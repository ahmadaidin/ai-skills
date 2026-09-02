---
name: github-review
description: Reviews GitHub pull requests in the current repository, then publishes Indonesian review feedback and a signed priority guide through the GitHub CLI. Use when the user asks to review a specific PR, every open PR, or pull requests requiring review.
---

# GitHub Pull Request Review

## Start with scope interview

If the PR URL is not specified, use the Ask tool to ask exactly:

> PR mana yang ingin direview?

Offer these choices:

1. **Semua PR terbuka** — review every open pull request in the current repository.
2. **PR yang membutuhkan review** — review open pull requests GitHub marks as `review:required`.

The Ask tool automatically provides **Other**. In that answer, the user can paste a specific PR number or URL. Interpret a valid PR number or URL as the specific-PR scope; do not ask a follow-up question for it.

Do not infer scope from a vague request. If the user already supplied an unambiguous scope, confirm it in the same interview response and continue without another scope question.

## Discover pull requests

DO this ONLY IF the PR link is not provided.

Use `gh` in the current repository. Confirm authentication and repository identity first:

```sh
gh auth status
gh repo view --json nameWithOwner --jq .nameWithOwner
```

Select PRs as follows:

- Specific PR: `gh pr view <number-or-url> --json number,url,title,author,baseRefName,headRefName`
- All open: `gh pr list --state open --limit 100 --json number,url,title,author,baseRefName,headRefName`
- Review required: `gh pr list --state open --search "review:required" --limit 100 --json number,url,title,author,baseRefName,headRefName`

If a selected scope contains no PRs, report that result and stop. Never review the current user's own PR unless explicitly requested.

## Review each PR

For every selected or provided PR, obtain its complete metadata, changed files, diff, commits, and discussion through `gh pr view`, `gh pr diff`, and `gh api` as needed.

Then load and follow the `review` skill for that PR if the skill exists. Its fixed point is the PR base branch and its reviewed revision is the PR head revision. Preserve its two independent axes—**Standards** and **Spec**—when gathering findings. If the skill does not exist, review using language or framework idioms and best practices instead

Review only actionable defects introduced by the PR: architecture consistency, code quality, correctness, security, data loss, concurrency, API compatibility, missing required behavior, and documented-standard violations. Do not file subjective style feedback, findings already covered by tooling, or unrelated pre-existing issues.

## Publish feedback

All GitHub-visible review text MUST be in Bahasa Indonesia. Use the review provider/model and active agent harness to render this exact footer dynamically:

```md
**Reviewed by:** *<provider>/<model> with <agent_harness>*
```

Every PR main review body MUST include this priority guide and footer:

```md
## Panduan prioritas
- **P0 — Kritis:** risiko keamanan, kehilangan/korupsi data, atau layanan utama gagal.
- **P1 — Tinggi:** bug nyata atau perubahan kompatibilitas yang memblokir pengguna.
- **P2 — Sedang:** masalah perilaku penting yang perlu diperbaiki sebelum merge.
- **P3 — Rendah:** perbaikan non-kritis; jangan gunakan untuk preferensi gaya.

**Reviewed by:** *<provider>/<model> with <agent_harness>*
```

For each confirmed finding, ALWAYS use an inline review comment on the exact changed line UNLESS the finding scope is not the exact changed line. Use a normal PR-level comment only when no changed line accurately represents the defect. Each finding MUST state priority, evidence, impact, and a concrete requested correction.

If one or more P0–P2 findings exist, submit a GitHub review with `REQUEST_CHANGES`. Otherwise submit `APPROVE` only when the PR has no actionable findings; do not approve when review evidence is incomplete. Submit the main review through `gh pr review` or `gh api` as appropriate.

## Final report

Return a compact Indonesian summary: each reviewed PR URL, review outcome, count by priority, and whether GitHub publication succeeded. Quote API or permission failures exactly and do not claim comments or a review state that GitHub did not confirm.
