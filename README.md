# herdr Claude Pane Refresh

> Apply now sends `/restart` by default. Claude updates in place and keeps the process, session and launch flags. Use `--method exit` for older builds that answer `Unknown command: /restart`. For Codex and Antigravity CLI panes, see the [agent update notes](skills/herdr-workspace-operations/references/agent-update.md).

Find Claude Code panes that run an older version than the one installed, show **Auto-update failed**, or show an installed update awaiting restart. The restart notice can read **Update installed · Restart to update** or **Update installed · /restart to apply**. Preview all panes in one command. Once the installation is healthy, an explicit apply request restarts eligible panes in place, one pane at a time. The `exit` method instead exits each pane and resumes its exact conversation in the same working folder.

## Install and use

Use Python 3.10+ with herdr 0.9.5 and Claude Code. There are no Python dependencies. Clone this repository and run the tool from a controlling pane in the local herdr session. Apply mode currently supports macOS and Linux. The `exit` method also needs a default Claude configuration directory and an ordinary zsh or bash shell.

~~~sh
git clone https://github.com/truth0530/herdr-claude-pane-refresh.git
cd herdr-claude-pane-refresh

python3 pane_refresh.py                          # read-only preview
python3 pane_refresh.py --apply --pane wA:p1      # one reviewed pane
python3 pane_refresh.py --apply --exclude wA:p2 --last wA:p3
python3 pane_refresh.py --apply --method exit --pane wA:p4   # build without /restart
~~~

![Illustrated herdr demo. A restart request clears warnings in eligible Claude panes while the active pane stays on its task.](docs/pane-refresh-demo.gif)

The GIF uses sample panes to illustrate the agent workflow. The commands above run the standalone CLI.

Replace the example coordinates with values from the preview. Repeat --pane, --exclude, or --last to select multiple panes. An unscoped --apply acts on the current preview's candidates. The tool reports protected command and messaging panes immediately before processing them at the end. Use --exclude to keep a pane out of a run.

The preview first prints the installed version from `claude --version`. It reports update failures, pending restarts and outdated panes separately, alongside clear and unreadable footers. A pane is outdated when its running version, read from the foreground process name, is older than the installed one even though no notice is visible. Each row ends with the running version, and the summary counts every older build, including panes whose screen is too small to check. A pane already on the installed version is not restarted even if it shows a failed-update notice, because restarting the same build cannot fix the install; check it with `claude doctor`. Each row shows the pane's activity, update notice and selection reason. If either update notice remains after resume, inspect the installation with `claude doctor`.

## What the tool verifies

- It reads visible screens in a bounded pool of eight workers. Pane and terminal IDs drive selection, regardless of labels, tabs or workspaces. Conversation text alone cannot match the footer. A scrolled-up screen is classified as unknown.
- It skips the controlling pane, focused panes, visible drafts, working or blocked agents and ambiguous launches. Apply rechecks the pane, session ID and footer immediately before sending input.
- `/restart` mode succeeds only when the same session returns ready on the installed version with no update notice. `Unknown command: /restart` and the Claude settings warning dialog are reported without sending more input. Launch flags are kept, so custom flags are allowed.
- The `exit` method rechecks the exact terminal, title, working folder and foreground process before sending /exit. The same UUID must identify a unique local transcript. Its project folder, recorded title and working-folder history must agree with the pane. A tool's last working directory can differ from the launch folder, so the last JSONL record alone is insufficient. An unreadable or changing transcript is a reason to skip.
- herdr queues the command and Enter together. Before resuming, the tool checks for the same shell, an empty prompt and Claude's exit receipt with the exact resume ID. It verifies the resumed ID and visible footer before moving to the next pane. Apply runs use a per-user advisory lock.
- The tool writes no update or user settings and does not remove update records. A persisted update failure blocks apply. The `exit` method also skips custom Claude flags, unsupported shells and ambiguous foreground-group processes.

The parallel read phase is inexpensive. Serial resume limits the interruption to one pane and makes it possible to verify the shell and the resumed conversation before the next exit. A whole-server restart and parallel pane exits have a wider failure scope. herdr does not provide an atomic focus-and-input check, so avoid typing in panes included in an apply run. A check can miss a focus change that happens immediately before input is sent.

## Recover after a failure

If a pane was skipped before exit, its conversation is still running. If delivery was uncertain, inspect the pane before sending anything again. If Claude has exited and the pane is visibly at an empty shell prompt, copy the exact resume command Claude printed and run it in the original working folder. Confirm the session in Claude with /status. Use the full ID and avoid selecting the newest conversation in a shared folder. If the wrong conversation is already open or a prompt is awaiting approval, inspect it before taking further action. When the old session opens but its warning persists, inspect the current update record with claude doctor.

## Validation

~~~sh
python3 -m unittest discover -s tests -v
python3 tests/benchmark.py
~~~

The read-only live test scanned 21 Claude panes across a herdr layout with 47 panes and 21 tabs in 0.031 s. Repeated read calls against the existing panes took a median of 0.055 s for 50 calls and 0.113 s for 100. These repeats measure CLI read throughput on the existing layout.

The synthetic benchmark assigns duplicate labels to different pane and session IDs. It adds 12 ms of simulated latency per read and compares a few tabs with one tab per pane. Recorded medians with eight workers were about 0.10 s for 50 panes and 0.19 s for 100 panes. Serial reads were about 0.72 s and 1.44 s. This benchmark can run without herdr and does not create real tabs.

Two approved non-critical Claude panes were refreshed in a live test on macOS with zsh. Both retained their session IDs and cleared the warning. Tests exercise duplicate IDs and labels, unreadable transcripts, wrong folders, focus changes, pending input, stale scrollback, a wrong exit receipt, a wrong resumed ID and command-delivery uncertainty. After the live test, extra rechecks for scrolled panes, replaced terminals and partial shell commands were verified in the test harness and against read-only live inventory.

A fleet-wide run on 2026-12-06 covered every pane on a macOS Herdr server (Claude 43, Codex 25, Antigravity CLI 4) and a remote Windows machine. Each pane was handled one at a time.

- Claude versions with `/restart` updated in place. The PID, session and launch flags stayed the same, at about 3 seconds per pane.
- Older Claude builds and the Windows panes used `/exit` and then the exact resume command Claude printed.
- Codex panes resumed with `codex resume <ID>` plus their original flags.
- Antigravity CLI panes resumed with `agy --conversation=<ID>`.

The [agent update notes](skills/herdr-workspace-operations/references/agent-update.md) record the procedure, timings and skip rules. `pane_refresh.py` automates the Claude part: `/restart` by default and `/exit` with resume through `--method exit`.

## Agent skills

Use the [workspace operations skill](skills/herdr-workspace-operations/SKILL.md) for guided Claude model switching, workspace and pane naming, and guarded session resume. Install it by copying the full skill folder into your agent's skill directory, such as `~/.agents/skills/` or `~/.claude/skills/`. The Python CLI automates the Claude update warning workflow. The [refresh-only skill](skills/herdr-claude-pane-refresh/SKILL.md) documents that workflow separately.

MIT license. See [LICENSE](LICENSE).
