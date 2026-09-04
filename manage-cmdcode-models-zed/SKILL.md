---
name: manage-cmdcode-models-zed
description: Add, remove, edit, list, or inspect individual CommandCode model entries in the Zed editor `settings.json` under `language_models.openai_compatible.CommandCode.available_models`. Use when the user asks to add/remove/edit one specific CommandCode / commandcode / MiniMax / minimax model in Zed.
---

# Manage CommandCode Models in Zed Editor

The CommandCode provider is registered under `language_models.openai_compatible.CommandCode` in `/Users/aidin/.config/zed/settings.json`. This skill edits specific entries within its `available_models` array — it does NOT replace the entire list (that is `sync-cmdcode-models-zed`).

## When to use

Trigger this skill when the user says any of:
- "add commandcode model X to zed"
- "remove minimax-m2.7 from zed"
- "edit the maxim_tokens for commandcode model X"
- "show me which commandcode models are in zed"
- "disable model X in zed commandcode"

Do NOT use this skill for a full list refresh — that is `sync-cmdcode-models-zed`.

## Files

- Settings file: `/Users/aidin/.config/zed/settings.json` (override with `ZED_SETTINGS` env var)
- Provider block path: `language_models.openai_compatible.CommandCode`
- Manage script: [scripts/manage_cmdcode_model.py](scripts/manage_cmdcode_model.py)

## Subcommands

| Command | Purpose |
|---|---|
| `list` | Print all model ids currently registered for CommandCode |
| `show <id>` | Print the full entry for one model |
| `add <id>` | Append a new entry (uses standard capability block; fetches `context_length` from API) |
| `remove <id>` | Drop the entry whose `name` matches `<id>` |
| `set <id> --max-tokens N` | Mutate one numeric field of an existing entry |
| `exists <id>` | Exit 0 if present, 1 if absent |

`<id>` is the exact `name` string Zed stores — e.g. `MiniMaxAI/MiniMax-M3`, `claude-sonnet-5`, `deepseek/deepseek-v4-pro`.

## Standard capability block

New entries use this block (matches the user's existing settings):

```json
{
  "reasoning_effort": "medium",
  "capabilities": {
    "tools": true,
    "images": true,
    "parallel_tool_calls": true,
    "prompt_cache_key": false,
    "chat_completions": true,
    "interleaved_reasoning": true,
    "max_tokens_parameter": false
  }
}
```

## Workflow

1. **Identify subcommand and target id** from the user's request. If unclear (e.g. "update that minimax model" without naming which), `list` first and ask.
2. **Back up the settings file** to `settings.json.bak.<unix-ts>` next to the original. **Every write is preceded by a backup — there is no flag to skip it.** Older backups beyond `--keep` (default 5) are pruned automatically.
3. **Run the matching subcommand** with `--dry-run` first when the change is non-trivial; show the diff to the user.
4. **Confirm** before any non-additive change. Additions are low-risk and may proceed without confirmation.
5. **Atomic write** via temp file + `os.replace`. Validate JSON after write.
6. **Report** the change, the backup path, and how many backups are retained, then remind the user to reload Zed.

## Run

```sh
python3 scripts/manage_cmdcode_model.py list
python3 scripts/manage_cmdcode_model.py show MiniMaxAI/MiniMax-M3
python3 scripts/manage_cmdcode_model.py add moonshotai/Kimi-K3
python3 scripts/manage_cmdcode_model.py remove deepseek/deepseek-v4-flash-fast
python3 scripts/manage_cmdcode_model.py set MiniMaxAI/MiniMax-M3 --max-tokens 800000
python3 scripts/manage_cmdcode_model.py --dry-run add claude-opus-5
```

Common flags (all subcommands): `--settings PATH`, `--api-url URL`, `--keep N` (retain N most recent `.bak.<ts>` files, default 5; `0` disables pruning). Mutating subcommands also accept `--dry-run`.

A backup is created before **every** write. There is no flag to disable backup — restore from the most recent `.bak.<ts>` if a write goes wrong.

## Validation

After any change:

```sh
python3 -c "import json,sys; json.load(open('/Users/aidin/.config/zed/settings.json'))" && echo OK
```

If the user wants the new model to appear as the default, point them to `agent.default_model` and `agent.favorite_models` in the same settings file — those reference the model `name` and are outside the CommandCode provider's scope.

## Field reference

Per-model entry fields the user may want to edit:

| Field | Type | Notes |
|---|---|---|
| `name` | string | Required; model id sent to the API |
| `max_tokens` | int | Total context window |
| `max_output_tokens` | int | Max generated tokens per call |
| `max_completion_tokens` | int | Some providers accept this instead of `max_tokens` |
| `reasoning_effort` | string | `low` / `medium` / `high` |
| `capabilities.*` | bool/object | See standard block above |

Field names mirror those in the existing CommandCode provider block. Edit via `set <id> --<field> <value>`.
