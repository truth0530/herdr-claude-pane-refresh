import unittest

from pane_refresh import inspect, restart, scan

from test_refresh import CLEAR, FakeHerdr, RESTART_FOOTER, pane

OLD, NEW = "2.1.334", "2.1.337"
SETTINGS = ("Settings Warning\n  Malformed rule skipped\n" + "  rule detail line\n" * 12 + "  ❯ 1. Continue\n    2. Fix with Claude\n"
            "    3. Exit and fix manually\n  Enter to confirm · Esc to cancel\n")


class VersionHerdr(FakeHerdr):
    def __init__(self, panes, version=OLD):
        super().__init__(panes)
        self.versions = {p["pane_id"]: version for p in panes}
        self.after_restart = "ok"

    def processes(self, pane_id):
        info = super().processes(pane_id)
        info["foreground_processes"][0]["name"] = self.versions[pane_id]
        return info

    def run(self, pane_id, command):
        if command != "/restart":
            return super().run(pane_id, command)
        self.calls.append((pane_id, command))
        if self.after_restart == "unknown":
            self.screens[pane_id] = "Unknown command: /restart\n" + CLEAR
        elif self.after_restart == "settings":
            self.data[pane_id]["agent_status"] = "blocked"
            self.screens[pane_id] = SETTINGS
        elif self.after_restart == "stale":
            self.screens[pane_id] = RESTART_FOOTER
        else:
            self.versions[pane_id] = NEW
            self.screens[pane_id] = CLEAR


class RestartTests(unittest.TestCase):
    def setUp(self):
        self.pane = pane()
        self.herdr = VersionHerdr([self.pane])
        self.herdr.screens[self.pane["pane_id"]] = CLEAR

    def test_old_version_without_notice_is_a_candidate(self):
        row = inspect(self.herdr, self.pane, installed=NEW)
        self.assertEqual((row.warning, row.eligible), ("outdated", True))

    def test_current_version_and_unknown_install_are_absent(self):
        self.assertEqual(inspect(self.herdr, self.pane).warning, "absent")
        self.herdr.versions[self.pane["pane_id"]] = NEW
        self.assertEqual(inspect(self.herdr, self.pane, installed=NEW).warning, "absent")

    def test_restart_keeps_session_and_reaches_installed_version(self):
        row = scan(self.herdr, installed=NEW)[0]
        self.assertEqual(restart(self.herdr, row, installed=NEW, timeout=0.2),
                         ("restarted", f"same session restarted on {NEW}"))
        self.assertEqual(self.herdr.calls, [("wA:p1", "/restart")])

    def test_custom_launch_flags_are_allowed(self):
        self.herdr.launch_args = ["--permission-mode", "auto"]
        row = scan(self.herdr, installed=NEW)[0]
        self.assertEqual(restart(self.herdr, row, installed=NEW, timeout=0.2)[0], "restarted")

    def test_old_build_without_restart_points_to_exit_method(self):
        self.herdr.after_restart = "unknown"
        row = scan(self.herdr, installed=NEW)[0]
        status, detail = restart(self.herdr, row, installed=NEW, timeout=0.2)
        self.assertEqual(status, "failed")
        self.assertIn("--method exit", detail)
        self.assertEqual(len(self.herdr.calls), 1)

    def test_settings_warning_is_reported_without_input(self):
        self.herdr.after_restart = "settings"
        row = scan(self.herdr, installed=NEW)[0]
        status, detail = restart(self.herdr, row, installed=NEW, timeout=0.2)
        self.assertEqual(status, "failed")
        self.assertIn("settings warning", detail)
        self.assertEqual(self.herdr.calls, [("wA:p1", "/restart")])

    def test_version_unchanged_is_not_success(self):
        self.herdr.after_restart = "stale"
        row = scan(self.herdr, installed=NEW)[0]
        self.assertEqual(restart(self.herdr, row, installed=NEW, timeout=0.2)[0], "failed")

    def test_failed_notice_on_installed_version_is_not_restarted(self):
        self.herdr.versions[self.pane["pane_id"]] = NEW
        self.herdr.screens[self.pane["pane_id"]] = "  ✘ Auto-update failed · Run claude doctor\n" + CLEAR
        row = scan(self.herdr, installed=NEW)[0]
        self.assertEqual(row.warning, "present")
        self.assertFalse(row.eligible)
        self.assertIn("installed version", row.reason)

    def test_unreadable_pane_still_reports_its_version(self):
        self.herdr.screens[self.pane["pane_id"]] = "small\n"
        row = scan(self.herdr, installed=NEW)[0]
        self.assertEqual((row.warning, row.version), ("unknown", OLD))

    def test_draft_or_focus_change_stops_before_restart(self):
        row = scan(self.herdr, installed=NEW)[0]
        self.herdr.data["wA:p1"]["focused"] = True
        with self.assertRaises(Exception):
            restart(self.herdr, row, installed=NEW, timeout=0.2)
        self.assertEqual(self.herdr.calls, [])


if __name__ == "__main__":
    unittest.main()
