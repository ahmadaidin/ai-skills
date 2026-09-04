#!/usr/bin/env python3
"""Sync CommandCode provider's available_models in Zed settings.json.

Replaces ONLY the `language_models.openai_compatible.CommandCode.available_models`
array with the authoritative list from the CommandCode /v1/models endpoint.
Everything else (comments, formatting, other providers, agent config) is preserved
byte-for-byte.

Workflow:
  1. Read the original file as text.
  2. Locate the CommandCode provider block by string match.
  3. Parse the inner available_models array (lenient JSON).
  4. Fetch live models, build replacement entries.
  5. Splice the replacement array back into the original text.
  6. Backup original, atomic write, validate via lenient parse.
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
            "User-Agent": "zed-cmdcode-sync/1.0 (+https://zed.dev)",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
        payload = json.load(resp)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list) or not data:
        raise SystemExit("API returned no models")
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
    """Return (start, end) char offsets of the value following `"<key>":`.

    Skips over nested braces/brackets via depth tracking.
    """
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


def find_inner_block(outer_text: str, key: str) -> tuple[int, int]:
    """Find a key inside outer_text (which starts at '[' or '{' and ends at the matching close)."""
    return find_block(outer_text, key)


def get_provider_block(text: str) -> tuple[int, int]:
    """Return offsets of the CommandCode provider object within language_models.openai_compatible."""
    lm_start, lm_end = find_block(text, "language_models")
    oai_text = text[lm_start:lm_end]
    oai_start, oai_end = find_inner_block(oai_text, "openai_compatible")
    abs_start = lm_start + oai_start
    abs_end = lm_start + oai_end
    oai_inner = text[abs_start:abs_end]
    cc_start, cc_end = find_inner_block(oai_inner, "CommandCode")
    return abs_start + cc_start, abs_start + cc_end


def get_available_models_block(text: str) -> tuple[int, int]:
    cc_start, cc_end = get_provider_block(text)
    cc_inner = text[cc_start:cc_end]
    am_start, am_end = find_inner_block(cc_inner, "available_models")
    return cc_start + am_start, cc_start + am_end


def format_entry(entry: dict, indent: str) -> str:
    """Render an entry matching the user's existing indent. Builds lines without
    trailing commas first, then inserts commas between every adjacent pair."""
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


def detect_indent(text: str, block_start: int) -> tuple[str, str]:
    """Return (indent_for_array_close, indent_for_items) based on the item indent in
    the existing array. We look at the first array element's indent — that's the
    canonical item indent for this array."""
    # Find the first '{' or '[' after block_start that opens an item.
    i = block_start + 1
    while i < len(text):
        c = text[i]
        if c in " \t\r\n":
            i += 1
            continue
        if c in "[{]":
            # Walk back to start of line to capture the item indent.
            line_start = text.rfind("\n", 0, i) + 1
            item_indent = text[line_start:i]
            # Base indent = the indent of the closing line; matches item indent level minus 2.
            base_indent = item_indent[:-2] if len(item_indent) >= 2 else ""
            return base_indent, item_indent
        break
    return "", "  "


def backup(path: Path, keep: int = 5) -> Path:
    """Copy settings to a timestamped .bak.<ts> file and prune older backups.

    Keeps the most recent `keep` backups (default 5). Older ones are deleted.
    Returns the new backup path.
    """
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--settings", type=Path, default=Path(os.environ.get("ZED_SETTINGS", DEFAULT_SETTINGS)))
    ap.add_argument("--api-url", default=DEFAULT_API)
    ap.add_argument("--additive", action="store_true", help="keep existing entries, only add missing ids")
    ap.add_argument("--prune", action="store_true", help="drop ids no longer in API response")
    ap.add_argument("--keep", type=int, default=5, help="number of .bak files to retain (default 5; 0 disables pruning)")
    ap.add_argument("--dry-run", action="store_true", help="print diff and exit without writing")
    args = ap.parse_args()

    settings_path: Path = args.settings
    if not settings_path.is_file():
        raise SystemExit(f"settings file not found: {settings_path}")

    text = settings_path.read_text()
    am_start, am_end = get_available_models_block(text)
    array_text = text[am_start:am_end]
    existing = lenient_loads(array_text)

    live = fetch_models(args.api_url)
    live_entries = [build_model_entry(m) for m in live]
    live_by_name = {e["name"]: e for e in live_entries}
    existing_names = {e["name"] for e in existing if isinstance(e, dict)}

    if args.additive and args.prune:
        merged = [e for e in existing if isinstance(e, dict) and e.get("name") in live_by_name]
        added = sorted(set(live_by_name) - existing_names)
        removed = sorted(existing_names - set(live_by_name))
    elif args.additive:
        merged = list(existing) + [live_by_name[n] for n in sorted(set(live_by_name) - existing_names)]
        added = sorted(set(live_by_name) - existing_names)
        removed = []
    else:
        merged = live_entries
        added = sorted(set(live_by_name) - existing_names)
        removed = sorted(existing_names - set(live_by_name))

    base_indent, item_indent = detect_indent(text, am_start)
    new_array = format_array(merged, base_indent, item_indent)
    new_text = text[:am_start] + new_array + text[am_end:]

    summary = {
        "previous_count": len(existing),
        "new_count": len(merged),
        "added": added,
        "removed": removed,
        "api_count": len(live_entries),
    }

    if args.dry_run:
        print(json.dumps(summary, indent=2))
        print("--- preview (first 40 lines of new available_models block) ---")
        for line in new_array.splitlines()[:40]:
            print(line)
        return 0

    backup_path = backup(settings_path, keep=args.keep)
    write_atomic(settings_path, new_text)
    # Validate via lenient parse — Zed's stricter parser may differ; lenient is our contract.
    with settings_path.open() as f:
        lenient_loads(f.read())

    print(f"backed up: {backup_path}")
    if args.keep > 0:
        remaining = sum(1 for _ in settings_path.parent.glob(settings_path.name + ".bak.*"))
        print(f"backup retention: kept {min(args.keep, remaining)} of {remaining} .bak files")
    print(f"wrote: {settings_path}")
    print(f"models: {summary['previous_count']} -> {summary['new_count']} (api: {summary['api_count']})")
    if added:
        print(f"added ({len(added)}): {', '.join(added)}")
    if removed:
        print(f"removed ({len(removed)}): {', '.join(removed)}")
    print("reload Zed (cmd-shift-p → reload window) for changes to take effect")
    return 0


if __name__ == "__main__":
    sys.exit(main())
