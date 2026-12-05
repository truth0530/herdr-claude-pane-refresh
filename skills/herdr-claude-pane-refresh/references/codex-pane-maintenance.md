# Codex pane maintenance

Use Herdr to inspect the user-specified Codex panes. Apply installation, configuration and restart changes when the user requests the corresponding action. Use the Claude refresher for Claude panes.

## Read the warnings and versions

1. Confirm the pane still belongs to Codex, is idle or done, and has an empty composer. Read the visible footer for a warning count and the F2 hint. On a short pane, report when the footer or warning text cannot be read.
2. Open F2 and read the warning text and category. Use the arrows to navigate. To close with warnings retained, return to the first entry, use `k` to keep each warning, and verify the composer and badge return. Wait for the next entry before sending another key. Esc dismisses displayed entries. [Warning viewer source](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/tui/src/bottom_pane/warnings_view.rs)
3. `codex --version` reports the version a shell launches. To verify a running pane, identify its foreground Codex PID with `herdr pane process-info --pane <pane>`. Read the binary from the startup UI or match the process executable to the file on disk before querying that file's version. On macOS, `lsof -a -p <PID> -d txt -F fin` exposes the executable path and inode. If the file was replaced, its current version alone cannot identify the old process.

## Repair and verify

- To update a supported Codex install, run `codex update` once and check `codex --version` after it succeeds. One install can serve several panes.
- For a dual-source hooks warning, inspect both files and preserve each hook's original matcher, command, timeout, enabled state, approval and order. A read-only `hooks/list` request to `codex app-server --stdio` can show effective hooks for the target working directories. Compare the reported hash, trust status and order before and after consolidation. Codex 0.173.0 loads JSON hooks before TOML hooks in the same layer. Its approval key includes source path, event, matcher group index and handler index. Carry an existing approval to the new key only for the identical hook and confirm that Codex still reports it trusted. Keep a private backup of both sources. [Hook discovery source](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/hooks/src/engine/discovery.rs)
- For a deprecated setting, compare effective values before and after editing. In Codex 0.173.0, removing an explicit `[features].multi_agent = true` uses the same V1 default. Verify the effective values of `multi_agent` and `multi_agent_v2` with `codex features list`. Check the installed version's defaults before generalizing the change. [Feature defaults](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/features/src/lib.rs)

## Resume one pane at a time

1. Record the full thread ID, terminal and shell identity, working folder and existing launch flags. Match the thread ID and folder to the saved session metadata and check for duplicate open copies. Recheck focus, activity and the empty composer immediately before sending `herdr pane run <pane> /exit`.
2. Verify that the same terminal returned to an empty shell and that Codex's exit receipt contains the expected ID. Confirm no other pane opened that ID. In the original working folder run `codex resume <ID>` with the original required flags, such as `--no-daemon`.
3. Verify the same working folder, active thread and new process version, then check the footer or F2. Herdr may temporarily omit the resumed thread ID. In that case use the new foreground process's exact resume argument together with the saved thread title, working folder and visibly restored conversation. If the outcome is uncertain, inspect the pane before sending any input again.
4. Report newly observed warnings separately from the original ones. A resume-model warning can describe a deliberate model change after the last recorded turn. Preserve the user's model selection and report the difference before changing it.
