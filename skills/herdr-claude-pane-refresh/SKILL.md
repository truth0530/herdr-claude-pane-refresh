---
name: herdr-claude-pane-refresh
description: Diagnose update notices and Codex F2 warnings in Herdr. Resume eligible Claude Code or Codex panes in their original conversations when requested.
license: MIT
---

For Codex panes, follow [Codex pane maintenance](references/codex-pane-maintenance.md).

To update every pane, follow [agent update notes](../herdr-workspace-operations/references/agent-update.md). Select panes by comparing the running version with the installed version. Send `/restart` to idle Claude panes whose version supports it. Use the steps below for older or Windows Claude panes, where `/restart` is unknown.

For Claude panes, run `pane_refresh.py` from the repository checkout inside the same local Herdr session. Read the repository README for requirements and recovery steps.

1. Run `python3 pane_refresh.py`. Report update failures and pending restarts separately, including unknown screens and excluded panes. The pending notice can say `Update installed · Restart to update` or `Update installed · /restart to apply`. Use `--pane` for a requested subset and `--exclude` for panes the user wants left alone.
2. Apply only if the user requests a restart. Use python3 pane_refresh.py --apply with the agreed scope. Treat command and messaging panes as protected. Use --last for additional protected panes and notify the user before processing them. The CLI scans screens in parallel and resumes one pane at a time.
3. Report the result for each pane. A confirmed success requires the original session ID and a clear footer. Inspect uncertain deliveries before issuing any more input. Keep real session IDs, conversation content and paths with personal information out of shared reports.
