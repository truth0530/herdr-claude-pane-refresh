import copy
import json
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import UUID

from pane_refresh import Guard, Herdr, inspect, refresh, report_result, scan


SID = str(UUID(int=1001))
OTHER = str(UUID(int=1002))
CONTROL = "  ⏵⏵ auto mode on (shift+tab to cycle)\n"
FRAME = "─" * 80 + "\n"
CLEAR = FRAME + "❯\n" + FRAME + CONTROL
FOOTER = "  ✘ Auto-update failed · Run claude doctor\n" + CLEAR
RESTART_FOOTER = "  ✔ Update installed · Restart to update\n" + CLEAR
BACKGROUND_EXIT = (
    "Background work is running\n  The following will stop when you exit:\n"
    + "  shell · test command\n" * 4
    + "  ❯ 1. Exit and stop tasks\n"
    "    2. Move to background and exit\n    3. Stay\n"
    "  Enter to confirm · Esc to cancel\n"
)


def pane(pane_id="wA:p1", sid=SID, cwd="/tmp/example", **overrides):
    return {
        "pane_id": pane_id,
        "tab_id": "wA:t1",
        "label": "same pane name",
        "terminal_id": f"test-{pane_id}",
        "terminal_title_stripped": "Example conversation",
        "agent": "claude",
        "agent_status": "idle",
        "agent_session": {"agent": "claude", "kind": "id", "value": sid},
        "focused": False,
        "scroll": {"offset_from_bottom": 0},
        "foreground_cwd": str(cwd),
        **overrides,
    }


class FakeHerdr:
    def __init__(self, panes, delay=0):
        self.data = {p["pane_id"]: p for p in panes}
        self.delay = delay
        self.calls = []
        self.screens = {}
        self.exit_prompt = "test example %"
        self.exit_sid = None
        self.resume_sid = None
        self.resumed_screen = CLEAR
        self.launch_args = []
        self.shell = "zsh"
        self.on_get = None
        self.detached = set()
        self.exit_dialog = False

    def panes(self):
        return copy.deepcopy(list(self.data.values()))

    def pane(self, pane_id):
        if self.on_get:
            self.on_get(self.data[pane_id])
        return copy.deepcopy(self.data[pane_id])

    def processes(self, pane_id):
        p = self.data[pane_id]
        group = 100 if not p.get("agent") else 101
        return {"shell_pid": 100, "foreground_process_group_id": group,
                "foreground_processes": [
                    {"pid": group, "argv": ["claude", *self.launch_args], "cwd": p["foreground_cwd"]},
                ]}

    def screen(self, pane_id, source="visible"):
        time.sleep(self.delay)
        data = self.screens.get(pane_id, FOOTER)
        if isinstance(data, Exception):
            raise data
        return data

    def background_processes(self, info):
        return self.detached.copy()

    def shell_name(self, pid):
        return self.shell

    def run(self, pane_id, command):
        self.calls.append((pane_id, command))
        p = self.data[pane_id]
        sid = p["agent_session"]["value"]
        if command == "/exit":
            if self.exit_dialog:
                p["agent_status"] = "blocked"
                self.detached = {202}
                self.screens[pane_id] = BACKGROUND_EXIT
            else:
                p["agent"] = None
                self.screens[pane_id] = f"Resume this session with:\nclaude --resume {self.exit_sid or sid}\n{self.exit_prompt}\n"
        else:
            p["agent"] = "claude"
            p["agent_session"]["value"] = self.resume_sid or sid
            self.screens[pane_id] = self.resumed_screen

    def send_escape(self, pane_id):
        self.calls.append((pane_id, "Escape"))
        self.data[pane_id]["agent_status"] = "idle"
        self.screens[pane_id] = FOOTER


class ScanTests(unittest.TestCase):
    def test_footer_not_conversation_text(self):
        p = pane()
        h = FakeHerdr([p])
        h.screens[p["pane_id"]] = "✘ Auto-update failed\nordinary explanation\ntext\ntext\n" + CLEAR
        self.assertEqual(inspect(h, p).warning, "absent")

    def test_restart_pending_footer_with_optional_status_prefix(self):
        p = pane()
        h = FakeHerdr([p])
        for message in ("Update installed · Restart to update", "Update installed · /restart to apply",
                        "Update installed · /re…", "Update installed · Res…", "Update installed…"):
            with self.subTest(message=message):
                h.screens[p["pane_id"]] = "  new task? /clear to save 12… · ✔ " + message + "\n" + CLEAR
                row = inspect(h, p)
                self.assertEqual(row.warning, "restart-pending")
                self.assertTrue(row.eligible)
        h.screens[p["pane_id"]] = "  ✔ Update installed a long time ago…\n" + CLEAR
        self.assertEqual(inspect(h, p).warning, "absent")
        h.screens[p["pane_id"]] = RESTART_FOOTER.splitlines()[0] + "\nordinary output\n" * 4 + CLEAR
        self.assertEqual(inspect(h, p).warning, "absent")

    def test_restart_pending_does_not_allow_a_draft(self):
        p = pane()
        h = FakeHerdr([p])
        h.screens[p["pane_id"]] = RESTART_FOOTER.replace("❯\n", "❯ pending user input\n")
        row = inspect(h, p)
        self.assertEqual(row.warning, "restart-pending")
        self.assertFalse(row.eligible)

    def test_busy_focus_and_draft_are_distinct(self):
        for change in ({"agent_status": "working"}, {"agent_status": "blocked"}, {"focused": True}):
            p = pane(**change)
            self.assertFalse(inspect(FakeHerdr([p]), p).eligible)
        p = pane()
        h = FakeHerdr([p])
        h.screens[p["pane_id"]] = FOOTER.replace("❯\n", "❯ pending user input\n")
        self.assertFalse(inspect(h, p).eligible)
        h.screens[p["pane_id"]] = FOOTER.replace("❯\n", "❯\n  wrapped draft\n")
        self.assertFalse(inspect(h, p).eligible)

    def test_unreadable_scrollback_is_unknown(self):
        p = pane(scroll={"offset_from_bottom": 4})
        h = FakeHerdr([p])
        self.assertEqual(inspect(h, p).warning, "unknown")
        p["scroll"]["offset_from_bottom"] = 0
        h.screens[p["pane_id"]] = Guard("could not read")
        self.assertEqual(inspect(h, p).warning, "unknown")

    def test_idle_with_two_shells_is_excluded(self):
        p = pane()
        h = FakeHerdr([p])
        h.screens[p["pane_id"]] = FOOTER.replace(CONTROL, "  ⏵⏵ auto mode on · 2 shells · ↓ to manage\n")
        reading = inspect(h, p)
        self.assertFalse(reading.eligible)
        self.assertIn("background shells", reading.reason)

    def test_unreadable_background_processes_exclude_pane(self):
        p = pane()
        h = FakeHerdr([p])
        with patch.object(h, "background_processes", side_effect=Guard("unverified process tree")):
            reading = inspect(h, p)
        self.assertFalse(reading.eligible)
        self.assertEqual(reading.reason, "unverified process tree")

    def test_clipped_footer_is_excluded(self):
        p = pane()
        h = FakeHerdr([p])
        for footer in ("", "  ⏵⏵ auto mode on · 2 shel…\n", "  ⏵⏵ " + "x" * 75 + "\n"):
            with self.subTest(footer=footer):
                h.screens[p["pane_id"]] = FOOTER.replace(CONTROL, footer)
                reading = inspect(h, p)
                self.assertFalse(reading.eligible)
                self.assertIn("clipped", reading.reason)

    def test_visible_warning_is_counted_when_lower_input_frame_is_missing(self):
        p = pane()
        h = FakeHerdr([p])
        h.screens[p["pane_id"]] = FOOTER.split("❯", 1)[0] + "❯\n"
        reading = inspect(h, p)
        self.assertEqual(reading.warning, "present")
        self.assertFalse(reading.eligible)
        self.assertIn("clipped", reading.reason)

    def test_same_names_across_one_hundred_tabs(self):
        panes = [pane(f"wA:p{i}", str(UUID(int=i+1)), tab_id=f"wA:t{i}") for i in range(100)]
        h = FakeHerdr(panes)
        result = scan(h, caller="wA:p0", scope={"wA:p99"})
        self.assertEqual(len(result), 100)
        self.assertEqual([r.pane["pane_id"] for r in result if r.eligible], ["wA:p99"])
        self.assertEqual(result[-1].pane["agent_session"]["value"], str(UUID(int=100)))
        self.assertEqual(h.calls, [])

    def test_alternate_agents_are_not_scanned(self):
        panes = [pane(agent="codex"), pane("wA:p2", agent="agy")]
        h = FakeHerdr(panes)
        self.assertEqual(scan(h), [])
        self.assertEqual(h.calls, [])


class ProcessTreeTests(unittest.TestCase):
    def test_separate_groups_at_any_depth_are_found(self):
        rows = "100 1 100\n101 100 101\n102 101 101\n202 101 202\n203 202 202\n303 102 303\n400 100 400\n"
        with patch("pane_refresh.subprocess.run") as ps:
            ps.return_value.stdout = rows
            self.assertEqual(Herdr().background_processes({"foreground_process_group_id": 101}),
                             {202, 203, 303})

    def test_missing_foreground_process_is_unverified(self):
        with patch("pane_refresh.subprocess.run") as ps:
            ps.return_value.stdout = "100 1 100\n"
            with self.assertRaisesRegex(Guard, "background process tree"):
                Herdr().background_processes({"foreground_process_group_id": 101})


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = Path(self.temp.name).resolve()
        self.cwd = self.config / "Project's practice folder"
        self.cwd.mkdir()
        self.pane = pane(cwd=self.cwd)
        self.herdr = FakeHerdr([self.pane])
        project = re.sub(r"[^a-zA-Z0-9]", "-", str(self.cwd))
        directory = self.config / "projects" / project
        directory.mkdir(parents=True)
        self.transcript = directory / f"{SID}.jsonl"
        self.transcript.write_text(
            json.dumps({"type": "ai-title", "aiTitle": "Example conversation"}) + "\n"
            + json.dumps({"sessionId": SID, "cwd": str(self.cwd)}) + "\n"
            + json.dumps({"sessionId": SID, "cwd": str(self.cwd/"child")}) + "\n",
            encoding="utf-8",
        )
        self.reading = scan(self.herdr)[0]

    def run_refresh(self):
        return refresh(self.herdr, self.reading, self.config, timeout=0)

    def test_success_verifies_same_id_and_quotes_path(self):
        self.assertEqual(self.run_refresh()[0], "success")
        self.assertEqual(self.herdr.calls[0][1], "/exit")
        import shlex
        command = shlex.split(self.herdr.calls[1][1])
        self.assertEqual(command, ["cd", "--", str(self.cwd), "&&", "claude", "--resume", SID])

    def test_focus_or_status_change_stops_before_exit(self):
        for changed in ({"focused": True}, {"agent_status": "working"}):
            self.herdr.data[self.pane["pane_id"]].update(changed)
            with self.assertRaisesRegex(Guard, "final check"):
                self.run_refresh()
            self.assertEqual(self.herdr.calls, [])

    def test_separate_group_child_stops_before_exit(self):
        self.herdr.detached = {202}
        reading = inspect(self.herdr, self.pane)
        self.assertFalse(reading.eligible)
        with self.assertRaisesRegex(Guard, "separate process groups"):
            self.run_refresh()
        self.assertEqual(self.herdr.calls, [])

    def test_new_work_after_status_is_detected_in_final_check(self):
        checks = iter((False, True))

        def job_starts(p):
            if next(checks, True):
                self.herdr.screens[p["pane_id"]] = FOOTER.replace(CONTROL, "  ⏵⏵ auto mode on · 1 shell\n")

        self.herdr.on_get = job_starts
        with self.assertRaisesRegex(Guard, "final check: Claude footer reports background shells"):
            self.run_refresh()
        self.assertEqual(self.herdr.calls, [])

    def test_background_exit_dialog_is_cancelled_and_processes_are_verified(self):
        self.herdr.exit_dialog = True
        status, detail = self.run_refresh()
        self.assertEqual(status, "cancelled")
        self.assertIn("original Claude and observed background processes verified", detail)
        self.assertEqual([command for _, command in self.herdr.calls], ["/exit", "Escape"])
        self.assertEqual(self.herdr.detached, {202})

    def test_background_exit_dialog_is_left_to_user_if_focus_changes(self):
        self.herdr.exit_dialog = True

        def take_focus(p):
            if p["agent_status"] == "blocked":
                p["focused"] = True

        self.herdr.on_get = take_focus
        status, _ = self.run_refresh()
        self.assertEqual(status, "failed")
        self.assertEqual([command for _, command in self.herdr.calls], ["/exit"])

    def test_escape_without_background_process_survival_is_unverified(self):
        self.herdr.exit_dialog = True
        escape = self.herdr.send_escape

        def lose_child(pane_id):
            escape(pane_id)
            self.herdr.detached.clear()

        with patch.object(self.herdr, "send_escape", side_effect=lose_child):
            status, detail = self.run_refresh()
        self.assertEqual(status, "failed")
        self.assertIn("survival could not be verified", detail)

    def test_pane_replacement_after_initial_recheck(self):
        calls = 0
        def replace(p):
            nonlocal calls
            calls += 1
            if calls >= 2:
                p["terminal_id"] = "swapped"
        self.herdr.on_get = replace
        with self.assertRaisesRegex(Guard, "identity changed"):
            self.run_refresh()
        self.assertEqual(self.herdr.calls, [])

    def test_duplicate_reference_prevents_exit(self):
        self.herdr.data["wA:p2"] = pane("wA:p2", cwd=self.cwd)
        with self.assertRaisesRegex(Guard, "duplicated"):
            self.run_refresh()
        self.assertEqual(self.herdr.calls, [])

    def test_same_names_and_different_tabs_only_refresh_selected_pane(self):
        other = pane("wA:p2", sid=OTHER, cwd=self.cwd, tab_id="wA:t2")
        self.herdr.data[other["pane_id"]] = other
        self.assertEqual(self.run_refresh()[0], "success")
        self.assertEqual([ident for ident, _ in self.herdr.calls], ["wA:p1", "wA:p1"])
        self.assertEqual(self.herdr.pane("wA:p2"), other)

    def test_bad_transcript_title_stops_before_exit(self):
        with self.transcript.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"customTitle": "Wrong conversation"}) + "\n")
        with self.assertRaisesRegex(Guard, "title"):
            self.run_refresh()
        self.assertEqual(self.herdr.calls, [])

    def test_transcript_in_wrong_project_is_rejected(self):
        wrong_project = self.transcript.parent.with_name("wrong")
        wrong_project.mkdir()
        self.transcript.rename(wrong_project / self.transcript.name)
        with self.assertRaisesRegex(Guard, "project directory"):
            self.run_refresh()
        self.assertEqual(self.herdr.calls, [])

    def test_unreadable_transcript_prevents_exit(self):
        with patch.object(Path, "open", side_effect=PermissionError):
            with self.assertRaisesRegex(Guard, "could not be read safely"):
                self.run_refresh()
        self.assertEqual(self.herdr.calls, [])

    def test_dispatch_error_does_not_retry(self):
        with patch.object(self.herdr, "run", side_effect=Guard("simulated rejection")) as run:
            status, detail = self.run_refresh()
        self.assertEqual(status, "failed")
        self.assertIn("delivery uncertain", detail)
        run.assert_called_once_with(self.pane["pane_id"], "/exit")

    def test_existing_update_failure_stops_before_exit(self):
        record = self.config / ".last-update-result.json"
        record.write_text('{"outcome":"failed","status":"install_failed"}', encoding="utf-8")
        with self.assertRaisesRegex(Guard, "stored update failure"):
            self.run_refresh()
        self.assertTrue(record.exists())
        self.assertEqual(self.herdr.calls, [])

    def test_nondefault_launch_flags_and_shell_are_skipped(self):
        self.herdr.launch_args = ["--model", "example"]
        with self.assertRaisesRegex(Guard, "custom launcher"):
            self.run_refresh()
        self.herdr.launch_args = []
        self.herdr.shell = "fish"
        with self.assertRaisesRegex(Guard, "zsh"):
            self.run_refresh()
        self.assertEqual(self.herdr.calls, [])

    def test_changed_shell_draft_is_not_submitted(self):
        self.herdr.exit_prompt = "test example % echo $"
        self.assertEqual(self.run_refresh()[0], "failed")
        self.assertEqual([command for _, command in self.herdr.calls], ["/exit"])

    def test_wrong_exit_receipt_is_not_resumed(self):
        self.herdr.exit_sid = OTHER
        self.assertEqual(self.run_refresh()[0], "failed")
        self.assertEqual([command for _, command in self.herdr.calls], ["/exit"])

    def test_wrong_session_after_launch_fails_without_retry(self):
        self.herdr.resume_sid = OTHER
        self.assertEqual(self.run_refresh()[0], "failed")
        self.assertEqual(len(self.herdr.calls), 2)

    def test_settings_warning_is_reported_without_waiting_or_sending_input(self):
        self.herdr.resumed_screen = (
            "Settings Warning\npermissions.allow: Invalid permission rule\n"
            "❯ 1. Continue\n  2. Fix with Claude\n  3. Exit and fix manually\n"
            "Enter to confirm · Esc to cancel\n"
        )
        run = self.herdr.run

        def show_warning(pane_id, command):
            run(pane_id, command)
            if command != "/exit":
                self.herdr.data[pane_id]["agent_status"] = "blocked"

        with patch.object(self.herdr, "run", side_effect=show_warning):
            status, detail = self.run_refresh()
        self.assertEqual(status, "failed")
        self.assertIn("resume paused at a Claude settings warning", detail)
        self.assertEqual(len(self.herdr.calls), 2)

    def test_warning_after_resume_is_a_failure(self):
        self.herdr.resumed_screen = FOOTER
        status, detail = self.run_refresh()
        self.assertEqual(status, "failed")
        self.assertIn("warning remains", detail)

    def test_restart_pending_after_resume_is_a_failure(self):
        self.herdr.screens[self.pane["pane_id"]] = RESTART_FOOTER
        self.reading = scan(self.herdr)[0]
        self.herdr.resumed_screen = RESTART_FOOTER
        status, detail = self.run_refresh()
        self.assertEqual(status, "failed")
        self.assertIn("pending restart", detail)


class ReportTests(unittest.TestCase):
    def test_stage_labels_distinguish_skip_cancel_and_resume(self):
        for status, label in (
            ("skipped", "종료 전 제외"),
            ("cancelled", "종료 요청 후 취소"),
            ("success", "재개 검증 완료"),
        ):
            with self.subTest(status=status), patch("builtins.print") as output:
                report_result("wA:p1", status, "details")
                output.assert_called_once_with(f"wA:p1\t{status}\tdetails\t{label}", flush=True)


if __name__ == "__main__":
    unittest.main()
