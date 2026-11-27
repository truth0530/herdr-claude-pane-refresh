---
name: herdr-claude-pane-refresh
description: Preview Herdr Claude Code panes with a stale Auto-update failed footer and, if requested, resume eligible panes in their original conversations.
license: MIT
---

Run pane_refresh.py from the checkout of this skill's repository, inside the same local Herdr session. Read the repository README for requirements and recovery steps.

1. Run python3 pane_refresh.py and report the preview, including unknown screens and excluded panes. Use --pane for a requested subset and --exclude for panes the user wants left alone.
2. Apply only if the user requests a restart. Use python3 pane_refresh.py --apply with the agreed scope. Treat command and messaging panes as protected. Use --last for additional protected panes and notify the user before processing them. The CLI scans screens in parallel and resumes one pane at a time.
3. Report the result for each pane. A confirmed success requires the original session ID and a clear footer. Inspect uncertain deliveries before issuing any more input. Keep real session IDs, conversation content and paths with personal information out of shared reports.
