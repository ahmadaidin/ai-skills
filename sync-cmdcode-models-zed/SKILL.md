---
name: sync-cmdcode-models-zed
description: Refresh the `CommandCode` provider's `available_models` list in the Zed editor `settings.json` against the live CommandCode `/v1/models` API. Use when the user asks to update, sync, refresh, or pull the latest CommandCode / commandcode / MiniMax / minimax models in Zed.
---

# Sync CommandCode Models in Zed Editor

The CommandCode provider is registered under `language_models.openai_compatible.CommandCode` in `/Users/aidin/.config/zed/settings.json`. This skill replaces its `available_models` array with the authoritative list served by `https://api.commandcode.ai/provider/v1/models`.

## When to use

Trigger this skill when the user says any of:
- "update commandcode models in zed"
- "refresh zed commandcode models"
- "sync zed commandcode settings"
- "pull latest minimax models into zed"
- "commandcode models are out of date in zed"

Do NOT use this skill for adding/removing a single model — that is the `manage-cmdcode-models-zed` skill.

## Files

- Settings file: `/Users/aidin/.config/zed/settings.json` (override with `ZED_SETTINGS` env var)
- Provider block path: `language_models.openai_compatible.CommandCode`
- Sync script: [scripts/sync_cmdcode_models.py](scripts/sync_cmdcode_models.py)

## Workflow

1. **Confirm scope.** If the user did not say "all" or "everything", ask whether they want a full replace or to keep existing entries. Default: full replace.
2. **Back up the settings file.** Copy to `settings.json.bak.<unix-ts>` next to the original. **Every write is preceded by a backup — there is no flag to skip it.** Older backups beyond `--keep` (default 5) are pruned automatically.
3. **Fetch live models** from `https://api.commandcode.ai/provider/v1/models`. The endpoint returns `{"object":"list","data":[{"id":...,"context_length":...}]}`. No API key is required for listing.
4. **Build the replacement array** using the standard capability block from the existing CommandCode entries (see below). Map each `id` → `name`, `context_length` → `max_tokens`, and derive `max_output_tokens` = `min(500000, max_tokens)`, `max_completion_tokens` = `max_tokens`.
5. **Atomic write.** Write to a temp file, then `os.replace` into place.
6. **Validate** with the lenient parser (strips `//` comments and trailing commas) against the original path.
7. **Report.** Print a short summary: added / removed / unchanged counts, total model count, backup path, and how many backups are retained.

## Standard capability block

Every model under `available_models` uses this block (matches the user's existing settings):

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

## Run

Default invocation (replace CommandCode list with live API):

```sh
python3 scripts/sync_cmdcode_models.py
```

Useful flags:

| Flag | Effect |
|---|---|
| `--settings PATH` | Override settings file location |
| `--additive` | Keep existing entries; only add missing ids |
| `--prune` | Drop ids no longer returned by the API |
| `--keep N` | Retain the N most recent `.bak.<ts>` files (default 5; `0` disables pruning) |
| `--dry-run` | Print diff and exit without writing |
| `--api-url URL` | Override the models endpoint |

A backup is created before **every** write. There is no flag to disable backup — restore from the most recent `.bak.<ts>` if a write goes wrong.

After any change, the user must reload Zed (`cmd-shift-p` → "reload window") for the new model list to appear in the model picker.

## Verification

After a successful sync:

```sh
python3 -c "import json; d=json.load(open('/Users/aidin/.config/zed/settings.json')); ms=d['language_models']['openai_compatible']['CommandCode']['available_models']; print(f'{len(ms)} models'); print('\n'.join(m['name'] for m in ms))"
```

The count should equal the live API count. Zed's model picker should show all entries after reload.
