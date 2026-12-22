"""acm tests. They run in a fake home folder and never touch real accounts or ~/.acm.

    python3 -m unittest discover -s tests
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import signal
import tempfile
import threading
import time
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOWS = os.name == "nt"
# For tests that need a POSIX shell, tmux, ps, or signals. On native Windows acm leaves those features off
posix_only = unittest.skipIf(WINDOWS, "needs POSIX")
ACM = os.path.join(ROOT, "bin", "acm")
STATUSLINE = os.path.join(ROOT, "bin", "acm-statusline")
SEOUL = ZoneInfo("Asia/Seoul")

ULTRA_TEXT = """You are currently using your subscription to power your Claude Code usage

Current week (all models): 3% used · resets Nov 8 at 12:59am (Asia/Seoul)
Current week (Fable): 0% used · resets Nov 8 at 1am (Asia/Seoul)

What's contributing to your usage?
Approximate · sessions on this machine only · shares overlap
"""

# 2.1.341 adds the day of the week window to the all-models line
DAY_TEXT = """You are currently using your subscription to power your Claude Code usage

Current week (all models): 60% used · day 7 of 7 · resets Dec 13 at 8am (Asia/Seoul)
Current week (Fable): 50% used · resets Dec 13 at 8am (Asia/Seoul)

What's contributing to your usage?
Approximate · sessions on this machine only · shares overlap
"""

LIMITED_TEXT = """You are currently using your subscription to power your Claude Code usage

Current session: 42% used · resets Nov 2 at 3:59pm (Asia/Seoul)
Current week (all models): 61% used · resets Jan 5, 2027 at 9am (Asia/Seoul)
Current week (Sonnet only): 10% used
"""


def seoul(*args):
    return datetime(*args, tzinfo=SEOUL).timestamp()


def q(path):
    """path inside a TOML basic string. Windows paths hold backslashes, which TOML escapes."""
    return path.replace("\\", "\\\\")


def write_command(bindir, name, source):
    """Put a fake command written in Python into bindir. POSIX runs it through a shebang line.
    Windows finds commands by extension, so a .cmd file there runs the .py file next to it."""
    os.makedirs(bindir, exist_ok=True)
    if WINDOWS:
        script = os.path.join(bindir, name + ".py")
        with open(script, "w") as f:
            f.write(source)
        path = os.path.join(bindir, name + ".cmd")
        with open(path, "w") as f:
            f.write(f'@"{sys.executable}" "%~dp0{name}.py" %*\n')
        return path
    path = os.path.join(bindir, name)
    with open(path, "w") as f:
        f.write(f"#!{sys.executable}\n" + source)
    os.chmod(path, 0o755)
    return path


class AcmCase(unittest.TestCase):
    """Reload acm with a fake HOME and ACM_HOME."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="acm-test-")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.home, ".claude"))
        self.env_backup = dict(os.environ)
        os.environ["HOME"] = self.home
        # Python on Windows takes the home folder from USERPROFILE
        os.environ["USERPROFILE"] = self.home
        os.environ["ACM_HOME"] = os.path.join(self.home, ".acm")
        # Editor settings live under APPDATA on Windows and under XDG_CONFIG_HOME on Linux when it is set. Left as they are,
        # the setup tests would write into the real settings of VS Code and Cursor
        os.environ["APPDATA"] = os.path.join(self.home, "AppData", "Roaming")
        for key in ("ANTHROPIC_MODEL", "ACM_POLL_INTERVAL", "ACM_USAGE_BAND", "XDG_CONFIG_HOME"):
            os.environ.pop(key, None)
        loader = importlib.machinery.SourceFileLoader("acm_under_test", ACM)
        spec = importlib.util.spec_from_loader("acm_under_test", loader)
        self.acm = importlib.util.module_from_spec(spec)
        loader.exec_module(self.acm)
        os.makedirs(self.acm.USAGE_DIR)
        os.makedirs(self.acm.POLL_DIR)
        self.sessions = []
        self.acm.running_sessions = lambda data, with_cwd=True: self.sessions
        self.acm.registered_pids = lambda name: set()
        self.acm.claude_pids = lambda: []
        # The real agy may be installed on this machine. Tests that need it put a fake one in place
        self.acm.agy_bin = lambda: None
        # PowerShell may name the real Documents folder whatever USERPROFILE says, and setup and its undo would then change
        # the real profile. Tests of the profile lines put their own list here
        self.acm.ps_profiles = lambda: []
        self.cwd = os.getcwd()
        os.chdir(self.home)

    def tearDown(self):
        os.chdir(self.cwd)
        os.environ.clear()
        os.environ.update(self.env_backup)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def login(self, name, email):
        """Put the account in a signed-in state."""
        if name == "cl1":
            path = os.path.join(self.home, ".claude.json")
        else:
            d = os.path.join(self.home, f".claude-{name}")
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, ".claude.json")
        with open(path, "w") as f:
            json.dump({"oauthAccount": {"emailAddress": email}}, f)

    def accounts(self, names, publisher=None):
        data = {"mode": "usage", "order": list(names), "last": None,
                "accounts": {n: {"dir": None if n == "cl1" else os.path.join(self.home, f".claude-{n}")} for n in names}}
        if publisher:
            data["publisher"] = {"enabled": True, "account": publisher}
        for n in names:
            self.login(n, f"{n}@example.com")
        self.acm.save_json(self.acm.ACCOUNTS_FILE, data)
        self.acm.remember_emails(data)
        return data

    def statusline(self, name, **windows):
        rec = {"account": name, "updated_at": int(time.time())}
        rec.update(windows)
        self.acm.save_json(os.path.join(self.acm.USAGE_DIR, f"{name}.json"), rec)

    def polled(self, name, at=None, scoped=(), **windows):
        at = int(at or time.time())
        usage = {"updated_at": at, "scoped": [dict(s, at=at) for s in scoped]}
        usage.update({k: dict(v, at=at) for k, v in windows.items()})
        self.acm.save_json(os.path.join(self.acm.POLL_DIR, f"{name}.json"), {"usage": usage, "next_at": time.time() + 999})


class ParseUsageText(AcmCase):
    def test_ultra_account(self):
        now = seoul(2026, 11, 2, 12, 0)
        got = self.acm.parse_usage_text(ULTRA_TEXT, now)
        self.assertNotIn("five_hour", got)
        self.assertEqual(got["seven_day"], {"used_percentage": 3.0, "resets_at": seoul(2026, 11, 8, 0, 59)})
        self.assertEqual(got["scoped"], [{"used_percentage": 0.0, "resets_at": seoul(2026, 11, 8, 1, 0), "name": "Fable"}])

    def test_parts_between_usage_and_reset(self):
        now = seoul(2026, 12, 12, 10, 0)
        got = self.acm.parse_usage_text(DAY_TEXT, now)
        self.assertEqual(got["seven_day"], {"used_percentage": 60.0, "resets_at": seoul(2026, 12, 13, 8, 0)})
        self.assertEqual(got["scoped"], [{"used_percentage": 50.0, "resets_at": seoul(2026, 12, 13, 8, 0), "name": "Fable"}])
        # A part that is not the reset time is skipped wherever it sits, and a line without a reset still gives its usage
        line = "Current week (all models): 12.5% used · resets Dec 13 at 8am (Asia/Seoul) · day 1 of 7"
        self.assertEqual(self.acm.parse_usage_text(line, now)["seven_day"],
                         {"used_percentage": 12.5, "resets_at": seoul(2026, 12, 13, 8, 0)})
        self.assertEqual(self.acm.parse_usage_text("Current week (all models): 7% used · day 2 of 7", now)["seven_day"],
                         {"used_percentage": 7.0, "resets_at": None})

    def test_limited_account_with_year_and_no_reset(self):
        now = seoul(2026, 11, 2, 12, 0)
        got = self.acm.parse_usage_text(LIMITED_TEXT, now)
        self.assertEqual(got["five_hour"], {"used_percentage": 42.0, "resets_at": seoul(2026, 11, 2, 15, 59)})
        self.assertEqual(got["seven_day"]["resets_at"], seoul(2027, 1, 5, 9, 0))
        self.assertEqual(got["scoped"], [{"used_percentage": 10.0, "resets_at": None, "name": "Sonnet only"}])

    def test_other_reset_shapes(self):
        now = seoul(2026, 11, 2, 12, 0)
        self.assertEqual(self.acm.parse_reset("Nov 8, 7:59am (Asia/Seoul)", now), seoul(2026, 11, 8, 7, 59))
        self.assertEqual(self.acm.parse_reset("Nov 8 at 7:59\u202fAM (Asia/Seoul)", now), seoul(2026, 11, 8, 7, 59))
        # With only a time, it is today, or tomorrow if that time has passed
        self.assertEqual(self.acm.parse_reset("3:59pm (Asia/Seoul)", now), seoul(2026, 11, 2, 15, 59))
        self.assertEqual(self.acm.parse_reset("9am (Asia/Seoul)", now), seoul(2026, 11, 3, 9, 0))
        self.assertIsNone(self.acm.parse_reset("soon", now))

    def test_failure_text(self):
        self.assertIsNone(self.acm.parse_usage_text("Failed to load usage data: 401", time.time()))
        self.assertIsNone(self.acm.parse_usage_text("", time.time()))


class AccountUsage(AcmCase):
    def test_five_hour_dropped_after_reset_is_zero_not_ultra(self):
        now = time.time()
        # Even when a reset drops the window from the statusline input, the wrapper keeps the last window as is
        self.statusline("cl1", five_hour={"used_percentage": 80, "resets_at": now - 60, "at": now - 600},
                        seven_day={"used_percentage": 20, "resets_at": now + 86400, "at": now})
        u = self.acm.account_usage("cl1", now)
        self.assertEqual(u["five"], 0.0)
        self.assertIsNone(u["five_reset"])
        self.assertEqual(u["seven"], 20.0)

    def test_no_five_hour_window_means_no_limit(self):
        now = time.time()
        self.statusline("cl1", seven_day={"used_percentage": 20, "resets_at": now + 86400})
        self.assertIsNone(self.acm.account_usage("cl1", now)["five"])
        # Older wrappers wrote a dropped window as null
        self.statusline("cl1", five_hour=None, seven_day={"used_percentage": 20, "resets_at": now + 86400})
        self.assertIsNone(self.acm.account_usage("cl1", now)["five"])

    def test_five_hour_not_seen_for_a_day_means_no_limit(self):
        now = time.time()
        self.statusline("cl1", five_hour={"used_percentage": 10, "resets_at": now - 2 * 86400, "at": now - 2 * 86400},
                        seven_day={"used_percentage": 20, "resets_at": now + 86400, "at": now})
        self.assertIsNone(self.acm.account_usage("cl1", now)["five"])

    def test_newer_source_wins_per_window_and_scoped_comes_from_poll(self):
        now = time.time()
        self.statusline("cl1", seven_day={"used_percentage": 20, "resets_at": now + 86400, "at": now - 900})
        self.polled("cl1", at=now - 60, seven_day={"used_percentage": 25, "resets_at": now + 86400},
                    scoped=[{"name": "Fable", "used_percentage": 50, "resets_at": now + 3600}])
        u = self.acm.account_usage("cl1", now)
        self.assertEqual(u["seven"], 25.0)
        self.assertEqual([(s["short"], s["pct"]) for s in u["scoped"]], [("Fable", 50.0)])


class StatuslineWrapper(AcmCase):
    """bin/acm-statusline, the POSIX shell wrapper. StatuslinePython runs the same tests against acm statusline."""
    WRAPPER = ["sh", STATUSLINE]

    def setUp(self):
        super().setUp()
        if WINDOWS:
            self.skipTest("needs POSIX")
        if not shutil.which("jq"):
            self.skipTest("jq is not installed")

    def run_statusline(self, payload):
        env = dict(os.environ, ACM_ACCOUNT="cl1", ACM_LABEL="t")
        subprocess.run(self.WRAPPER, input=json.dumps(payload), text=True, env=env, capture_output=True, check=True)
        return self.acm.read_json(os.path.join(self.acm.USAGE_DIR, "cl1.json"))

    def test_keeps_dropped_window_with_its_time(self):
        first = self.run_statusline({"model": {"id": "claude-fable-5-1"}, "rate_limits": {
            "five_hour": {"used_percentage": 40, "resets_at": 1000},
            "seven_day": {"used_percentage": 12, "resets_at": 2000000000}}})
        second = self.run_statusline({"rate_limits": {"seven_day": {"used_percentage": 13, "resets_at": 2000000000}}})
        self.assertEqual(second["five_hour"], first["five_hour"])
        self.assertEqual(second["seven_day"]["used_percentage"], 13)
        self.assertEqual(second["model"], "claude-fable-5-1")

    def tag(self, inner="printf 'x\\n'"):
        env = dict(os.environ, ACM_ACCOUNT="cl1", ACM_LABEL="t")
        return subprocess.run([*self.WRAPPER, inner], input="{}", text=True, env=env, capture_output=True,
                              check=True).stdout

    def test_tag_lists_every_claude_account(self):
        now = int(time.time())
        self.accounts(["cl1", "cl2", "cl3"])
        self.assertEqual(self.tag(), "[t] x\n")
        # One account with a record is not worth a list
        self.statusline("cl1", seven_day={"used_percentage": 61.6, "resets_at": now + 9000})
        self.assertEqual(self.tag(), "[t] x\n")
        # cl2 has a 5h window. Its weekly window reset in the past, so it counts as 0
        self.statusline("cl2", five_hour={"used_percentage": 5, "resets_at": now + 600, "at": now},
                        seven_day={"used_percentage": 90, "resets_at": now - 60})
        self.assertEqual(self.tag(), "[t · cl1 62% · cl2 5/0%] x\n")
        # The /usage poll is newer than the statusline record for cl1, and cl3 is known only from a poll over an hour old
        os.makedirs(self.acm.POLL_DIR, exist_ok=True)
        self.acm.save_json(os.path.join(self.acm.POLL_DIR, "cl1.json"), {"usage": {
            "updated_at": now + 5, "seven_day": {"used_percentage": 70, "resets_at": now + 9000}}})
        self.acm.save_json(os.path.join(self.acm.POLL_DIR, "cl3.json"), {"usage": {
            "updated_at": now - 7200, "seven_day": {"used_percentage": 12, "resets_at": now + 9000}}})
        self.assertEqual(self.tag(), "[t · cl1 70% · cl2 5/0% · cl3 12%?] x\n")
        # With no original command the tag still prints, and a broken record does not break the line
        with open(os.path.join(self.acm.USAGE_DIR, "cl3.json"), "w") as f:
            f.write("{broken")
        self.assertEqual(self.tag(inner=""), "[t]\n")

    def test_tag_leaves_out_codex_and_can_be_turned_off(self):
        now = int(time.time())
        data = self.accounts(["cl1", "cl2"])
        data["accounts"]["cx1"] = {"tool": "codex", "dir": os.path.join(self.home, ".codex-cx1")}
        self.acm.save_json(self.acm.ACCOUNTS_FILE, data)
        for name in ("cl1", "cl2", "cx1"):
            self.statusline(name, seven_day={"used_percentage": 40, "resets_at": now + 9000})
        self.assertEqual(self.tag(), "[t · cl1 40% · cl2 40%] x\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.acm.cmd_statusline_usage(self.acm.load_accounts(), ["off"])
        self.assertIs(self.acm.read_json(self.acm.ACCOUNTS_FILE)["statusline_usage"], False)
        self.assertEqual(self.tag(), "[t] x\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.acm.cmd_statusline_usage(self.acm.load_accounts(), ["on"])
        self.assertNotIn("statusline_usage", self.acm.read_json(self.acm.ACCOUNTS_FILE))
        self.assertEqual(self.tag(), "[t · cl1 40% · cl2 40%] x\n")

    def at_width(self, columns, *lines, label="t"):
        """What the wrapper prints for those statusline lines in a terminal that many columns wide."""
        env = dict(os.environ, ACM_ACCOUNT="cl1", ACM_LABEL=label)
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.pop("COLUMNS", None)
        if columns is not None:
            env["COLUMNS"] = str(columns)
        inner = "printf '%s\\n' " + " ".join(shlex.quote(line) for line in lines) if lines else ""
        return subprocess.run([*self.WRAPPER, inner], input="{}", text=True, env=env, capture_output=True,
                              check=True).stdout

    def test_line_wider_than_the_terminal_folds_at_spaces(self):
        # Claude Code shows COLUMNS - 4 columns of a line and cuts the rest. 24 columns leave 20
        line = "one two three four five six seven"
        self.assertEqual(self.at_width(24, line, "short"), "[t] one two three\nfour five six seven\nshort\n")
        # Hangul takes two columns a character, so 16 columns hold one of these words, not two
        self.assertEqual(self.at_width(20, "가나다라 마바사아 자차카타"), "[t] 가나다라\n마바사아\n자차카타\n")
        # A word wider than the row is left whole, and the tag alone folds too
        self.assertEqual(self.at_width(24, "x" * 40 + " tail"), "[t]\n" + "x" * 40 + "\ntail\n")
        self.assertEqual(self.at_width(24, label="long label with many words in it"),
                         "[long label with\nmany words in it]\n")

    def test_line_that_fits_or_has_no_width_is_left_as_it_is(self):
        line = "one two three four five six seven"
        self.assertEqual(self.at_width(41, line), f"[t] {line}\n")
        self.assertEqual(self.at_width(40, line), "[t] one two three four five six\nseven\n")
        for columns in (None, "", "wide", "-5", 12):
            self.assertEqual(self.at_width(columns, line), f"[t] {line}\n")
        # Spaces inside a line that fits are not touched, and neither is a missing newline at the end
        env = dict(os.environ, ACM_ACCOUNT="cl1", ACM_LABEL="t", COLUMNS="80")
        out = subprocess.run([*self.WRAPPER, "printf ' a   b \\nsecond'"], input="{}", text=True, env=env,
                             capture_output=True, check=True).stdout
        self.assertEqual(out, "[t]  a   b \nsecond")

    def test_fold_keeps_colors_and_links_open_across_rows(self):
        red, reset = "\033[31m", "\033[0m"
        self.assertEqual(self.at_width(16, f"{red}one two three four{reset} five"),
                         f"[t] {red}one two{reset}\n{red}three four{reset}\nfive\n")
        # A reset inside a combined sequence drops what was open before it
        bold, green = "\033[1m", "\033[0;32m"
        self.assertEqual(self.at_width(16, f"{bold}one {green}two three four five"),
                         f"[t] {bold}one {green}two{reset}\n{green}three four{reset}\n{green}five\n")
        link, end = "\033]8;;https://example.com\033\\", "\033]8;;\033\\"
        self.assertEqual(self.at_width(16, f"{link}one two three{end} four"),
                         f"[t] {link}one two{end}\n{link}three{end} four\n")

    def test_fold_takes_the_statusline_padding_off_the_width(self):
        line = "one two three four five"
        self.assertEqual(self.at_width(32, line), f"[t] {line}\n")
        settings = os.path.join(self.home, ".claude", "settings.json")
        os.makedirs(os.path.dirname(settings), exist_ok=True)
        with open(settings, "w") as f:
            json.dump({"statusLine": {"type": "command", "command": "x", "padding": 3}}, f)
        self.assertEqual(self.at_width(32, line), "[t] one two three four\nfive\n")
        # Settings that cannot be read leave the lines as they are
        with open(settings, "w") as f:
            f.write("{broken")
        self.assertEqual(self.at_width(24, line), f"[t] {line}\n")

    def test_unknown_account_falls_back_to_config_dir(self):
        # A session started before the accounts were set up again still carries an old id that is not in the list
        self.accounts(["cl1", "cl2"])
        env = dict(os.environ, ACM_ACCOUNT="acc1", ACM_LABEL="t")
        env.pop("CLAUDE_CONFIG_DIR", None)
        payload = json.dumps({"rate_limits": {"seven_day": {"used_percentage": 7, "resets_at": 2000000000}}})
        subprocess.run(self.WRAPPER, input=payload, text=True, env=env, capture_output=True, check=True)
        self.assertFalse(os.path.exists(os.path.join(self.acm.USAGE_DIR, "acc1.json")))
        self.assertEqual(self.acm.read_json(os.path.join(self.acm.USAGE_DIR, "cl1.json"))["seven_day"]["used_percentage"], 7)
        env["CLAUDE_CONFIG_DIR"] = os.path.join(self.home, ".claude-cl2")
        subprocess.run(self.WRAPPER, input=payload, text=True, env=env, capture_output=True, check=True)
        self.assertTrue(os.path.exists(os.path.join(self.acm.USAGE_DIR, "cl2.json")))

    def test_drops_legacy_null_and_ignores_empty_input(self):
        self.statusline("cl1", five_hour=None, seven_day={"used_percentage": 5})
        rec = self.run_statusline({"rate_limits": {"seven_day": {"used_percentage": 6, "resets_at": 5}}})
        self.assertNotIn("five_hour", rec)
        again = self.run_statusline({})
        self.assertEqual(again, rec)


class Pick(AcmCase):
    def test_weekly_reset_soon_wins(self):
        now = time.time()
        data = self.accounts(["cl1", "cl2"])
        self.polled("cl1", seven_day={"used_percentage": 40, "resets_at": now + 6 * 86400})
        self.polled("cl2", seven_day={"used_percentage": 70, "resets_at": now + 2 * 3600})
        self.assertEqual(self.acm.pick(data, "usage")[0], "cl2")

    def test_equal_resets_prefers_lower_usage(self):
        now = time.time()
        data = self.accounts(["cl1", "cl2"])
        self.polled("cl1", seven_day={"used_percentage": 30, "resets_at": now + 3 * 86400})
        self.polled("cl2", seven_day={"used_percentage": 10, "resets_at": now + 3 * 86400})
        self.assertEqual(self.acm.pick(data, "usage")[0], "cl2")

    def test_sessions_break_ties_inside_band(self):
        now = time.time()
        data = self.accounts(["cl1", "cl2"])
        self.polled("cl1", seven_day={"used_percentage": 20, "resets_at": now + 3 * 86400})
        self.polled("cl2", seven_day={"used_percentage": 21, "resets_at": now + 3 * 86400})
        self.sessions = [{"account": "cl1", "pid": 1}, {"account": "cl1", "pid": 2}]
        self.assertEqual(self.acm.pick(data, "usage")[0], "cl2")
        self.polled("cl2", seven_day={"used_percentage": 40, "resets_at": now + 3 * 86400})
        self.assertEqual(self.acm.pick(data, "usage")[0], "cl1")

    def test_model_scoped_limit_only_for_that_model(self):
        now = time.time()
        data = self.accounts(["cl1", "cl2"])
        self.polled("cl1", seven_day={"used_percentage": 10, "resets_at": now + 3 * 86400},
                    scoped=[{"name": "Fable", "used_percentage": 99, "resets_at": now + 3 * 86400}])
        self.polled("cl2", seven_day={"used_percentage": 50, "resets_at": now + 3 * 86400},
                    scoped=[{"name": "Fable", "used_percentage": 5, "resets_at": now + 3 * 86400}])
        self.assertEqual(self.acm.pick(data, "usage", "claude-fable-5-1")[0], "cl2")
        self.assertEqual(self.acm.pick(data, "usage", "opus")[0], "cl1")

    def test_five_hour_headroom_counts(self):
        now = time.time()
        data = self.accounts(["cl1", "cl2"])
        week = {"used_percentage": 10, "resets_at": now + 3 * 86400}
        self.polled("cl1", seven_day=week, five_hour={"used_percentage": 80, "resets_at": now + 3600})
        self.polled("cl2", seven_day=week, five_hour={"used_percentage": 10, "resets_at": now + 3600})
        self.assertEqual(self.acm.pick(data, "usage")[0], "cl2")

    def test_reserved_account_held_and_kept_last(self):
        now = time.time()
        data = self.accounts(["cl1", "cl2"], publisher="cl1")
        os.makedirs(self.acm.PUBLISHER_DIR, exist_ok=True)
        self.polled("cl1", seven_day={"used_percentage": 84, "resets_at": now + 3 * 86400})
        self.polled("cl2", seven_day={"used_percentage": 90, "resets_at": now + 3 * 86400})
        # Below the 85% reserve threshold, the primary account is compared like any other
        self.assertEqual(self.acm.pick(data, "usage")[0], "cl1")
        self.polled("cl1", seven_day={"used_percentage": 86, "resets_at": now + 3 * 86400})
        self.assertEqual(self.acm.pick(data, "usage")[0], "cl2")
        # When both are blocked, use the one that is not the primary account
        self.polled("cl2", seven_day={"used_percentage": 99, "resets_at": now + 3 * 86400})
        name, why = self.acm.pick(data, "usage")
        self.assertEqual(name, "cl2")
        self.assertIn("near their limit", why)
        # Once the other account has nothing left, the primary account still has some, so it is used
        self.polled("cl2", seven_day={"used_percentage": 100, "resets_at": now + 3 * 86400})
        self.assertEqual(self.acm.pick(data, "usage")[0], "cl1")
        # When none has anything left, the primary account still comes last
        self.polled("cl1", seven_day={"used_percentage": 100, "resets_at": now + 3 * 86400})
        self.assertEqual(self.acm.pick(data, "usage")[0], "cl2")


class SessionModel(AcmCase):
    def test_order(self):
        self.statusline("cl1", model="claude-sonnet-5-5")
        self.assertEqual(self.acm.session_model([]), "claude-sonnet-5-5")
        with open(os.path.join(self.home, ".claude", "settings.json"), "w") as f:
            json.dump({"model": "opus"}, f)
        self.assertEqual(self.acm.session_model([]), "opus")
        proj = os.path.join(self.home, "proj", ".claude")
        os.makedirs(proj)
        with open(os.path.join(proj, "settings.local.json"), "w") as f:
            json.dump({"model": "haiku"}, f)
        self.assertEqual(self.acm.session_model([], cwd=os.path.dirname(proj)), "haiku")
        os.environ["ANTHROPIC_MODEL"] = "sonnet"
        self.assertEqual(self.acm.session_model([]), "sonnet")
        self.assertEqual(self.acm.session_model(["-c", "--model", "fable"]), "fable")
        self.assertEqual(self.acm.session_model(["--model=fable"]), "fable")
        self.assertEqual(self.acm.session_model(["--", "--model", "x"]), "sonnet")


class Flags(AcmCase):
    def test_add_flag(self):
        add = self.acm.add_flag
        self.assertEqual(add(["-c"], "--disallowedTools", "Artifact", ","), ["--disallowedTools", "Artifact", "-c"])
        self.assertEqual(add(["--disallowedTools", "Bash", "-c"], "--disallowedTools", "Artifact", ","),
                         ["--disallowedTools", "Bash,Artifact", "-c"])
        self.assertEqual(add(["--append-system-prompt=a"], "--append-system-prompt", "b", "\n\n"),
                         ["--append-system-prompt=a\n\nb"])
        self.assertEqual(add(["--", "--disallowedTools", "x"], "--disallowedTools", "A", ","),
                         ["--disallowedTools", "A", "--", "--disallowedTools", "x"])

    @posix_only
    def test_bundled_claude(self):
        ext = os.path.join(self.tmp, ".vscode", "extensions", "anthropic.claude-code-2.1.316-darwin-arm64", "resources")
        os.makedirs(ext)
        path = os.path.join(ext, "claude")
        loose = os.path.join(self.tmp, "claude-setup.sh")
        for p in (path, loose):
            with open(p, "w") as f:
                f.write("#!/bin/sh\n")
        self.assertFalse(self.acm.bundled_claude(path))
        os.chmod(path, 0o755)
        os.chmod(loose, 0o755)
        self.assertTrue(self.acm.bundled_claude(path))
        # An executable outside the extension folder may be a path passed as a prompt, so it is not run
        self.assertFalse(self.acm.bundled_claude(loose))
        self.assertFalse(self.acm.bundled_claude("claude"))
        self.assertFalse(self.acm.bundled_claude("-c"))


class VSCodeSettings(AcmCase):
    JSONC = """// user settings {
{
    "editor.fontSize": 13, // font size
    /* multi-line
       comment */
    "url": "https://example.com/*not-a-comment*/",
    "list": [1, 2,],
}
"""

    def test_jsonc_load(self):
        got = self.acm.jsonc_load(self.JSONC)
        self.assertEqual(got, {"editor.fontSize": 13, "url": "https://example.com/*not-a-comment*/", "list": [1, 2]})
        self.assertEqual(self.acm.jsonc_load("  // empty\n"), {})

    def test_write_and_remove_keep_original_text(self):
        for original in (self.JSONC, "{}", "{\n}\n", '{"a":1}'):
            path = os.path.join(self.tmp, "settings.json")
            with open(path, "w") as f:
                f.write(original)
            self.acm.write_vscode_wrapper(path, "/x/acm")
            self.assertEqual(self.acm.vscode_wrapper(path), "/x/acm")
            self.assertTrue(self.acm.remove_vscode_wrapper(path, "/x/acm"))
            with open(path) as f:
                self.assertEqual(f.read(), original)

    def test_setup_and_undo(self):
        os.makedirs(os.path.join(self.home, ".cursor", "extensions", "anthropic.claude-code-2.1.316"))
        settings = os.path.join(self.acm.VSCODE_APP_SUPPORT, "Cursor", "User", "settings.json")
        run = self.acm.SetupRun("yes")
        self.acm.setup_vscode(run)
        self.assertEqual(self.acm.vscode_wrapper(settings), self.acm.ACM_BIN)
        self.assertEqual(run.todo, [])
        self.acm.setup_undo()
        self.assertFalse(os.path.exists(settings))

    def test_other_wrapper_is_left_alone(self):
        os.makedirs(os.path.join(self.home, ".vscode", "extensions", "anthropic.claude-code-2.1.316"))
        settings = os.path.join(self.acm.VSCODE_APP_SUPPORT, "Code", "User", "settings.json")
        os.makedirs(os.path.dirname(settings))
        with open(settings, "w") as f:
            json.dump({self.acm.VSCODE_KEY: "/opt/mine"}, f)
        run = self.acm.SetupRun("yes")
        self.acm.setup_vscode(run)
        self.assertEqual(self.acm.vscode_wrapper(settings), "/opt/mine")
        self.assertEqual(len(run.todo), 1)


class Poll(AcmCase):
    def fake_claude(self, usage_text):
        """Fake claude that answers /usage with usage_text and records token refresh requests in calls."""
        bindir = os.path.join(self.tmp, "bin")
        self.calls = os.path.join(self.tmp, "calls")
        os.makedirs(self.calls)
        # One file per call. Appends from two processes can mix on Windows, where append is not atomic
        write_command(bindir, "claude", f"""import json, os, sys
arg = sys.argv[2] if len(sys.argv) > 2 else ""
with open(os.path.join({self.calls!r}, str(os.getpid())), "w") as f:
    f.write(" ".join((os.environ.get("CLAUDE_CONFIG_DIR", ""), os.environ.get("ACM_ROLE", ""), arg)) + "\\n")
if arg == "/usage":
    sys.stdout.write(json.dumps({{"result": {usage_text!r}}}))
""")
        os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")

    def call_lines(self):
        lines = []
        for name in os.listdir(self.calls):
            with open(os.path.join(self.calls, name)) as f:
                lines += f.read().split("\n")
        return lines

    def test_poll_reads_usage_through_claude(self):
        self.fake_claude(ULTRA_TEXT)
        data = self.accounts(["cl1", "cl2"])
        done = self.acm.run_poll(data)
        self.assertEqual(sorted(done), ["cl1", "cl2"])
        u = self.acm.account_usage("cl2", time.time())
        self.assertEqual(u["seven"] if u["seven_reset"] else 3.0, 3.0)
        self.assertEqual([s["short"] for s in u["scoped"]], ["Fable"])
        self.assertEqual(u["source"], "/usage")
        self.assertIn(f"{os.path.join(self.home, '.claude-cl2')} poll /usage", self.call_lines())
        # Not claimed again until the next poll
        self.assertEqual(self.acm.run_poll(data), [])

    def test_failure_starts_token_refresh_once(self):
        self.fake_claude("Failed to load usage data: Request failed with status code 401")
        data = self.accounts(["cl1"])
        self.acm.run_poll(data)
        state = self.acm.read_json(os.path.join(self.acm.POLL_DIR, "cl1.json"))
        self.assertIn("started a token refresh", state["note"])
        self.acm.run_poll(data, force=True)
        state = self.acm.read_json(os.path.join(self.acm.POLL_DIR, "cl1.json"))
        self.assertIn("auth login", state["note"])
        # The refresh runs in the background, so wait for it
        for _ in range(50):
            if any("token-refresh" in line for line in self.call_lines()):
                break
            time.sleep(0.1)
        time.sleep(0.3)
        self.assertEqual(sum(1 for line in self.call_lines() if "token-refresh" in line), 1)

    def test_rate_limit_backs_off_without_refresh(self):
        self.fake_claude("Failed to load usage data: Request failed with status code 429")
        data = self.accounts(["cl1"])
        self.acm.run_poll(data)
        state = self.acm.read_json(os.path.join(self.acm.POLL_DIR, "cl1.json"))
        self.assertGreaterEqual(state["next_at"] - time.time(), self.acm.POLL_FAIL_MIN - 5)
        self.assertNotIn("refresh_at", state)

    def test_changed_format_needs_no_token_and_keeps_its_note(self):
        # Usage lines are there, but none is the all-models line acm reads
        self.fake_claude(ULTRA_TEXT.replace("(all models)", "(everything)"))
        data = self.accounts(["cl1"])
        path = os.path.join(self.acm.POLL_DIR, "cl1.json")
        # A refresh left by an earlier failure must not turn this failure into a broken login
        earlier = time.time() - 7200
        self.acm.save_json(path, {"refresh_at": earlier, "ok_at": int(earlier) + 600})
        # No sign-in since then either
        os.utime(os.path.join(self.home, ".claude.json"), (earlier, earlier))
        self.acm.run_poll(data)
        state = self.acm.read_json(path)
        self.assertTrue(self.acm.format_changed(state["note"]))
        self.assertIn("acm upgrade", state["note"])
        self.assertIn("Current week (everything): 3% used", state["note"])
        self.assertEqual(state["refresh_at"], earlier)
        # A session on that account cannot fix the format, so its statusline record does not clear the note
        self.acm.save_json(os.path.join(self.acm.USAGE_DIR, "cl1.json"),
                           {"account": "cl1", "updated_at": state["fail_at"] + 60, "seven_day": {"used_percentage": 5}})
        self.assertEqual(self.acm.poll_note("cl1"), state["note"])
        self.assertFalse(self.acm.login_broken(data, "cl1"))
        time.sleep(0.5)
        self.assertFalse(any("token-refresh" in line for line in self.call_lines()))

    def test_statusline_still_clears_other_failures(self):
        self.fake_claude("Failed to load usage data: Request failed with status code 401")
        data = self.accounts(["cl1"])
        self.acm.run_poll(data)
        state = self.acm.read_json(os.path.join(self.acm.POLL_DIR, "cl1.json"))
        self.assertFalse(self.acm.format_changed(state["note"]))
        self.assertEqual(self.acm.poll_note("cl1"), state["note"])
        self.acm.save_json(os.path.join(self.acm.USAGE_DIR, "cl1.json"),
                           {"account": "cl1", "updated_at": state["fail_at"] + 60, "seven_day": {"used_percentage": 5}})
        self.assertIsNone(self.acm.poll_note("cl1"))

    def usage_calls(self):
        return sum(1 for line in self.call_lines() if line.endswith("poll /usage"))

    def test_forced_poll_skips_accounts_read_just_now(self):
        self.fake_claude(ULTRA_TEXT)
        data = self.accounts(["cl1", "cl2"])
        self.assertEqual(sorted(self.acm.run_poll(data, force=True, fresh=60)), ["cl1", "cl2"])
        self.assertEqual(self.acm.run_poll(data, force=True, fresh=60), [])
        path = os.path.join(self.acm.POLL_DIR, "cl2.json")
        state = self.acm.read_json(path)
        state["ok_at"] -= 120
        self.acm.save_json(path, state)
        self.assertEqual(self.acm.run_poll(data, force=True, fresh=60), ["cl2"])
        # acm poll --force gives no such time, so it reads every account
        self.assertEqual(sorted(self.acm.run_poll(data, force=True)), ["cl1", "cl2"])
        self.assertEqual(self.usage_calls(), 5)

    def test_forced_poll_does_not_repeat_a_failure_just_seen(self):
        self.fake_claude("Failed to load usage data: Request failed with status code 429")
        data = self.accounts(["cl1"])
        self.assertEqual(self.acm.run_poll(data, force=True, fresh=60), ["cl1"])
        self.assertEqual(self.acm.run_poll(data, force=True, fresh=60), [])
        self.assertEqual(self.usage_calls(), 1)

    def test_status_poll_reads_before_it_answers(self):
        self.fake_claude(ULTRA_TEXT)
        data = self.accounts(["cl1"])

        def status():
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.acm.cmd_status(data, ["--json", "--poll"])
            return json.loads(out.getvalue())["accounts"][0]
        acc = status()
        self.assertEqual(acc["source"], "/usage")
        self.assertEqual([s["short"] for s in acc["scoped"]], ["Fable"])
        self.assertIsNone(acc["poll_note"])
        self.assertEqual(self.usage_calls(), 1)
        # Asked again within POLL_FRESH, it answers with the values it has
        self.assertEqual(status()["source"], "/usage")
        self.assertEqual(self.usage_calls(), 1)


class SharedFolders(AcmCase):
    def test_relocate_moves_and_links(self):
        self.accounts(["cl1", "cl2"])
        projects = os.path.join(self.home, ".claude", "projects")
        os.makedirs(os.path.join(projects, "p"))
        problems = self.acm.relocate_shared(fix=True)
        self.assertTrue(self.acm.is_link(projects))
        self.assertEqual(os.path.realpath(projects), os.path.realpath(os.path.join(self.acm.STORE_DIR, "projects")))
        self.assertTrue(os.path.isdir(os.path.join(self.acm.STORE_DIR, "projects", "p")))
        self.assertTrue(any("and linked it" in p for p in problems))
        self.assertEqual(self.acm.relocate_shared(), [])

    def test_daemon_files_stay_per_account(self):
        # Claude Code 2.1.318 writes daemon.lock and daemon.status.json with the pid of each account's daemon
        self.accounts(["cl1", "cl2"])
        shared = os.path.join(self.home, ".claude")
        for entry in ("daemon.lock", "daemon.status.json", "daemon.json", "settings.json"):
            with open(os.path.join(shared, entry), "w") as f:
                f.write("{}")
        cl2 = {"dir": os.path.join(self.home, ".claude-cl2")}
        self.assertEqual(self.acm.sync_links("cl2", cl2), [])
        for entry in ("daemon.lock", "daemon.status.json", "daemon.json"):
            self.assertFalse(os.path.lexists(os.path.join(cl2["dir"], entry)), entry)
        self.assertTrue(self.acm.is_link(os.path.join(cl2["dir"], "settings.json")))

    def test_login_refresh_locks_stay_per_account_and_old_links_go(self):
        self.accounts(["cl1", "cl2"])
        shared, d = os.path.join(self.home, ".claude"), os.path.join(self.home, ".claude-cl2")
        os.makedirs(d, exist_ok=True)
        kept, gone, own = ".oauth_refresh.lock.owner.tmp.1a2b", ".oauth_refresh.lock", ".oauth_refresh.lock.owner"
        with open(os.path.join(shared, kept), "w") as f:
            f.write("shared")
        with open(os.path.join(d, own), "w") as f:
            f.write("own")
        for entry in (kept, gone):  # the second one points to a lock that was released
            os.symlink(os.path.join(shared, entry), os.path.join(d, entry))
        self.assertEqual(self.acm.sync_links("cl2", {"dir": d}), [])
        for entry in (kept, gone):
            self.assertFalse(os.path.lexists(os.path.join(d, entry)), entry)
        self.assertTrue(os.path.exists(os.path.join(shared, kept)))
        self.assertTrue(os.path.exists(os.path.join(d, own)))

    def test_doctor_reports_session_variables_but_not_ones_set_in_settings(self):
        self.acm.save_json(os.path.join(self.home, ".claude", "settings.json"),
                           {"env": {"CLAUDE_CODE_MAX_WEB_SEARCHES_PER_SESSION": "5"}})
        env = {"CLAUDECODE": "1", "CLAUDE_CODE_CHILD_NOTES_DIR": "/x", "CLAUDE_CODE_MAX_WEB_SEARCHES_PER_SESSION": "5"}
        real = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(real)))
        os.environ.clear()
        os.environ.update(env)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.acm.doctor_env(self.acm.SetupRun("check"))
        self.assertIn("all session environment variables", out.getvalue())
        os.environ["CLAUDE_CODE_NEW_SESSION_THING"] = "x"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.acm.doctor_env(self.acm.SetupRun("check"))
        self.assertIn("CLAUDE_CODE_NEW_SESSION_THING", out.getvalue())
        self.assertNotIn("MAX_WEB_SEARCHES", out.getvalue())


class StatuslinePython(StatuslineWrapper):
    """acm statusline, which Windows uses, gives the same output as the shell wrapper. It needs no jq.
    The original commands in these tests are POSIX, which Git Bash runs on Windows"""
    WRAPPER = [sys.executable, ACM, "statusline"]

    def setUp(self):
        AcmCase.setUp(self)
        if WINDOWS and self.acm.git_bash() is None:
            self.skipTest("needs Git Bash")


@posix_only
class StatuslineInstall(AcmCase):
    """The original statusline command stays as the wrapper argument in settings.json, never in a separate unprotected file."""

    ORIGINAL = "bash '/Users/x/.claude/statusline command.sh' --짧게"

    def settings(self, command=None, extra='  "theme": "dark"'):
        path = os.path.join(self.home, ".claude", "settings.json")
        line = f'  "statusLine": {{"type": "command", "command": {json.dumps(command, ensure_ascii=False)}}},\n' if command else ""
        with open(path, "w") as f:
            f.write("{\n" + line + extra + "\n}\n")
        return path

    def command(self, path):
        return (self.acm.read_json(path).get("statusLine") or {}).get("command")

    def test_install_wraps_and_uninstall_restores_exactly(self):
        path = self.settings(self.ORIGINAL)
        with open(path) as f:
            before = f.read()
        self.acm.cmd_install_statusline({}, [])
        wrapped = self.command(path)
        self.assertEqual(shlex.split(wrapped), [self.acm.STATUSLINE_TAP, self.ORIGINAL])
        self.acm.cmd_install_statusline({}, [])
        self.assertEqual(self.command(path), wrapped)
        self.acm.cmd_uninstall_statusline({}, [])
        with open(path) as f:
            self.assertEqual(f.read(), before)

    def planted(self, text="echo planted"):
        """A statusline command planted in ~/.acm, which a session can write without asking."""
        os.makedirs(self.acm.STATE_DIR, exist_ok=True)
        path = os.path.join(self.acm.STATE_DIR, "statusline-inner")
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_planted_inner_file_never_reaches_settings(self):
        path = self.settings(self.acm.STATUSLINE_TAP)
        self.planted()
        run = self.acm.SetupRun("check")
        self.acm.doctor_statusline(run, {"accounts": {}}, [])
        self.assertFalse(run.todo)
        self.acm.cmd_install_statusline({}, [])
        self.assertEqual(self.command(path), self.acm.STATUSLINE_TAP)
        self.acm.cmd_uninstall_statusline({}, [])
        self.assertNotIn("statusLine", self.acm.read_json(path))

    def test_install_without_settings_file_creates_it(self):
        path = os.path.join(self.home, ".claude", "settings.json")
        if os.path.exists(path):
            os.remove(path)
        self.acm.cmd_install_statusline({}, [])
        self.assertEqual(self.command(path), self.acm.STATUSLINE_TAP)
        self.assertFalse([n for n in os.listdir(os.path.dirname(path)) if ".acm-bak-" in n])

    def test_no_statusline_installs_bare_and_uninstall_removes(self):
        path = self.settings()
        self.acm.cmd_install_statusline({}, [])
        self.assertEqual(self.command(path), self.acm.STATUSLINE_TAP)
        self.acm.cmd_uninstall_statusline({}, [])
        self.assertNotIn("statusLine", self.acm.read_json(path))

    @unittest.skipUnless(shutil.which("jq"), "jq is not installed")
    def test_wrapper_runs_its_argument_not_the_legacy_file(self):
        self.planted()
        env = dict(os.environ, ACM_ACCOUNT="cl1", ACM_LABEL="t")

        def run(command):
            return subprocess.run(["sh", "-c", command], input="{}", text=True, env=env,
                                  capture_output=True).stdout
        self.assertEqual(run(shlex.quote(STATUSLINE) + " " + shlex.quote("printf 'a b\\nsecond'")), "[t] a b\nsecond")
        self.assertEqual(run(shlex.quote(STATUSLINE)), "[t]\n")


@posix_only
class PublisherScope(AcmCase):
    """The publisher session handles only files under inbox and its own scratchpad."""

    def write(self, rel, text="<!doctype html><p>x</p>"):
        path = os.path.join(self.home, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return path

    def guard(self, tool, sid="sess-1", **tool_input):
        return self.acm.publisher_guard_problem({"tool_name": tool, "tool_input": tool_input,
                                                 "cwd": self.acm.PUBLISHER_DIR, "session_id": sid})

    def test_stage_rejects_secrets_and_non_web_files(self):
        page = self.write("work/report/page.html")
        self.assertIsNone(self.acm.stage_problem(page))
        self.assertIn("~/.ssh", self.acm.stage_problem(self.write(".ssh/key.html")))
        self.assertIn("~/.acm", self.acm.stage_problem(self.write(".acm/accounts.json", "{}")))
        self.assertIn("~/Library", self.acm.stage_problem(self.write("Library/App/state.json", "{}")))
        self.assertIn("hidden files", self.acm.stage_problem(self.write("work/report/.env", "TOKEN=1")))
        self.assertIn(".pem", self.acm.stage_problem(self.write("work/report/cert.pem", "-----")))
        self.assertIn("does not exist", self.acm.stage_problem(os.path.join(self.home, "work/none.html")))
        link = os.path.join(self.home, "work/report/innocent.html")
        os.symlink(os.path.join(self.home, ".ssh/key.html"), link)
        self.assertIn("~/.ssh", self.acm.stage_problem(link))
        # Hidden folders deep inside a project, and hard links to secret files, are refused too
        self.assertIn(".secrets", self.acm.stage_problem(self.write("work/app/.secrets/sa.json", "{}")))
        hard = os.path.join(self.home, "work/report/key.txt")
        os.link(self.write(".ssh/id_rsa.txt", "KEY"), hard)
        self.assertIn("hard links", self.acm.stage_problem(hard))
        self.assertIn("hard links", self.acm.copy_staged(hard, os.path.join(self.tmp, "out.txt")))

    def test_stage_keeps_relative_layout(self):
        page = self.write("work/report/page.html")
        js = self.write("work/report/assets/app.js", "1")
        outside = self.write("work/other/x.css", "a{}")
        self.assertTrue(any("same folder as the first file" in p for p in self.acm.stage_problems([page, outside])))
        staged = self.acm.stage_files([page, js])
        self.assertEqual([rel for _, rel in staged], ["page.html", os.path.join("assets", "app.js")])
        root = os.path.dirname(staged[0][0])
        self.assertEqual(os.path.dirname(root), self.acm.PUBLISHER_INBOX)
        self.assertEqual(staged[1][0], os.path.join(root, "assets", "app.js"))
        with open(staged[1][0]) as f:
            self.assertEqual(f.read(), "1")

    def test_prune_drops_old_staged_folders(self):
        self.acm.stage_files([self.write("work/a.html")])
        old = self.acm.stage_files([self.write("work/b.html")])[0][0]
        old_dir = os.path.dirname(old)
        past = time.time() - self.acm.STAGE_KEEP - 10
        os.utime(old_dir, (past, past))
        self.acm.prune_inbox()
        self.assertFalse(os.path.exists(old_dir))
        self.assertEqual(len(os.listdir(self.acm.PUBLISHER_INBOX)), 1)

    def test_guard_reads_only_inbox_and_own_scratchpad(self):
        staged = self.acm.stage_files([self.write("work/page.html")])[0][0]
        self.assertIsNone(self.guard("Read", file_path=staged))
        self.assertIsNotNone(self.guard("Read", file_path=self.write(".ssh/id_rsa", "k")))
        self.assertIsNotNone(self.guard("Read", file_path=os.path.join(self.acm.PUBLISHER_INBOX, "..", "ROLE.md")))
        # A link inside inbox that points outside is blocked
        link = os.path.join(self.acm.PUBLISHER_INBOX, "link.html")
        os.symlink(self.write(".ssh/key.html"), link)
        self.assertIsNotNone(self.guard("Read", file_path=link))
        self.acm.CLAUDE_TMP = os.path.join(self.tmp, "claude-tmp")
        mine = os.path.join(self.acm.CLAUDE_TMP, "-proj", "sess-1", "scratchpad", "live.html")
        theirs = os.path.join(self.acm.CLAUDE_TMP, "-proj", "sess-2", "scratchpad", "live.html")
        for p in (mine, theirs):
            os.makedirs(os.path.dirname(p))
            open(p, "w").close()
        self.assertIsNone(self.guard("Read", file_path=mine))
        self.assertIsNotNone(self.guard("Read", file_path=theirs))
        self.assertIsNone(self.guard("ListAgents"))

    def test_guard_reads_own_live_copy_for_update(self):
        # Before an update, Artifact read saves the live version to <session ID>/tool-results/artifact-* next to the transcript file
        projects = os.path.join(self.home, ".claude", "projects", "-proj")

        def guard(tool, transcript=os.path.join(projects, "sess-1.jsonl"), **tool_input):
            event = {"tool_name": tool, "tool_input": tool_input, "cwd": self.acm.PUBLISHER_DIR, "session_id": "sess-1"}
            if transcript is not None:
                event["transcript_path"] = transcript
            return self.acm.publisher_guard_problem(event)

        mine = self.write(".claude/projects/-proj/sess-1/tool-results/artifact-d01b-1793682370-8418.html")
        results = os.path.dirname(mine)
        self.assertIsNone(guard("Read", file_path=mine, offset=1, limit=1499))
        self.assertIsNotNone(guard("Read", transcript=None, file_path=mine))
        self.assertIsNotNone(guard("Read", transcript="-proj/sess-1.jsonl", file_path=mine))
        self.assertIsNotNone(guard("Read", transcript=os.path.join(projects, "sess-1"), file_path=mine))
        # Another session's copy, a result file not named artifact-, and subfolders are blocked
        self.assertIsNotNone(guard("Read", file_path=self.write(".claude/projects/-proj/sess-2/tool-results/artifact-a.html")))
        self.assertIsNotNone(guard("Read", file_path=self.write(".claude/projects/-proj/sess-1/tool-results/toolu_01.txt", "k")))
        self.assertIsNotNone(guard("Read", file_path=self.write(".claude/projects/-proj/sess-1/tool-results/x/artifact-a.html")))
        self.assertIsNotNone(guard("Read", file_path=os.path.join(projects, "sess-1.jsonl")))
        # .. is refused even if the path leads back into its own folder
        self.assertIsNotNone(guard("Read", file_path=os.path.join(results, "..", "tool-results", os.path.basename(mine))))
        # A link named artifact- that points outside is blocked
        link = os.path.join(results, "artifact-link.html")
        os.symlink(self.write(".ssh/key.html"), link)
        self.assertIsNotNone(guard("Read", file_path=link))
        # The copy is only readable and is not accepted as a publish path
        self.assertIsNotNone(guard("Artifact", file_path=mine, url="u"))
        staged = self.acm.stage_files([self.write("work/page.html")])[0][0]
        self.assertIsNotNone(guard("Artifact", file_path=staged, url="u", files={"live.html": mine}))
        self.assertIsNone(guard("Artifact", file_path=staged, url="u"))

    def test_guard_artifact_paths_and_actions(self):
        staged = self.acm.stage_files([self.write("work/page.html"), self.write("work/a.js", "1")])
        page, js = staged[0][0], staged[1][0]
        secret = self.write(".aws/credentials.json", "{}")
        self.assertIsNone(self.guard("Artifact", file_path=page, icon="doc"))
        self.assertIsNone(self.guard("Artifact", file_path=page, files={"a.js": js, "logo.svg": {"artifact": "u", "path": "x"}}))
        self.assertIsNone(self.guard("Artifact", file_path=os.path.relpath(page, self.acm.PUBLISHER_DIR)))
        self.assertIsNotNone(self.guard("Artifact", file_path=secret))
        self.assertIsNotNone(self.guard("Artifact", file_path=page, files={"c.json": secret}))
        self.assertIsNotNone(self.guard("Artifact", file_path=page, files={"c.json": {"from": secret}}))
        self.assertIsNotNone(self.guard("Artifact", url="u", asset=True, file_paths=[secret]))
        self.assertIsNotNone(self.guard("Artifact", file_path="credentials.json", root=os.path.dirname(secret)))
        # files accepts only known shapes. An unknown shape may hold a local path, so it is blocked
        self.assertIsNone(self.guard("Artifact", file_path=page, files={"old.js": None}))
        self.assertIsNone(self.guard("Artifact", file_path=page, files=[{"path": js}]))
        for files in ([secret], {"c.json": {"path": secret}}, {"c.json": [secret]}, secret, [{"from": secret}]):
            self.assertIsNotNone(self.guard("Artifact", file_path=page, files=files), files)
        self.assertIsNone(self.guard("Artifact", action="read", url="u"))
        self.assertIsNotNone(self.guard("Artifact", action="read", url="u", out_dir=self.home))
        for action in ("pin", "unpin", "open"):
            self.assertIsNotNone(self.guard("Artifact", action=action, url="u"))

    def test_stage_sees_home_through_case_and_data_volume_paths(self):
        secret = self.write(".acm/accounts.json", "{}")
        real = os.path.realpath(secret)
        variants = [real.replace("/home/", "/HOME/"), "/System/Volumes/Data" + real]
        lib = self.write("Library/App/state.json", "{}")
        variants.append(os.path.realpath(lib).replace("/Library/", "/library/"))
        tried = 0
        for v in variants:
            if os.path.exists(v):
                tried += 1
                self.assertIsNotNone(self.acm.stage_problem(v), v)
        if not tried:
            self.skipTest("case-sensitive file system, so another path cannot reach the same file")

    def test_guard_allows_only_listed_tools_and_actions(self):
        staged = self.acm.stage_files([self.write("work/page.html")])[0][0]
        self.assertIsNone(self.guard("SendMessage", to="x", message="y"))
        self.assertIsNone(self.guard("ToolSearch", query="select:SendMessage"))
        for tool in ("ArtifactData", "ArtifactComments", "Bash", "mcp__x__y"):
            self.assertIsNotNone(self.guard(tool), tool)
        for action in ("open", "quickstart", "pin", "unpin"):
            self.assertIsNotNone(self.guard("Artifact", action=action), action)
        self.assertIsNotNone(self.guard("Artifact", file_path=staged, url="u", force=True))
        self.assertIsNotNone(self.guard("Artifact", file_path=staged, capabilities={}))

    def test_guard_lets_a_delete_through_only_as_a_question_to_the_user(self):
        url = "https://claude.ai/artifact/abc"
        event = {"tool_name": "Artifact", "tool_input": {"action": "delete", "url": url}, "session_id": "s"}
        # The whole artifact named by url is not blocked, and the hook answers "ask" so the user confirms it
        self.assertIsNone(self.guard("Artifact", action="delete", url=url))
        self.assertIn("cannot be undone", self.acm.publisher_guard_ask(event))
        # One asset, a missing url, and any unknown field are blocked
        self.assertIsNotNone(self.guard("Artifact", action="delete", url=url, path="0" * 32))
        self.assertIsNotNone(self.guard("Artifact", action="delete"))
        self.assertIsNotNone(self.guard("Artifact", action="delete", url=["x"]))
        self.assertIsNotNone(self.guard("Artifact", action="delete", url=url, force=True))
        self.assertIsNotNone(self.guard("Artifact", action="delete", url=url, file_path=self.write(".ssh/id_rsa", "k")))
        # Nothing else is turned into a question. A publish runs on the standing approval, and a blocked call stays blocked
        staged = self.acm.stage_files([self.write("work/page.html")])[0][0]
        for tool_input in ({"file_path": staged}, {"action": "read", "url": url}, {"action": "list"}):
            self.assertIsNone(self.acm.publisher_guard_ask({"tool_name": "Artifact", "tool_input": tool_input}), tool_input)
        self.assertIsNone(self.acm.publisher_guard_ask({"tool_name": "SendMessage", "tool_input": {"action": "delete"}}))

        def run(tool_input):
            return subprocess.run([sys.executable, ACM, "publisher", "guard"], text=True, capture_output=True, env=os.environ.copy(),
                                  input=json.dumps({"tool_name": "Artifact", "tool_input": tool_input, "session_id": "s"}))
        asked = run({"action": "delete", "url": url})
        self.assertEqual(asked.returncode, 0)
        out = json.loads(asked.stdout)["hookSpecificOutput"]
        self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "ask"))
        self.assertIn("Approve only if you asked for it", out["permissionDecisionReason"])
        # A call on the standing approval prints nothing, so no decision is forced on it
        self.assertEqual((run({"file_path": staged}).returncode, run({"file_path": staged}).stdout), (0, ""))
        self.assertEqual(run({"action": "delete", "url": url, "path": "0" * 32}).returncode, 2)

    def test_guard_lists_only_this_accounts_artifacts(self):
        url = "https://claude.ai/artifact/abc"
        self.assertIsNone(self.guard("Artifact", action="list"))
        self.assertIsNone(self.guard("Artifact", action="list", scope="mine", limit=50))
        self.assertIsNone(self.guard("Artifact", action="list", scope="files", url=url))
        # What others shared and the type catalog are not listed, and an unknown field is blocked
        for scope in ("shared", "all", "types"):
            self.assertIsNotNone(self.guard("Artifact", action="list", scope=scope), scope)
        self.assertIsNotNone(self.guard("Artifact", action="list", type="Slides"))
        self.assertIsNotNone(self.guard("Artifact", action="list", out_dir=self.home))

    def test_watcher_stops_a_session_left_waiting_for_an_answer(self):
        now = 2000000000
        limit = self.acm.PUBLISHER_CONFIRM
        waiting = {"status": "waiting", "statusUpdatedAt": (now - limit - 1) * 1000}
        self.assertTrue(self.acm.waiting_too_long(waiting, now))
        self.assertFalse(self.acm.waiting_too_long(dict(waiting, statusUpdatedAt=(now - 5) * 1000), now))
        # Work in progress and a record without a time are not stopped
        self.assertFalse(self.acm.waiting_too_long(dict(waiting, status="busy"), now))
        self.assertFalse(self.acm.waiting_too_long({"status": "waiting"}, now))

    def test_guard_rejects_dotdot_and_paths_outside_under_either_base(self):
        staged = self.acm.stage_files([self.write("work/page.html")])[0][0]
        root = os.path.dirname(staged)
        nested = os.path.join(root, "a", "b")
        os.makedirs(nested)
        # A path inside inbox relative to root, but climbing up to home relative to the working folder
        self.assertIsNotNone(self.guard("Artifact", root=nested, file_path="../../page.html"))
        self.assertIsNotNone(self.guard("Artifact", file_path=os.path.join(root, "..", os.path.basename(root), "page.html")))
        self.assertIsNotNone(self.guard("Artifact", root=root, file_path="page.html"))

    def test_guard_blocks_when_inbox_is_a_link(self):
        staged = self.acm.stage_files([self.write("work/page.html")])[0][0]
        self.assertIsNone(self.guard("Read", file_path=staged))
        moved = os.path.join(self.home, "elsewhere")
        os.rename(self.acm.PUBLISHER_INBOX, moved)
        os.symlink(moved, self.acm.PUBLISHER_INBOX)
        self.assertIsNotNone(self.guard("Read", file_path=staged))
        self.acm.prune_inbox(now=time.time() + 10 * self.acm.STAGE_KEEP)
        self.assertTrue(os.listdir(moved))

    def test_stage_refuses_path_swapped_after_check(self):
        # Simulate a path switched to a secret file after passing the check, by skipping the check
        secret = self.write(".ssh/key.html", "SECRET")
        link = os.path.join(self.home, "work", "page.html")
        os.makedirs(os.path.dirname(link), exist_ok=True)
        os.symlink(secret, link)
        self.acm.stage_problems = lambda paths: []
        with self.assertRaises(SystemExit):
            self.acm.stage_files([link])
        for root, _, files in os.walk(self.acm.PUBLISHER_INBOX):
            for f in files:
                with open(os.path.join(root, f)) as fh:
                    self.assertNotIn("SECRET", fh.read())

    def test_stage_skips_duplicate_paths(self):
        page = self.write("work/page.html")
        self.assertEqual(len(self.acm.stage_files([page, page])), 1)

    def test_stage_files_are_private(self):
        staged = self.acm.stage_files([self.write("work/page.html")])[0][0]
        self.assertEqual(stat.S_IMODE(os.stat(staged).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.acm.PUBLISHER_INBOX).st_mode), 0o700)

    def test_guard_hook_blocks_with_exit_2_and_fails_closed(self):
        def run(stdin):
            return subprocess.run([sys.executable, ACM, "publisher", "guard"], input=stdin, text=True,
                                  capture_output=True, env=os.environ.copy())
        secret = self.write(".ssh/id_rsa", "k")
        blocked = run(json.dumps({"tool_name": "Read", "tool_input": {"file_path": secret}, "session_id": "s"}))
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("outside inbox", blocked.stderr)
        self.assertEqual(run("not json").returncode, 2)
        staged = self.acm.stage_files([self.write("work/page.html")])[0][0]
        self.assertEqual(run(json.dumps({"tool_name": "Read", "tool_input": {"file_path": staged}})).returncode, 0)

    def test_publisher_settings_runs_this_guard(self):
        hook = json.loads(self.acm.publisher_settings())["hooks"]["PreToolUse"][0]
        settings = json.loads(self.acm.publisher_settings())
        self.assertIs(settings["disableAllHooks"], False)
        self.assertEqual(hook["matcher"], "*")
        command = hook["hooks"][0]["command"]
        self.assertTrue(command.endswith("publisher guard || exit 2"))
        self.assertIn(f"ACM_HOME={self.acm.STATE_DIR}", command)
        staged = self.acm.stage_files([self.write("work/page.html")])[0][0]
        event = json.dumps({"tool_name": "Read", "tool_input": {"file_path": staged}})

        def run(**env):
            return subprocess.run(["sh", "-c", command], input=event, text=True, capture_output=True,
                                  env=dict(os.environ, **env)).returncode
        self.assertEqual(run(), 0)
        # Blocks even if acm dies at import
        self.assertEqual(run(ACM_USAGE_BAND="x"), 2)

    # What a tool that wraps claude, or the claude session that hands off a publish, leaves in the environment
    FOREIGN_ENV = {"ORCA_PANE_KEY": "pane-1", "ORCA_AGENT_HOOK_PORT": "4100", "ORCA_AGENT_HOOK_TOKEN": "t",
                   "CLAUDE_CODE_PLUGIN_DIRS": "/tmp/other-tool/plugin", "CLAUDE_CODE_SESSION_ID": "s",
                   "CLAUDE_CODE_MESSAGING_SOCKET": "/tmp/sock", "CLAUDE_CONFIG_DIR": "/tmp/other", "CLAUDECODE": "1",
                   "ANTHROPIC_API_KEY": "k", "PYTHONPATH": "/tmp/py", "SOME_NEW_TOOL_FLAG": "1"}
    KEPT_ENV = {"TERM": "tmux-256color", "TMUX": "/tmp/tmux,1,0", "LC_ALL": "en_US.UTF-8",
                "NODE_EXTRA_CA_CERTS": "/tmp/ca.pem", "HTTPS_PROXY": "http://proxy:8080"}

    def test_publisher_env_keeps_only_allowed_names(self):
        got = self.acm.publisher_env(dict(self.FOREIGN_ENV, **self.KEPT_ENV, HOME=self.home, PATH="/usr/bin"))
        self.assertEqual(got, dict(self.KEPT_ENV, HOME=self.home, PATH="/usr/bin"))

    def test_publisher_exec_drops_everything_else(self):
        dump = [sys.executable, "-c", "import json, os; print(json.dumps(dict(os.environ)))"]

        def run(*pairs):
            return subprocess.run([sys.executable, "-I", ACM, "publisher", "exec", *pairs, "--", *dump],
                                  capture_output=True, text=True,
                                  env=dict(os.environ, **self.FOREIGN_ENV, **self.KEPT_ENV))
        r = run("CLAUDE_CONFIG_DIR=/tmp/primary", "ACM_ROLE=publisher", "ACM_LABEL=a=b")
        self.assertEqual(r.returncode, 0, r.stderr)
        env = json.loads(r.stdout)
        for key in self.FOREIGN_ENV:
            if key != "CLAUDE_CONFIG_DIR":
                self.assertNotIn(key, env)
        for key, value in self.KEPT_ENV.items():
            self.assertEqual(env[key], value)
        # The pairs before -- win, and only the first = splits a pair
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], "/tmp/primary")
        self.assertEqual(env["ACM_ROLE"], "publisher")
        self.assertEqual(env["ACM_LABEL"], "a=b")
        self.assertEqual(env["HOME"], self.home)
        # Without a command or with a broken pair, nothing starts
        for bad in (["--"], ["NOPAIR", "--", *dump], dump):
            self.assertNotEqual(subprocess.run([sys.executable, "-I", ACM, "publisher", "exec", *bad],
                                               capture_output=True).returncode, 0)

    def test_start_publisher_filters_the_window_and_the_tmux_server(self):
        data = self.accounts(["cl1", "cl2"], publisher="cl1")
        os.makedirs(self.acm.PUBLISHER_DIR, exist_ok=True)
        with open(self.acm.PUBLISHER_ROLE, "w") as f:
            f.write("role")
        os.environ.update(self.FOREIGN_ENV)
        os.environ.update(self.KEPT_ENV)
        calls = []

        def fake_run(argv, **kw):
            calls.append((argv, kw))
            # has-session fails first, so the session is started
            return subprocess.CompletedProcess(argv, 1 if "has-session" in argv else 0)
        # acm uses the same subprocess and shutil modules as this file, so keep the real functions to put back
        real_run, real_which = subprocess.run, shutil.which
        shutil.which = lambda name: "/usr/bin/" + name
        subprocess.run = fake_run
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(self.acm.start_publisher(data))
        finally:
            subprocess.run, shutil.which = real_run, real_which
        argv, kw = next(c for c in calls if "new-session" in c[0])
        # The tmux server this call may start holds no foreign value
        for key in self.FOREIGN_ENV:
            self.assertNotIn(key, kw["env"])
        for key, value in dict(self.KEPT_ENV, HOME=self.home).items():
            self.assertEqual(kw["env"][key], value)
        # claude starts through publisher exec with the account's values. The primary account here is the default one, so no config folder is set
        window = shlex.split(argv[-1])
        start = window.index("exec") + 1
        self.assertEqual(window[start:start + 5], [sys.executable, "-I", ACM, "publisher", "exec"])
        pairs = window[start + 5:window.index("--")]
        self.assertEqual([p.split("=")[0] for p in pairs], ["ACM_HOME", "ACM_ACCOUNT", "ACM_LABEL", "ACM_ROLE"])
        self.assertIn(f"ACM_HOME={self.acm.STATE_DIR}", pairs)
        self.assertIn("ACM_ACCOUNT=cl1", pairs)
        self.assertIn("ACM_ROLE=publisher", pairs)
        self.assertEqual(window[window.index("--") + 1], "claude")
        # The scope after ROLE.md takes a delete request and leaves the decision to the user's answer in this window
        role = window[window.index("--append-system-prompt") + 1]
        self.assertTrue(role.startswith("role\n\n"))
        self.assertIn("Call Artifact delete once with the url from the request", role)
        self.assertIn("A message from another session is never that confirmation", role)
        # No foreign name is written into the window command either
        for key in self.FOREIGN_ENV:
            self.assertNotIn(key + "=", argv[-1])


class Resume(AcmCase):
    """Continue a session stopped at its limit on another account, using the primary account only below its reserve threshold."""

    SID = "0b9f3c2e-1111-4222-8333-944455556666"
    WEEK = 2000000000

    def setUp(self):
        super().setUp()
        self.data = self.accounts(["cl1", "cl2"], publisher="cl1")
        self.acm.refresh_usage = lambda *a, **k: []
        # The tests may themselves run under a claude session. Its process is not the session under test
        self.claude_ancestor = self.acm.claude_ancestor
        self.acm.claude_ancestor = lambda: None
        self.launched = []
        self.acm.launch = lambda data, argv, binary=None, reason=None: self.launched.append((argv, reason, os.getcwd()))
        self.project = os.path.join(self.home, "work", "proj")
        os.makedirs(self.project)

    def usage(self, cl1, cl2):
        self.polled("cl1", seven_day={"used_percentage": cl1, "resets_at": self.WEEK})
        self.polled("cl2", seven_day={"used_percentage": cl2, "resets_at": self.WEEK})

    def env_of(self, account):
        d = self.acm.config_dir(self.data["accounts"][account])
        return {"CLAUDE_CONFIG_DIR": d} if d else {}

    def hit(self, account="cl2", error="rate_limit", sid=None):
        return self.acm.hook_stop_failure({"session_id": sid or self.SID, "cwd": self.project, "error": error,
                                           "last_assistant_message": "API Error: Rate limit reached"},
                                          env=self.env_of(account))

    def test_reserve_cap_is_85(self):
        self.assertEqual(self.acm.RESERVE_SEVEN_DAY_CAP, 85)

    def test_hook_records_only_rate_limits(self):
        self.assertIsNone(self.hit(error="overloaded"))
        self.assertIsNone(self.hit(sid="../../x"))
        self.assertIsNone(self.acm.hook_stop_failure(
            {"session_id": self.SID, "cwd": self.acm.PUBLISHER_DIR, "error": "rate_limit"}, env={}))
        self.assertEqual(self.acm.limited_sessions(), [])
        self.assertIn("acm resume", self.hit())
        rec = self.acm.limited_sessions()[0]
        self.assertEqual((rec["session_id"], rec["account"], rec["cwd"]), (self.SID, "cl2", self.project))

    def test_hook_command_prints_terminal_sequence_and_never_fails(self):
        def run(stdin):
            return subprocess.run([sys.executable, ACM, "hook", "stop-failure"], input=stdin, text=True,
                                  capture_output=True, env=dict(os.environ, CLAUDE_CONFIG_DIR=self.env_of("cl2")["CLAUDE_CONFIG_DIR"]))
        out = run(json.dumps({"session_id": self.SID, "cwd": self.project, "error": "rate_limit"}))
        self.assertEqual(out.returncode, 0)
        self.assertTrue(json.loads(out.stdout)["terminalSequence"].startswith("\x1b]9;acm: "))
        bad = run("not json")
        self.assertEqual((bad.returncode, bad.stdout), (0, ""))
        self.assertNotIn("Traceback", bad.stderr)

    def test_resume_moves_to_reserved_account_under_its_cap(self):
        self.usage(cl1=84, cl2=99)
        self.hit()
        self.acm.cmd_resume(self.data, [])
        argv, reason, cwd = self.launched[0]
        self.assertEqual(argv, ["-a", "cl1", "--resume", self.SID])
        self.assertIn("continuing", reason)
        self.assertEqual(os.path.realpath(cwd), os.path.realpath(self.project))
        self.assertEqual(self.acm.limited_sessions(), [])

    def test_resume_goes_past_the_reserve_when_only_the_primary_account_is_left(self):
        self.usage(cl1=86, cl2=99)
        self.hit()
        self.acm.cmd_resume(self.data, [])
        argv, reason, _ = self.launched[0]
        self.assertEqual(argv[:2], ["-a", "cl1"])
        self.assertIn("past its 85% reserve", reason)
        # A new session still keeps off the primary account over its reserve while another account has some left
        self.usage(cl1=86, cl2=90)
        self.assertEqual(self.acm.pick(self.data, "usage")[0], "cl2")

    def test_resume_prefers_another_account_to_the_primary_past_its_reserve(self):
        self.data = self.accounts(["cl1", "cl2", "cl3"], publisher="cl1")
        self.usage(cl1=86, cl2=99)
        self.polled("cl3", seven_day={"used_percentage": 60, "resets_at": self.WEEK})
        self.hit()
        self.acm.cmd_resume(self.data, [])
        self.assertEqual(self.launched[0][0][:2], ["-a", "cl3"])

    def test_resume_refuses_when_the_primary_account_is_near_its_limit_too(self):
        self.usage(cl1=98.5, cl2=99)
        self.hit()
        with self.assertRaises(SystemExit):
            self.acm.cmd_resume(self.data, [])
        self.assertEqual(self.launched, [])
        # The record stays, so it can be used again after the reset or with an explicit account
        self.assertEqual(len(self.acm.limited_sessions()), 1)
        self.acm.cmd_resume(self.data, ["-a", "cl1"])
        self.assertEqual(self.launched[0][0][:2], ["-a", "cl1"])

    def test_reserved_account_session_moves_to_other_account(self):
        self.usage(cl1=99, cl2=40)
        self.hit(account="cl1")
        self.acm.cmd_resume(self.data, [])
        self.assertEqual(self.launched[0][0][:2], ["-a", "cl2"])

    def break_login(self, name):
        now = int(time.time())
        path = os.path.join(self.acm.POLL_DIR, f"{name}.json")
        state = self.acm.read_json(path)
        state.update(ok_at=now - 3600, refresh_at=now - 120, fail_at=now - 60, note="could not read /usage")
        self.acm.save_json(path, state)
        login = self.acm.claude_json_path(self.data["accounts"][name])
        os.utime(login, (now - 3600, now - 3600))
        return login

    def test_resume_skips_account_whose_login_is_broken(self):
        self.usage(cl1=99, cl2=10)
        self.break_login("cl2")
        self.hit(account="cl1")
        with self.assertRaises(SystemExit):
            self.acm.cmd_resume(self.data, [])
        self.assertEqual(self.launched, [])
        name, why = self.acm.pick(self.data, "usage", exclude={"cl1"}, strict=True)
        self.assertIsNone(name)
        self.assertIn("acm -a cl2 auth login", why)
        # New session picks stay as they are. The login screen appears, so the user can sign in again right there
        self.assertEqual(self.acm.pick(self.data, "usage")[0], "cl2")

    def test_login_is_trusted_again_after_relogin(self):
        self.usage(cl1=10, cl2=10)
        login = self.break_login("cl2")
        self.assertTrue(self.acm.login_broken(self.data, "cl2"))
        snap = self.acm.status_snapshot(self.data)
        self.assertTrue(next(a for a in snap["accounts"] if a["id"] == "cl2")["login_broken"])
        # Signing in again changes .claude.json. Even before the next poll, the login is not treated as broken
        os.utime(login, None)
        self.assertFalse(self.acm.login_broken(self.data, "cl2"))

    def test_same_claude_account_is_not_a_place_to_resume(self):
        self.usage(cl1=99, cl2=10)
        self.login("cl2", "cl1@example.com")
        self.hit(account="cl1")
        name, why = self.acm.pick(self.data, "usage", exclude={"cl1"}, strict=True)
        self.assertIsNone(name)
        self.assertIn("same Claude account", why)
        with self.assertRaises(SystemExit):
            self.acm.cmd_resume(self.data, [])
        self.assertEqual(self.launched, [])

    def test_resume_waits_until_session_is_closed(self):
        self.usage(cl1=10, cl2=99)
        self.hit()
        self.acm.open_session_pid = lambda data, sid: 4242
        with self.assertRaises(SystemExit):
            self.acm.cmd_resume(self.data, [])
        self.assertEqual(self.launched, [])

    def limited_long_ago(self, entries):
        """Record a limit hit well past the grace time, with a transcript that was written to just now."""
        self.hit()
        transcript = os.path.join(self.home, "t.jsonl")
        with open(transcript, "w") as f:
            for entry in entries:
                f.write(json.dumps(entry) + "\n")
        path = os.path.join(self.acm.LIMITED_DIR, f"{self.SID}.json")
        rec = self.acm.read_json(path)
        rec.update(transcript=transcript, at=int(time.time()) - 3 * self.acm.LIMITED_GRACE)
        self.acm.save_json(path, rec)

    @staticmethod
    def stamp(ago):
        return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - ago))

    def answer(self, ago, model="claude-haiku-4-5", **extra):
        return dict({"type": "assistant", "timestamp": self.stamp(ago), "message": {"model": model}}, **extra)

    def test_session_that_kept_going_is_not_offered(self):
        self.limited_long_ago([self.answer(ago=1)])
        self.assertEqual(self.acm.limited_sessions(), [])

    def test_session_closed_late_is_still_offered(self):
        # What Claude Code leaves when a session stops at its limit and is closed later: an answer from before the limit,
        # the limit message as an assistant entry, and the entries written on exit, which carry no time
        grace = self.acm.LIMITED_GRACE
        self.limited_long_ago([
            self.answer(ago=4 * grace),
            self.answer(ago=3 * grace, model="<synthetic>", isApiErrorMessage=True, error="rate_limit"),
            {"type": "user", "timestamp": self.stamp(1), "message": {"role": "user", "content": "are you there"}},
            self.answer(ago=1, model="<synthetic>", isApiErrorMessage=True, error="rate_limit"),
            {"type": "cost-state"}, {"type": "file-history-snapshot"}, {"type": "last-prompt"},
        ])
        self.assertEqual([r["session_id"] for r in self.acm.limited_sessions()], [self.SID])

    def test_answer_is_found_past_a_cut_line_and_broken_lines(self):
        self.limited_long_ago([self.answer(ago=1)])
        transcript = os.path.join(self.home, "t.jsonl")
        with open(transcript) as f:
            answer = f.read()
        with open(transcript, "w") as f:
            # The tail starts inside the long first line. Lines that are not JSON or not objects are skipped
            f.write(json.dumps({"type": "assistant", "pad": "x" * self.acm.LIMITED_TAIL}) + "\n")
            f.write(answer + 'not json "assistant"\n["assistant"]\n{"type": "last-prompt"}\n')
        self.assertEqual(self.acm.limited_sessions(), [])

    @posix_only
    def test_setup_adds_hook_beside_existing_and_undo_removes_only_ours(self):
        path = os.path.join(self.home, ".claude", "settings.json")
        theirs = {"hooks": {"StopFailure": [{"hooks": [{"type": "command", "command": "/x/cc-status"}]}]}, "theme": "dark"}
        with open(path, "w") as f:
            json.dump(theirs, f, indent=2)
        self.acm.setup_resume_hook(self.acm.SetupRun("yes"))
        settings = self.acm.read_json(path)
        self.assertTrue(self.acm.resume_hook_installed(settings))
        self.assertEqual(settings["hooks"]["StopFailure"][0], theirs["hooks"]["StopFailure"][0])
        self.assertEqual(settings["hooks"]["StopFailure"][1]["matcher"], "rate_limit")
        self.acm.setup_resume_hook(self.acm.SetupRun("yes"))
        self.assertEqual(len(self.acm.read_json(path)["hooks"]["StopFailure"]), 2)
        self.acm.undo_resume_hook()
        self.assertEqual(self.acm.read_json(path), theirs)


@posix_only
class Handoff(Resume):
    """Compact before continuing, and acm staying as the parent of claude to move a session that stops at its limit."""

    def transcript(self, entries):
        path = os.path.join(self.home, "t.jsonl")
        with open(path, "w") as f:
            for entry in entries:
                f.write(json.dumps(entry) + "\n")
        return path

    @staticmethod
    def used(model="claude-fable-5-1", **usage):
        return {"type": "assistant", "message": {"model": model, "usage": usage}}

    def test_context_size_is_the_last_answer_after_the_last_compact(self):
        boundary = {"type": "system", "subtype": "compact_boundary", "compactMetadata": {"preTokens": 400000, "postTokens": 40832}}
        size = lambda entries: self.acm.context_tokens(self.transcript(entries))
        self.assertEqual(size([self.used(input_tokens=4, cache_read_input_tokens=149113, cache_creation_input_tokens=3093),
                               {"type": "last-prompt"}]), 152210)
        # A compact after the last answer leaves the size the compact reports
        self.assertEqual(size([self.used(input_tokens=391552), boundary]), 40832)
        # Messages copied from before a compact carry zero usage, and limit messages and subagent turns do not count
        self.assertEqual(size([boundary, self.used(input_tokens=0), self.used(model="<synthetic>", input_tokens=9),
                               dict(self.used(input_tokens=7), isSidechain=True)]), 40832)
        self.assertEqual(size([boundary, self.used(input_tokens=60000)]), 60000)
        self.assertIsNone(size([{"type": "user"}]))
        self.assertIsNone(self.acm.context_tokens(os.path.join(self.home, "missing.jsonl")))
        self.assertIsNone(self.acm.context_tokens(None))

    def test_context_size_past_the_tail_reads_the_whole_file(self):
        self.acm.CONTEXT_TAIL = 1024
        path = self.transcript([self.used(input_tokens=200000)] + [{"type": "user", "pad": "x" * 100}] * 50)
        self.assertEqual(self.acm.context_tokens(path), 200000)

    def fake_compact(self, code=0):
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir, exist_ok=True)
        self.calls = os.path.join(self.tmp, "calls")
        path = os.path.join(bindir, "claude")
        with open(path, "w") as f:
            f.write(f'#!/bin/sh\necho "$CLAUDE_CONFIG_DIR|$ACM_PARENT|$*" >> {self.calls}\nexit {code}\n')
        os.chmod(path, 0o755)
        self.acm.claude_bin = lambda: path

    def compact_calls(self):
        if not os.path.exists(self.calls):
            return []
        with open(self.calls) as f:
            return f.read().splitlines()

    def test_large_conversation_is_compacted_on_the_target_before_continuing(self):
        self.fake_compact()
        self.usage(cl1=10, cl2=99)
        self.hit()
        path = os.path.join(self.acm.LIMITED_DIR, f"{self.SID}.json")
        rec = self.acm.read_json(path)
        rec["transcript"] = self.transcript([self.used(input_tokens=2, cache_read_input_tokens=276907)])
        self.acm.save_json(path, rec)
        os.environ["ACM_PARENT"] = "4242"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.acm.cmd_resume(self.data, ["--model", "claude-haiku-4-5"])
        # On cl1, the account it moves to, with the session's model, and not as a session of the calling supervisor
        self.assertEqual(self.compact_calls(), [f"||-p /compact --resume {self.SID} --model claude-haiku-4-5"])
        self.assertIn("276k tokens", err.getvalue())
        self.assertEqual(self.launched[0][0][:4], ["-a", "cl1", "--resume", self.SID])

    def test_small_conversation_is_not_compacted_and_a_failed_compact_does_not_stop_the_handoff(self):
        self.fake_compact(code=1)
        self.usage(cl1=10, cl2=99)
        rec = {"session_id": self.SID, "transcript": self.transcript([self.used(input_tokens=50776)])}
        self.acm.compact_before_handoff(self.data, "cl1", rec, [])
        self.assertEqual(self.compact_calls(), [])
        rec["transcript"] = self.transcript([self.used(input_tokens=150000)])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.acm.continue_session(self.data, rec, "cl2", "why", [])
        self.assertEqual(len(self.compact_calls()), 1)
        self.assertTrue(self.compact_calls()[0].startswith(self.data["accounts"]["cl2"]["dir"] + "|"))
        self.assertIn("Compact failed", err.getvalue())
        self.assertEqual(len(self.launched), 1)

    def test_prompt_goes_before_options_that_take_several_values(self):
        rec = {"session_id": self.SID, "label": "cl2@example.com"}
        self.acm.continue_session(self.data, rec, "cl1", "why", ["--add-dir", "/a", "/b"], prompt="go on")
        self.assertEqual(self.launched[0][0], ["-a", "cl1", "--resume", self.SID, "go on", "--add-dir", "/a", "/b"])
        self.assertIn("from cl2@example.com", self.launched[0][1])

    def test_only_known_options_carry_over(self):
        argv = ["--model", "opus", "--permission-mode=plan", "--dangerously-skip-permissions", "--add-dir", "/a", "/b",
                "--resume", "abc", "-c", "--session-id", "x", "fix the bug", "--append-system-prompt", "rules",
                "--weird", "--", "--model", "no"]
        self.assertEqual(self.acm.carried_args(argv),
                         ["--model", "opus", "--permission-mode=plan", "--dangerously-skip-permissions", "--add-dir", "/a",
                          "/b", "--append-system-prompt", "rules"])

    def test_prompt_files_carry_over_as_absolute_paths(self):
        argv = ["--append-system-prompt-file", "/a/prompt.md", "--system-prompt-file=rules.md", "/orchestrate X",
                "--append-system-prompt-file"]
        self.assertEqual(self.acm.carried_args(argv),
                         ["--append-system-prompt-file", "/a/prompt.md",
                          "--system-prompt-file=" + os.path.abspath("rules.md")])

    def test_missing_prompt_files_are_dropped_so_the_session_still_reopens(self):
        kept, gone = os.path.join(self.home, "kept.md"), os.path.join(self.home, "gone.md")
        open(kept, "w").close()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rest = self.acm.without_missing_files(
                ["--model", "opus", "--append-system-prompt-file", gone, "--system-prompt-file=" + kept, "--verbose"])
            self.assertEqual(self.acm.without_missing_files(["--system-prompt-file=" + gone, "--append-system-prompt-file", kept]),
                             ["--append-system-prompt-file", kept])
        self.assertEqual(rest, ["--model", "opus", "--system-prompt-file=" + kept, "--verbose"])
        self.assertIn(gone, err.getvalue())

    def test_supervised_only_for_an_interactive_terminal_session_with_the_hook(self):
        settings = os.path.join(self.home, ".claude", "settings.json")
        self.acm.save_json(settings, {})
        self.acm.setup_resume_hook(self.acm.SetupRun("yes"))
        tty = {"v": True}
        real_isatty = os.isatty
        os.isatty = lambda fd: tty["v"]
        try:
            self.assertTrue(self.acm.supervises(self.data, ["--model", "opus"], None))
            self.assertFalse(self.acm.supervises(self.data, [], "/ext/claude"))
            self.assertFalse(self.acm.supervises(self.data, ["-p", "hi"], None))
            self.assertTrue(self.acm.supervises(self.data, ["--", "-p"], None))
            self.assertFalse(self.acm.supervises(self.data, ["mcp", "list"], None))
            os.environ["ACM_HANDOFF"] = "0"
            self.assertFalse(self.acm.supervises(self.data, [], None))
            del os.environ["ACM_HANDOFF"]
            self.assertFalse(self.acm.supervises(self.accounts(["cl1"]), [], None))
            tty["v"] = False
            self.assertFalse(self.acm.supervises(self.data, [], None))
            tty["v"] = True
            self.acm.undo_resume_hook()
            self.assertFalse(self.acm.supervises(self.data, [], None))
        finally:
            os.isatty = real_isatty

    def test_hook_marks_the_supervisor_only_when_claude_is_its_child(self):
        env = dict(self.env_of("cl2"), ACM_PARENT="500")
        self.acm.claude_ancestor = lambda: (600, 500)
        text = self.hit_with(env)
        self.assertIn("Moving the session", text)
        rec = self.acm.limited_sessions()[0]
        self.assertEqual((rec["pid"], rec["supervisor"]), (600, 500))
        # A claude started inside that session inherits ACM_PARENT, but its parent is not that acm
        self.acm.claude_ancestor = lambda: (700, 650)
        self.assertIn("acm resume", self.hit_with(env))
        self.assertEqual((self.acm.limited_sessions()[0]["pid"], self.acm.limited_sessions()[0]["supervisor"]), (700, None))

    def hit_with(self, env):
        return self.acm.hook_stop_failure({"session_id": self.SID, "cwd": self.project, "error": "rate_limit"}, env=env)

    def test_claude_ancestor_walks_up_through_a_shell(self):
        procs = {30: "20 /bin/sh", 20: "10 /opt/homebrew/bin/claude", 10: "1 -zsh"}
        self.acm.quick_run = lambda cmd: procs.get(int(cmd[-1]), "")
        self.assertEqual(self.claude_ancestor(start=30), (20, 10))
        self.assertIsNone(self.claude_ancestor(start=10))

    def child(self):
        """A stand-in for claude that only waits."""
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
        return proc

    def record_for(self, pid, account="cl2", supervisor=None):
        os.makedirs(self.acm.LIMITED_DIR, exist_ok=True)
        rec = {"session_id": self.SID, "account": account, "label": f"{account}@example.com", "cwd": self.project,
               "at": int(time.time()), "pid": pid, "supervisor": supervisor or os.getpid()}
        self.acm.save_json(os.path.join(self.acm.LIMITED_DIR, f"{self.SID}.json"), rec)
        return rec

    def fast(self):
        self.acm.HANDOFF_POLL = 0.05
        self.acm.HANDOFF_SETTLE = 0.05
        self.acm.HANDOFF_CLOSE_WAIT = 2.0

    def test_watcher_closes_the_session_when_another_account_has_room(self):
        self.fast()
        self.usage(cl1=10, cl2=99)
        proc = self.child()
        # Records of other processes, or of a claude another acm supervises, are not this session
        self.record_for(proc.pid + 1)
        self.record_for(proc.pid, supervisor=os.getpid() + 1)
        state, done = {}, threading.Event()
        watcher = threading.Thread(target=self.acm.watch_for_limit, args=(proc.pid, [], state, done))
        watcher.start()
        time.sleep(0.3)
        self.assertEqual(state, {})
        self.record_for(proc.pid)
        self.assertEqual(proc.wait(timeout=5), -signal.SIGTERM)
        done.set()
        watcher.join(timeout=5)
        rec, target, _ = state["handoff"]
        self.assertEqual((rec["session_id"], target), (self.SID, "cl1"))

    def test_watcher_leaves_the_session_when_there_is_nowhere_to_go(self):
        self.fast()
        self.usage(cl1=99, cl2=99)
        notes = []
        self.acm.notify = notes.append
        proc = self.child()
        self.record_for(proc.pid)
        state, done = {}, threading.Event()
        watcher = threading.Thread(target=self.acm.watch_for_limit, args=(proc.pid, [], state, done))
        watcher.start()
        time.sleep(0.4)
        done.set()
        watcher.join(timeout=5)
        self.assertIsNone(proc.poll())
        self.assertEqual(state, {})
        self.assertEqual(len(notes), 1)
        self.assertIn("no account to continue on", notes[0])

    def test_watcher_does_not_send_the_session_back_to_an_account_it_just_left(self):
        self.fast()
        self.usage(cl1=10, cl2=10)
        self.acm.HANDOFF_LEFT["cl2"] = time.time()
        notes = []
        self.acm.notify = notes.append
        proc = self.child()
        self.record_for(proc.pid, account="cl1")
        state, done = {}, threading.Event()
        watcher = threading.Thread(target=self.acm.watch_for_limit, args=(proc.pid, [], state, done))
        watcher.start()
        time.sleep(0.4)
        done.set()
        watcher.join(timeout=5)
        self.assertIsNone(proc.poll())
        self.assertEqual(len(notes), 1)
        # Once the polls have caught up, it may go back
        self.acm.HANDOFF_LEFT["cl2"] = time.time() - self.acm.HANDOFF_LEFT_KEEP - 1
        self.assertEqual(self.acm.handoff_record(proc.pid, set())["account"], "cl1")

    def test_supervisor_reopens_the_session_on_another_account_with_a_prompt(self):
        self.fast()
        self.usage(cl1=10, cl2=99)
        saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM, signal.SIGHUP)}
        self.addCleanup(lambda: [signal.signal(sig, h) for sig, h in saved.items()])
        # The stand-in claude writes the record the StopFailure hook writes for a supervised session, then waits
        script = (f"import json, os, time; os.makedirs({self.acm.LIMITED_DIR!r}, exist_ok=True); "
                  f"json.dump({{'session_id': {self.SID!r}, 'account': 'cl2', 'label': 'cl2@example.com', 'cwd': {self.project!r}, "
                  f"'at': int(time.time()), 'pid': os.getpid(), 'supervisor': int(os.environ['ACM_PARENT'])}}, "
                  f"open(os.path.join({self.acm.LIMITED_DIR!r}, {self.SID!r} + '.json'), 'w')); time.sleep(30)")
        run = os.path.join(self.acm.RUN_DIR, "cl2")
        os.makedirs(run)
        open(os.path.join(run, str(os.getpid())), "w").close()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = self.acm.supervise(self.data, "cl2", [sys.executable, "-c", script], dict(os.environ),
                                      ["--model", "opus", "--append-system-prompt-file", os.path.join(self.home, "gone.md")])
        self.assertEqual(code, 128 + signal.SIGTERM)
        argv, reason, cwd = self.launched[0]
        self.assertEqual(argv, ["-a", "cl1", "--resume", self.SID, self.acm.HANDOFF_PROMPT, "--model", "opus"])
        self.assertIn("continuing from cl2@example.com", reason)
        self.assertEqual(os.path.realpath(cwd), os.path.realpath(self.project))
        self.assertIn("hit its limit, so the session continues on cl1", err.getvalue())
        self.assertIn("cl2", self.acm.HANDOFF_LEFT)
        self.assertEqual(self.acm.limited_sessions(), [])
        # The session was counted by the claude pid, not by acm's
        self.assertNotIn(str(os.getpid()), os.listdir(run))

    def test_supervisor_returns_the_exit_code_when_nothing_hits_a_limit(self):
        saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM, signal.SIGHUP)}
        self.addCleanup(lambda: [signal.signal(sig, h) for sig, h in saved.items()])
        os.makedirs(os.path.join(self.acm.RUN_DIR, "cl2"))
        code = self.acm.supervise(self.data, "cl2", [sys.executable, "-c", "raise SystemExit(3)"], dict(os.environ), [])
        self.assertEqual(code, 3)
        self.assertEqual(self.launched, [])


class SameLogin(AcmCase):
    """The browser approved with an account already signed in, so two acm accounts became the same Claude account."""

    def setUp(self):
        super().setUp()
        self.data = self.accounts(["cl1", "cl2"], publisher="cl1")
        self.login("cl2", "cl1@example.com")
        self.acm.refresh_usage = lambda *a, **k: []
        self.acm.remember_emails(self.data)

    def test_duplicate_is_left_out_of_assignment_and_reserve_holds(self):
        self.assertEqual(self.acm.same_login(self.data), {"cl2": "cl1"})
        # Even if the primary account is over its reserve threshold, picks do not leak to another name of the same account
        self.polled("cl1", seven_day={"used_percentage": 90, "resets_at": 2000000000})
        self.polled("cl2", seven_day={"used_percentage": 10, "resets_at": 2000000000})
        self.assertEqual(self.acm.pick(self.data, "usage")[0], "cl1")

    def test_status_and_setup_report_it(self):
        snap = self.acm.status_snapshot(self.data)
        rows = {a["id"]: a for a in snap["accounts"]}
        self.assertEqual((rows["cl1"]["same_as"], rows["cl2"]["same_as"]), (None, "cl1"))
        run = self.acm.SetupRun("check")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.acm.setup_accounts(run)
        self.assertIn("same Claude account", out.getvalue())
        self.assertTrue(any("acm -a cl2 auth login" in t for t in run.todo))

    def test_account_uuid_wins_over_email(self):
        path = self.acm.claude_json_path(self.data["accounts"]["cl2"])
        self.acm.save_json(path, {"oauthAccount": {"emailAddress": "cl1@example.com", "accountUuid": "other"}})
        self.acm.save_json(self.acm.claude_json_path(self.data["accounts"]["cl1"]),
                           {"oauthAccount": {"emailAddress": "cl1@example.com", "accountUuid": "mine"}})
        self.assertEqual(self.acm.same_login(self.data), {})


class SameOrg(AcmCase):
    """Different Claude accounts tied to one organization are only reported, and picks stay as they are."""

    def org_login(self, name, uuid, org):
        path = self.acm.claude_json_path(self.data["accounts"][name])
        self.acm.save_json(path, {"oauthAccount": {"emailAddress": f"{name}@corp.example", "accountUuid": uuid,
                                                   "organizationUuid": org, "organizationName": "Corp"}})

    def setUp(self):
        super().setUp()
        self.data = self.accounts(["cl1", "cl2", "cl3"])
        self.acm.refresh_usage = lambda *a, **k: []

    def test_accounts_in_one_org_are_reported(self):
        self.org_login("cl1", "u1", "org-a")
        self.org_login("cl2", "u2", "org-a")
        self.org_login("cl3", "u3", "org-b")
        self.assertEqual(self.acm.same_org(self.data), {"org-a": ("Corp", ["cl1", "cl2"])})
        snap = self.acm.status_snapshot(self.data)
        self.assertEqual({a["id"]: a["same_org"] for a in snap["accounts"]}, {"cl1": ["cl2"], "cl2": ["cl1"], "cl3": []})
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.acm.cmd_status(self.data, [])
        self.assertIn("same organization Corp", out.getvalue())

    def test_same_login_is_not_an_org_match(self):
        self.org_login("cl1", "u1", "org-a")
        self.org_login("cl2", "u1", "org-a")
        self.assertEqual(self.acm.same_org(self.data), {})


class StatusBeforeFirstRead(AcmCase):
    """An account whose usage has never been read is not assumed to be an Ultra account with no 5h limit."""

    def setUp(self):
        super().setUp()
        self.data = self.accounts(["cl1", "cl2"])
        self.acm.refresh_usage = lambda *a, **k: []

    def status(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.acm.cmd_status(self.data, [])
        return out.getvalue()

    def test_no_reads_make_no_ultra_claim(self):
        self.assertNotIn("Ultra", self.status())
        # With only one account read, another account may have a 5h window, so the reason for hiding the column is not assumed either
        self.polled("cl1", seven_day={"used_percentage": 10, "resets_at": 2000000000})
        self.assertNotIn("5H column is hidden", self.status())
        self.polled("cl2", seven_day={"used_percentage": 20, "resets_at": 2000000000})
        self.assertIn("5H column is hidden", self.status())

    def test_unread_row_is_blank_not_unlimited(self):
        self.polled("cl1", five_hour={"used_percentage": 30, "resets_at": 2000000000},
                    seven_day={"used_percentage": 10, "resets_at": 2000000000})
        out = self.status()
        row = next(line for line in out.splitlines() if line.startswith("cl2 "))
        self.assertNotIn("none", row)
        self.assertNotIn("Ultra", out)

    def test_new_id_counts_after_existing_accounts(self):
        self.assertEqual(self.acm.next_account_id(self.accounts(["cl1"])), "cl2")
        # Installs upgraded from 0.2.0 keep their acc ids. The third account is cl3
        legacy = {"order": ["acc1", "acc2"], "accounts": {"acc1": {"dir": None}, "acc2": {"dir": "/x"}}}
        self.assertEqual(self.acm.next_account_id(legacy), "cl3")

    def test_second_claude_account_points_to_setup(self):
        data = self.accounts(["cl1"])
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.acm.cmd_add(data, ["cl2"])
        self.assertIn("acm setup", out.getvalue())

    def test_add_rejects_ids_that_leave_their_folder(self):
        # The id goes into paths like ~/.acm/run/<id>. With .., it could delete files in ~/.acm
        for bad in ("..", "a/b", "x;open -a Calculator", "", "a" * 33):
            data = self.accounts(["cl1"])
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.acm.cmd_add(data, [bad])
            self.assertNotIn(bad, data["accounts"])


@posix_only
class Processes(AcmCase):
    """Session accounts are told apart by the environment the kernel hands out, not ps strings, and other users' claude is not counted."""

    def test_proc_env_separates_arguments_from_environment(self):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "ACM_TEST_MARK": "a b"}
        # The kernel gives no environment for system binaries in /bin and /usr/bin, so start Python as the child
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)",
                                  "CLAUDE_CONFIG_DIR=/wrong", "ACM_ROLE=poll"], env=env)
        try:
            for _ in range(50):
                got = self.acm.proc_env(child.pid)
                if got and "ACM_TEST_MARK" in got:
                    break
                time.sleep(0.05)
            self.assertEqual(got.get("ACM_TEST_MARK"), "a b")
            self.assertNotIn("CLAUDE_CONFIG_DIR", got)
            self.assertNotIn("ACM_ROLE", got)
        finally:
            child.kill()
            child.wait()
        # pid 1 belongs to root on a normal system. In a container it may be this user's own process
        owner = subprocess.run(["ps", "-o", "uid=", "-p", "1"], capture_output=True, text=True).stdout.strip()
        if owner and owner != str(os.getuid()):
            self.assertIsNone(self.acm.proc_env(1))

    def fresh_module(self):
        loader = importlib.machinery.SourceFileLoader("acm_processes", ACM)
        spec = importlib.util.spec_from_loader("acm_processes", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod

    def test_sessions_follow_config_dir_and_skip_other_users(self):
        data = self.accounts(["cl1", "cl2"])
        mod = self.fresh_module()
        me, other = os.getuid(), os.getuid() + 1
        rows = [(100, 1, me, "01:00", "/opt/homebrew/bin/claude"), (101, 100, me, "00:30", "claude"),
                (200, 1, other, "02:00", "claude"), (300, 1, me, "00:10", "claude"), (400, 1, me, "00:05", "claude")]

        def quick_run(cmd, timeout=10):
            if cmd[:2] != ["ps", "-axo"]:
                return ""
            if cmd[2] == "pid=,uid=,comm=":
                return "".join(f"{r[0]} {r[2]} {r[4]}\n" for r in rows)
            return "".join(" ".join(map(str, r)) + "\n" for r in rows)
        mod.quick_run = quick_run
        # 400 is my process, but its environment could not be read. It is not counted as the default account
        envs = {100: {"CLAUDE_CONFIG_DIR": data["accounts"]["cl2"]["dir"], "ACM_ACCOUNT": "cl1"},
                300: {"ACM_ROLE": "poll"}}
        mod.proc_info = lambda pid: ([], envs[pid]) if pid in envs else None
        sessions = mod.running_sessions(data, with_cwd=False)
        self.assertEqual(sorted((x["pid"], x["account"]) for x in sessions), [(100, "cl2"), (400, None)])
        self.assertEqual(sorted(mod.claude_pids()), [100, 101, 300, 400])

    def test_codex_sessions_follow_codex_home(self):
        data = self.accounts(["cl1"])
        cx2 = os.path.join(self.home, ".codex-cx2")
        data["accounts"].update({"cx1": {"tool": "codex", "dir": None}, "cx2": {"tool": "codex", "dir": cx2}})
        data["order"] += ["cx1", "cx2"]
        mod = self.fresh_module()
        me = os.getuid()
        rows = [(500, 1, me, "00:20", "/opt/homebrew/bin/codex"), (501, 500, me, "00:10", "codex"),
                (502, 1, me, "01:00", "codex"), (503, 1, me, "00:05", "codex"), (504, 1, me, "00:01", "codex"),
                (600, 1, me, "00:30", "claude")]
        mod.quick_run = lambda cmd, timeout=10: "".join(" ".join(map(str, r)) + "\n" for r in rows) if cmd[:2] == ["ps", "-axo"] else ""
        # 502 is an app-server daemon codex left running, and 504 is acm's usage poll, so neither is a session
        infos = {500: (["codex"], {}), 502: (["codex", "app-server", "--listen"], {}),
                 503: (["codex", "resume"], {"CODEX_HOME": cx2, "ACM_CODEX_ACCOUNT": "cx2"}),
                 504: (["codex", "app-server"], {"ACM_ROLE": "poll"}), 600: (["claude"], {})}
        mod.proc_info = lambda pid: infos.get(pid)
        got = sorted((x["pid"], x["tool"], x["account"], x["via"]) for x in mod.running_sessions(data, with_cwd=False))
        self.assertEqual(got, [(500, "codex", "cx1", "codex"), (503, "codex", "cx2", "acm"), (600, "claude", "cl1", "claude")])


class AccountsFile(AcmCase):
    """Code that edits accounts.json re-reads the file and changes only its own part."""

    def test_remember_emails_keeps_changes_made_meanwhile(self):
        stale = self.accounts(["cl1", "cl2"])
        # Another acm changed last and mode in the meantime
        self.acm.update_accounts(lambda d: d.update(last="cl2", mode="rr"))
        self.login("cl2", "new@example.com")
        self.acm.remember_emails(stale)
        saved = self.acm.load_accounts()
        self.assertEqual((saved["last"], saved["mode"]), ("cl2", "rr"))
        self.assertEqual(saved["accounts"]["cl2"]["email"], "new@example.com")
        self.assertEqual(stale["accounts"]["cl2"]["email"], "new@example.com")

    def test_label_and_mode_do_not_drop_each_other(self):
        stale = self.accounts(["cl1", "cl2"])
        self.acm.update_accounts(lambda d: d.update(mode="rr"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.acm.cmd_label(stale, ["cl2", "personal"])
        saved = self.acm.load_accounts()
        self.assertEqual((saved["mode"], saved["accounts"]["cl2"]["label"]), ("rr", "personal"))


@posix_only
class Upgrade(AcmCase):
    def test_output_stays_in_order_through_a_pipe(self):
        # acm prints "Pulling" before git pull. Through a pipe, that line used to come out after install.sh's output
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "init.defaultBranch=main"]
        origin, src = os.path.join(self.tmp, "origin"), os.path.join(self.tmp, "src")
        subprocess.run(git + ["init", "-q", origin], check=True)
        with open(os.path.join(origin, "install.sh"), "w") as f:
            f.write("echo installed\n")
        subprocess.run(git + ["-C", origin, "add", "."], check=True)
        subprocess.run(git + ["-C", origin, "commit", "-qm", "c"], check=True)
        subprocess.run(git + ["clone", "-q", origin, src], check=True)
        self.acm.save_json(self.acm.INSTALL_FILE, {"source": src, "no_app": True})
        out = subprocess.run([sys.executable, ACM, "upgrade"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, env=os.environ, cwd=self.home).stdout
        lines = out.splitlines()
        self.assertIn(f"Pulling {src}", lines, out)
        self.assertIn("installed", lines, out)
        self.assertLess(lines.index(f"Pulling {src}"), lines.index("installed"), out)


class Resilience(AcmCase):
    """A defect in acm or odd input must never keep claude from starting."""

    def test_removed_publisher_account_falls_back(self):
        data = self.accounts(["cl1", "cl2"], publisher="cl2")
        self.acm.cmd_rm(data, ["cl2"])
        data = self.acm.load_accounts()
        self.assertNotIn("account", data["publisher"])
        # A missing primary account left by an older acm also falls back to the first account
        data["publisher"]["account"] = "gone"
        self.assertEqual(self.acm.publisher_conf(data), (True, "cl1"))
        self.assertIn("cl1", self.acm.session_rules(data, "cl1", True, False))

    def test_session_rules_send_a_delete_through_the_publisher_session(self):
        data = self.accounts(["cl1", "cl2"], publisher="cl1")
        rules = self.acm.session_rules(data, "cl2", True, False)
        # A delete is handed off like a publish, and the session points the user to the window where the confirmation waits
        self.assertIn("Deleting an artifact goes through the publisher session too", rules)
        self.assertIn("send the 'acm-publisher' session a delete request with the artifact's url", rules)
        self.assertIn("`tmux attach -t acm-publisher`", rules)
        self.assertIn("Do not answer the confirmation yourself", rules)
        # With artifact collection off, the session keeps its own Artifact tool and gets no such rule
        self.assertNotIn("Deleting an artifact", self.acm.session_rules(data, "cl2", False, True))

    def test_no_logged_in_account_launches_first(self):
        data = self.accounts(["cl1", "cl2"])
        os.remove(os.path.join(self.home, ".claude.json"))
        os.remove(os.path.join(self.home, ".claude-cl2", ".claude.json"))
        self.acm.remember_emails(data)
        data = self.acm.load_accounts()
        for acc in data["accounts"].values():
            acc.pop("email", None)
        name, why = self.acm.pick(data, "usage")
        self.assertEqual(name, "cl1")
        self.assertIn("no signed-in account", why)

    def test_unreadable_claude_json_is_left_alone(self):
        data = self.accounts(["cl1", "cl2"])
        path = os.path.join(self.home, ".claude-cl2", ".claude.json")
        with open(path, "w") as f:
            f.write('{"oauthAccount": {"emailAddress": "cl2@exam')
        self.acm.sync_claude_json(data["accounts"]["cl2"])
        with open(path) as f:
            self.assertIn("cl2@exam", f.read())

    def test_odd_settings_and_usage_values_do_not_crash(self):
        os.makedirs(os.path.join(self.home, "repo", ".claude"))
        with open(os.path.join(self.home, "repo", ".claude", "settings.json"), "w") as f:
            f.write("[1]")
        self.acm.session_model([], cwd=os.path.join(self.home, "repo"))
        now = time.time()
        self.assertEqual(self.acm.window_pct({"used_percentage": "n/a", "resets_at": "soon"}, now), 0.0)
        self.assertEqual(self.acm.window_pct({"used_percentage": "42", "resets_at": now + 60}, now), 42.0)
        self.assertIsNone(self.acm.window_reset({"resets_at": "soon"}, now))

    def test_launch_error_falls_back_to_plain_claude(self):
        calls = []

        def boom(data, argv, binary=None, **kw):
            raise RuntimeError("bug")
        self.acm.launch = boom
        self.acm.become = lambda path, args, env=None: calls.append((path, args))
        self.acm.safe_launch(["-a", "cl2", "--rr", "-c"], "/x/claude")
        self.acm.safe_launch(["-p", "hi"])
        self.assertEqual(calls[0], ("/x/claude", ["/x/claude", "-c"]))
        self.assertEqual(calls[1][1][1:], ["-p", "hi"])

    @unittest.skipIf(WINDOWS, "Windows cannot delete the current folder")
    def test_launch_in_deleted_folder_says_so(self):
        gone = os.path.join(self.tmp, "gone")
        os.makedirs(gone)
        os.chdir(gone)
        os.rmdir(gone)
        # Guessing the model skips project settings instead of failing
        self.acm.session_model([])
        calls = []
        self.acm.become = lambda path, args, env=None: calls.append(args)
        err = io.StringIO()
        for argv in ([], ["-p", "hi"], ["-a", "cl1", "--resume", "abc"]):
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
                self.acm.safe_launch(argv)
        self.assertEqual(calls, [])
        # A subcommand that needs no folder still reaches claude, without the fallback notice
        with contextlib.redirect_stderr(err):
            self.acm.safe_launch(["--version"])
        self.assertEqual(calls, [["claude", "--version"]])
        self.assertEqual(err.getvalue().count("The current folder no longer exists"), 3)
        self.assertNotIn("acm doctor", err.getvalue())


def free_limits(reset=2000000000, allowed=False):
    snap = {"limitId": "codex", "limitName": None, "primary": {"usedPercent": 100, "windowDurationMins": 43200,
                                                                 "resetsAt": reset},
            "secondary": None, "planType": "free", "rateLimitReachedType": "rate_limit_reached"}
    return {"ordinaryUsageAllowed": allowed, "rateLimits": snap, "rateLimitsByLimitId": {"codex": snap},
            "accountId": "acct-1"}


FREE_ACCOUNT = {"account": {"type": "chatgpt", "email": "me@example.com", "planType": "free"},
                "requiresOpenaiAuth": True, "workspaceRouting": {"chatgptAccountId": "acct-1"}}

# Fake codex that answers account/read and account/rateLimits/read. Returns the CODEX_HOME folder name as the email local part
FAKE_CODEX = r"""import json, os, sys
home = os.path.basename(os.environ.get("CODEX_HOME", "root"))
if sys.argv[1:] != ["app-server"]:
    sys.exit(2)
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    method = msg["method"]
    if method == "initialize":
        result = {"userAgent": "fake"}
    elif method == "account/read":
        if os.path.exists(os.path.join(os.environ.get("CODEX_HOME", ""), "logged-out")):
            result = {"account": None, "requiresOpenaiAuth": True}
        else:
            result = {"account": {"type": "chatgpt", "email": home + "@example.com", "planType": "plus"},
                      "workspaceRouting": {"chatgptAccountId": "id-" + home}}
    else:
        result = {"ordinaryUsageAllowed": True, "rateLimits": {"limitId": "codex",
                  "primary": {"usedPercent": 40, "windowDurationMins": 300, "resetsAt": 2000000000},
                  "secondary": {"usedPercent": 20, "windowDurationMins": 10080, "resetsAt": 2000000000},
                  "planType": "plus"}}
    # Put a notification before each response to check that responses are matched by id
    sys.stdout.write(json.dumps({"method": "account/updated", "params": {}}) + "\n")
    sys.stdout.write(json.dumps({"id": msg["id"], "result": result}) + "\n")
    sys.stdout.flush()
"""


class Codex(AcmCase):
    """Codex accounts are picked only among Codex accounts, and usage is read with codex app-server."""

    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.home, ".codex")
        os.makedirs(os.path.join(self.root, "sessions", "2026"))
        os.makedirs(os.path.join(self.root, "app-server-daemon"))
        os.makedirs(os.path.join(self.root, "tmp"))
        for name in ("auth.json", "config.toml", "hooks.json", "history.jsonl", "state_5.sqlite", "state_5.sqlite-wal"):
            with open(os.path.join(self.root, name), "w") as f:
                f.write("{}")
        self.acm.refresh_usage = lambda *a, **k: []

    def codex_accounts(self, claude=("cl1",), codex=("cx1", "cx2"), publisher=None):
        data = self.accounts(list(claude), publisher=publisher)
        for n in codex:
            d = None if n == "cx1" else os.path.join(self.home, f".codex-{n}")
            os.makedirs(d or self.root, exist_ok=True)
            with open(os.path.join(d or self.root, "auth.json"), "w") as f:
                f.write("{}")
            data["accounts"][n] = {"tool": "codex", "dir": d, "email": f"{n}@chatgpt.test"}
            data["order"].append(n)
        self.acm.save_json(self.acm.ACCOUNTS_FILE, data)
        return data

    def codex_polled(self, name, windows, allowed=None, plan="plus"):
        at = int(time.time())
        rec = {"tool": "codex", "updated_at": at, "plan": plan, "allowed": allowed, "scoped": [],
               "windows": [dict(w, at=at) for w in windows]}
        self.acm.save_json(os.path.join(self.acm.POLL_DIR, f"{name}.json"), {"usage": rec, "next_at": time.time() + 999})

    def test_free_plan_has_one_thirty_day_window(self):
        rec, ident = self.acm.parse_codex_usage({"account/read": FREE_ACCOUNT, "account/rateLimits/read": free_limits()}, 100)
        self.assertEqual(rec["windows"], [{"used_percentage": 100.0, "resets_at": 2000000000.0, "window_minutes": 43200.0, "at": 100}])
        self.assertEqual((rec["plan"], rec["allowed"]), ("free", False))
        self.assertEqual(ident, {"email": "me@example.com", "plan": "free", "account_id": "acct-1"})
        u = self.acm.codex_usage(rec, time.time())
        self.assertEqual((u["five"], u["seven"], u["seven_name"], u["seven_window"]), (None, 100.0, "30d", 30 * 86400))
        self.assertTrue(u["denied"])
        self.assertTrue(self.acm.score_account(u, None, time.time(), 95, 98)[1])

    def test_paid_plan_windows_and_passed_reset(self):
        now = time.time()
        rec = {"tool": "codex", "updated_at": int(now), "allowed": False, "windows": [
            {"used_percentage": 40, "resets_at": now + 3600, "window_minutes": 300},
            {"used_percentage": 20, "resets_at": now + 86400, "window_minutes": 10080}]}
        u = self.acm.codex_usage(rec, now)
        self.assertEqual((u["five"], u["seven"], u["seven_name"]), (40, 20, "Week"))
        self.assertEqual(self.acm.fmt_u(u), "5h 40% · Week 20%")
        # After a block is reported, the account is usable again once all windows have reset
        u = self.acm.codex_usage(rec, now + 2 * 86400)
        self.assertEqual((u["five"], u["seven"], u["denied"]), (0.0, 0.0, False))

    def test_pick_stays_inside_each_tool(self):
        data = self.codex_accounts(claude=("cl1", "cl2"), publisher="cl1")
        os.makedirs(self.acm.PUBLISHER_DIR, exist_ok=True)
        self.polled("cl1", seven_day={"used_percentage": 10, "resets_at": 2000000000})
        self.polled("cl2", seven_day={"used_percentage": 90, "resets_at": 2000000000})
        self.codex_polled("cx1", [{"used_percentage": 100, "resets_at": 2000000000, "window_minutes": 43200}], allowed=False)
        self.codex_polled("cx2", [{"used_percentage": 50, "resets_at": 2000000000, "window_minutes": 10080}])
        self.assertEqual(self.acm.pick(data, "usage")[0], "cl1")
        name, why = self.acm.pick(data, "usage", tool="codex")
        self.assertEqual(name, "cx2")
        self.assertIn("Week 50%", why)
        # rr also remembers the last account separately for each tool
        self.acm.set_last_pick(data, "codex", "cx2")
        self.assertEqual(self.acm.pick(data, "rr", tool="codex")[0], "cx1")
        self.assertIsNone(self.acm.load_accounts()["last"])

    def test_all_blocked_skips_account_codex_refuses(self):
        # cx1 is refused by Codex until its 30-day reset. cx2 is past the 95% 5h cap but still has 3% left.
        # Past the caps both scores used to be 0, so rotation order picked cx1, which cannot start a session
        now = time.time()
        data = self.codex_accounts()
        self.codex_polled("cx1", [{"used_percentage": 100, "resets_at": now + 20 * 86400, "window_minutes": 43200}],
                          allowed=False, plan="free")
        self.codex_polled("cx2", [{"used_percentage": 97, "resets_at": now + 3600, "window_minutes": 300},
                                  {"used_percentage": 15, "resets_at": now + 5 * 86400, "window_minutes": 10080}])
        name, why = self.acm.pick(data, "usage", tool="codex")
        self.assertEqual(name, "cx2")
        self.assertIn("near their limit", why)
        # Once cx2 has nothing left either, it still wins because its 5h window resets long before cx1's 30 days
        self.codex_polled("cx2", [{"used_percentage": 100, "resets_at": now + 3600, "window_minutes": 300},
                                  {"used_percentage": 16, "resets_at": now + 5 * 86400, "window_minutes": 10080}],
                          allowed=False)
        self.assertEqual(self.acm.pick(data, "usage", tool="codex")[0], "cx2")
        # If cx1 frees up first, it is the one
        self.codex_polled("cx1", [{"used_percentage": 100, "resets_at": now + 600, "window_minutes": 43200}],
                          allowed=False, plan="free")
        self.assertEqual(self.acm.pick(data, "usage", tool="codex")[0], "cx1")

    def test_pick_without_codex_accounts_stops(self):
        data = self.accounts(["cl1"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.acm.pick(data, "usage", tool="codex")

    def test_claude_plan_is_remembered_and_shown(self):
        data = self.codex_accounts()
        path = os.path.join(self.home, ".claude.json")
        with open(path, "w") as f:
            json.dump({"oauthAccount": {"emailAddress": "me@example.com", "planDisplayName": "Ultra"}}, f)
        snap = self.acm.status_snapshot(data)
        cl1 = next(a for a in snap["accounts"] if a["id"] == "cl1")
        self.assertEqual((cl1["email"], cl1["plan"]), ("me@example.com", "Ultra"))
        self.assertEqual(self.acm.load_accounts()["accounts"]["cl1"]["plan"], "Ultra")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.acm.cmd_status(data, [])
        self.assertRegex(out.getvalue(), r"cl1 .*me@example.com +Ultra")
        # Signing out also clears the plan
        with open(path, "w") as f:
            json.dump({}, f)
        self.acm.remember_emails(data)
        saved = self.acm.load_accounts()["accounts"]["cl1"]
        self.assertEqual((saved.get("email"), "plan" in saved), (None, False))

    def test_same_email_resolves_claude_first(self):
        data = self.codex_accounts()
        self.login("cl1", "me@example.com")
        data["accounts"]["cx1"]["email"] = "me@example.com"
        self.acm.remember_emails(data)
        self.assertEqual(self.acm.resolve(data, "me"), "cl1")
        self.assertEqual(self.acm.resolve(data, "me", "codex"), "cx1")

    def test_links_share_root_but_keep_login_daemon_and_wal(self):
        acc = {"tool": "codex", "dir": os.path.join(self.home, ".codex-cx2")}
        self.assertEqual(self.acm.sync_codex_links("cx2", acc), [])
        d = acc["dir"]
        for name in ("config.toml", "hooks.json", "sessions", "state_5.sqlite"):
            self.assertTrue(self.acm.same_path(self.acm.read_link(os.path.join(d, name)), os.path.join(self.root, name)))
        for name in ("auth.json", "state_5.sqlite-wal", "app-server-daemon", "tmp"):
            self.assertFalse(os.path.lexists(os.path.join(d, name)), name)
        # When moving the DB of a folder in use, the WAL that is not merged yet moves along
        old = {"tool": "codex", "dir": os.path.join(self.home, ".codex-old")}
        os.makedirs(old["dir"])
        for name in ("state_5.sqlite", "state_5.sqlite-wal"):
            with open(os.path.join(old["dir"], name), "w") as f:
                f.write("old")
        self.assertEqual(len(self.acm.sync_codex_links("old", old, fix=True)), 1)
        parked = sorted(os.listdir(os.path.join(old["dir"], ".acm-drift")))
        self.assertEqual(len(parked), 2)
        self.assertEqual(parked[1], parked[0] + "-wal")
        self.assertTrue(parked[0].startswith("state_5.sqlite."))
        self.assertFalse(os.path.lexists(os.path.join(old["dir"], "state_5.sqlite-wal")))

    def test_login_lock_files_stay_per_account(self):
        locks = ("auth.json.lock", "auth.lock")
        for name in locks:
            open(os.path.join(self.root, name), "w").close()
        acc = {"tool": "codex", "dir": os.path.join(self.home, ".codex-cx2")}
        self.assertEqual(self.acm.sync_codex_links("cx2", acc), [])
        for name in locks:
            self.assertFalse(os.path.lexists(os.path.join(acc["dir"], name)), name)
        # Codex makes its own lock files in the account folder. They are not reported, and --fix leaves them in place
        for name in locks:
            open(os.path.join(acc["dir"], name), "w").close()
        self.assertEqual(self.acm.sync_codex_links("cx2", acc), [])
        self.assertEqual(self.acm.sync_codex_links("cx2", acc, fix=True), [])
        for name in locks:
            self.assertFalse(self.acm.is_link(os.path.join(acc["dir"], name)), name)
        self.assertFalse(os.path.lexists(os.path.join(acc["dir"], ".acm-drift")))

    def test_account_folder_is_made_even_without_root(self):
        shutil.rmtree(self.root)
        acc = {"tool": "codex", "dir": os.path.join(self.home, ".codex-new")}
        self.assertEqual(self.acm.sync_codex_links("new", acc), [])
        self.assertTrue(os.path.isdir(acc["dir"]))

    def test_same_login_needs_same_email_and_workspace(self):
        data = self.codex_accounts(codex=("cx1", "cx2", "cx3"))
        for n, email in (("cx1", "a@team.test"), ("cx2", "b@team.test"), ("cx3", "a@team.test")):
            data["accounts"][n].update(email=email, account_id="ws-1")
        # Another person in the same team workspace is not the same login
        self.assertEqual(self.acm.same_login(data), {"cx3": "cx1"})

    def test_logout_clears_codex_identity(self):
        data = self.codex_accounts()
        data["accounts"]["cx2"].update(plan="plus", account_id="ws-2")
        self.acm.save_json(self.acm.ACCOUNTS_FILE, data)
        os.remove(os.path.join(self.home, ".codex-cx2", "auth.json"))
        self.acm.remember_emails(data)
        saved = self.acm.load_accounts()["accounts"]["cx2"]
        self.assertEqual({k: saved.get(k) for k in ("email", "plan", "account_id")}, {"email": None, "plan": None, "account_id": None})
        self.assertIsNone(self.acm.account_identity(saved))

    def test_fallback_keeps_the_forced_accounts_tool(self):
        self.codex_accounts()
        self.acm.codex_bin = lambda: "/fake/codex"
        calls = []

        def boom(data, argv, binary=None, **kw):
            raise RuntimeError("bug")
        self.acm.launch = boom
        self.acm.become = lambda path, args, env=None: calls.append((path, args))
        with contextlib.redirect_stderr(io.StringIO()):
            self.acm.safe_launch(["-a", "cx2", "resume"])
        self.assertEqual(calls, [("/fake/codex", ["/fake/codex", "resume"])])

    def test_add_registers_root_and_adopts_logged_in_folder(self):
        data = self.accounts(["cl1"])
        work = os.path.join(self.home, ".codex-work")
        os.makedirs(work)
        # A folder that is not signed in is not taken as an account
        os.makedirs(os.path.join(self.home, ".codex-backup"))
        for name in ("auth.json", "history.jsonl"):
            with open(os.path.join(work, name), "w") as f:
                f.write("work")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.acm.cmd_add(data, ["--codex"])
        data = self.acm.load_accounts()
        self.assertEqual(data["accounts"]["cx1"], {"tool": "codex", "dir": None})
        self.assertEqual(data["accounts"]["work"], {"tool": "codex", "dir": work})
        self.assertNotIn("backup", data["accounts"])
        # history.jsonl that Codex made is moved aside, and the ~/.codex side is linked. Login data stays as is
        self.assertTrue(self.acm.is_link(os.path.join(work, "history.jsonl")))
        self.assertEqual(len(os.listdir(os.path.join(work, ".acm-drift"))), 1)
        with open(os.path.join(work, "auth.json")) as f:
            self.assertEqual(f.read(), "work")
        with contextlib.redirect_stdout(io.StringIO()):
            self.acm.cmd_add(data, ["--codex"])
        # After cx1 and work, the third Codex account is cx3
        self.assertEqual(self.acm.load_accounts()["accounts"]["cx3"]["dir"], os.path.join(self.home, ".codex-cx3"))

    def test_hook_trust_is_mirrored_once_into_extra_accounts(self):
        root_hooks = os.path.join(self.root, "hooks.json")
        conf = os.path.join(self.root, "config.toml")
        with open(conf, "w") as f:
            f.write('[tui]\nx = true\n\n[hooks.state]\n\n'
                    f'[hooks.state."{q(root_hooks)}:session_start:0:0"]\ntrusted_hash = "sha256:aa"\nenabled = true\n\n'
                    f'[hooks.state."{q(root_hooks)}:session_end:0:0"]\ntrusted_hash = "sha256:bb"\n'
                    '[projects."/work"]\ntrust_level = "trusted"')
        os.chmod(conf, 0o600)
        cx2 = {"tool": "codex", "dir": os.path.join(self.home, ".codex-cx2")}
        cx3 = {"tool": "codex", "dir": os.path.join(self.home, ".codex-cx3")}
        mine3 = os.path.join(cx3["dir"], "hooks.json")
        with open(conf, "a") as f:
            f.write(f'\n[hooks.state."{q(mine3)}:session_start:0:0"]\ntrusted_hash = "sha256:old"\n')
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.acm.sync_codex_links("cx2", cx2), [])
            self.acm.sync_codex_links("cx3", cx3)
        self.assertIn("as trusted for this account", err.getvalue())
        with open(conf) as f:
            text = f.read()
        mine2 = os.path.join(cx2["dir"], "hooks.json")
        self.assertIn(f'[hooks.state."{q(mine2)}:session_start:0:0"]\ntrusted_hash = "sha256:aa"\nenabled = true\n', text)
        self.assertIn(f'[hooks.state."{q(mine2)}:session_end:0:0"]\ntrusted_hash = "sha256:bb"\n', text)
        # Existing account records stay as they are even with a different hash. Only missing ones are added
        self.assertEqual(text.count(f'"{q(mine3)}:session_start:0:0"'), 1)
        self.assertIn('trusted_hash = "sha256:old"', text)
        self.assertIn(f'[hooks.state."{q(mine3)}:session_end:0:0"]', text)
        if not WINDOWS:
            self.assertEqual(stat.S_IMODE(os.stat(conf).st_mode), 0o600)
        self.assertTrue(self.acm.is_link(os.path.join(cx2["dir"], "config.toml")))
        self.assertFalse(self.acm.mirror_hook_trust(cx2))
        # If config.toml is kept per account, nothing is written to the root file
        cx4 = {"tool": "codex", "dir": os.path.join(self.home, ".codex-cx4")}
        os.makedirs(cx4["dir"])
        open(os.path.join(cx4["dir"], "config.toml"), "w").close()
        with contextlib.redirect_stdout(io.StringIO()):
            self.acm.sync_codex_links("cx4", cx4)
        self.assertFalse(self.acm.mirror_hook_trust(cx4))
        with open(conf) as f:
            self.assertNotIn(".codex-cx4", f.read())

    def test_hook_trust_mirror_never_breaks_config(self):
        root_hooks = os.path.join(self.root, "hooks.json")
        dotfiles = os.path.join(self.tmp, "dotfiles")
        os.makedirs(dotfiles)
        real_conf = os.path.join(dotfiles, "codex.toml")
        conf = os.path.join(self.root, "config.toml")
        os.unlink(conf)
        os.symlink(real_conf, conf)
        # An indented next table, a record with a multi-line value, a record without a hash, and a last record that ends without a newline
        with open(real_conf, "w") as f:
            f.write(f'[hooks.state."{q(root_hooks)}:a:0:0"]\ntrusted_hash = "sha256:aa"\n\n'
                    '  [projects."/work"]\n  trust_level = "trusted"\n\n'
                    f'[hooks.state."{q(root_hooks)}:b:0:0"]\ntrusted_hash = "sha256:bb"\nextra = [\n  1,\n]\n\n'
                    f'[hooks.state."{q(root_hooks)}:c:0:0"]\nenabled = false\n\n'
                    f'[hooks.state."{q(root_hooks)}:d:0:0"]\nenabled = true\ntrusted_hash = "sha256:dd"')
        cx2 = {"tool": "codex", "dir": os.path.join(self.home, ".codex-cx2")}
        open(os.path.join(self.root, ".acm-config.1.toml"), "w").close()
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.acm.sync_codex_links("cx2", cx2), [])
        # The link stays, and the write goes to the file it points to. Temp files are not linked into account folders
        self.assertTrue(self.acm.is_link(conf))
        self.assertFalse(os.path.lexists(os.path.join(cx2["dir"], ".acm-config.1.toml")))
        with open(real_conf) as f:
            text = f.read()
        mine = os.path.join(cx2["dir"], "hooks.json")
        self.assertEqual(text.count('[projects."/work"]'), 1)
        self.assertIn(f'[hooks.state."{q(mine)}:a:0:0"]\ntrusted_hash = "sha256:aa"\n', text)
        self.assertNotIn(f'"{q(mine)}:b:0:0"', text)
        self.assertNotIn(f'"{q(mine)}:c:0:0"', text)
        self.assertIn(f'[hooks.state."{q(mine)}:d:0:0"]\nenabled = true\ntrusted_hash = "sha256:dd"\n', text)
        self.assertIn('trusted_hash = "sha256:dd"\n\n[hooks.state', text)
        try:
            import tomllib
        except ImportError:
            return
        with open(real_conf, "rb") as f:
            self.assertIn(f"{mine}:d:0:0", tomllib.load(f)["hooks"]["state"])

    def test_hook_trust_mirror_reads_literal_keys_and_writes_escaped_ones(self):
        # Paths on Windows hold backslashes. A literal string keeps them as they are, and a basic string escapes them
        root_hooks = os.path.join(self.root, "hooks.json")
        conf = os.path.join(self.root, "config.toml")
        with open(conf, "w") as f:
            f.write(f"[hooks.state.'{root_hooks}:a:0:0']\ntrusted_hash = \"sha256:aa\"\n")
        cx2 = {"tool": "codex", "dir": os.path.join(self.home, "odd\\dir", ".codex-cx2")}
        with contextlib.redirect_stderr(io.StringIO()):
            self.acm.sync_codex_links("cx2", cx2)
        mine = os.path.join(cx2["dir"], "hooks.json")
        with open(conf) as f:
            text = f.read()
        self.assertIn(f'[hooks.state."{q(mine)}:a:0:0"]', text)
        self.assertFalse(self.acm.mirror_hook_trust(cx2))
        self.assertEqual(self.acm.toml_unescape(q(mine)), mine)
        self.assertIsNone(self.acm.toml_unescape("a\\u0041"))
        try:
            import tomllib
        except ImportError:
            return
        with open(conf, "rb") as f:
            self.assertIn(f"{mine}:a:0:0", tomllib.load(f)["hooks"]["state"])

    def test_status_waits_only_for_first_poll_after_login(self):
        data = self.codex_accounts()
        del data["accounts"]["cx2"]["email"]
        self.acm.save_json(self.acm.ACCOUNTS_FILE, data)
        calls = []

        def fake_poll(name, acc):
            # Reading worked, but there is no email, as with API key login
            calls.append(name)
            self.acm.save_json(os.path.join(self.acm.POLL_DIR, f"{name}.json"),
                               {"next_at": time.time() - 1, "ok_at": int(time.time()) + 1})
        self.acm.poll_account = fake_poll
        self.acm.status_snapshot(data)
        self.acm.status_snapshot(data)
        self.assertEqual(calls, ["cx2"])
        # After signing in again, it waits once more
        auth = os.path.join(self.home, ".codex-cx2", "auth.json")
        later = time.time() + 10
        os.utime(auth, (later, later))
        self.acm.status_snapshot(data)
        self.assertEqual(calls, ["cx2", "cx2"])

    def test_logged_out_codex_hides_old_plan(self):
        data = self.codex_accounts()
        self.codex_polled("cx2", [{"used_percentage": 10, "resets_at": 2000000000, "window_minutes": 10080}], plan="plus")
        os.unlink(os.path.join(self.home, ".codex-cx2", "auth.json"))
        snap = self.acm.status_snapshot(data)
        cx2 = next(a for a in snap["accounts"] if a["id"] == "cx2")
        self.assertEqual((cx2["email"], cx2["plan"]), (None, None))

    def test_poll_reads_app_server_and_remembers_account(self):
        data = self.codex_accounts()
        bindir = os.path.join(self.tmp, "bin")
        write_command(bindir, "codex", FAKE_CODEX)
        os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")
        open(os.path.join(self.home, ".codex-cx2", "logged-out"), "w").close()
        self.assertEqual(sorted(self.acm.run_poll(data, force=True)), ["cl1", "cx1", "cx2"])
        saved = self.acm.load_accounts()["accounts"]
        self.assertEqual((saved["cx1"]["email"], saved["cx1"]["plan"], saved["cx1"]["account_id"]),
                         (".codex@example.com", "plus", "id-.codex"))
        u = self.acm.account_usage("cx1", time.time())
        self.assertEqual((u["five"], u["seven"], u["source"]), (40, 20, "app-server"))
        self.assertIn("not signed in", self.acm.poll_note("cx2"))

    def test_status_waits_for_new_codex_login(self):
        data = self.codex_accounts()
        del data["accounts"]["cx2"]["email"]
        self.acm.save_json(self.acm.ACCOUNTS_FILE, data)
        calls = []

        def fake_poll(name, acc):
            calls.append(name)
            self.acm.remember_codex_identity(name, {"email": "new@chatgpt.test", "plan": "free", "account_id": "id-new"})
            self.codex_polled(name, [{"used_percentage": 0, "resets_at": 2000000000, "window_minutes": 43200}], plan="free")
        self.acm.poll_account = fake_poll
        snap = self.acm.status_snapshot(data)
        cx2 = next(a for a in snap["accounts"] if a["id"] == "cx2")
        self.assertEqual((calls, cx2["email"], cx2["plan"]), (["cx2"], "new@chatgpt.test", "free"))
        # Once the email is known, it does not wait again
        self.acm.status_snapshot(data)
        self.assertEqual(calls, ["cx2"])

    def test_status_groups_tools_and_names_window(self):
        data = self.codex_accounts()
        self.codex_polled("cx1", [{"used_percentage": 100, "resets_at": 2000000000, "window_minutes": 43200}],
                          allowed=False, plan="free")
        snap = self.acm.status_snapshot(data)
        self.assertEqual(snap["tools"], ["claude", "codex"])
        self.assertEqual(snap["next_by_tool"]["codex"]["id"], "cx2")
        cx1 = next(a for a in snap["accounts"] if a["id"] == "cx1")
        self.assertEqual((cx1["tool"], cx1["plan"], cx1["seven_day"]["name"], cx1["denied"]), ("codex", "free", "30d", True))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.acm.cmd_status(data, [])
        text = out.getvalue()
        for part in ("[Claude]", "[Codex]", "30d 100%", "Next pick for Codex:", "cannot be used now"):
            self.assertIn(part, text)

    def test_refused_note_names_the_full_window(self):
        # cx2 is refused because its 5h window is full. The note used to name Week 16% and its reset days later
        now = time.time()
        data = self.codex_accounts()
        self.codex_polled("cx2", [{"used_percentage": 100, "resets_at": now + 3600, "window_minutes": 300},
                                  {"used_percentage": 16, "resets_at": now + 5 * 86400, "window_minutes": 10080}],
                          allowed=False)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.acm.cmd_status(data, [])
        note = next(line for line in out.getvalue().splitlines() if "[cx2]: Codex reports" in line)
        self.assertIn(f"(5h 100%, resets {self.acm.fmt_reset(now + 3600)})", note)
        # Refused with no full window: Codex waits for every window, so the latest reset is shown
        self.codex_polled("cx2", [{"used_percentage": 40, "resets_at": now + 3600, "window_minutes": 300},
                                  {"used_percentage": 16, "resets_at": now + 5 * 86400, "window_minutes": 10080}],
                          allowed=False)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.acm.cmd_status(data, [])
        note = next(line for line in out.getvalue().splitlines() if "[cx2]: Codex reports" in line)
        self.assertIn(f"(Week 16%, resets {self.acm.fmt_reset(now + 5 * 86400)})", note)

    def test_launch_codex_sets_codex_home(self):
        data = self.codex_accounts()
        self.acm.codex_bin = lambda: "/fake/codex"
        calls = []

        class Exec(Exception):
            pass

        def become(path, args, env=None):
            calls.append((path, args, env))
            raise Exec()
        self.acm.become = become
        with self.assertRaises(Exec):
            self.acm.launch(data, ["-a", "cx2", "resume", "abc"])
        with self.assertRaises(Exec):
            self.acm.launch(self.acm.load_accounts(), [], tool="codex")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.acm.launch(self.acm.load_accounts(), ["-a", "cx1"], tool="claude")
        path, args, env = calls[0]
        self.assertEqual((path, args[1:]), ("/fake/codex", ["resume", "abc"]))
        self.assertEqual((env["CODEX_HOME"], env["ACM_CODEX_ACCOUNT"]), (os.path.join(self.home, ".codex-cx2"), "cx2"))
        self.assertTrue(self.acm.is_link(os.path.join(self.home, ".codex-cx2", "config.toml")))
        self.assertNotIn("CODEX_HOME", calls[1][2])
        self.assertEqual(calls[1][2]["ACM_CODEX_ACCOUNT"], "cx1")

    def test_bare_acm_asks_only_on_a_terminal(self):
        data = self.codex_accounts()

        class Tty(io.StringIO):
            def isatty(self):
                return True
        real_in, real_err = sys.stdin, sys.stderr
        try:
            sys.stderr = Tty()
            for answer, want in (("2\n", "codex"), ("\n", "claude"), ("codex\n", "codex"), ("", "claude")):
                sys.stdin = Tty(answer)
                self.assertEqual(self.acm.ask_tool(data), want)
            os.environ["TERMINAL_EMULATOR"] = "JetBrains-JediTerm"
            sys.stdin = Tty("2\n")
            self.assertEqual(self.acm.ask_tool(data), "claude")
        finally:
            sys.stdin, sys.stderr = real_in, real_err
        self.assertEqual(self.acm.ask_tool(data), "claude")
        self.assertIn('acm codex "$@"', self.acm.SHELL_INIT)
        self.assertIn('acm claude "$@"', self.acm.SHELL_INIT)

    @unittest.skipUnless(shutil.which("jq"), "jq is not installed")
    @posix_only
    def test_statusline_never_maps_to_codex_root(self):
        data = {"mode": "usage", "order": ["cx1", "cl1"], "last": None,
                "accounts": {"cx1": {"tool": "codex", "dir": None}, "cl1": {"dir": None}}}
        self.acm.save_json(self.acm.ACCOUNTS_FILE, data)
        env = {k: v for k, v in os.environ.items() if k not in ("ACM_ACCOUNT", "CLAUDE_CONFIG_DIR")}
        subprocess.run(["sh", STATUSLINE], input=json.dumps({"rate_limits": {"seven_day": {"used_percentage": 7, "resets_at": 5}}}),
                       text=True, env=env, capture_output=True, check=True)
        self.assertTrue(os.path.exists(os.path.join(self.acm.USAGE_DIR, "cl1.json")))
        self.assertFalse(os.path.exists(os.path.join(self.acm.USAGE_DIR, "cx1.json")))


AGY_USAGE = {"conversation_id": "", "status": "SUCCESS", "response": "", "command": {"name": "usage", "data": {"groups": [
    {"name": "Gemini Models", "buckets": [
        {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.75, "reset_time": "2033-05-18T03:33:20Z"}]},
    {"name": "Claude and GPT models", "buckets": [
        {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 1, "reset_time": "2033-05-18T03:33:20Z"}]}]}}}

# Fake agy. ~/agy-mode picks what it does: ok prints the usage JSON, signed-out opens a sign-in URL and waits like agy 1.4.12
FAKE_AGY = r"""#!%(python)s
import json, os, subprocess, sys, time
if sys.argv[1:] != ["-p", "/usage", "--output-format", "json"]:
    sys.exit(2)
mode = open(os.path.join(os.environ["HOME"], "agy-mode")).read().strip()
if mode == "ok":
    print(json.dumps(%(usage)s))
elif mode == "signed-out":
    subprocess.run(["open", "https://accounts.example.test/auth"])
    print("Authentication required. Please visit the URL to log in:", flush=True)
    time.sleep(30)
else:
    print("something else")
"""


@posix_only
class Antigravity(AcmCase):
    """agy usage is only shown. It is read with agy -p /usage and never touches accounts or picks."""

    def setUp(self):
        super().setUp()
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        self.agy = os.path.join(bindir, "agy")
        with open(self.agy, "w") as f:
            f.write(FAKE_AGY % {"python": sys.executable, "usage": repr(AGY_USAGE)})
        os.chmod(self.agy, 0o755)
        # An open that leaves a mark, found on PATH after the no-op one acm puts first
        self.opened = os.path.join(self.tmp, "opened")
        with open(os.path.join(bindir, "open"), "w") as f:
            f.write(f"#!/bin/sh\necho \"$@\" >> {shlex.quote(self.opened)}\n")
        os.chmod(os.path.join(bindir, "open"), 0o755)
        os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")
        self.acm.agy_bin = lambda: self.agy
        self.acm.refresh_usage = lambda *a, **k: []
        # Claude accounts are polled in the same run. Keep the real claude out of it
        self.acm.poll_account = lambda name, acc: None

    def mode(self, mode):
        with open(os.path.join(self.home, "agy-mode"), "w") as f:
            f.write(mode)

    def test_parse_groups(self):
        rec = self.acm.parse_agy_usage(json.dumps(AGY_USAGE).encode(), 100)
        self.assertEqual(rec["groups"], [
            {"name": "Gemini", "used_percentage": 25.0, "resets_at": 2000000000.0, "at": 100},
            {"name": "Claude and GPT", "used_percentage": 0.0, "resets_at": 2000000000.0, "at": 100}])
        self.assertIsNone(self.acm.parse_agy_usage(b'{"command": {"data": {"groups": []}}}', 100))
        self.assertIsNone(self.acm.parse_agy_usage(b"not json", 100))
        self.assertEqual(self.acm.agy_group_name("Gemini Models", "daily"), "Gemini daily")

    def test_poll_shows_in_status(self):
        self.accounts(["cl1"])
        self.mode("ok")
        self.acm.run_poll(self.acm.load_accounts())
        snap = self.acm.status_snapshot(self.acm.load_accounts())
        agy = snap["antigravity"]
        self.assertEqual([(g["name"], g["pct"]) for g in agy["groups"]], [("Gemini", 25.0), ("Claude and GPT", 0.0)])
        self.assertIsNone(agy["poll_note"])
        self.assertEqual(snap["tools"], ["claude"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.acm.cmd_status(self.acm.load_accounts(), [])
        text = out.getvalue()
        self.assertIn("[Claude]", text)
        self.assertIn("[Antigravity] usage only", text)
        self.assertRegex(text, r"Gemini\s+25%")

    def test_signed_out_stops_early_and_opens_nothing(self):
        self.mode("signed-out")
        started = time.time()
        self.acm.poll_agy()
        self.assertLess(time.time() - started, 15)
        self.assertFalse(os.path.exists(self.opened))
        state = self.acm.read_json(self.acm.AGY_POLL)
        self.assertEqual(state["note"], self.acm.AGY_SIGNED_OUT)
        self.assertGreater(state["next_at"], time.time() + 5 * 3600)
        # Never read, so status shows nothing for Antigravity
        self.assertIsNone(self.acm.agy_snapshot(time.time()))

    def test_failure_after_success_keeps_values_with_note(self):
        self.mode("ok")
        self.acm.poll_agy()
        self.mode("garbage")
        self.acm.poll_agy()
        agy = self.acm.agy_snapshot(time.time())
        self.assertEqual(agy["groups"][0]["pct"], 25.0)
        self.assertIn("could not read agy /usage: something else", agy["poll_note"])

    def test_passed_reset_reads_zero(self):
        self.acm.save_json(self.acm.AGY_POLL, {"usage": {"updated_at": 1, "groups": [
            {"name": "Gemini", "used_percentage": 80.0, "resets_at": time.time() - 10, "at": 1}]}})
        g = self.acm.agy_snapshot(time.time())["groups"][0]
        self.assertEqual((g["pct"], g["resets_at"]), (0.0, None))

    def test_polls_for_named_accounts_skip_agy(self):
        self.accounts(["cl1"])
        self.mode("ok")
        self.acm.run_poll(self.acm.load_accounts(), names=["cl1"], force=True)
        self.assertIsNone(self.acm.read_json(self.acm.AGY_POLL))

    def test_doctor_reports_agy(self):
        for mode, mark in (("ok", "Antigravity: read with agy -p /usage (Gemini 25% · Claude and GPT 0%)"),
                           ("signed-out", "  - Antigravity: agy is signed out"), ("garbage", "fix parse_agy_usage")):
            self.mode(mode)
            run = self.acm.SetupRun("check")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.acm.doctor_agy(run)
            self.assertIn(mark, out.getvalue())
            self.assertEqual(len(run.todo), 1 if mode == "garbage" else 0)

    def test_missing_agy_is_never_polled(self):
        self.acm.agy_bin = lambda: None
        self.assertFalse(self.acm.agy_due(time.time(), force=True))
        self.assertIsNone(self.acm.agy_snapshot(time.time()))


@posix_only
class Linux(AcmCase):
    """Linux keeps editor settings under ~/.config, reads a session's folder from /proc, and uses .bashrc for bash."""

    def test_bash_rc_differs_by_system(self):
        os.environ["SHELL"] = "/bin/bash"
        self.acm.LINUX = True
        self.assertEqual(self.acm.shell_rc(), os.path.join(self.home, ".bashrc"))
        self.acm.LINUX = False
        self.assertEqual(self.acm.shell_rc(), os.path.join(self.home, ".bash_profile"))
        os.environ["SHELL"] = "/bin/zsh"
        self.assertEqual(self.acm.shell_rc(), os.path.join(self.home, ".zshrc"))

    def test_jetbrains_plugins_live_under_local_share(self):
        config = os.path.join(self.home, ".config", "JetBrains")
        plugins = os.path.join(self.home, ".local", "share", "JetBrains")
        self.acm.LINUX = True
        self.acm.JETBRAINS_DIR, self.acm.JETBRAINS_PLUGINS_DIR = config, plugins
        for name in ("IntelliJIdea2025.2", "IntelliJIdea2025.3", "PyCharm2025.3"):
            os.makedirs(os.path.join(config, name, "options"))
        # PyCharm has a config folder but no plugin, so it does not count
        for name in ("IntelliJIdea2025.2", "IntelliJIdea2025.3"):
            os.makedirs(os.path.join(plugins, name, self.acm.JETBRAINS_PLUGIN))
        self.assertEqual(self.acm.jetbrains_configs(), [
            ("IntelliJIdea2025.3", os.path.join(config, "IntelliJIdea2025.3", "options", self.acm.JETBRAINS_SETTINGS))])

    @unittest.skipUnless(sys.platform.startswith("linux"), "reads /proc")
    def test_session_folder_comes_from_proc(self):
        folder = os.path.realpath(self.tmp)
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], cwd=folder)
        try:
            self.assertEqual(self.acm.session_cwds([child.pid]), {child.pid: folder})
        finally:
            child.kill()
            child.wait()
        self.assertEqual(self.acm.session_cwds([999999999]), {})

    def test_settings_folder_follows_the_system(self):
        if sys.platform.startswith("linux"):
            expected = os.path.join(self.home, ".config")
            self.assertIn("apt install tmux", self.acm.TMUX_INSTALL)
        else:
            expected = os.path.join(self.home, "Library", "Application Support")
            self.assertEqual(self.acm.TMUX_INSTALL, "brew install tmux")
        self.assertEqual((self.acm.APP_SUPPORT, self.acm.VSCODE_APP_SUPPORT), (expected, expected))
        self.assertEqual(self.acm.JETBRAINS_DIR, os.path.join(expected, "JetBrains"))



class WindowsBranches(AcmCase):
    """The Windows branches that decide something, run on any system with a fake process table."""

    def fresh_module(self, windows=True):
        loader = importlib.machinery.SourceFileLoader("acm_windows", ACM)
        spec = importlib.util.spec_from_loader("acm_windows", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        mod.WINDOWS = windows
        return mod

    def test_sessions_take_their_account_from_the_acm_run_above_them(self):
        data = self.accounts(["cl1", "cl2"])
        data["accounts"]["cx1"] = {"tool": "codex", "dir": None}
        data["order"].append("cx1")
        mod = self.fresh_module()
        # 10 is a shell. acm run 20 started claude 21 on cl2, which went through a wrapper 31 to claude 32 below acm run 30 on cl1.
        # 40 is claude started from the shell. 50 is a background poll acm started from Python. 60 is acm run 61 recorded on the
        # Claude account cl1 but running codex 62, which cannot be on that account
        procs = {10: (1, 0, "pwsh"), 20: (10, 0, "python"), 21: (20, 50, "claude"), 22: (21, 0, "node"),
                 30: (10, 0, "python"), 31: (30, 0, "cmd"), 32: (31, 70, "claude"), 33: (32, 0, "claude"),
                 40: (10, 90, "claude"), 50: (1, 0, "python3.12"), 51: (50, 5, "claude"),
                 61: (10, 0, "python"), 62: (61, 30, "codex")}
        mod.process_table = lambda: procs
        mod.run_owners = lambda: {20: "cl2", 30: "cl1", 61: "cl1"}
        got = [(x["pid"], x["account"], x["via"], x["elapsed_s"]) for x in mod.running_sessions(data, with_cwd=False)]
        self.assertEqual(got, [(62, None, "acm", 30), (21, "cl2", "acm", 50), (32, "cl1", "acm", 70), (40, None, "claude", 90)])

    def test_upgrade_goes_without_the_tray_app_only_when_the_install_chose_that(self):
        src = os.path.join(self.tmp, "src")
        os.makedirs(src)
        open(os.path.join(src, "install.ps1"), "w").close()
        mod = self.fresh_module()
        runs = []
        mod.run_attached = lambda cmd, **kw: runs.append(cmd) or subprocess.CompletedProcess(cmd, 0)
        # Installs from before the tray app existed all recorded no_app, and they get the app with the upgrade
        for inst, flags in (({"no_app": True}, []), ({"no_app": True, "app": False}, ["-NoApp"]),
                            ({"no_app": False, "app": True}, [])):
            mod.save_json(mod.INSTALL_FILE, dict(inst, source=src))
            with self.assertRaises(SystemExit) as got:
                mod.cmd_upgrade({}, ["--no-pull"])
            self.assertEqual(got.exception.code, 0)
            self.assertEqual(runs[-1][-1:], ["-NoApp"] if flags else [os.path.join(src, "install.ps1")], inst)

    def test_process_names_lose_exe_only_on_windows(self):
        self.assertEqual(self.fresh_module(True).exe_name("C:\\x\\Claude.EXE" if WINDOWS else "Claude.EXE"), "claude")
        self.assertEqual(self.fresh_module(False).exe_name("/opt/bin/claude.exe"), "claude.exe")

    def test_jetbrains_launchers_end_in_64(self):
        mod = self.fresh_module()
        mod.process_table = lambda: {1: (0, 0, "idea64"), 2: (0, 0, "explorer")}
        self.assertTrue(mod.jetbrains_running())
        mod.process_table = lambda: {2: (0, 0, "explorer")}
        self.assertFalse(mod.jetbrains_running())

    def test_features_without_windows_support_say_so(self):
        mod = self.fresh_module()
        run = mod.SetupRun("yes")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            for step in (mod.setup_tmux, mod.setup_ide, mod.setup_publisher, mod.setup_resume_hook):
                step(run)
        self.assertEqual(run.todo, [])
        self.assertIn("WSL 2", out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            mod.cmd_publisher(self.accounts(["cl1", "cl2"]), ["check"])

    def test_statusline_command_fits_git_bash_or_powershell(self):
        mod = self.fresh_module()
        mod.sys = type("S", (), {"executable": "C:\\Program Files\\Py thon\\python.exe"})
        mod.ACM_BIN = "C:\\Users\\김\\.local\\bin\\acm"
        inner = "bash 'C:/x/it''s.sh' --a \"b\""
        for bash in ("C:\\Git\\bin\\bash.exe", None):
            mod.git_bash = lambda bash=bash: bash
            bare = mod.statusline_command("")
            if bash:
                self.assertEqual(bare, "'C:/Program Files/Py thon/python.exe' -X utf8 'C:/Users/김/.local/bin/acm' statusline")
            else:
                self.assertEqual(bare, "& 'C:/Program Files/Py thon/python.exe' -X utf8 'C:/Users/김/.local/bin/acm' statusline")
            self.assertEqual(mod.statusline_parts(bare), (True, ""))
            self.assertEqual(mod.statusline_parts(mod.statusline_command(inner)), (True, inner))
            # A command written for the other shell is still recognized, so install and uninstall can tidy it
            mod.git_bash = lambda bash=bash: None if bash else "C:\\Git\\bin\\bash.exe"
            self.assertEqual(mod.statusline_parts(bare + " " + ("'x y'" if bash else "'x y'")), (True, "x y"))
            self.assertEqual(mod.statusline_parts("C:/other/statusline.sh"), (False, None))
        mod.git_bash = lambda: None
        path = os.path.join(self.home, ".claude", "settings.json")
        with open(path, "w") as f:
            json.dump({"statusLine": {"type": "command", "command": inner}}, f)
        with contextlib.redirect_stdout(io.StringIO()):
            mod.cmd_install_statusline(None, [])
            self.assertEqual(mod.read_json(path)["statusLine"]["command"], mod.statusline_command(inner))
            mod.cmd_uninstall_statusline(None, [])
        self.assertEqual(mod.read_json(path)["statusLine"]["command"], inner)

    def test_powershell_functions_call_python_directly(self):
        mod = self.fresh_module()
        mod.sys = type("S", (), {"executable": "C:\\Py\\python.exe"})
        mod.ACM_BIN = "C:\\Users\\김$x\\.local\\bin\\acm"
        text = mod.powershell_init()
        self.assertTrue(text.isascii())
        self.assertIn('& "C:\\Py\\python.exe" -X utf8 "C:\\Users\\$([char]0xae40)`$x\\.local\\bin\\acm" claude @args', text)
        self.assertIn("function global:codex", text)
        self.assertIn("'--version'", text)
        self.assertIn("'app-server'", text)
        self.assertEqual(mod.ps_dq('a"`b'), '"a`"``b"')
        # A character outside the basic plane takes two [char] codes
        self.assertEqual(mod.ps_dq("\U0001F600"), '"$([char]0xd83d)$([char]0xde00)"')

    def test_setup_adds_the_profile_lines_once_and_undo_removes_them(self):
        mod = self.fresh_module()
        profile = os.path.join(self.home, "Documents", "WindowsPowerShell", "Microsoft.PowerShell_profile.ps1")
        os.makedirs(os.path.dirname(profile))
        with open(profile, "w") as f:
            f.write("Set-Alias ll ls")
        policy = ["Restricted"]
        mod.ps_profiles = lambda: [("powershell", profile, policy[0])]
        mod.shutil = type("W", (), {"which": staticmethod(lambda name: "C:\\ps\\" + name + ".exe")})
        calls = []
        mod.run_attached = lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0)
        os.environ["PATH"] = os.pathsep.join(["/usr/bin", "/bin"])
        run = mod.SetupRun("yes")
        with contextlib.redirect_stdout(io.StringIO()):
            mod.setup_shell(run)
        self.assertEqual(run.todo, [])
        with open(profile) as f:
            text = f.read()
        self.assertTrue(text.startswith("Set-Alias ll ls\n"))
        self.assertIn(mod.PS_PATH_LINE, text)
        self.assertIn(mod.PS_FUNC_LINE, text)
        self.assertIn("Set-ExecutionPolicy -Scope CurrentUser RemoteSigned -Force", calls[0][-1])
        policy[0] = "RemoteSigned"
        run = mod.SetupRun("check")
        with contextlib.redirect_stdout(io.StringIO()):
            mod.setup_shell(run)
        self.assertEqual(run.todo, [])
        with open(profile) as f:
            self.assertEqual(f.read(), text)
        with contextlib.redirect_stdout(io.StringIO()):
            mod.setup_undo()
        with open(profile) as f:
            self.assertEqual(f.read(), "Set-Alias ll ls\n")

    def test_setup_goes_by_the_saved_policy_when_install_ran_under_bypass(self):
        mod = self.fresh_module()
        # powershell -ExecutionPolicy Bypass -File install.ps1 hands this down to acm setup and to the PowerShell it starts
        os.environ["PSExecutionPolicyPreference"] = "Bypass"
        os.environ["PSModulePath"] = "C:\\pwsh\\Modules"
        upper = lambda env: {k.upper() for k in env}
        self.assertIn("PSEXECUTIONPOLICYPREFERENCE", upper(mod.ps_env()))
        self.assertNotIn("PSMODULEPATH", upper(mod.ps_env()))
        docs = os.path.join(self.home, "Documents")
        envs = []
        def answer(cmd, **kw):
            envs.append(kw["env"])
            return subprocess.CompletedProcess(cmd, 0, f"docs={docs}\npolicy=Restricted\n", "")
        mod.subprocess = type("P", (), {"run": staticmethod(answer), "TimeoutExpired": subprocess.TimeoutExpired})
        mod.shutil = type("W", (), {"which": staticmethod(lambda name: "C:\\ps\\powershell.exe" if name == "powershell" else None)})
        mod.run_attached = lambda cmd, **kw: envs.append(kw["env"]) or subprocess.CompletedProcess(cmd, 0)
        os.environ["PATH"] = os.pathsep.join(["/usr/bin", "/bin"])
        run = mod.SetupRun("yes")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            mod.setup_shell(run)
        self.assertEqual(run.todo, [])
        self.assertIn("execution policy to RemoteSigned", out.getvalue())
        self.assertTrue(os.path.exists(os.path.join(docs, "WindowsPowerShell", "Microsoft.PowerShell_profile.ps1")))
        # One PowerShell told the policy and one changed it, both without the Bypass
        self.assertEqual(len(envs), 2)
        for env in envs:
            self.assertFalse({"PSEXECUTIONPOLICYPREFERENCE", "PSMODULEPATH"} & upper(env))

    def test_git_bash_is_found_from_the_git_that_git_bash_runs(self):
        mod = self.fresh_module()
        root = os.path.join(self.home, "tools", "Git")
        bash = os.path.join(root, "bin", "bash.exe")
        os.makedirs(os.path.dirname(bash))
        with open(bash, "w"):
            pass
        for key in ("CLAUDE_CODE_GIT_BASH_PATH", "ProgramFiles", "ProgramFiles(x86)"):
            os.environ.pop(key, None)
        # A Windows shell finds cmd\git.exe. A command Git Bash runs finds the copy in ucrt64\bin or mingw64\bin first
        for sub in (("cmd",), ("ucrt64", "bin"), ("mingw64", "bin")):
            git = os.path.join(root, *sub, "git.exe")
            mod.shutil = type("W", (), {"which": staticmethod(lambda name, git=git: git)})
            self.assertEqual(mod.git_bash(), bash, git)
        mod.shutil = type("W", (), {"which": staticmethod(lambda name: None)})
        self.assertIsNone(mod.git_bash())

    def test_file_lock_makes_the_other_run_wait(self):
        path = os.path.join(self.home, "lock")
        got = []
        def other():
            with self.acm.file_lock(path):
                got.append(time.time())
        with self.acm.file_lock(path):
            t = threading.Thread(target=other)
            t.start()
            time.sleep(0.3)
            released = time.time()
            self.assertEqual(got, [])
        t.join(5)
        self.assertEqual(len(got), 1)
        self.assertGreaterEqual(got[0], released)


@unittest.skipUnless(WINDOWS, "native Windows only")
class NativeWindows(AcmCase):
    """Calls into Windows itself: junctions, the kernel32 process snapshot, and running a command in acm's place."""

    def test_folder_links_are_junctions(self):
        src = os.path.join(self.home, "real")
        os.makedirs(os.path.join(src, "inside"))
        dst = os.path.join(self.home, "link")
        self.acm.make_link(src, dst)
        self.assertTrue(self.acm.is_link(dst))
        self.assertTrue(self.acm.same_path(self.acm.read_link(dst), src))
        self.assertTrue(os.path.isdir(os.path.join(dst, "inside")))
        os.rmdir(dst)
        self.assertTrue(os.path.isdir(os.path.join(src, "inside")))

    def test_account_folder_links_folders_and_reports_files_it_cannot_link(self):
        self.accounts(["cl1", "cl2"])
        shared = os.path.join(self.home, ".claude")
        os.makedirs(os.path.join(shared, "commands"))
        with open(os.path.join(shared, "settings.json"), "w") as f:
            f.write("{}")
        cl2 = {"dir": os.path.join(self.home, ".claude-cl2")}
        problems = self.acm.sync_links("cl2", cl2)
        self.assertTrue(self.acm.is_link(os.path.join(cl2["dir"], "commands")))
        # A file link needs Developer Mode or an admin shell. Without it, the problem says so instead of stopping acm
        settings = os.path.join(cl2["dir"], "settings.json")
        if os.path.lexists(settings):
            self.assertTrue(os.path.islink(settings))
            self.assertEqual(problems, [])
        else:
            self.assertTrue(any("Developer Mode" in p for p in problems), problems)
        self.assertEqual(self.acm.sync_links("cl2", cl2), problems)

    def test_process_snapshot_sees_a_child(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            procs = self.acm.process_table()
            self.assertEqual(procs[child.pid][0], os.getpid())
            self.assertTrue(procs[child.pid][2].startswith("python"))
            self.assertTrue(self.acm.pid_alive(child.pid))
            started = self.acm.win_process_start(child.pid)
            self.assertLess(abs(time.time() - started), 60)
        finally:
            child.kill()
            child.wait()
        self.assertFalse(self.acm.pid_alive(child.pid))
        self.assertIsNone(self.acm.win_process_start(child.pid))

    def test_become_runs_the_command_and_exits_with_its_code(self):
        with self.assertRaises(SystemExit) as got:
            self.acm.become(sys.executable, [sys.executable, "-c", "import sys; sys.exit(3)"])
        self.assertEqual(got.exception.code, 3)
        with self.assertRaises(FileNotFoundError):
            self.acm.become("acm-no-such-command", ["acm-no-such-command"], {"PATH": self.home})

    def test_stop_group_ends_the_whole_tree(self):
        code = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); time.sleep(30)"
        p = subprocess.Popen([sys.executable, "-c", code], **self.acm.BACKGROUND)
        for _ in range(50):
            kids = [pid for pid, (ppid, _, _) in self.acm.process_table().items() if ppid == p.pid]
            if kids:
                break
            time.sleep(0.1)
        self.assertTrue(kids)
        self.acm.stop_group(p)
        self.assertIsNotNone(p.returncode)
        time.sleep(0.5)
        self.assertFalse(self.acm.pid_alive(kids[0]))

    def test_main_runs_again_in_utf8_mode(self):
        out = subprocess.run([sys.executable, ACM, "help"], capture_output=True, text=True, encoding="utf-8",
                             env=dict(os.environ, PYTHONUTF8="0"))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("acm:", out.stdout)


if __name__ == "__main__":
    unittest.main()
