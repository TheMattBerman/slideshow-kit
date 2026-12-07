# Agent Instructions

This file provides cross-agent system-prompt context. Claude Code, Codex, and any agent that reads SKILL.md skills read this when slideshow-kit is loaded.

## What this kit does

Composes brand-DNA-driven carousel generation with optional daily-loop orchestration. Read `SKILL.md` for routing logic.

## Hard rules

1. **Live-spend gating.** New brands default to `mode: "draft"` for the first 7 daily runs. Image generation never spends without `--live` (and `--yes` when non-interactive). Rerolls stay inside `--max-images`. Only build posts from runs with `qa_status: "pass"`.
2. **Save-first.** Generated images get downloaded to local disk immediately. Never reference an ephemeral provider URL as the canonical artifact.
3. **Decoupling.** Telegram failures never block postiz publishing. Postiz failures never block Telegram alerts.
4. **No fabrication.** When extracting brand DNA from interviews, never invent specifics the user didn't provide. Use clearly-marked placeholders (`<TODO: confirm with user>`).
5. **No XML tags in skill bodies.** Use markdown headings only. References stay one level deep (no chained imports).

## Cross-agent invocation

When the daily-loop workflow says to invoke a trend skill (for example `last30`, if one is available), each agent uses its native skill mechanism:
- Claude Code: `Skill` tool
- Codex: skill invocation per Codex docs
- Other agents: whatever loads SKILL.md skills for that host

## Conventions

- All bash: `set -euo pipefail`
- Paths: forward slashes only
- Dates: ISO 8601 (`YYYY-MM-DD`)
- Brand workspaces: `$SLIDESHOW_BRANDS_ROOT/<slug>/` (see `references/brand-management.md` for the resolution order)
- Logs: per-run dir at `$SLIDESHOW_BRANDS_ROOT/<slug>/runs/<date>/`
- Global config: `${XDG_CONFIG_HOME:-~/.config}/slideshow-kit/config.json`
