#!/usr/bin/env python3
"""Add/remove/edit individual CommandCode model entries in Zed settings.json.

Uses surgical text replacement so the rest of the file (comments, other providers,
agent config) is preserved byte-for-byte. Targets only
`language_models.openai_compatible.CommandCode.available_models`.

Subcommands:
  list                print all model ids currently registered for CommandCode
  show <id>           print the full entry for one model
  exists <id>         exit 0 if present, 1 if absent
  add <id>            append a new entry (fetches context_length from API)
  remove <id>         drop the entry whose name matches <id>
  set <id> --<field>  mutate one field of an existing entry
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_SETTINGS = Path.home() / ".config" / "zed" / "settings.json"
DEFAULT_API = "https://api.commandcode.ai/provider/v1/models"

STANDARD_CAPABILITIES = {
    "tools": True,
    "images": True,
    "parallel_tool_calls": True,
    "prompt_cache_key": False,
    "chat_completions": True,
    "interleaved_reasoning": True,
    "max_tokens_parameter": False,
}

MUTABLE_FIELDS = {
    "max_tokens": int,
    "max_output_tokens": int,
    "max_completion_tokens": int,
    "reasoning_effort": str,
    "name": str,
}


def lenient_loads(text: str):
    cleaned = "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("//")
    )
    cleaned = re.sub(r",(\s*[}\]])", r"\1", cleaned)
    return json.loads(cleaned)


def fetch_models(api_url: str) -> list[dict]:
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/json",
            "User-Agent": "zed-cmdcode-manage/1.0 (+https://zed.dev)",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
        payload = json.load(resp)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise SystemExit("API returned unexpected payload")
    return data


def build_model_entry(model: dict) -> dict:
    model_id = model["id"]
    ctx = int(model.get("context_length") or 200000)
    max_output = 500000 if ctx >= 1000000 else ctx
    return {
        "name": model_id,
        "max_tokens": ctx,
        "max_output_tokens": max_output,
        "max_completion_tokens": ctx,
        "reasoning_effort": "medium",
        "capabilities": dict(STANDARD_CAPABILITIES),
    }


def find_block(text: str, key: str) -> tuple[int, int]:
    """Return offsets of the value following `"<key>":` in text."""
    pattern = re.compile(r'"' + re.escape(key) + r'"\s*:\s*')
    match = pattern.search(text)
    if not match:
        raise SystemExit(f"key not found: {key}")
    start = match.end()
    while start < len(text) and text[start] in " \t\r\n":
        start += 1
    if start >= len(text) or text[start] not in "[{":
        raise SystemExit(f"unexpected value at: {key}")
    open_ch, close_ch = text[start], "]" if text[start] == "[" else "}"
    depth = 0
    in_str = False
    escape = False
    i = start
    while i < len(text):
        c = text[i]
        if in_str:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == open_ch:
                depth += 1
            elif c == close_ch:
                depth -= 1
                if depth == 0:
                    return start, i + 1
        i += 1
    raise SystemExit(f"unterminated block: {key}")


def get_available_models_block(text: str) -> tuple[int, int]:
    lm_start, lm_end = find_block(text, "language_models")
    oai_text = text[lm_start:lm_end]
    oai_start, oai_end = find_block(oai_text, "openai_compatible")
    abs_start = lm_start + oai_start
    abs_end = lm_start + oai_end
    oai_inner = text[abs_start:abs_end]
    cc_start, cc_end = find_block(oai_inner, "CommandCode")
    cc_inner = text[abs_start + cc_start:abs_start + cc_end]
    am_start, am_end = find_block(cc_inner, "available_models")
    return abs_start + cc_start + am_start, abs_start + cc_start + am_end


def detect_indent(text: str, block_start: int) -> tuple[str, str]:
    """Return (indent_for_array_close, indent_for_items) based on the item indent in
    the existing array."""
    i = block_start + 1
    while i < len(text):
        c = text[i]
        if c in " \t\r\n":
            i += 1
            continue
        if c in "[{]":
            line_start = text.rfind("\n", 0, i) + 1
            item_indent = text[line_start:i]
            base_indent = item_indent[:-2] if len(item_indent) >= 2 else ""
            return base_indent, item_indent
        break
    return "", "  "


def format_entry(entry: dict, indent: str) -> str:
    """Render an entry. Build blocks without commas, then join with commas."""
    order = ["name", "max_tokens", "max_output_tokens", "max_completion_tokens",
             "reasoning_effort", "capabilities"]
    inner = indent + "  "
    blocks: list[str] = []
    for key in order:
        if key not in entry:
            continue
        if key == "capabilities":
            cap = entry["capabilities"]
            deep = inner + "  "
            inner_lines = [
                f'{deep}"{k}": {"true" if v else "false"}' for k, v in cap.items()
            ]
            cap_body = ",\n".join(inner_lines)
            cap_block = f'{inner}"capabilities": {{\n{cap_body}\n{inner}}}'
            blocks.append(cap_block)
            continue
        value = entry[key]
        if isinstance(value, str):
            blocks.append(f'{inner}"{key}": "{value}"')
        elif isinstance(value, bool):
            blocks.append(f'{inner}"{key}": {"true" if value else "false"}')
        elif isinstance(value, int):
            blocks.append(f'{inner}"{key}": {value}')

    body = ",\n".join(blocks)
    return f"{indent}{{\n{body}\n{indent}}}"


def format_array(entries: list[dict], base_indent: str, item_indent: str) -> str:
    if not entries:
        return "[]"
    body = ",\n".join(format_entry(e, item_indent) for e in entries)
    return f"[\n{body}\n{base_indent}]"


def backup(path: Path, keep: int = 5) -> Path:
    """Copy settings to a timestamped .bak.<ts> file and prune older backups."""
    backup_path = path.with_suffix(f".json.bak.{int(time.time())}")
    shutil.copy2(path, backup_path)
    prune_backups(path, keep)
    return backup_path


def prune_backups(path: Path, keep: int) -> int:
    """Delete oldest backups beyond `keep`. Returns count deleted."""
    if keep <= 0:
        return 0
    pattern = path.name + ".bak."
    backups = []
    for entry in path.parent.iterdir():
        if entry.name.startswith(pattern):
            try:
                ts = int(entry.name[len(pattern):])
                backups.append((ts, entry))
            except ValueError:
                continue
    backups.sort(reverse=True)
    deleted = 0
    for ts, entry in backups[keep:]:
        try:
            entry.unlink()
            deleted += 1
        except OSError:
            pass
    return deleted


def write_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".settings.", suffix=".json.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_state(text: str) -> tuple[list, int, int, tuple[str, str]]:
    am_start, am_end = get_available_models_block(text)
    entries = lenient_loads(text[am_start:am_end])
    base_indent, item_indent = detect_indent(text, am_start)
    return entries, am_start, am_end, (base_indent, item_indent)


def find_by_name(entries: list, model_id: str) -> int:
    for idx, e in enumerate(entries):
        if isinstance(e, dict) and e.get("name") == model_id:
            return idx
    return -1


def cmd_list(entries: list, *_: Any) -> int:
    for e in entries:
        if isinstance(e, dict):
            print(e.get("name", "<unnamed>"))
    return 0


def cmd_show(entries: list, model_id: str, *_: Any) -> int:
    idx = find_by_name(entries, model_id)
    if idx < 0:
        print(f"not found: {model_id}", file=sys.stderr)
        return 1
    print(json.dumps(entries[idx], indent=2))
    return 0


def cmd_exists(entries: list, model_id: str, *_: Any) -> int:
    return 0 if find_by_name(entries, model_id) >= 0 else 1


def cmd_add(entries: list, model_id: str, *, api_url: str, dry_run: bool) -> int:
    if find_by_name(entries, model_id) >= 0:
        print(f"already present: {model_id}")
        return 0
    live = fetch_models(api_url)
    match = next((m for m in live if m.get("id") == model_id), None)
    if match is None:
        print(f"id not in API: {model_id}", file=sys.stderr)
        return 2
    new_entry = build_model_entry(match)
    if dry_run:
        print(json.dumps({"would_add": new_entry}, indent=2))
        return 0
    entries.append(new_entry)
    print(f"added: {model_id}")
    return 0


def cmd_remove(entries: list, model_id: str, *, dry_run: bool) -> int:
    idx = find_by_name(entries, model_id)
    if idx < 0:
        print(f"not found: {model_id}", file=sys.stderr)
        return 1
    if dry_run:
        print(json.dumps({"would_remove": entries[idx]}, indent=2))
        return 0
    entries.pop(idx)
    print(f"removed: {model_id}")
    return 0


def cmd_set(entries: list, model_id: str, *, field: str, value: str, dry_run: bool) -> int:
    if field not in MUTABLE_FIELDS:
        raise SystemExit(
            f"field not editable: {field}; allowed: {', '.join(sorted(MUTABLE_FIELDS))}"
        )
    idx = find_by_name(entries, model_id)
    if idx < 0:
        print(f"not found: {model_id}", file=sys.stderr)
        return 1
    target = entries[idx]
    cast = MUTABLE_FIELDS[field]
    new_value = cast(value)
    if dry_run:
        print(
            json.dumps(
                {"would_change": {"name": model_id, "field": field, "from": target.get(field), "to": new_value}},
                indent=2,
            )
        )
        return 0
    target[field] = new_value
    print(f"updated: {model_id}.{field} = {new_value}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--settings", type=Path, default=Path(os.environ.get("ZED_SETTINGS", DEFAULT_SETTINGS)))
    ap.add_argument("--api-url", default=DEFAULT_API)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep", type=int, default=5, help="number of .bak files to retain (default 5; 0 disables pruning)")

    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p_show = sub.add_parser("show")
    p_show.add_argument("model_id")
    p_exists = sub.add_parser("exists")
    p_exists.add_argument("model_id")
    p_add = sub.add_parser("add")
    p_add.add_argument("model_id")
    p_rm = sub.add_parser("remove")
    p_rm.add_argument("model_id")
    p_set = sub.add_parser("set")
    p_set.add_argument("model_id")
    p_set.add_argument("--max-tokens", dest="max_tokens", default=None)
    p_set.add_argument("--max-output-tokens", dest="max_output_tokens", default=None)
    p_set.add_argument("--max-completion-tokens", dest="max_completion_tokens", default=None)
    p_set.add_argument("--reasoning-effort", dest="reasoning_effort", default=None)
    p_set.add_argument("--name", dest="name", default=None)

    args = ap.parse_args()
    if not args.settings.is_file():
        raise SystemExit(f"settings file not found: {args.settings}")

    text = args.settings.read_text()
    entries, am_start, am_end, indents = load_state(text)
    base_indent, item_indent = indents

    rc = 1
    if args.cmd == "list":
        return cmd_list(entries)
    if args.cmd == "show":
        return cmd_show(entries, args.model_id)
    if args.cmd == "exists":
        return cmd_exists(entries, args.model_id)
    if args.cmd == "add":
        rc = cmd_add(entries, args.model_id, api_url=args.api_url, dry_run=args.dry_run)
    elif args.cmd == "remove":
        rc = cmd_remove(entries, args.model_id, dry_run=args.dry_run)
    elif args.cmd == "set":
        candidates = {
            "max_tokens": args.max_tokens,
            "max_output_tokens": args.max_output_tokens,
            "max_completion_tokens": args.max_completion_tokens,
            "reasoning_effort": args.reasoning_effort,
            "name": args.name,
        }
        chosen = [(k, v) for k, v in candidates.items() if v is not None]
        if len(chosen) != 1:
            raise SystemExit("set requires exactly one --field flag")
        field, value = chosen[0]
        rc = cmd_set(entries, args.model_id, field=field, value=value, dry_run=args.dry_run)

    if args.dry_run or rc != 0:
        return rc

    new_array = format_array(entries, base_indent, item_indent)
    new_text = text[:am_start] + new_array + text[am_end:]
    backup_path = backup(args.settings, keep=args.keep)
    write_atomic(args.settings, new_text)
    with args.settings.open() as f:
        lenient_loads(f.read())

    print(f"backed up: {backup_path}")
    if args.keep > 0:
        remaining = sum(1 for _ in args.settings.parent.glob(args.settings.name + ".bak.*"))
        print(f"backup retention: kept {min(args.keep, remaining)} of {remaining} .bak files")
    print(f"wrote: {args.settings}")
    print("reload Zed (cmd-shift-p → reload window) for changes to take effect")
    return rc


if __name__ == "__main__":
    sys.exit(main())
