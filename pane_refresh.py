#!/usr/bin/env python3
"""Find Claude panes that need an update in Herdr and restart or resume the same sessions."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

from dataclasses import dataclass

WARNING = re.compile(r"^\s*[✘✗×]\s*Auto-update failed(?:\b|$)")
RESTART_NOTICE = re.compile(r"(?:^\s*|·\s*)[✔✓]\s*(Update installed.*)$")
RESTART_MESSAGES = ("Update installed · Restart to update", "Update installed · /restart to apply")
RULE = re.compile(r"^\s*[─━—]{3,}\s*$")
PROMPT = re.compile(r"^\s*❯(?:\s|$)")
CONTROL_LINE = re.compile(r"^\s*(?:⏵⏵\s|\? for shortcuts)")
SHELL_COUNT = re.compile(r"\b[1-9]\d*\s+shells?\b", re.I)
EXIT_DIALOG = ("Background work is running", "Exit and stop tasks",
               "Move to background and exit", "Esc to cancel")
SHELL_PROMPT = re.compile(r"^\s*[^%$❯]*[%$❯]\s*$")
VERSION = re.compile(r"\d+\.\d+\.\d+")
SESSION = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
READY = {"idle", "done"}
PROTECTED_LABEL = re.compile(r"\b(command|coordination|kakao|katok)\b|지휘|커맨드|카톡|총괄", re.I)
RESULT_LABELS = {
    "skipped": "종료 전 제외",
    "cancelled": "종료 요청 후 취소",
    "success": "재개 검증 완료",
    "restarted": "재시작 검증 완료",
    "failed": "확인 필요",
}


class Guard(Exception):
    pass


class BackgroundExitDialog(Exception):
    pass


class Herdr:
    def call(self, *args):
        try:
            return subprocess.run(
                ("herdr", *args), check=True, capture_output=True, text=True, timeout=5,
            ).stdout
        except (OSError, subprocess.SubprocessError, UnicodeError):
            # Raw command output can contain private terminal contents.
            raise Guard(f"Herdr {' '.join(args[:2])} failed or timed out") from None

    def result(self, *args):
        try:
            return json.loads(self.call(*args))["result"]
        except (ValueError, KeyError, TypeError):
            raise Guard("invalid Herdr JSON response") from None

    def panes(self):
        return self.result("pane", "list")["panes"]

    def pane(self, pane_id):
        return self.result("pane", "get", pane_id)["pane"]

    def processes(self, pane_id):
        return self.result("pane", "process-info", "--pane", pane_id)["process_info"]

    def background_processes(self, info):
        group = info.get("foreground_process_group_id")
        if not isinstance(group, int) or group <= 0:
            raise Guard("foreground process group could not be verified")
        try:
            output = subprocess.run(
                ("ps", "-ax", "-o", "pid=,ppid=,pgid="),
                check=True, capture_output=True, text=True, timeout=3,
            ).stdout
            by_parent = {}
            root_found = False
            for line in output.splitlines():
                pid, parent, pgid = map(int, line.split())
                by_parent.setdefault(parent, []).append((pid, pgid))
                if pid == group and pgid == group:
                    root_found = True
            if not root_found:
                raise ValueError("foreground process missing")
        except (OSError, subprocess.SubprocessError, ValueError):
            raise Guard("background process tree could not be verified") from None

        detached = set()
        seen = {group}
        pending = [group]
        while pending:
            for pid, pgid in by_parent.get(pending.pop(), ()):
                if pid in seen:
                    continue
                seen.add(pid)
                if pgid != group:
                    detached.add(pid)
                pending.append(pid)
        return detached

    def screen(self, pane_id, source="visible"):
        options = ("--lines", "30") if source == "recent-unwrapped" else ()
        return self.call("pane", "read", pane_id, "--source", source, "--format", "text", *options)

    def run(self, pane_id, command):
        self.call("pane", "run", pane_id, command)

    def send_escape(self, pane_id):
        self.call("pane", "send-keys", pane_id, "Escape")

    def shell_name(self, pid):
        if not isinstance(pid, int) or pid <= 0:
            return ""
        try:
            result = subprocess.run(
                ("ps", "-p", str(pid), "-o", "comm="), capture_output=True, text=True, timeout=3,
            )
            return Path(result.stdout.strip()).name.removeprefix("-") if result.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return ""


def installed_version():
    try:
        output = subprocess.run(("claude", "--version"), check=True, capture_output=True,
                                text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    found = VERSION.search(output)
    return found[0] if found else None


def running_version(info):
    # A native install runs the versioned binary, so the process name is the version.
    group = info.get("foreground_process_group_id")
    for process in info.get("foreground_processes", []):
        if process.get("pid") == group and VERSION.fullmatch(process.get("name") or ""):
            return process["name"]
    return None


def older(version, target):
    return tuple(map(int, version.split("."))) < tuple(map(int, target.split(".")))


def settings_warning(screen):
    return ("Settings Warning" in screen and "Enter to confirm · Esc to cancel" in screen
            and "1. Continue" in screen and "3. Exit and fix manually" in screen)


def session_id(pane):
    identity = pane.get("agent_session") or {}
    value = identity.get("value")
    if identity.get("agent") == "claude" and identity.get("kind") == "id" and isinstance(value, str):
        return value if SESSION.fullmatch(value) else None
    return None


@dataclass
class Reading:
    pane: dict
    warning: str
    reason: str
    version: str = ""

    @property
    def eligible(self):
        return self.reason == "candidate"


def restart_pending(line):
    notice = RESTART_NOTICE.search(line)
    if notice is None:
        return False
    message = notice[1].rstrip()
    if message.endswith("…"):
        # Claude clips the footer to fit narrow panes.
        return any(text.startswith(message[:-1]) for text in RESTART_MESSAGES)
    return message in RESTART_MESSAGES


def pane_version(herdr, pane_id):
    try:
        return running_version(herdr.processes(pane_id))
    except Guard:
        return None


def inspect(herdr, pane, caller=None, excluded=(), installed=None, running=None):
    pane_id = pane["pane_id"]
    if installed and running is None:
        running = pane_version(herdr, pane_id)
    if (pane.get("scroll") or {}).get("offset_from_bottom") != 0:
        return Reading(pane, "unknown", "live terminal footer not confirmed")
    try:
        lines = herdr.screen(pane_id).splitlines()
    except Guard as error:
        return Reading(pane, "unknown", str(error))
    prompts = [i for i, line in enumerate(lines) if PROMPT.match(line)]
    if not prompts or prompts[-1] < len(lines) - 9:
        return Reading(pane, "unknown", "input footer not visible")
    pos = prompts[-1]
    if pos == 0 or not RULE.fullmatch(lines[pos - 1]):
        return Reading(pane, "unknown", "unrecognized input frame")
    footer = lines[max(0, pos - 4):pos - 1]
    if any(WARNING.match(line) for line in footer):
        update_status = "present"
    elif any(restart_pending(line) for line in footer):
        update_status = "restart-pending"
    else:
        if pos + 1 == len(lines):
            return Reading(pane, "unknown", "unrecognized input frame")
        # The notice can scroll away or never appear, so compare versions too.
        if not installed or not running or not older(running, installed):
            return Reading(pane, "absent", "no update notice")
        update_status = "outdated"
    if installed and running and not older(running, installed):
        # Restarting the same build cannot clear a failed install.
        return Reading(pane, update_status, "already on the installed version; check claude doctor")
    if pane.get("agent") != "claude" or pane.get("agent_status") not in READY:
        return Reading(pane, update_status, "Claude is not idle or done")
    if pane.get("focused") is not False or pane_id == caller:
        return Reading(pane, update_status, "focused or controlling pane")
    if pane_id in excluded:
        return Reading(pane, update_status, "excluded pane")
    if pos + 1 == len(lines):
        return Reading(pane, update_status, "background work footer is clipped or unrecognized")
    if lines[pos].strip() != "❯" or not RULE.fullmatch(lines[pos + 1]):
        return Reading(pane, update_status, "draft, modal or unrecognized prompt")
    if session_id(pane) is None:
        return Reading(pane, update_status, "no verified Claude session reference")
    controls = lines[pos + 2:]
    if any(SHELL_COUNT.search(line) for line in controls):
        return Reading(pane, update_status, "Claude footer reports background shells")
    visible_controls = [line for line in controls if CONTROL_LINE.match(line)]
    width = len(lines[pos + 1].strip())
    if not visible_controls or any("…" in line or "..." in line or len(line.rstrip()) >= width
                                   for line in visible_controls):
        return Reading(pane, update_status, "background work footer is clipped or unrecognized")
    try:
        if herdr.background_processes(herdr.processes(pane_id)):
            return Reading(pane, update_status, "children in separate process groups are present")
    except Guard as error:
        return Reading(pane, update_status, str(error))
    return Reading(pane, update_status, "candidate")


def scan(herdr, caller=None, excluded=(), workers=8, scope=(), installed=None):
    panes = [p for p in herdr.panes() if p.get("agent") == "claude"]
    def read(p):
        running = pane_version(herdr, p["pane_id"]) if installed else None
        row = inspect(herdr, p, caller, excluded, installed, running or "")
        row.version = running or ""
        return row

    with ThreadPoolExecutor(max_workers=workers) as pool:
        readings = list(pool.map(read, panes))
    for row in readings:
        if scope and row.eligible and row.pane["pane_id"] not in scope:
            row.reason = "outside requested scope"
    return readings


def ensure_transcript(path, sid, cwd, title):
    matches = [p for p in (path / "projects").glob(f"*/{sid}.jsonl")
               if not p.is_symlink() and not p.parent.is_symlink() and p.is_file()]
    if len(matches) != 1:
        raise Guard("missing or ambiguous transcript")
    transcript = matches[0]
    project_key = re.sub(r"[^a-zA-Z0-9]", "-", str(cwd))
    if transcript.parent.name != project_key:
        raise Guard("transcript project directory does not match the pane")
    try:
        modified = transcript.stat().st_mtime_ns
        title_seen = None
        cwd_seen = False
        with transcript.open(encoding="utf-8") as stream:
            for line in stream:
                item = json.loads(line)
                for key in ("customTitle", "aiTitle", "sessionTitle", "title"):
                    if isinstance(item.get(key), str):
                        title_seen = item[key]
                if item.get("sessionId") == sid and item.get("cwd") == str(cwd):
                    cwd_seen = True
        unchanged = transcript.stat().st_mtime_ns == modified
    except (OSError, ValueError, TypeError, AttributeError):
        raise Guard("transcript could not be read safely") from None
    if not unchanged:
        raise Guard("transcript changed during verification")
    if not title or title_seen != title or not cwd_seen:
        raise Guard("transcript title or working folder does not match")
    return transcript, modified


def guard_update_record(path):
    record = path / ".last-update-result.json"
    if record.exists() or record.is_symlink():
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
            if data.get("outcome") == "failed" or data.get("status") in {"failed", "install_failed"}:
                raise Guard("a stored update failure is still present; diagnose it first")
        except (OSError, ValueError, AttributeError):
            raise Guard("stored update result could not be checked") from None


def verify_process(info, sid, cwd):
    shell_pid = info.get("shell_pid")
    pgid = info.get("foreground_process_group_id")
    items = info.get("foreground_processes", [])
    main = [p for p in items if p.get("pid") == pgid]
    if len(main) != 1 or pgid == shell_pid:
        raise Guard("Claude does not own the foreground")
    process = main[0]
    argv = process.get("argv") or []
    if (not argv or Path(argv[0]).name != "claude"
            or (argv[0] != "claude" and not Path(argv[0]).is_absolute())
            or argv[1:] not in ([], ["--resume", sid])
            or not isinstance(process.get("cwd"), str)
            or Path(process["cwd"]).resolve() != cwd):
        raise Guard("custom launcher, flags or a different working folder")
    # MCP servers may share the foreground process group. Any other child is
    # ambiguous and may be work the lifecycle indicator did not see.
    if any(p.get("pid") != pgid and Path(p.get("argv0", "")).name != "codebase-memory-mcp"
           for p in items):
        raise Guard("other foreground-group processes are present")
    return shell_pid, pgid, argv[0]


def wait_until(check, timeout):
    deadline = time.monotonic() + timeout
    while True:
        if check():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(min(0.2, timeout))


def refresh(herdr, reading, config_dir, caller=None, timeout=20):
    original = reading.pane
    pane_id = original["pane_id"]
    sid = session_id(original)
    raw_cwd = original.get("foreground_cwd")
    if (not sid or not original.get("terminal_id") or not isinstance(raw_cwd, str) or not Path(raw_cwd).is_absolute()
            or any(ord(char) < 32 or ord(char) == 127 for char in raw_cwd)):
        raise Guard("missing terminal identity, session ID or safe working folder")
    cwd = Path(raw_cwd).resolve()
    title = original.get("terminal_title_stripped")
    guard_update_record(config_dir)
    if not cwd.is_dir():
        raise Guard("working folder no longer exists")
    transcript, modified = ensure_transcript(config_dir, sid, cwd, title)
    shell_pid, process_id, binary = verify_process(herdr.processes(pane_id), sid, cwd)
    if herdr.shell_name(shell_pid) not in {"bash", "zsh"}:
        raise Guard("only a confirmed bash or zsh shell is supported")
    references = [p for p in herdr.panes() if session_id(p) == sid]
    if len(references) != 1 or references[0]["pane_id"] != pane_id:
        raise Guard("session is duplicated or moved")
    def matches_identity(pane):
        return (pane.get("terminal_id") == original.get("terminal_id")
                and session_id(pane) == sid and pane.get("foreground_cwd") == raw_cwd
                and pane.get("terminal_title_stripped") == title)

    if not matches_identity(herdr.pane(pane_id)):
        raise Guard("pane identity changed since preview")
    if verify_process(herdr.processes(pane_id), sid, cwd)[:2] != (shell_pid, process_id):
        raise Guard("foreground process changed since preview")
    checked = inspect(herdr, herdr.pane(pane_id), caller)
    if not checked.eligible or not matches_identity(checked.pane):
        raise Guard(f"final check: {checked.reason if not checked.eligible else 'pane identity changed'}")
    try:
        if transcript.stat().st_mtime_ns != modified:
            raise Guard("session file changed before exit")
    except OSError:
        raise Guard("session file disappeared before exit") from None

    # The single Herdr call queues the slash command and Enter together.
    # No second Enter is sent if delivery or action is uncertain.
    try:
        herdr.run(pane_id, "/exit")
    except Guard as error:
        return "failed", f"exit delivery uncertain: {error}"

    def is_original_claude(info):
        return (info.get("shell_pid") == shell_pid
                and info.get("foreground_process_group_id") == process_id
                and any(p.get("pid") == process_id for p in info.get("foreground_processes", [])))

    def has_exit_dialog():
        lines = [line.strip() for line in herdr.screen(pane_id).splitlines() if line.strip()]
        if EXIT_DIALOG[0] not in lines or not lines[-1].endswith("Esc to cancel"):
            return False
        dialog = "\n".join(lines[lines.index(EXIT_DIALOG[0]):])
        return all(marker in dialog for marker in EXIT_DIALOG)

    def shell_ready():
        pane = herdr.pane(pane_id)
        if pane.get("terminal_id") != original.get("terminal_id"):
            raise Guard("terminal identity changed")
        if pane.get("agent") == "claude" and has_exit_dialog():
            raise BackgroundExitDialog
        if (pane.get("agent") or pane.get("focused") is not False
                or (pane.get("scroll") or {}).get("offset_from_bottom") != 0):
            return False
        info = herdr.processes(pane_id)
        if info.get("shell_pid") != shell_pid or info.get("foreground_process_group_id") != shell_pid:
            return False
        lines = [line for line in herdr.screen(pane_id, "recent-unwrapped").splitlines() if line.strip()]
        if len(lines) < 3 or not SHELL_PROMPT.fullmatch(lines[-1]):
            return False
        # Require the exit receipt next to the new shell prompt, not an old
        # resume command elsewhere in the terminal scrollback.
        return (lines[-3].strip() == "Resume this session with:"
                and lines[-2].strip() == f"claude --resume {sid}")

    try:
        if not wait_until(shell_ready, timeout):
            return "failed", "exit sent; matching resume receipt and empty shell not confirmed"
        if not shell_ready():
            return "failed", "shell changed before resume"
        command = f"cd -- {shlex.quote(str(cwd))} && {shlex.join([binary, '--resume', sid])}"
        herdr.run(pane_id, command)

        def resumed():
            pane = herdr.pane(pane_id)
            if pane.get("terminal_id") != original.get("terminal_id"):
                raise Guard("terminal identity changed during resume")
            if pane.get("agent") == "claude" and pane.get("agent_status") == "blocked":
                if settings_warning(herdr.screen(pane_id, "recent-unwrapped")):
                    raise Guard("resume paused at a Claude settings warning")
            return (session_id(pane) == sid and pane.get("foreground_cwd") == raw_cwd
                    and pane.get("agent_status") in READY
                    and inspect(herdr, pane, caller).warning != "unknown")

        if not wait_until(resumed, timeout):
            return "failed", "resume sent; same ready session could not be confirmed"
        result = inspect(herdr, herdr.pane(pane_id), caller)
        if result.warning == "restart-pending":
            return "failed", "same session resumed; update still pending restart"
        if result.warning != "absent":
            return "failed", "same session resumed; update warning remains or is unreadable"
        return "success", "same session resumed; warning absent"
    except BackgroundExitDialog:
        try:
            pane = herdr.pane(pane_id)
            info = herdr.processes(pane_id)
            if (not matches_identity(pane) or pane.get("focused") is not False
                    or (pane.get("scroll") or {}).get("offset_from_bottom") != 0
                    or not is_original_claude(info) or not has_exit_dialog()):
                return "failed", "background exit dialog could not be safely cancelled"
            try:
                jobs = herdr.background_processes(info)
            except Guard:
                jobs = None
            herdr.send_escape(pane_id)

            def cancellation_verified():
                pane = herdr.pane(pane_id)
                info = herdr.processes(pane_id)
                return (matches_identity(pane) and is_original_claude(info)
                        and pane.get("agent_status") != "blocked"
                        and (pane.get("scroll") or {}).get("offset_from_bottom") == 0
                        and not has_exit_dialog()
                        and (jobs is None or jobs <= herdr.background_processes(info)))

            if wait_until(cancellation_verified, timeout):
                detail = ("original Claude verified; background processes unconfirmed" if not jobs
                          else "original Claude and observed background processes verified")
                return "cancelled", detail
            return "failed", "Escape sent; original process survival could not be verified"
        except Guard as error:
            return "failed", f"background exit cancellation unconfirmed: {error}"
    except Guard as error:
        return "failed", f"after exit: {error}"


def restart(herdr, reading, caller=None, installed=None, timeout=30):
    """Apply an installed update with /restart, which keeps the process, session and flags."""
    original = reading.pane
    pane_id = original["pane_id"]
    sid = session_id(original)
    terminal = original.get("terminal_id")
    if not sid or not terminal:
        raise Guard("missing terminal identity or session ID")
    references = [p for p in herdr.panes() if session_id(p) == sid]
    if len(references) != 1 or references[0]["pane_id"] != pane_id:
        raise Guard("session is duplicated or moved")
    checked = inspect(herdr, herdr.pane(pane_id), caller, installed=installed)
    if not checked.eligible:
        raise Guard(f"final check: {checked.reason}")
    if checked.pane.get("terminal_id") != terminal or session_id(checked.pane) != sid:
        raise Guard("final check: pane identity changed")

    # One Herdr call sends the command and Enter. Nothing is resent.
    try:
        herdr.run(pane_id, "/restart")
    except Guard as error:
        return "failed", f"restart delivery uncertain: {error}"

    def restarted():
        pane = herdr.pane(pane_id)
        if pane.get("terminal_id") != terminal:
            raise Guard("terminal identity changed during restart")
        lines = [line.strip() for line in herdr.screen(pane_id).splitlines() if line.strip()]
        tail = lines[-12:]
        if any(line.startswith("Unknown command: /restart") for line in tail):
            raise Guard("this Claude build has no /restart; rerun with --method exit")
        if pane.get("agent_status") == "blocked" and settings_warning("\n".join(lines)):
            raise Guard("restarted; paused at a Claude settings warning (default is Continue)")
        if session_id(pane) != sid or pane.get("agent_status") not in READY:
            return False
        if installed and running_version(herdr.processes(pane_id)) != installed:
            return False
        return inspect(herdr, pane, caller).warning not in {"unknown", "restart-pending"}

    try:
        if not wait_until(restarted, timeout):
            return "failed", "restart sent; same ready session on the new build not confirmed"
        result = inspect(herdr, herdr.pane(pane_id), caller, installed=installed)
    except Guard as error:
        return "failed", f"after restart: {error}"
    if result.warning != "absent":
        return "failed", "same session restarted; update notice remains or is unreadable"
    return "restarted", f"same session restarted on {installed}" if installed else "same session restarted"


def show(readings, elapsed, installed=None):
    print(f"Claude panes {len(readings)} | working {sum(r.pane.get('agent_status') == 'working' for r in readings)}"
          f" | warning {sum(r.warning == 'present' for r in readings)}"
          f" | restart pending {sum(r.warning == 'restart-pending' for r in readings)}"
          f" | outdated {sum(r.warning == 'outdated' for r in readings)}"
          f" | older build {sum(bool(installed and r.version and older(r.version, installed)) for r in readings)}"
          f" | clear {sum(r.warning == 'absent' for r in readings)}"
          f" | unknown {sum(r.warning == 'unknown' for r in readings)}"
          f" | candidates {sum(r.eligible for r in readings)} | {elapsed:.3f} s", flush=True)
    for row in readings:
        print(f"{row.pane['pane_id']}\t{row.pane.get('agent_status', 'unknown')}\t{row.warning}\t{row.reason}"
              f"\t{row.version or '-'}", flush=True)


def report_result(pane_id, status, detail):
    print(f"{pane_id}\t{status}\t{detail}\t{RESULT_LABELS[status]}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="update eligible panes after showing the preview")
    parser.add_argument("--method", choices=("restart", "exit"), default="restart",
                        help="restart: /restart in place (default); exit: /exit then claude --resume, for builds without /restart")
    parser.add_argument("--pane", action="append", default=[], help="limit apply to this pane; repeatable")
    parser.add_argument("--exclude", action="append", default=[], help="skip this pane; repeatable")
    parser.add_argument("--last", action="append", default=[], help="treat this pane as protected; repeatable")
    args = parser.parse_args()
    if os.environ.get("HERDR_ENV") != "1":
        parser.error("run inside a local Herdr session")
    if args.apply and sys.platform not in {"darwin", "linux"}:
        parser.error("apply supports macOS and Linux")
    if args.apply and args.method == "exit" and os.environ.get("CLAUDE_CONFIG_DIR"):
        parser.error("apply requires the default Claude configuration directory")
    caller = os.environ.get("HERDR_PANE_ID")
    if args.apply and not caller:
        parser.error("cannot identify the controlling pane")
    herdr = Herdr()
    config_dir = Path.home() / ".claude"
    try:
        start = time.monotonic()
        installed = installed_version()
        print(f"Installed Claude {installed or 'unknown (update notices only)'}", flush=True)
        readings = scan(herdr, caller, args.exclude, scope=args.pane, installed=installed)
        show(readings, time.monotonic() - start, installed)
        if not args.apply:
            return 0
        for row in readings:
            pane_id = row.pane["pane_id"]
            if not row.eligible and row.warning != "absent" and (not args.pane or pane_id in args.pane):
                report_result(pane_id, "skipped", row.reason)
        if not any(row.eligible for row in readings):
            return 0
        import fcntl
        lock_path = config_dir / ".herdr-claude-pane-refresh.lock"
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

            def protected(row):
                return row.pane["pane_id"] in args.last or bool(PROTECTED_LABEL.search(row.pane.get("label") or ""))

            failed = False
            for row in sorted((row for row in readings if row.eligible), key=protected):
                pane_id = row.pane["pane_id"]
                if protected(row):
                    print(f"{pane_id}: about to process protected pane", flush=True)
                try:
                    if args.method == "restart":
                        status, detail = restart(herdr, row, caller, installed)
                    else:
                        status, detail = refresh(herdr, row, config_dir, caller)
                except Guard as error:
                    status, detail = "skipped", str(error)
                report_result(pane_id, status, detail)
                failed |= status == "failed"
            print(f"Batch elapsed {time.monotonic() - start:.2f} s", flush=True)
            return int(failed)
    except BlockingIOError:
        print("Another refresh is already running.", file=sys.stderr)
        return 2
    except (Guard, OSError) as error:
        print(f"Refresh stopped: {error if isinstance(error, Guard) else 'local I/O failed'}.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
