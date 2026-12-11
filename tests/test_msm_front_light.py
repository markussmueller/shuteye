"""shuteye (msm-front-light inside): the model table, the source list and the reference build, levels and the night
window, the root helper's argument handling, request parsing, caller and key checks, and the CLI end to end: the
trial (interrupted, mismatched), restore, confirm, the watcher's stop, version checks, install guards and the
install record, the watcher's LaunchAgent, the uninstall order and the root scripts' steps in a sandbox. Everything runs against fake_smc.c; nothing writes the real controller and nothing is
installed. The end-to-end classes need a Mac listed in models.inc (the fake reader takes the model from hw.model);
elsewhere, CI included, they are skipped and the rest runs."""
import contextlib
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT
CLI = SRC / "msm-front-light"

# Every file sources.sha256 must list: what build.sh reads and both scripts root runs. A new source file is a review.
LISTED = {"build.sh", "fake_smc.c", "helper.c", "install-helper.sh", "models.h", "models.inc", "read.c", "smc.c",
          "smc.h", "smc_text.c", "uninstall-helper.sh", "version.h"}

# The reviewed table. Changing models.inc means changing this line too, on purpose: a new key is a review.
REVIEWED = {"Mac17,14": ("LS0C", 0xc4, "LS0P"), "Mac16,10": ("LS0C", 0xc4, "LS0P")}

FAKE_KEYS = """LS0C ui16 2 c4 ffff
LS0P ui16 2 80 434f
LS0S ui16 2 c4 4f43
LS1C ui16 2 c4 ffff
LSLN ui16 2 c0 ffff
LSLF ui16 2 c0 0000
LSSB hex_ 2 50 0000
"""


def load_cli(env=None):
    """The CLI as a module; with env, a separate copy whose paths come from that environment."""
    loader = importlib.machinery.SourceFileLoader("msm_front_light", str(CLI))
    spec = importlib.util.spec_from_loader("msm_front_light", loader)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(os.environ, env or {}):
        loader.exec_module(module)
    return module


fl = load_cli()


class Build:
    """Builds the C programs once into a temporary folder, removed when the tests end."""
    out = None

    @classmethod
    def get(cls):
        if cls.out is None:
            cls.out = Path(tempfile.mkdtemp(prefix="msm-front-light-test-"))
            subprocess.run([str(SRC / "build.sh"), str(cls.out)], check=True, capture_output=True,
                           env=fl.build_environment())  # the toolchain install uses, not one DEVELOPER_DIR picks
        return cls.out


def tearDownModule():
    if Build.out:
        shutil.rmtree(Build.out, ignore_errors=True)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class CodeOwners(unittest.TestCase):
    def test_everything_that_decides_what_root_runs_needs_the_maintainers_review(self):
        """Not only the listed sources: the command line picks the script root runs, its arguments and the build's
        environment, and makes every check; the tests and CI are what would notice a change to it. GitHub applies
        the last pattern that matches, so a later line could take a path away; this follows the same rule."""
        rules = []
        for line in (SRC / ".github" / "CODEOWNERS").read_text().splitlines():
            if line.strip() and not line.startswith("#"):
                pattern, *owners = line.split()
                rules.append((pattern, owners))

        def matches(pattern, path):
            if pattern == "*":
                return True
            if pattern.endswith("/"):
                return f"/{path}".startswith(pattern)
            return f"/{path}" == pattern

        listed, _ = fl.read_sources(SRC / "sources.sha256")
        decide = [*listed, "sources.sha256", "helper.sha256", "msm-front-light", "shuteye", "a-new-module.py",
                  "tests/test_msm_front_light.py", ".github/workflows/test.yml", ".github/CODEOWNERS"]
        self.assertTrue(all(pattern == "*" or pattern.startswith("/") for pattern, _ in rules), rules)
        for path in decide:
            owners = [o for p, o in rules if matches(p, path)]
            self.assertEqual(owners[-1:], [["@markussmueller"]], f"{path} has no code owner")


class Table(unittest.TestCase):
    def test_table_is_the_reviewed_one(self):
        table = fl.load_table()
        self.assertEqual({m: (r["key"], r["attr"], r["applied"]) for m, r in table.items()}, REVIEWED)

    def test_every_entry_is_well_formed(self):
        for model, row in fl.load_table().items():
            self.assertRegex(model, r"^Mac\d+,\d+$")
            self.assertRegex(row["key"], r"^[A-Za-z0-9]{4}$")
            self.assertEqual((row["type"], row["size"], row["max"]), ("ui16", 2, 255))

    def test_a_malformed_or_repeated_line_is_rejected(self):
        good = '{"Mac17,14", "x", "LS0C", "ui16", 2, 0xc4, 255, "LS0P"},\n'
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "models.inc"
            for text in (good + good, good.replace("LS0C", "LS0"), good.replace(" 0xc4,", ""),
                         good.replace('"LS0P"', '"LS0"')):
                bad.write_text(text)
                with self.assertRaises(ValueError, msg=text):
                    fl.load_table(bad)

    def test_the_compiled_table_matches_the_file(self):
        out = subprocess.run([str(Build.get() / "msm-front-light-read"), "model"], capture_output=True, text=True)
        data = json.loads(out.stdout)
        row = fl.load_table().get(data["model"])
        if row is None:
            self.assertEqual((out.returncode, data["supported"]), (3, False))
        else:
            for field in ("key", "type", "size", "attr", "max"):
                self.assertEqual(data[field], row[field], field)
            self.assertEqual(data["applied_key"], row["applied"])
            self.assertEqual(data["version"], fl.VERSION)

    def test_the_reader_has_no_write_path(self):
        symbols = subprocess.run(["nm", str(Build.get() / "msm-front-light-read")], capture_output=True, text=True)
        self.assertNotIn("smc_write", symbols.stdout)
        helper = subprocess.run(["nm", str(Build.get() / "msm-front-light-helper")], capture_output=True, text=True)
        self.assertIn("smc_write", helper.stdout)
        self.assertNotIn("smc_key_at", helper.stdout, "the helper carries no key enumeration")

    def test_the_reference_build_is_this_build(self):
        """The build is deterministic: with the reference toolchain, helper.sha256 names exactly what build.sh makes
        from these sources. A change to any C file fails here until helper.sha256 (and version.h) are updated."""
        built = sha256(Build.get() / "msm-front-light-helper")
        reference = fl.reference_toolchain(SRC / "helper.sha256")
        self.assertTrue(reference, "helper.sha256 names the toolchain of the reference build")
        if fl.toolchain() != reference:
            self.skipTest(f"the reference was built with {reference}; this is {fl.toolchain()}, which builds {built}")
        self.assertEqual(built, fl.read_pin(SRC / "helper.sha256"))

    def test_the_source_list_is_this_checkout(self):
        """sources.sha256 lists exactly the files the build reads and the root scripts, with their current hashes.
        A change to any of them fails here until the list is updated, on purpose: that is the review."""
        listed, digest = fl.read_sources(SRC / "sources.sha256")
        self.assertEqual(digest, sha256(SRC / "sources.sha256"))
        self.assertEqual(set(listed), LISTED)
        self.assertEqual(listed, {name: sha256(SRC / name) for name in LISTED})
        on_disk = {p.name for p in SRC.iterdir() if p.suffix in (".c", ".h", ".inc") or p.name.endswith("-helper.sh")}
        self.assertEqual(on_disk - set(listed), set(), "every C file, header and root script is listed")
        check = subprocess.run(["shasum", "-a", "256", "-c", "sources.sha256"], cwd=SRC, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_the_compiler_searches_only_the_sdk(self):
        """Plain `xcrun clang` adds /usr/local/include and /usr/local/lib, outside the SDK, where any header or
        library there could end up in the helper; build.sh names the SDK so neither is searched."""
        cc = re.search(r'^cc="([^"]+)"$', (SRC / "build.sh").read_text(), re.M).group(1).split()
        plan = subprocess.run([*cc, "-###", "-x", "c", "-", "-o", "/dev/null"], input="", capture_output=True,
                              text=True, env=fl.build_environment())
        self.assertEqual(plan.returncode, 0, plan.stderr)
        arguments = plan.stderr.replace('"', "").split()
        self.assertNotIn("-I/usr/local/include", arguments)
        self.assertNotIn("-L/usr/local/lib", arguments)
        self.assertIn("-isysroot", arguments)


class Levels(unittest.TestCase):
    def test_percent_to_level(self):
        self.assertEqual(fl.percent_to_level(0), 0)
        self.assertEqual(fl.percent_to_level(1), 1)
        self.assertEqual(fl.percent_to_level(30), 23)
        self.assertEqual(fl.percent_to_level(50), 64)
        self.assertEqual(fl.percent_to_level(100), 255)
        for bad in (-1, 101, 1000):
            with self.assertRaises(fl.Refused):
                fl.percent_to_level(bad)

    def test_levels_rise_with_the_percentage_and_round_trip(self):
        levels = [fl.percent_to_level(p) for p in range(101)]
        self.assertEqual(levels, sorted(levels))
        for percent in range(10, 101):  # below 10 % the squared curve sits on levels 1 to 3
            self.assertLessEqual(abs(fl.level_to_percent(fl.percent_to_level(percent)) - percent), 2)

    def test_night_window_across_midnight(self):
        night = {"enabled": True, "from": "20:00", "to": "07:00"}
        clock = fl.parse_clock
        self.assertTrue(fl.in_night(night, clock("20:00")))
        self.assertTrue(fl.in_night(night, clock("23:59")))
        self.assertTrue(fl.in_night(night, clock("00:00")))
        self.assertTrue(fl.in_night(night, clock("06:59")))
        self.assertFalse(fl.in_night(night, clock("07:00")))
        self.assertFalse(fl.in_night(night, clock("19:59")))
        self.assertFalse(fl.in_night(dict(night, enabled=False), clock("23:00")))
        self.assertTrue(fl.in_night({"enabled": True, "from": "13:00", "to": "14:00"}, clock("13:30")))

    def test_wanted_level(self):
        state = {"mode": "dim", "dim": 50, "night": {"enabled": True, "from": "20:00", "to": "07:00"}}
        self.assertEqual(fl.wanted_level(state, fl.parse_clock("12:00")), 64)
        self.assertEqual(fl.wanted_level(state, fl.parse_clock("22:00")), 0)
        self.assertEqual(fl.wanted_level(dict(state, mode="on"), fl.parse_clock("12:00")), 255)
        self.assertEqual(fl.wanted_level(dict(state, mode="off"), fl.parse_clock("12:00")), 0)

    def test_bad_clock(self):
        for bad in ("24:00", "7", "07:60", "", None):
            with self.assertRaises(fl.Refused):
                fl.parse_clock(bad)


THIS_MODEL = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.model"], capture_output=True, text=True).stdout.strip()


class FakeMac(unittest.TestCase):
    """A fake controller file, a fake-backed helper on a temporary socket, and the CLI pointed at both."""

    def setUp(self):
        self.build = Build.get()
        self.tmp = Path(tempfile.mkdtemp(prefix="mfl-", dir="/tmp"))  # short: a socket path has a length limit
        self.smc = self.tmp / "smc"
        self.smc.write_text(FAKE_KEYS)
        self.sock = self.tmp / "s"
        self.helpers = []
        fake_helper = self.build / "test" / "helper-fake"
        pin = self.tmp / "pin"
        pin.write_text(f"{sha256(fake_helper)}  msm-front-light-helper\n")
        self.env = dict(os.environ, MSM_FAKE_SMC=str(self.smc), MSM_FRONT_LIGHT_SOCKET=str(self.sock),
                        MSM_FRONT_LIGHT_READER=str(self.build / "test" / "read-fake"),
                        MSM_FRONT_LIGHT_HELPER_BIN=str(fake_helper), MSM_FRONT_LIGHT_PIN=str(pin),
                        MSM_FRONT_LIGHT_STATE_DIR=str(self.tmp / "state"), MSM_FRONT_LIGHT_LOG=str(self.tmp / "log"),
                        MSM_FRONT_LIGHT_TRIAL_HOLD="0", MSM_FRONT_LIGHT_NOW="12:00", MSM_FRONT_LIGHT_SETTLE="0.5",
                        MSM_FRONT_LIGHT_LAUNCH_AGENTS=str(self.tmp / "agents"))

    def tearDown(self):
        self.stop_helpers()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def stop_helpers(self):
        for process in self.helpers:
            process.kill()
            process.wait()
            process.stdout.close()
            process.stderr.close()
        self.helpers = []

    def start_helper(self, uid=None, model="Mac17,14", **env):
        """A fresh fake helper; env adds variables such as MSM_FAKE_SMC_FREEZE_AFTER for this helper only."""
        self.stop_helpers()
        if self.sock.exists():
            self.sock.unlink()
        process = subprocess.Popen(
            [str(self.build / "test" / "helper-fake"), "--allow-uid", str(uid or os.getuid()),
             "--test-socket", str(self.sock), "--test-model", model],
            env=dict(self.env, **env), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.helpers.append(process)
        for _ in range(100):
            if self.sock.exists():
                return process
            time.sleep(0.02)
        self.fail(f"helper did not start: {process.stderr.read() if process.poll() is not None else ''}")

    def ask(self, *parts, pause=0.0) -> str:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect(str(self.sock))
            for part in parts:
                s.sendall(part)
                time.sleep(pause)
            return s.recv(128).decode()

    def value(self, key="LS0C"):
        for line in self.smc.read_text().splitlines():
            name, _, _, _, value = line.split()
            if name == key:
                return value
        return None

    def set_value(self, raw, key="LS0C"):
        """In one step (write, then rename), so a reader running at the same time never sees half a file."""
        text = re.sub(rf"^({key} \S+ \S+ \S+) \S+$", rf"\g<1> {raw}", self.smc.read_text(), flags=re.M)
        part = self.smc.with_name("smc.part")
        part.write_text(text)
        os.replace(part, self.smc)

    def writes(self):
        path = Path(str(self.smc) + ".writes")
        return path.read_text().splitlines() if path.exists() else []

    def cli(self, *args):
        return subprocess.run([str(CLI), *args], env=self.env, capture_output=True, text=True, timeout=60)

    def state(self):
        path = self.tmp / "state" / "state.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def status(self):
        return json.loads(self.cli("status", "--json").stdout)

    def trial_and_confirm(self):
        trial = self.cli("trial")
        self.assertEqual(trial.returncode, 0, trial.stderr)
        self.assertEqual(self.cli("confirm").returncode, 0)


class HelperArguments(FakeMac):
    def run_helper(self, *args, binary=None):
        return subprocess.run([str(binary or self.build / "test" / "helper-fake"), *args], env=self.env,
                              capture_output=True, text=True, timeout=10)

    def test_usage_errors(self):
        for args in ([], ["--allow-uid"], ["--allow-uid", "0"], ["--allow-uid", "abc"], ["--allow-uid", "-5"],
                     ["--allow-uid", "501x"], ["--allow-uid", "501", "--key", "LS1C"], ["LS0C"]):
            self.assertEqual(self.run_helper(*args).returncode, 2, args)

    def test_installed_build_has_no_test_switches(self):
        production = self.build / "msm-front-light-helper"
        result = self.run_helper("--allow-uid", "501", "--test-socket", str(self.sock), binary=production)
        self.assertEqual(result.returncode, 2)
        result = self.run_helper("--allow-uid", "501", "--test-model", "Mac17,14", binary=production)
        self.assertEqual(result.returncode, 2)

    def test_unknown_model_answers_err_so_launchd_does_not_loop(self):
        process = self.start_helper(model="MacBookPro18,1")
        self.assertEqual(self.ask(b"set 0\n"), f"err this Mac is not in the table key=???? v={fl.VERSION}\n")
        self.assertEqual(self.ask(b"get\n"), f"err this Mac is not in the table key=???? v={fl.VERSION}\n")
        self.assertEqual(process.wait(timeout=10), 3)
        self.assertIn(b"not in the table", process.stderr.read())
        self.assertEqual(self.writes(), [])


class HelperProtocol(FakeMac):
    def ok(self, raw):
        return f"ok {raw} key=LS0C v={fl.VERSION}\n"

    def test_get_and_set(self):
        self.start_helper()
        self.assertEqual(self.ask(b"get\n"), self.ok("ffff"))
        self.assertEqual(self.ask(b"set 0\n"), self.ok("0000"))
        self.assertEqual(self.value(), "0000")
        self.assertEqual(self.ask(b"set 64\n"), self.ok("4040"))
        self.assertEqual(self.ask(b"set 255\n"), self.ok("ffff"))
        self.assertEqual(self.writes(), ["LS0C 0000", "LS0C 4040", "LS0C ffff"])

    def test_same_value_is_not_written_again(self):
        self.start_helper()
        self.assertEqual(self.ask(b"set 255\n"), self.ok("ffff"))
        self.assertEqual(self.writes(), [])

    def test_everything_else_is_refused_and_nothing_is_written(self):
        self.start_helper()
        bad = [b"set 256\n", b"set 01\n", b"set -1\n", b"set +1\n", b"set 1 2\n", b"set 25x\n", b"SET 1\n",
               b"set\n", b"set \n", b"set 1", b"get extra\n", b"set LS1C 0\n", b"write LS1C 00 00\n",
               b"read LSLN\n", b"set 1\nset 2\n", b"set 0\x00\n", b"set 0000000000000\n", b"x" * 64 + b"\n", b"\n"]
        for request in bad:
            self.assertEqual(self.ask(request), f"err bad request key=LS0C v={fl.VERSION}\n", request)
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.smc.read_text(), FAKE_KEYS)

    def test_one_deadline_for_the_whole_request(self):
        self.start_helper()
        self.assertEqual(self.ask(b"se", b"t 0\n", pause=0.3), self.ok("0000"))  # split but in time: fine
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:  # each piece in time, the whole too slow
            s.settimeout(5)
            s.connect(str(self.sock))
            for piece in (b"s", b"e", b"t", b" ", b"2", b"55\n"):
                try:
                    s.sendall(piece)
                except OSError:  # the helper already answered and closed
                    break
                time.sleep(0.45)
            answer = s.recv(128).decode()
        self.assertEqual(answer, f"err bad request key=LS0C v={fl.VERSION}\n")
        self.assertEqual(self.writes(), ["LS0C 0000"], "set 255 arrived after the deadline and was not written")

    def test_only_the_allowed_uid_may_call(self):
        self.start_helper(uid=os.getuid() + 1)
        self.assertEqual(self.ask(b"set 0\n"), f"err not allowed key=LS0C v={fl.VERSION}\n")
        self.assertEqual(self.ask(b"get\n"), f"err not allowed key=LS0C v={fl.VERSION}\n")
        self.assertEqual(self.writes(), [])

    def test_a_key_unlike_the_table_is_never_touched(self):
        """Type, size and the exact attribute byte (c4) must match the table before anything is read or written."""
        for line in ("LS0C flt_ 4 c4 0000803f", "LS0C hex_ 2 c4 ffff", "LS0C ui16 2 80 ffff", "LS0C ui16 2 d4 ffff",
                     "LS0C ui16 2 c0 ffff", "LS0C ui16 2 c5 ffff", "LS0C ui16 2 c6 ffff", "LS0C ui16 2 cc ffff"):
            self.smc.write_text(FAKE_KEYS.replace("LS0C ui16 2 c4 ffff", line))
            self.start_helper()
            self.assertEqual(self.ask(b"set 0\n"),
                             f"err controller key does not match the table key=LS0C v={fl.VERSION}\n", line)
            if THIS_MODEL in fl.load_table():  # the fake reader takes the model from hw.model
                reader = subprocess.run([str(self.build / "test" / "read-fake"), "get"], env=self.env,
                                        capture_output=True, text=True)
                self.assertEqual(reader.returncode, 4, line)  # the reader refuses the same key too
        self.assertEqual(self.writes(), [])

    def test_missing_key_is_refused(self):
        self.smc.write_text(FAKE_KEYS.replace("LS0C ui16 2 c4 ffff\n", ""))
        self.start_helper()
        self.assertTrue(self.ask(b"set 0\n").startswith("err "))
        self.assertEqual(self.writes(), [])

    def test_exits_when_idle(self):
        process = self.start_helper()
        self.assertEqual(process.wait(timeout=10), 0)


class FakeHelper:
    """A pretend helper on the socket that always gives one fixed answer: another version or another key."""

    def __init__(self, path, answer):
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        self.server.listen(4)
        self.answer = answer.encode()
        self.requests = []
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                self.requests.append(conn.recv(64))
                conn.sendall(self.answer)

    def close(self):
        self.server.close()


class SupportedMac(FakeMac):
    """The CLI end to end: the fake reader reports this Mac's hw.model, so it must be a model in the table."""

    def setUp(self):
        if THIS_MODEL not in fl.load_table():
            self.skipTest(f"{THIS_MODEL or 'this Mac'} is not in models.inc; the CLI end to end runs only on a listed Mac")
        super().setUp()


class CommandLine(SupportedMac):
    def test_nothing_is_written_before_confirm(self):
        self.start_helper()
        result = self.cli("off")
        self.assertEqual(result.returncode, 3)
        self.assertIn("not been confirmed", result.stderr)
        self.assertEqual(self.writes(), [])

    def test_trial_blinks_twice_restores_exactly_and_shows_the_applied_value(self):
        self.start_helper()
        result = self.cli("trial")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.writes(), ["LS0C 0000", "LS0C ffff", "LS0C 0000", "LS0C ffff"])
        self.assertEqual(self.value(), "ffff")
        self.assertEqual(len(re.findall(r"LS0C \S+  LS0P 434f", result.stdout)), 6)  # before, 4 steps, after
        self.assertIn("LS0P did not follow; only your eye counts", result.stdout)
        self.assertIn("Then: shuteye confirm", result.stdout)
        state = self.state()
        self.assertNotIn("restore", state)
        self.assertTrue(state["trial"]["Mac17,14"]["passed"])

    def test_trial_reports_when_the_applied_value_follows(self):
        self.set_value("ffff", key="LS0P")
        self.start_helper(MSM_FAKE_SMC_MIRROR="LS0CLS0P")
        result = self.cli("trial")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"off +[0-9.]+ s  LS0C 0000  LS0P 0000")
        self.assertIn("LS0P followed each step", result.stdout)

    def test_trial_waits_for_the_applied_value_and_recheck_only_reads(self):
        self.start_helper(MSM_FAKE_SMC_MIRROR="LS0CLS0P")  # LS0P starts at 434f, ends at ffff
        result = self.cli("trial")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("restore written, applied value not back yet", result.stderr)
        self.assertIn("LS0P reads ffff, not 434f, after 0.5 s", result.stderr)
        self.assertRegex(result.stdout, r"LS0P after the restore: 0\.0 s ffff \(not back to 434f\)")
        self.assertNotIn("Then: shuteye confirm", result.stdout)
        self.assertEqual(self.value(), "ffff")
        self.assertNotIn("restore", self.state())  # LS0C is back exactly: nothing to restore
        self.assertEqual(self.cli("confirm").returncode, 3)  # no confirm by eye alone
        self.assertIn("the trial waits for the applied value (shuteye trial --recheck)",
                      self.cli("doctor").stdout)
        cli = load_cli(self.env)
        cli.HELPER_PLIST = self.tmp / "helper.plist"  # as if installed, so the menu shows the waiting trial
        cli.HELPER_PLIST.touch()
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(cli.status_data(cli.load_state())["problem"],
                             "Test not settled: shuteye trial --recheck")
        writes = self.writes()
        still = self.cli("trial", "--recheck")
        self.assertEqual(still.returncode, 3)
        self.assertIn("LS0P still reads ffff, not 434f", still.stderr)
        self.set_value("434f", key="LS0P")  # the applied value comes back later
        passed = self.cli("trial", "--recheck")
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertIn("Then: shuteye confirm", passed.stdout)
        self.assertEqual(self.writes(), writes, "--recheck only reads")
        self.assertEqual(self.cli("confirm").returncode, 0)
        self.assertEqual(self.cli("trial", "--recheck").returncode, 3)  # nothing waiting any more

    def test_recheck_needs_ls0c_unchanged_and_a_waiting_trial(self):
        self.start_helper()
        nothing = self.cli("trial", "--recheck")
        self.assertEqual(nothing.returncode, 3)
        self.assertIn("is waiting for its applied value", nothing.stderr)
        self.start_helper(MSM_FAKE_SMC_MIRROR="LS0CLS0P")
        self.assertEqual(self.cli("trial").returncode, 3)
        self.set_value("434f", key="LS0P")
        self.set_value("8080")  # something changed LS0C since the trial
        moved = self.cli("trial", "--recheck")
        self.assertEqual(moved.returncode, 3)
        self.assertIn("LS0C reads 8080, not ffff as after the trial", moved.stderr)
        self.assertFalse(self.state()["trial"]["Mac17,14"]["passed"])

    def test_trial_passes_once_the_applied_value_comes_back_within_the_wait(self):
        self.start_helper(MSM_FAKE_SMC_MIRROR="LS0CLS0P")
        env = dict(self.env, MSM_FRONT_LIGHT_SETTLE="10")
        trial = subprocess.Popen([str(CLI), "trial"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True)
        deadline = time.time() + 20
        while len(self.writes()) < 4 and time.time() < deadline:  # the last blink; the restore follows at once
            time.sleep(0.02)
        time.sleep(0.6)  # the restore is written and the wait for LS0P is running
        self.set_value("434f", key="LS0P")
        out, err = trial.communicate(timeout=30)
        self.assertEqual(trial.returncode, 0, out + err)
        self.assertRegex(out, r"LS0P after the restore: 0\.0 s ffff, [0-9.]+ s 434f \(back to 434f\)")
        self.assertIn("Then: shuteye confirm", out)
        self.assertTrue(self.state()["trial"]["Mac17,14"]["passed"])

    def test_mismatched_restore_fails_and_restore_still_works(self):
        self.start_helper(MSM_FAKE_SMC_FREEZE_AFTER="3")  # the controller ignores the fourth write: stuck off
        result = self.cli("trial")
        self.assertEqual(result.returncode, 3)
        self.assertIn("not ffff as before: run `shuteye restore`", result.stderr)
        self.assertNotIn("Then: shuteye confirm", result.stdout)
        self.assertEqual(self.value(), "0000")
        self.assertEqual(self.state()["restore"]["raw"], "ffff")
        self.assertFalse(self.state()["trial"]["Mac17,14"]["passed"])
        confirm = self.cli("confirm")
        self.assertEqual(confirm.returncode, 3)
        self.assertIn("no passed trial", confirm.stderr)
        self.assertEqual(self.cli("trial").returncode, 3)  # a second trial waits for the restore
        self.start_helper()  # the controller takes writes again
        restored = self.cli("restore")
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertEqual(self.value(), "ffff")
        self.assertNotIn("restore", self.state())

    def interrupt_trial(self, sig):
        self.env["MSM_FRONT_LIGHT_TRIAL_HOLD"] = "20"
        self.start_helper()
        process = subprocess.Popen([str(CLI), "trial"], env=self.env, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        for _ in range(200):
            if self.writes():
                break
            time.sleep(0.05)
        self.assertEqual(self.value(), "0000")  # off, in its 20-second hold
        process.send_signal(sig)
        out, err = process.communicate(timeout=20)
        return process.returncode, out, err

    def check_interrupted(self, sig, name):
        code, out, err = self.interrupt_trial(sig)
        self.assertEqual(code, 3, err)
        self.assertIn(f"stopped by {name}; the light is back to ffff exactly", err)
        self.assertNotIn("Then: shuteye confirm", out)
        self.assertEqual(self.writes(), ["LS0C 0000", "LS0C ffff"])
        self.assertEqual(self.value(), "ffff")
        self.assertNotIn("restore", self.state())
        self.assertEqual(self.cli("restore").returncode, 0)  # and the restore path still works
        self.assertEqual(self.value(), "ffff")
        self.assertEqual(self.cli("confirm").returncode, 3)

    def test_sigterm_mid_trial_restores(self):
        self.check_interrupted(signal.SIGTERM, "SIGTERM")

    def test_sighup_mid_trial_restores(self):
        self.check_interrupted(signal.SIGHUP, "SIGHUP")

    def test_ctrl_c_mid_trial_restores(self):
        self.check_interrupted(signal.SIGINT, "SIGINT")

    def test_a_killed_trial_leaves_a_working_restore(self):
        code, out, err = self.interrupt_trial(signal.SIGKILL)  # no handler can run: the light stays off
        self.assertEqual(self.value(), "0000")
        self.assertEqual(self.state()["restore"]["raw"], "ffff")
        self.assertEqual(self.cli("on").returncode, 3)  # still unconfirmed
        self.assertIn("did not finish", self.cli("trial").stderr)
        self.assertEqual(self.status()["problem"], "A test did not finish: shuteye restore")
        restored = self.cli("restore")
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertIn("reads ffff again (the value recorded before the trial", restored.stdout)
        self.assertEqual(self.value(), "ffff")
        self.assertNotIn("restore", self.state())

    def test_restore_without_a_record_goes_to_full(self):
        self.set_value("1010")
        self.start_helper()
        restored = self.cli("restore")
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertIn("(full brightness)", restored.stdout)
        self.assertEqual(self.value(), "ffff")

    def test_trial_refuses_when_already_off_or_confirmed(self):
        self.set_value("0000")
        self.start_helper()
        self.assertEqual(self.cli("trial").returncode, 3)
        self.assertEqual(self.writes(), [])
        self.set_value("ffff")
        self.trial_and_confirm()
        again = self.cli("trial")
        self.assertEqual(again.returncode, 3)
        self.assertIn("already confirmed", again.stderr)

    def test_confirm_needs_a_passed_trial(self):
        self.start_helper()
        result = self.cli("confirm")
        self.assertEqual(result.returncode, 3)
        self.assertIn("no passed trial", result.stderr)

    def test_dry_run_confirm_records_nothing(self):
        self.start_helper()
        self.assertEqual(self.cli("trial").returncode, 0)
        before = self.state()
        result = self.cli("--dry-run", "confirm")
        self.assertEqual(result.returncode, 0)
        self.assertIn("(dry run) would record: Confirmed", result.stdout)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.state()["confirmed"], {})

    def test_another_helper_version_or_key_is_refused(self):
        for answer in (f"ok ffff key=LS0C v={fl.VERSION + 1}\n", f"ok ffff key=LS1C v={fl.VERSION}\n", "ok ffff\n"):
            with self.subTest(answer):
                fake = FakeHelper(self.sock, answer)
                try:
                    result = self.cli("trial")
                    self.assertEqual(result.returncode, 3)
                    self.assertIn("reinstall", result.stderr)
                    self.assertEqual([r for r in fake.requests if r != b"get\n"], [])  # it never sent a set
                finally:
                    fake.close()
                    self.sock.unlink()
        self.assertEqual(self.writes(), [])

    def test_restore_tolerates_another_version_but_never_another_key(self):
        cases = ((f"ok ffff key=LS1C v={fl.VERSION}\n", 3), (f"ok ffff key=LS0C v={fl.VERSION + 1}\n", 0))
        for answer, code in cases:
            with self.subTest(answer):
                fake = FakeHelper(self.sock, answer)
                try:
                    result = self.cli("restore")
                    self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                    sets = [r for r in fake.requests if r != b"get\n"]
                    if code:
                        self.assertIn("is for key LS1C, this tool for key LS0C", result.stderr)
                        self.assertEqual(sets, [], "nothing asked of a helper for another key")
                    else:
                        self.assertIn(f"note: the root helper is version {fl.VERSION + 1}", result.stdout)
                        self.assertEqual(sets, [b"set 255\n"])
                finally:
                    fake.close()
                    self.sock.unlink()

    def test_a_helper_other_than_the_reference_build_without_a_record_is_refused(self):
        self.start_helper()
        Path(self.env["MSM_FRONT_LIGHT_PIN"]).write_text("0" * 64 + "  msm-front-light-helper\n")
        result = self.cli("trial")
        self.assertEqual(result.returncode, 3)
        self.assertIn("is not the reference build (0000000000000000) and has no install record", result.stderr)
        self.assertEqual(self.writes(), [])

    def test_an_older_reader_is_refused(self):
        old_reader = self.tmp / "reader"
        old_reader.write_text('#!/bin/sh\necho \'{"model":"Mac17,14","supported":true,"name":"x","key":"LS0C",'
                              '"type":"ui16","size":2,"attr":196,"max":255,"applied_key":"LS0P","version":1}\'\n')
        old_reader.chmod(0o755)
        self.env["MSM_FRONT_LIGHT_READER"] = str(old_reader)
        self.start_helper()
        result = self.cli("trial")
        self.assertEqual(result.returncode, 3)
        self.assertIn("is not this tool's (version", result.stderr)
        self.assertEqual(self.status()["problem"], "Reader out of date, reinstall needed")
        self.assertEqual(self.writes(), [])

    def test_modes_end_to_end(self):
        self.start_helper()
        self.trial_and_confirm()
        self.assertEqual(self.cli("off").returncode, 0)
        self.assertEqual(self.value(), "0000")
        self.assertEqual(self.cli("dim", "50").returncode, 0)
        self.assertEqual(self.value(), "4040")
        self.assertEqual(self.cli("dim").returncode, 0)  # the saved dim level again, already set: no write
        self.assertEqual(self.cli("on").returncode, 0)
        self.assertEqual(self.value(), "ffff")
        self.assertEqual(self.writes()[4:], ["LS0C 0000", "LS0C 4040", "LS0C ffff"])
        for other, raw in (("LS1C", "ffff"), ("LSLN", "ffff"), ("LSLF", "0000"), ("LS0P", "434f"), ("LS0S", "4f43")):
            self.assertEqual(self.value(other), raw)
        self.assertEqual({line.split()[0] for line in self.writes()}, {"LS0C"})

    def test_dim_range(self):
        self.start_helper()
        self.trial_and_confirm()
        for bad in ("0", "101", "-3", "x"):
            self.assertNotEqual(self.cli("dim", bad).returncode, 0, bad)
        self.assertEqual(len(self.writes()), 4)

    def test_night_rule_and_apply(self):
        self.start_helper()
        self.trial_and_confirm()
        self.env["MSM_FRONT_LIGHT_NOW"] = "21:30"
        self.assertEqual(self.cli("night", "on").returncode, 0)
        self.assertEqual(self.value(), "0000")
        self.env["MSM_FRONT_LIGHT_NOW"] = "07:00"
        self.assertEqual(self.cli("apply").returncode, 0)
        self.assertEqual(self.value(), "ffff")
        self.assertEqual(self.cli("apply").returncode, 0)  # already right: no write
        self.assertEqual(self.writes()[4:], ["LS0C 0000", "LS0C ffff"])
        status = self.status()
        self.assertEqual((status["night"]["enabled"], status["night_now"], status["level"]), (True, False, 255))

    def test_watch_once_brings_a_reset_light_back(self):
        self.start_helper()
        self.trial_and_confirm()
        self.cli("off")
        self.set_value("ffff")  # «after a wake»
        result = self.cli("watch", "--once")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.value(), "0000")
        self.assertIsNone(self.status()["stopped"])
        writes = self.writes()
        quiet = self.cli("watch", "--once")  # the light is right: the round is logged and writes nothing
        self.assertEqual(quiet.stdout, "watch: ok\n")
        self.assertEqual(self.writes(), writes)
        self.assertTrue((self.tmp / "log").read_text().rstrip().endswith("watch: ok"))

    def test_watch_stops_after_three_rounds_in_a_row_that_needed_a_write(self):
        self.start_helper()
        self.trial_and_confirm()
        self.cli("off")
        for _ in range(3):
            self.set_value("ffff")  # something resets it every round
            self.cli("watch", "--once")
        writes = len(self.writes())
        self.set_value("ffff")
        self.cli("watch", "--once")
        self.assertEqual(len(self.writes()), writes, "a stopped watcher writes nothing")
        self.assertEqual(self.value(), "ffff")
        self.assertEqual(self.status()["stopped"], "Stopped: the Mac keeps resetting it")
        self.assertIn("watcher stopped writing", self.cli("doctor").stdout)
        self.assertEqual(self.cli("off").returncode, 0)  # choosing a setting lets it write again
        self.assertEqual(self.value(), "0000")
        self.assertIsNone(self.status()["stopped"])

    def test_a_watch_round_that_is_right_resets_the_count(self):
        self.start_helper()
        self.trial_and_confirm()
        self.cli("off")
        for _ in range(4):
            self.set_value("ffff")
            self.cli("watch", "--once")
            self.cli("watch", "--once")  # right now: the count starts again
        self.assertIsNone(self.status()["stopped"])

    def test_a_failing_write_counts_toward_the_stop(self):
        self.start_helper()
        self.trial_and_confirm()
        self.cli("off")
        self.stop_helpers()
        self.sock.unlink()
        fake = FakeHelper(self.sock, f"err write failed key=LS0C v={fl.VERSION}\n")
        try:
            self.set_value("ffff")  # the light differs from the setting, and the write is refused
            self.cli("watch", "--once")
            self.assertIsNone(self.status()["stopped"])
            self.assertIn("the watcher's last write failed (1 of 3 before it stops)", self.cli("status").stdout)
            self.assertIn("the last write failed: the root helper refused: write failed", self.cli("doctor").stdout)
            for _ in range(2):
                self.cli("watch", "--once")
            self.assertEqual(self.status()["stopped"], "Stopped: the write keeps failing")
            self.assertIn("watcher stopped writing", self.cli("doctor").stdout)
            self.assertIn("Stopped: the write keeps failing", self.cli("status").stdout)
            asked = len(fake.requests)
            self.cli("watch", "--once")
            self.assertEqual(len(fake.requests), asked, "a stopped watcher asks the helper nothing")
        finally:
            fake.close()

    def test_watch_stops_at_once_when_the_light_reads_back_wrong(self):
        self.start_helper()
        self.trial_and_confirm()
        state = self.state()
        state["mode"] = "off"
        (self.tmp / "state" / "state.json").write_text(json.dumps(state))
        self.start_helper(MSM_FAKE_SMC_FREEZE_AFTER="4")  # from now on the controller keeps its value
        self.cli("watch", "--once")
        self.assertEqual(self.status()["stopped"], "Stopped: the light did not take it")
        self.cli("watch", "--once")
        self.assertEqual(len(self.writes()), 5, "one write, then nothing more")

    def test_dry_run_end_to_end_writes_nothing(self):
        self.start_helper()
        self.trial_and_confirm()
        before = (self.tmp / "state" / "state.json").read_text()
        writes = self.writes()
        for args in (["--dry-run", "off"], ["dim", "40", "--dry-run"], ["--dry-run", "night", "on"],
                     ["--dry-run", "apply"], ["--dry-run", "restore"], ["--dry-run", "confirm", "--remove"],
                     ["--dry-run", "uninstall"]):
            result = self.cli(*args)
            self.assertEqual(result.returncode, 0, (args, result.stderr))
        self.assertIn("would set the front light to level 0 (0000)", self.cli("--dry-run", "off").stdout)
        self.assertEqual(self.writes(), writes)
        self.assertEqual(self.value(), "ffff")
        self.assertEqual((self.tmp / "state" / "state.json").read_text(), before)

    def test_dry_run_trial_writes_nothing(self):
        self.start_helper()
        result = self.cli("--dry-run", "trial")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("then write 0000, ffff, 0000, ffff", result.stdout)
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.state(), {})

    def test_unknown_mac_is_refused_without_contacting_the_helper(self):
        fake_reader = self.tmp / "reader"
        fake_reader.write_text('#!/bin/sh\necho \'{"model":"MacBookPro18,1","supported":false}\'\nexit 3\n')
        fake_reader.chmod(0o755)
        self.env["MSM_FRONT_LIGHT_READER"] = str(fake_reader)
        self.start_helper()
        for args in (["off"], ["trial"], ["confirm"], ["dim", "20"], ["restore"]):
            result = self.cli(*args)
            self.assertEqual(result.returncode, 3, args)
            self.assertIn("not in the model table", result.stderr)
        self.assertEqual(self.writes(), [])
        self.assertFalse(self.status()["supported"])

    def test_helper_missing_is_a_clear_refusal(self):
        result = self.cli("restore")
        self.assertEqual(result.returncode, 3)
        self.assertIn("root helper is not installed", result.stderr)


class RecordDecisions(unittest.TestCase):
    """What doctor and every write decide from the installed helper, its install record and the reference build.
    Needs no listed Mac, so it runs on GitHub's runner too."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="msm-front-light-record-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.installed = self.tmp / "helper"
        self.installed.write_bytes(b"a helper")
        self.record = self.tmp / "helper.sha256"
        self.pin = self.tmp / "pin"
        self.reference(sha256(self.installed))

    def reference(self, digest):
        self.pin.write_text(f"{digest}  msm-front-light-helper\n")

    def recorded(self, helper=None, sources=None):
        self.record.write_text(f"{helper or sha256(self.installed)}  msm-front-light-helper\n"
                               f"{sources or sha256(SRC / 'sources.sha256')}  sources.sha256\n")

    def decide(self):
        cli = load_cli({"MSM_FRONT_LIGHT_HELPER_BIN": str(self.installed), "MSM_FRONT_LIGHT_HELPER_RECORD":
                        str(self.record), "MSM_FRONT_LIGHT_PIN": str(self.pin)})
        return cli.installed_helper()

    def test_an_install_from_before_records_passes_only_as_the_reference_build(self):
        self.assertEqual(self.decide(), (None, f"the installed helper is the reference build "
                                               f"({sha256(self.installed)[:16]}), installed before installs were recorded"))
        self.reference("0" * 64)
        problem, _ = self.decide()
        self.assertIn("is not the reference build (0000000000000000) and has no install record", problem)

    def test_a_recorded_helper_passes_whichever_compiler_built_it(self):
        self.recorded()
        self.assertEqual(self.decide()[0], None)
        self.reference("0" * 64)
        problem, what = self.decide()
        self.assertIsNone(problem)
        self.assertIn("built on this Mac from the checked sources; the reference build is 0000000000000000", what)

    def test_a_helper_replaced_after_the_install_fails(self):
        self.recorded(helper="1" * 64)
        problem, _ = self.decide()
        self.assertIn("is not the one its install recorded (1111111111111111); it was replaced after the install",
                      problem)

    def test_a_helper_from_older_sources_fails_until_reinstalled(self):
        """After an update that changes sources.sha256 the recorded helper is still intact, but not this code's."""
        self.recorded(sources="2" * 64)
        problem, _ = self.decide()
        self.assertIn("was built from other sources than", problem)
        self.assertIn("sources.sha256 changed since the install", problem)

    def test_a_record_that_is_not_a_plain_record_fails_and_never_counts_as_missing(self):
        for make, why in ((lambda: self.record.symlink_to(self.tmp / "nowhere"), "cannot read the install record"),
                          (lambda: self.record.symlink_to(self.pin), "cannot read the install record"),
                          (lambda: self.record.write_bytes(b"\xff\xfe" * 40), "is not an install record"),
                          (lambda: self.record.write_text(f"{sha256(self.installed)}  msm-front-light-helper\n"),
                           "is not an install record"),
                          (lambda: self.record.mkdir(), "is not an install record"),
                          (lambda: os.mkfifo(self.record), "is not an install record")):
            with self.subTest(why=why):
                make()
                problem, _ = self.decide()
                self.assertIsNotNone(problem)
                self.assertIn(why, problem)
                if self.record.is_dir() and not self.record.is_symlink():
                    self.record.rmdir()
                else:
                    self.record.unlink()


class InstallRecord(SupportedMac):
    """The installed helper is checked against the hash its install recorded; an install from before records were
    kept is valid when it is the reference build. The helper file here is a copy that is only hashed, never run."""

    def setUp(self):
        super().setUp()
        self.installed = self.tmp / "helper-bin"
        shutil.copyfile(self.build / "test" / "helper-fake", self.installed)
        self.record = self.tmp / "helper-bin.sha256"
        self.env.update(MSM_FRONT_LIGHT_HELPER_BIN=str(self.installed), MSM_FRONT_LIGHT_HELPER_RECORD=str(self.record))

    def record_as_installed(self, digest=None):
        self.record.write_text(f"{digest or sha256(self.installed)}  msm-front-light-helper\n"
                               f"{sha256(SRC / 'sources.sha256')}  sources.sha256\n")

    def doctor_row(self, with_output=False, job=None):
        """doctor's line about the installed helper, with the helper job file standing in for an installed one."""
        cli = load_cli(self.env)
        cli.HELPER_PLIST = self.tmp / "helper.plist"
        cli.HELPER_PLIST.write_bytes(cli.helper_job(os.getuid()) if job is None else job)
        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env), contextlib.redirect_stdout(out):
            cli.main(["doctor"])
        rows = [line for line in out.getvalue().splitlines()
                if any(text in line for text in ("the installed helper", "no helper", "install record"))]
        self.assertEqual(len(rows), 1, out.getvalue())
        return (rows[0], out.getvalue()) if with_output else rows[0]

    def test_an_install_from_before_records_that_is_the_reference_build_passes(self):
        self.assertFalse(self.record.exists())
        row = self.doctor_row()
        self.assertTrue(row.startswith("ok"), row)
        self.assertIn(f"is the reference build ({sha256(self.installed)[:16]}), installed before installs were recorded",
                      row)
        self.start_helper()
        self.trial_and_confirm()
        self.assertEqual(self.cli("off").returncode, 0)
        self.assertEqual(self.value(), "0000")

    def test_a_recorded_build_other_than_the_reference_passes(self):
        """A stranger's compiler: the pin names another build, the record names this one."""
        Path(self.env["MSM_FRONT_LIGHT_PIN"]).write_text("0" * 64 + "  msm-front-light-helper\n")
        self.record_as_installed()
        row = self.doctor_row()
        self.assertTrue(row.startswith("ok"), row)
        self.assertIn("is the one its install recorded", row)
        self.assertIn("built on this Mac from the checked sources; the reference build is 0000000000000000", row)
        self.start_helper()
        self.trial_and_confirm()
        self.assertEqual(self.cli("dim", "50").returncode, 0)
        self.assertEqual(self.value(), "4040")

    def test_a_helper_swapped_after_the_install_is_caught(self):
        self.record_as_installed()
        self.start_helper()
        self.trial_and_confirm()
        with self.installed.open("ab") as helper:
            helper.write(b"\0")  # someone with root replaced the helper after the install
        row, out = self.doctor_row(with_output=True)
        self.assertTrue(row.startswith("FAIL"), row)
        self.assertIn("is not the one its install recorded", row)
        self.assertIn("it was replaced after the install", row)
        self.assertIn("helper not asked: it failed a check above", out)
        self.assertNotIn("helper answers", out)
        writes = self.writes()
        result = self.cli("off")
        self.assertEqual(result.returncode, 3)
        self.assertIn("is not the one its install recorded", result.stderr)
        self.assertEqual(self.writes(), writes, "nothing written through a replaced helper")

    def test_doctor_never_contacts_a_helper_that_failed_any_check(self):
        """Here the helper's files belong to this account, not root, so the ownership rows fail: doctor must not
        start the helper through its socket, even though its hash is right."""
        self.record_as_installed()
        self.start_helper()
        connections = []
        cli = load_cli(self.env)
        cli.HELPER_PLIST = self.tmp / "helper.plist"
        cli.HELPER_PLIST.touch()
        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env), mock.patch.object(cli, "helper", lambda *a, **k:
                                                                      connections.append(a) or "ffff"), \
                contextlib.redirect_stdout(out):
            cli.main(["doctor"])
        self.assertIn("is root-owned and not writable by others", out.getvalue())
        self.assertIn("helper not asked: it failed a check above", out.getvalue())
        self.assertEqual(connections, [])

    def test_the_record_wins_over_the_reference_build(self):
        """A helper put back to the reference build over a recorded install is still not the one installed."""
        self.record_as_installed("1" * 64)
        row = self.doctor_row()
        self.assertTrue(row.startswith("FAIL"), row)
        self.assertIn("(1111111111111111)", row)

    def test_a_damaged_record_fails_closed(self):
        self.record.write_text("not a hash\n")
        row = self.doctor_row()
        self.assertTrue(row.startswith("FAIL"), row)
        self.assertIn("is not an install record", row)

    def test_a_helper_job_that_runs_something_else_is_caught(self):
        """Root can point the job at another program and leave the checked helper in place: doctor compares the job
        with the exact text install-helper.sh writes, and only that row decides here whether the helper is asked."""
        self.record_as_installed()
        self.start_helper()
        self.sock.chmod(0o600)
        uid = os.getuid()
        other = fl.helper_job(uid).replace(b"/Library/PrivilegedHelperTools/msm-front-light-helper", b"/tmp/other")
        for job, asked in ((fl.helper_job(uid), 1), (other, 0), (fl.helper_job(uid + 1), 0),
                           (fl.helper_job(uid) + b"\n", 0), (b"", 0)):
            cli = load_cli(self.env)
            cli.HELPER_PLIST = self.tmp / "helper.plist"
            cli.HELPER_PLIST.write_bytes(job)
            calls, out = [], io.StringIO()
            with mock.patch.dict(os.environ, self.env), mock.patch.object(cli, "owned_by_root", lambda *a, **k: True), \
                    mock.patch.object(cli, "helper", lambda *a, **k: calls.append(a) or "ffff"), \
                    contextlib.redirect_stdout(out):
                cli.main(["doctor"])
            self.assertEqual(len(calls), asked, out.getvalue())
            if asked:
                self.assertIn("ok    helper job file is exactly what install-helper.sh writes: "
                              f"/Library/PrivilegedHelperTools/msm-front-light-helper for uid {uid}", out.getvalue())
            else:
                self.assertIn(f"FAIL  helper job {self.tmp / 'helper.plist'} is not the one install-helper.sh writes "
                              f"for uid {uid}, so launchd may start another program", out.getvalue())
                self.assertIn("helper not asked: it failed a check above", out.getvalue())



class ShutEyeName(SupportedMac):
    """The user-facing command is `shuteye`, a link to msm-front-light in the repository: it finds its files
    through the link and answers in its own name."""

    def shuteye(self, *args):
        return subprocess.run([str(SRC / "shuteye"), *args], env=self.env, capture_output=True, text=True, timeout=60)

    def test_the_link_points_at_the_cli(self):
        self.assertTrue((SRC / "shuteye").is_symlink())
        self.assertEqual((SRC / "shuteye").resolve(), CLI.resolve())

    def test_status_and_dry_runs_work_through_the_link(self):
        self.start_helper()
        status = self.shuteye("--dry-run", "status", "--json")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertEqual(json.loads(status.stdout)["key"], "LS0C")
        refused = self.shuteye("off")
        self.assertEqual(refused.returncode, 3)
        self.assertIn("shuteye: saved «Off», not applied: the front light key", refused.stderr)
        self.assertIn("run `shuteye trial`", refused.stderr)
        self.trial_and_confirm()
        dry = self.shuteye("--dry-run", "off")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("would set the front light to level 0 (0000)", dry.stdout)
        self.assertEqual(self.writes(), ["LS0C 0000", "LS0C ffff", "LS0C 0000", "LS0C ffff"], "the trial's only")
        self.assertIn("usage: shuteye", self.shuteye("--help").stdout)


class Uninstall(SupportedMac):
    """Run in-process so the admin prompt and the watcher can be replaced by recorders; nothing reaches osascript."""

    def run_uninstall(self, *flags, reader=True, cancel=False, watcher_back="The watcher is registered again.",
                      here=None):
        env = dict(self.env)
        if not reader:
            env["MSM_FRONT_LIGHT_READER"] = str(self.tmp / "no-reader")
        cli = load_cli(env)
        cli.HERE = here or cli.HERE
        calls = []
        cli.INSTALLED_READER, cli.INSTALLED_CLI = self.tmp / "bin-reader", self.tmp / "bin-cli"
        cli.HELPER_PLIST, cli.HELPER_BIN = self.tmp / "helper.plist", self.tmp / "helper"

        def stop_watcher(mac, dry_run):
            calls.append(("stop watcher", self.value()))
            return "stopped the watcher", True

        def start_watcher(mac):
            calls.append(("start watcher", self.value()))
            return watcher_back

        def admin_prompt(script, arguments, prompt, dry_run):
            calls.append((Path(script).name, self.value()))
            self.assertNotEqual(Path(script).parent, SRC, "root runs the checked copy, not the clone's file")
            self.assertEqual(Path(script).read_bytes(), (SRC / "uninstall-helper.sh").read_bytes())
            if cancel:  # what admin_prompt raises on Cancel
                raise cli.Refused("the administrator dialog was cancelled; nothing changed")
            self.stop_helpers()  # what uninstall-helper.sh does
            self.sock.unlink()

        out = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(cli, "stop_watcher", stop_watcher), \
                mock.patch.object(cli, "start_watcher", start_watcher), \
                mock.patch.object(cli, "admin_prompt", admin_prompt), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(["uninstall", *flags])
        return code, calls, out.getvalue()

    def test_order_stop_watcher_then_restore_then_remove(self):
        self.start_helper()
        self.trial_and_confirm()
        self.assertEqual(self.cli("off").returncode, 0)
        code, calls, out = self.run_uninstall()
        self.assertEqual(code, 0, out)
        self.assertEqual(calls, [("stop watcher", "0000"), ("uninstall-helper.sh", "ffff")])
        self.assertIn("the front light reads ffff again", out)
        self.assertIn("Front light reads ffff; nothing of the helper is left", out)

    def test_works_without_the_reader(self):
        if fl.load_table().get(subprocess.run(["sysctl", "-n", "hw.model"], capture_output=True,
                                              text=True).stdout.strip()) is None:
            self.skipTest("this Mac is not in the table")
        self.start_helper()
        self.trial_and_confirm()
        self.cli("off")
        code, calls, out = self.run_uninstall(reader=False)
        self.assertEqual(code, 0, out)
        self.assertEqual([c[0] for c in calls], ["stop watcher", "uninstall-helper.sh"])
        self.assertEqual(self.value(), "ffff")
        self.assertIn("Front light reads unknown (no reader)", out)

    def test_a_failed_restore_keeps_the_helper_unless_anyway(self):
        self.start_helper()
        self.trial_and_confirm()
        self.cli("off")
        self.start_helper(MSM_FAKE_SMC_FREEZE_AFTER=str(len(self.writes())))
        code, calls, out = self.run_uninstall()
        self.assertEqual(code, 3)
        self.assertEqual([c[0] for c in calls], ["stop watcher", "start watcher"])
        self.assertIn("the helper stays so `shuteye restore` can try again", out)
        self.assertIn("The watcher is registered again.", out)
        code, calls, out = self.run_uninstall("--anyway")
        self.assertEqual(code, 0, out)
        self.assertEqual([c[0] for c in calls], ["stop watcher", "uninstall-helper.sh"])
        self.assertIn("Front light reads 0000", out)


    def test_a_cancelled_dialog_brings_the_watcher_back(self):
        self.start_helper()
        self.trial_and_confirm()
        self.cli("off")
        code, calls, out = self.run_uninstall(cancel=True)
        self.assertEqual(code, 3, out)
        self.assertEqual([c[0] for c in calls], ["stop watcher", "uninstall-helper.sh", "start watcher"])
        self.assertIn("the administrator dialog was cancelled", out)
        self.assertIn("The watcher is registered again.", out)
        self.assertTrue(self.sock.exists(), "the helper stays")
        code, calls, out = self.run_uninstall(cancel=True, watcher_back="The watcher front-light-studio is OFF: …")
        self.assertIn("is OFF", out)

    def test_a_changed_removal_script_is_refused_before_anything_happens(self):
        self.start_helper()
        self.trial_and_confirm()
        self.cli("off")
        here = self.tmp / "clone"
        here.mkdir()
        for name in (*LISTED, "sources.sha256"):
            shutil.copyfile(SRC / name, here / name)
        with (here / "uninstall-helper.sh").open("a") as script:
            script.write("rm -rf /\n")
        code, calls, out = self.run_uninstall(here=here)
        self.assertEqual(code, 3, out)
        self.assertIn("uninstall-helper.sh is not the reviewed file", out)
        self.assertIn("nothing removed", out)
        self.assertEqual(calls, [], "the watcher was not even stopped")
        self.assertEqual(self.value(), "0000")

    def test_a_clone_another_account_can_change_is_refused_before_anything_happens(self):
        """Its files all match, but another account could swap them, so root runs nothing from it."""
        self.start_helper()
        here = self.tmp / "clone"
        here.mkdir()
        for name in (*LISTED, "sources.sha256"):
            shutil.copyfile(SRC / name, here / name)
        here.chmod(0o777)
        code, calls, out = self.run_uninstall(here=here)
        self.assertEqual(code, 3, out)
        self.assertIn(f"{here.resolve()} can be changed by another account", out)
        self.assertIn("nothing removed", out)
        self.assertEqual(calls, [], "the watcher was not even stopped")

    def test_uninstall_refuses_a_helper_for_another_key(self):
        self.start_helper()
        self.trial_and_confirm()
        self.stop_helpers()
        self.sock.unlink()
        fake = FakeHelper(self.sock, f"ok ffff key=LS1C v={fl.VERSION}\n")
        try:
            code, calls, out = self.run_uninstall()
            self.assertEqual(code, 3, out)
            self.assertIn("is for key LS1C, this tool for key LS0C", out)
            self.assertEqual([c[0] for c in calls], ["stop watcher", "start watcher"])
            self.assertEqual([r for r in fake.requests if r != b"get\n"], [])
        finally:
            fake.close()

    def test_the_real_watcher_steps_with_a_stand_in_for_launchctl(self):
        """watcher on and off, stop_watcher and start_watcher themselves, with launchctl replaced by a script that
        loads or unloads by touching a marker file, or fails."""
        agents, loaded = self.tmp / "agents", self.tmp / "loaded"
        stand_in = self.tmp / "launchctl"
        stand_in.write_text('#!/bin/sh\n[ -e "$0.fail" ] && { echo "launchctl said no" >&2; exit 5; }\n'
                            f'case "$1" in bootstrap) touch "{loaded}" ;; bootout) rm -f "{loaded}" ;; '
                            f'print) [ -e "{loaded}" ] || exit 113 ;; esac\n')
        stand_in.chmod(0o755)
        env = dict(self.env, MSM_FRONT_LIGHT_LAUNCHCTL=str(stand_in))
        cli = load_cli(env)
        cli.INSTALLED_CLI = self.tmp / "bin-cli"
        mac = {"name": "Mac Studio (M5 Max, 2026)"}
        agent = agents / "msm.front-light-watch.plist"
        self.assertEqual(cli.stop_watcher(mac, False), ("no watcher registered", False))

        self.start_helper()
        self.trial_and_confirm()
        cli.INSTALLED_CLI.touch()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["watcher", "on"]), 0)
        self.assertTrue(agent.exists() and loaded.exists())
        text = agent.read_text()
        self.assertIn(f"<string>{cli.INSTALLED_CLI}</string>", text)
        self.assertNotIn("__", text)
        self.assertEqual(subprocess.run(["/usr/bin/plutil", "-lint", str(agent)], capture_output=True).returncode, 0)
        self.assertTrue(cli.watcher_registered())

        self.assertEqual(cli.stop_watcher(mac, False), ("stopped the watcher msm.front-light-watch", True))
        self.assertTrue(agent.exists(), "the file stays so an aborted uninstall can load it again")
        self.assertFalse(loaded.exists())
        self.assertEqual(cli.start_watcher(mac), "The watcher msm.front-light-watch is registered again.")
        self.assertTrue(loaded.exists())
        loaded.unlink()
        Path(str(stand_in) + ".fail").touch()
        text = cli.start_watcher(mac)
        self.assertIn("The watcher msm.front-light-watch is OFF", text)
        self.assertIn("launchctl said no", text)
        self.assertIn("run `shuteye watcher on`", text)
        Path(str(stand_in) + ".fail").unlink()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["watcher", "off"]), 0)
        self.assertFalse(agent.exists())

    def test_the_watcher_needs_a_confirmed_light(self):
        self.start_helper()
        result = self.cli("watcher", "on")
        self.assertEqual(result.returncode, 3)
        self.assertIn("not been confirmed", result.stderr)
        self.assertFalse((self.tmp / "agents" / "msm.front-light-watch.plist").exists())


class Install(unittest.TestCase):
    """install only from a clean git checkout, and only the pinned helper build."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="msm-front-light-install-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

        def git(*args, cwd):
            subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)

        self.git = git
        repo = self.tmp / "repo"
        git("init", "-b", "main", str(repo), cwd=self.tmp)
        self.folder = repo
        (self.folder / "helper.sha256").write_text("a" * 64 + "  msm-front-light-helper\n")
        (self.folder / "helper.c").write_text("int main(void) { return 0; }\n")
        git("add", ".", cwd=repo)
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "x", cwd=repo)
        self.repo = repo
        table = {"model": "Mac17,14", "name": "Mac Studio (M5 Max, 2026)", "key": "LS0C"}
        patcher = mock.patch.object(fl, "mac_from_table", return_value=table)  # any Mac, CI included
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_clean_checkout_passes_on_any_branch(self):
        commit, pin = fl.install_source(self.folder)
        self.assertRegex(commit, r"^[0-9a-f]{10}$")
        self.assertEqual(pin, "a" * 64)
        self.git("checkout", "-b", "v0.1.0-test", cwd=self.repo)
        self.assertEqual(fl.install_source(self.folder)[0], commit)

    def test_a_folder_that_is_not_a_git_checkout_is_refused(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        (plain / "helper.sha256").write_text("a" * 64 + "\n")
        with self.assertRaisesRegex(fl.Refused, "not a git checkout"):
            fl.install_source(plain)

    def test_uncommitted_or_untracked_changes_are_refused(self):
        (self.folder / "helper.c").write_text("int main(void) { return 1; }\n")
        with self.assertRaisesRegex(fl.Refused, "uncommitted changes"):
            fl.install_source(self.folder)
        self.git("checkout", "--", ".", cwd=self.repo)
        (self.folder / "extra.c").write_text("")
        with self.assertRaisesRegex(fl.Refused, "uncommitted changes"):
            fl.install_source(self.folder)

    def test_git_runs_nothing_the_checkout_or_path_names(self):
        """install_source runs git in the clone before the admin prompt: no core.fsmonitor program and no hook from
        the checkout's configuration may run then, and git is the system's, not the first one on PATH."""
        marker = self.tmp / "ran"
        program = self.tmp / "program"
        program.write_text(f"#!/bin/sh\necho \"$0 $*\" >> '{marker}'\nexit 1\n")
        program.chmod(0o755)
        self.git("config", "core.fsmonitor", str(program), cwd=self.repo)
        self.assertEqual(fl.install_source(self.folder)[1], "a" * 64)
        self.assertFalse(marker.exists(), "core.fsmonitor ran")
        self.git("config", "--unset", "core.fsmonitor", cwd=self.repo)
        self.git("config", "core.hooksPath", str(self.tmp), cwd=self.repo)
        (self.tmp / "post-index-change").symlink_to(program)
        os.utime(self.folder / "helper.c", (1, 1))  # status refreshes the index and writes it
        fl.install_source(self.folder)
        self.assertFalse(marker.exists(), "a hook ran")
        stand_in = self.tmp / "bin"
        stand_in.mkdir()
        (stand_in / "git").write_text(f"#!/bin/sh\necho git >> '{marker}'\nexec /usr/bin/git \"$@\"\n")
        (stand_in / "git").chmod(0o755)
        real, calls = subprocess.run, []

        def run(command, *args, **kwargs):
            calls.append((command, kwargs.get("env")))
            return real(command, *args, **kwargs)

        with mock.patch.dict(os.environ, {"PATH": f"{stand_in}:{os.environ['PATH']}", "GIT_DIR": str(self.tmp)}), \
                mock.patch.object(fl.subprocess, "run", run):
            fl.install_source(self.folder)
        self.assertFalse(marker.exists(), "git came from PATH")
        self.assertTrue(calls)
        expected = {"PATH": fl.ROOT_PATH, "HOME": str(fl.HOME), "LANG": "C", "GIT_NO_LAZY_FETCH": "1",
                    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
        gitdir = (self.repo / ".git").resolve()
        bound = ["/usr/bin/git", f"--git-dir={gitdir}", f"--work-tree={self.repo.resolve()}", "-c",
                 "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "log.showSignature=false", "-C",
                 str(self.folder.resolve())]
        self.assertEqual(calls[0], (["/usr/bin/git", "config", "--file", str(gitdir / "config"), "--no-includes",
                                     "--list", "-z"], expected))
        for command, env in calls[1:]:
            self.assertEqual(command[:len(bound)], bound)
            self.assertEqual(env, expected)
        status = [command for command, _ in calls if "status" in command]
        self.assertEqual(len(status), 1)
        self.assertIn("--ignore-submodules=all", status[0])

    def test_a_filter_from_your_own_git_configuration_does_not_run(self):
        """A `.gitattributes` file in the clone can select a filter; git runs a filter's program when status reads a
        file again. Install reads no git configuration but the checked repository's, so no such program is named."""
        marker = self.tmp / "ran"
        home = self.tmp / "home"
        home.mkdir()
        program = self.tmp / "filter"
        program.write_text(f"#!/bin/sh\necho ran >> '{marker}'\nexec cat\n")
        program.chmod(0o755)
        (home / ".gitconfig").write_text(f"[filter \"x\"]\n\tclean = {program}\n")
        (self.folder / ".gitattributes").write_text("* filter=x\n")
        self.git("add", ".", cwd=self.repo)
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "attributes", cwd=self.repo)
        os.utime(self.folder / "helper.c", (1, 1))  # status reads the file again
        with mock.patch.object(fl, "HOME", home):
            fl.install_source(self.folder)
        self.assertFalse(marker.exists(), "a filter from the user's git configuration ran")

    def test_git_uses_the_git_folder_that_was_checked(self):
        """git looks further up when a `.git` folder is no repository; install binds it to the folder the clone check
        covered, so it never reads another repository's configuration."""
        inner = self.folder / "inner"
        (inner / ".git").mkdir(parents=True)  # an empty folder: no repository, so git would use the one above
        (inner / "helper.sha256").write_text("a" * 64 + "  msm-front-light-helper\n")
        with self.assertRaisesRegex(fl.Refused, "not a git checkout"):
            fl.install_source(inner)

    def test_a_status_git_is_told_to_skip_or_a_config_that_includes_another_file_is_refused(self):
        self.git("update-index", "--assume-unchanged", "helper.c", cwd=self.repo)
        (self.folder / "helper.c").write_text("int main(void) { return 1; }\n")
        with self.assertRaisesRegex(fl.Refused, "helper.c in .*assume-unchanged or skip-worktree"):
            fl.install_source(self.folder)
        self.git("update-index", "--no-assume-unchanged", "helper.c", cwd=self.repo)
        self.git("checkout", "--", ".", cwd=self.repo)
        self.git("update-index", "--skip-worktree", "helper.c", cwd=self.repo)
        with self.assertRaisesRegex(fl.Refused, "assume-unchanged or skip-worktree"):
            fl.install_source(self.folder)
        self.git("update-index", "--no-skip-worktree", "helper.c", cwd=self.repo)
        fl.install_source(self.folder)
        config = (self.repo / ".git" / "config").resolve()
        before = config.read_bytes()
        for setting, written in (("include.path", b"[include]\n\tpath = /elsewhere\n"),
                                 ("include.path", b"\xef\xbb\xbf[include]\n\tpath = /elsewhere\n"),  # a byte order mark
                                 ("includeif.gitdir:/.path", b"[includeIf \"gitdir:/\"]\n\tpath = /elsewhere\n"),
                                 ("filter.x.clean", b"[filter \"x\"]\n\tclean = cat\n")):
            config.write_bytes(written + before)
            with self.assertRaisesRegex(fl.Refused, f"{config} sets {setting}: another file or a program the clone "
                                                    "check does not cover"):
                fl.install_source(self.folder)
        config.write_bytes(b"[core\n" + before)
        with self.assertRaisesRegex(fl.Refused, "cannot be read by git"):
            fl.install_source(self.folder)
        config.write_bytes(before)
        alternates = config.parent / "objects" / "info" / "alternates"
        alternates.write_text(f"{self.tmp}\n")
        with self.assertRaisesRegex(fl.Refused, r"takes objects from another folder \(objects/info/alternates\)"):
            fl.install_source(self.folder)
        alternates.unlink()
        found = fl.git_folders(self.folder.resolve())
        with mock.patch.object(fl, "git_folders", return_value=(found[0], [found[1][0], self.tmp.resolve()], [])), \
                self.assertRaisesRegex(fl.Refused, "not the git folder the clone check covered"):
            fl.install_source(self.folder)
        fl.install_source(self.folder)

    def test_dry_run_checks_the_sources_builds_nothing_and_shows_commit(self):
        out = io.StringIO()
        pin = "b" * 64
        with mock.patch.object(fl, "install_source", return_value=("abc1234567", pin)), \
                mock.patch.object(fl, "build", side_effect=AssertionError("a dry run must not build")), \
                contextlib.redirect_stdout(out):
            self.assertEqual(fl.main(["--dry-run", "install"]), 0)
        self.assertIn(f"All {len(LISTED)} files in {SRC} match sources.sha256 (commit abc1234567)", out.getvalue())
        self.assertIn("reference build (bbbbbbbbbbbbbbbb)", out.getvalue())
        self.assertIn("Commit abc1234567, helper sha256 <its sha256>", out.getvalue())
        self.assertIn(f"'<its sha256>' '{os.getuid()}' '<sources.sha256'\"'\"'s sha256>'", out.getvalue())
        self.assertIn("This dry run built nothing, so it did not compare the helper", out.getvalue())


class GitMustAnswer(unittest.TestCase):
    def test_a_failing_git_status_is_never_taken_for_a_clean_checkout(self):
        real = subprocess.run

        def run(command, *args, **kwargs):
            if "status" in command:
                return subprocess.CompletedProcess(command, 128, "", "fatal: unsafe repository")
            return real(command, *args, **kwargs)

        with mock.patch.object(fl.subprocess, "run", run):
            with self.assertRaisesRegex(fl.Refused, "git status failed .*unsafe repository; nothing installed"):
                fl.install_source()


class StopBeforeRoot(Exception):
    """Raised by the stand-in admin prompt: everything before it ran, nothing that needs root did."""


class InstallChecks(unittest.TestCase):
    """install's checks on a copy of the clone: the files against sources.sha256, the build from the checked copies,
    the comparison with the reference build. The admin prompt is a stand-in that records and stops."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="msm-front-light-checks-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.here = self.tmp / "clone"
        self.here.mkdir()
        for name in (*LISTED, "sources.sha256", "helper.sha256"):
            shutil.copyfile(SRC / name, self.here / name)
        self.built = sha256(Build.get() / "msm-front-light-helper")  # what any build here makes with this compiler

    def reference(self, digest, toolchain):
        (self.here / "helper.sha256").write_text(f"{digest}  msm-front-light-helper\n# reference build: {toolchain}\n")

    def install(self):
        """(exit code, output, the admin prompt's call or None)."""
        calls = []

        def admin_prompt(script, arguments, prompt, dry_run):
            calls.append((Path(script), arguments, prompt, Path(script).read_bytes(), sha256(arguments[0]),
                          Path(script).parent.parent.stat().st_mode & 0o777))
            raise StopBeforeRoot()

        out = io.StringIO()
        pin = fl.read_pin(self.here / "helper.sha256")
        with mock.patch.object(fl, "HERE", self.here), \
                mock.patch.object(fl, "install_source", return_value=("abc1234567", pin)), \
                mock.patch.object(fl, "mac_from_table", return_value={"model": "Mac17,14", "name": "Mac Studio"}), \
                mock.patch.object(fl, "admin_prompt", admin_prompt), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = fl.main(["install"])
            except StopBeforeRoot:
                code = None
        return code, out.getvalue(), calls[0] if calls else None

    def test_a_changed_source_is_refused_and_named(self):
        with (self.here / "helper.c").open("a") as source:
            source.write("/* one more line */\n")
        code, out, call = self.install()
        self.assertEqual(code, 3)
        self.assertIn("helper.c is not the reviewed file: its sha256 is", out)
        self.assertIn(f"sources.sha256 lists {sha256(SRC / 'helper.c')}; nothing installed", out)
        self.assertIsNone(call, "nothing offered to root")

    def test_a_changed_root_script_is_refused_and_named(self):
        (self.here / "install-helper.sh").write_text("#!/bin/sh\nexit 0\n")
        code, out, call = self.install()
        self.assertEqual(code, 3)
        self.assertIn("install-helper.sh is not the reviewed file", out)
        self.assertIsNone(call)

    def test_a_link_or_a_missing_file_is_refused_and_named(self):
        (self.here / "models.inc").unlink()
        (self.here / "models.inc").symlink_to(SRC / "models.inc")  # same bytes, but a link is never followed
        code, out, call = self.install()
        self.assertEqual(code, 3)
        self.assertIn("models.inc is listed in sources.sha256 but missing or a link", out)
        (self.here / "models.inc").unlink()
        code, out, call = self.install()
        self.assertIn("models.inc is listed in sources.sha256 but missing or a link", out)
        self.assertIsNone(call)

    def test_a_list_without_the_root_scripts_or_with_a_bad_line_is_refused(self):
        lines = (self.here / "sources.sha256").read_text().splitlines()
        (self.here / "sources.sha256").write_text("\n".join(l for l in lines if "install-helper" not in l) + "\n")
        code, out, call = self.install()
        self.assertIn("sources.sha256 does not list install-helper.sh, uninstall-helper.sh", out)
        (self.here / "sources.sha256").write_text("\n".join(lines + ["0" * 64 + "  ../escape.c"]) + "\n")
        code, out, call = self.install()
        self.assertIn("sources.sha256: cannot read", out)
        self.assertIsNone(call)

    def test_another_compiler_is_installed_with_a_note(self):
        """A stranger's compiler, simulated by a reference build and toolchain that this Mac does not have."""
        self.reference("0" * 64, "Apple clang version 1.0.0 (clang-1), ld-1, macOS SDK 1.0")
        code, out, call = self.install()
        self.assertIsNotNone(call, out)
        script, arguments, prompt, script_bytes, built, mode = call
        self.assertIn(f"All {len(LISTED)} files match sources.sha256", out)
        self.assertIn(f"The helper built here ({self.built[:16]}) differs from the reference build (0000000000000000). "
                      f"Your toolchain reports itself as {fl.toolchain()}; the reference was built with Apple clang "
                      "version 1.0.0 (clang-1), ld-1, macOS SDK 1.0.", out)
        self.assertNotIn("because", out, "the note says what the toolchain reports, not why the bytes differ")
        self.assertEqual(arguments, [arguments[0], self.built, str(os.getuid()), sha256(self.here / "sources.sha256")])
        self.assertEqual(built, self.built, "root gets the hash of exactly the file it is asked to copy")
        self.assertEqual(Path(arguments[0]).name, "msm-front-light-helper")
        self.assertEqual(script.name, "install-helper.sh")
        self.assertEqual(script.parent.parent, Path(arguments[0]).parent.parent, "script and build in one private folder")
        self.assertNotEqual(script.parent, self.here)
        self.assertEqual(oct(mode), oct(0o700), "the private folder is the user's alone")
        self.assertEqual(script_bytes, (SRC / "install-helper.sh").read_bytes())
        self.assertIn(f"helper sha256 {self.built[:16]}, built on this Mac; not the reference build.", prompt)
        self.assertFalse(script.parent.parent.exists(), "the private folder is removed afterwards")

    def test_the_reference_build_is_named_as_such(self):
        self.reference(self.built, "whatever toolchain made it")
        code, out, call = self.install()
        self.assertIsNotNone(call, out)
        self.assertIn(f"The helper matches the reference build ({self.built[:16]}).", out)
        self.assertIn(f"helper sha256 {self.built[:16]}, the reference build.", call[2])

    def test_the_callers_environment_does_not_reach_the_build(self):
        """A header folder in CPATH or C_INCLUDE_PATH, or another SDK, would put files from outside the checked
        copies into the helper; the build runs with its own short environment instead."""
        trap = self.tmp / "trap"
        trap.mkdir()
        for header in ("stdio.h", "stdlib.h", "string.h", "stdint.h", "unistd.h"):
            (trap / header).write_text('#error "a header from outside the checked sources"\n')
        self.reference(self.built, "whatever toolchain made it")
        with mock.patch.dict(os.environ, {"CPATH": str(trap), "C_INCLUDE_PATH": str(trap), "SDKROOT": str(trap),
                                          "PATH": f"{trap}:{os.environ['PATH']}"}):
            code, out, call = self.install()
        self.assertIsNotNone(call, out)
        self.assertIn(f"The helper matches the reference build ({self.built[:16]}).", out)

    def test_developer_dir_does_not_choose_the_compiler(self):
        """DEVELOPER_DIR would let the caller pick any toolchain, its own included; the build uses the Xcode an
        administrator selected. A folder that is no Xcode at all makes the difference visible."""
        self.reference(self.built, "whatever toolchain made it")
        with mock.patch.dict(os.environ, {"DEVELOPER_DIR": str(self.tmp / "not-an-xcode")}):
            self.assertNotIn("DEVELOPER_DIR", fl.build_environment())
            code, out, call = self.install()
        self.assertIsNotNone(call, out)
        self.assertIn(f"The helper matches the reference build ({self.built[:16]}).", out)

    def test_the_build_uses_only_the_checked_copies(self):
        """A clone file changed right after the check must not reach the helper: the build reads the copies."""
        self.reference(self.built, "whatever toolchain made it")
        real = fl.checked_copies

        def then_change_the_clone(*args, **kwargs):
            result = real(*args, **kwargs)
            with (self.here / "helper.c").open("a") as source:
                source.write('\n#error "built from the clone, not from the checked copy"\n')
            return result

        with mock.patch.object(fl, "checked_copies", then_change_the_clone):
            code, out, call = self.install()
        self.assertIsNotNone(call, out)
        self.assertIn("#error", (self.here / "helper.c").read_text(), "the clone did change")
        self.assertEqual(call[4], self.built, "the helper is the build of the unchanged sources")

    def test_a_clone_another_account_can_change_is_refused(self):
        """Every file matches, but another account could swap one between the check and the build, or change the
        command line itself; nothing from such a clone is offered to root."""
        self.reference(self.built, "whatever toolchain made it")
        for folder in (self.here, self.tmp):
            folder.chmod(0o777)
            code, out, call = self.install()
            folder.chmod(0o700)
            self.assertEqual(code, 3, out)
            self.assertIn(f"{folder.resolve()} can be changed by another account, so nothing from "
                          f"{self.here.resolve()} is trusted; nothing installed", out)
            self.assertIsNone(call)
        self.here.chmod(0o1777)  # sticky protects what others keep in a folder, not the folder's own files
        code, out, call = self.install()
        self.here.chmod(0o700)
        self.assertIn(f"{self.here.resolve()} can be changed by another account", out)
        self.assertIsNone(call)
        subprocess.run(["/bin/chmod", "+a", "everyone allow add_file,delete_child", str(self.here)], check=True)
        code, out, call = self.install()  # mode 0700, but an access control list lets everyone add and replace
        subprocess.run(["/bin/chmod", "-N", str(self.here)], check=True)
        self.assertIn(f"{self.here.resolve()} can be changed by another account", out)
        self.assertIsNone(call)
        for name in ("sources.sha256", "helper.sha256", "helper.c"):
            (self.here / name).chmod(0o666)
            code, out, call = self.install()
            (self.here / name).chmod(0o644)
            self.assertIn(f"{(self.here / name).resolve()} can be changed by another account", out)
            self.assertIsNone(call)
        (self.here / "helper.sha256").rename(self.tmp / "pin")
        (self.here / "helper.sha256").symlink_to(self.tmp / "pin")
        code, out, call = self.install()
        self.assertIn(f"{self.here.resolve() / 'helper.sha256'} is a link", out)
        self.assertIsNone(call)
        cli_file = self.tmp / "msm-front-light"
        shutil.copyfile(CLI, cli_file)
        cli_file.chmod(0o666)
        with mock.patch.object(fl, "__file__", str(cli_file)):
            code, out, call = self.install()
        self.assertIn(f"{cli_file.resolve()} can be changed by another account", out)
        self.assertIsNone(call)

    def test_the_clone_is_checked_before_git_runs_in_it(self):
        """git runs programs a clone's configuration names, so the clone check comes before install_source."""
        self.here.chmod(0o777)
        out = io.StringIO()
        with mock.patch.object(fl, "HERE", self.here), \
                mock.patch.object(fl, "install_source", side_effect=AssertionError("git ran first")) as source, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = fl.main(["install"])
        self.here.chmod(0o700)
        self.assertEqual(code, 3, out.getvalue())
        self.assertIn(f"{self.here.resolve()} can be changed by another account", out.getvalue())
        self.assertEqual(source.call_count, 0)

    def git(self, *args, cwd=None):
        subprocess.run(["/usr/bin/git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd or self.here,
                       check=True, capture_output=True)

    def refused(self, path):
        code, out, call = self.install()
        self.assertEqual(code, 3, out)
        self.assertIn(f"{path} can be changed by another account, so nothing from {self.here.resolve()} is trusted; "
                      "nothing installed", out)
        self.assertIsNone(call, "nothing offered to root")

    def test_the_git_folder_is_checked_like_the_clone(self):
        """git runs in the clone before the admin prompt and runs what its configuration and hooks name, so a git
        folder another account can change is refused like the clone: the folder, anything in it, what a link in it
        points to, or a git folder elsewhere that a `.git` file («gitdir: …») names."""
        self.reference(self.built, "whatever toolchain made it")
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "x")
        code, out, call = self.install()
        self.assertIsNotNone(call, out)
        dot = self.here.resolve() / ".git"
        for path, mode in ((dot / "config", 0o666), (dot / "objects", 0o777), (dot, 0o777)):
            before = path.stat().st_mode & 0o777
            path.chmod(mode)
            try:
                self.refused(path)
            finally:
                path.chmod(before)
        subprocess.run(["/bin/chmod", "+a", "everyone allow write", str(dot / "config")], check=True)
        try:
            self.refused(dot / "config")
        finally:
            subprocess.run(["/bin/chmod", "-N", str(dot / "config")], check=True)
        shared = self.tmp / "shared"
        shared.mkdir()
        (shared / "hook").write_text("#!/bin/sh\n")
        shared.chmod(0o777)
        (dot / "hooks" / "post-index-change").symlink_to(shared / "hook")
        self.refused(shared.resolve())
        (dot / "hooks" / "post-index-change").unlink()

        elsewhere = self.tmp / "git-folder"
        dot.rename(elsewhere)
        (self.here / ".git").write_text("gitdir: ../git-folder\n")
        code, out, call = self.install()
        self.assertIsNotNone(call, out)
        elsewhere = elsewhere.resolve()
        for path, mode in ((elsewhere, 0o777), (elsewhere / "HEAD", 0o666)):
            before = path.stat().st_mode & 0o777
            path.chmod(mode)
            try:
                self.refused(path)
            finally:
                path.chmod(before)
        shared, hooks = self.tmp / "shared-2", self.tmp / "hooks"
        (shared / "inner").mkdir(parents=True)
        (shared / "inner" / "git-folder").symlink_to(elsewhere)
        shared.chmod(0o777)
        (self.here / ".git").write_text("gitdir: ../shared-2/inner/git-folder\n")  # through a link another account
        self.refused(shared.resolve())                                              # could swap
        (self.here / ".git").write_text("gitdir: ../git-folder\n")
        hooks.mkdir()
        (hooks / "pre-commit").write_text("#!/bin/sh\n")
        (hooks / "pre-commit").chmod(0o666)
        shutil.rmtree(elsewhere / "hooks")
        (elsewhere / "hooks").symlink_to(hooks)  # a linked folder is walked too
        self.refused((hooks / "pre-commit").resolve())
        (hooks / "pre-commit").chmod(0o644)
        (elsewhere / "dangling").symlink_to(self.tmp / "nothing-here")
        code, out, call = self.install()
        self.assertIn(f"{elsewhere / 'dangling'} is a link that points nowhere", out)
        self.assertIsNone(call)
        (elsewhere / "dangling").unlink()
        (elsewhere / "logs").chmod(0)
        try:
            code, out, call = self.install()
        finally:
            (elsewhere / "logs").chmod(0o755)
        self.assertIn(f"{elsewhere / 'logs'} cannot be read", out)
        self.assertIsNone(call)
        shared_3, outer = self.tmp / "shared-3", self.tmp / "outer"
        shared_3.mkdir()
        (shared_3 / "link-2").symlink_to(elsewhere)
        shared_3.chmod(0o777)
        outer.mkdir()
        (outer / "link-1").symlink_to(shared_3 / "link-2")  # a safe link that leads to a link another account can swap
        (self.here / ".git").write_text("gitdir: ../outer/link-1\n")
        self.refused(shared_3.resolve())
        (shared_3 / "sub").mkdir()
        (self.here / ".git").write_text("gitdir: ../shared-3/sub/../../git-folder\n")  # in and out of a shared folder
        self.refused(shared_3.resolve())
        (self.tmp / "loop-1").symlink_to(self.tmp / "loop-2")
        (self.tmp / "loop-2").symlink_to(self.tmp / "loop-1")
        for written in ("gitdir: ../loop-1\n", "gitdir: ../git-folder\0x\n", "x" * 5000):
            (self.here / ".git").write_text(written)
            code, out, call = self.install()
            self.assertIn(f"{dot} names no git folder, so nothing from {self.here.resolve()} is trusted", out)
            self.assertIsNone(call)
        (self.here / ".git").unlink()
        os.mkfifo(self.here / ".git")  # read without waiting for a writer
        code, out, call = self.install()
        self.assertIn(f"{dot} names no git folder", out)
        (self.here / ".git").unlink()
        (self.here / ".git").write_text("not a pointer to a git folder\n")
        code, out, call = self.install()
        self.assertIn(f"{dot} names no git folder, so nothing from {self.here.resolve()} is trusted", out)
        self.assertIsNone(call)

    def test_a_worktree_is_checked_with_the_repository_it_belongs_to(self):
        """A worktree's `.git` file names a folder inside the main repository, whose `commondir` leads back to the
        repository's git folder: git reads the configuration there, so that folder is checked too."""
        self.reference(self.built, "whatever toolchain made it")
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "x")
        self.git("worktree", "add", "-q", str(self.tmp / "worktree"))
        main = self.here.resolve()
        self.here = self.tmp / "worktree"
        code, out, call = self.install()
        self.assertIsNotNone(call, out)
        self.assertEqual(fl.install_source(self.here)[1], fl.read_pin(self.here / "helper.sha256"),
                         "git reads the worktree's own folder and the repository's")
        (main / ".git" / "config").chmod(0o666)
        self.refused(main / ".git" / "config")

    def test_a_clone_or_command_line_on_a_volume_that_ignores_ownership_is_refused(self):
        """On a volume mounted with ownership ignored («noowners», common on external disks) every account may change
        every file, whatever owner and mode say; a clone or command line there is refused although its modes look
        private. Proven with a small disk image attached that way, which needs no administrator."""
        self.reference(self.built, "whatever toolchain made it")
        volume, image = self.tmp / "volume", self.tmp / "volume.dmg"
        volume.mkdir()
        made = subprocess.run(["/usr/bin/hdiutil", "create", "-quiet", "-size", "8m", "-fs", "HFS+", "-volname",
                               "msm-front-light-test", str(image)], capture_output=True, text=True)
        attached = made.returncode == 0 and subprocess.run(
            ["/usr/bin/hdiutil", "attach", "-quiet", "-nobrowse", "-owners", "off", "-mountpoint", str(volume),
             str(image)], capture_output=True, text=True).returncode == 0
        if not attached:
            self.skipTest(f"no disk image could be attached here: {made.stderr.strip()}")
        self.addCleanup(subprocess.run, ["/usr/bin/hdiutil", "detach", "-force", "-quiet", str(volume)],
                        capture_output=True)
        self.assertIn("noowners", subprocess.run(["/sbin/mount"], capture_output=True, text=True).stdout)
        clone = volume / "clone"
        shutil.copytree(self.here, clone)
        mine = self.here
        self.here = clone
        code, out, call = self.install()
        self.assertEqual(code, 3, out)
        self.assertIn(f"{clone.resolve()} is on a volume that ignores ownership (mounted noowners), where every "
                      f"account may change every file, so nothing from {clone.resolve()} is trusted; nothing installed",
                      out)
        self.assertIsNone(call)
        self.here = mine
        cli_file = volume / "msm-front-light"
        shutil.copyfile(CLI, cli_file)
        with mock.patch.object(fl, "__file__", str(cli_file)):
            code, out, call = self.install()
        self.assertIn(f"{cli_file.resolve()} is on a volume that ignores ownership", out)
        self.assertIsNone(call)
        real = subprocess.run

        def user_temp_on_the_volume(command, *args, **kwargs):  # where the build and root's script would go
            if command[0] == "/usr/bin/getconf":
                return subprocess.CompletedProcess(command, 0, f"{volume}/\n", "")
            return real(command, *args, **kwargs)

        with mock.patch.object(fl.subprocess, "run", user_temp_on_the_volume):
            code, out, call = self.install()
        self.assertIn(f"{volume.resolve()} is on a volume that ignores ownership (mounted noowners), so nothing is "
                      "built or run below it", out)
        self.assertIsNone(call)
        self.git("init", "-q", "-b", "main")
        dot = self.here.resolve() / ".git"
        (dot / "hooks" / "on-the-volume").symlink_to(volume)
        code, out, call = self.install()
        (dot / "hooks" / "on-the-volume").unlink()
        self.assertIn(f"{volume.resolve()} is on a volume that ignores ownership", out)
        self.assertIsNone(call)
        subprocess.run(["/usr/bin/hdiutil", "detach", "-force", "-quiet", str(volume)], capture_output=True)
        nested = dot / "objects" / "nested"
        nested.mkdir()
        attached = subprocess.run(["/usr/bin/hdiutil", "attach", "-quiet", "-nobrowse", "-owners", "off",
                                   "-mountpoint", str(nested), str(image)], capture_output=True, text=True)
        self.assertEqual(attached.returncode, 0, attached.stderr)
        self.addCleanup(subprocess.run, ["/usr/bin/hdiutil", "detach", "-force", "-quiet", str(nested)],
                        capture_output=True)
        code, out, call = self.install()  # a volume mounted inside the git folder
        self.assertIn(f"{nested} is on a volume that ignores ownership", out)
        self.assertIsNone(call)

    def test_uninstall_checks_the_clone_before_anything_from_it_runs(self):
        """uninstall may run the reader the clone built; the clone check comes first."""
        self.here.chmod(0o777)
        out = io.StringIO()
        with mock.patch.object(fl, "HERE", self.here), \
                mock.patch.object(fl, "this_mac", side_effect=AssertionError("the reader ran first")) as mac, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = fl.main(["uninstall"])
        self.here.chmod(0o700)
        self.assertEqual(code, 3, out.getvalue())
        self.assertIn(f"{self.here.resolve()} can be changed by another account", out.getvalue())
        self.assertEqual(mac.call_count, 0)

    def test_the_clones_own_reader_runs_only_while_no_other_account_can_change_it(self):
        built = self.here / "build" / "msm-front-light-read"
        built.parent.mkdir()
        shutil.copyfile(Build.get() / "msm-front-light-read", built)
        built.chmod(0o755)
        clean = {name: value for name, value in os.environ.items() if name != "MSM_FRONT_LIGHT_READER"}
        with mock.patch.object(fl, "HERE", self.here), mock.patch.object(fl, "INSTALLED_READER", self.tmp / "none"), \
                mock.patch.dict(os.environ, clean, clear=True):
            self.assertEqual(fl.reader_path(), str(built))
            built.parent.chmod(0o777)
            try:
                self.assertIsNone(fl.reader_path())
            finally:
                built.parent.chmod(0o755)
            safe = self.tmp / "safe-build"
            built.parent.rename(safe)
            built.parent.symlink_to(safe)  # a link another account could swap if the clone let it: run nothing
            self.assertIsNone(fl.reader_path())
            built.parent.unlink()
            built.parent.mkdir()
            built.symlink_to(safe / "msm-front-light-read")
            self.assertIsNone(fl.reader_path())

    def test_the_private_folder_never_follows_tmpdir(self):
        """A TMPDIR another account can write to would let it rename the folder root later runs a script from."""
        shared = self.tmp / "shared"
        shared.mkdir()
        shared.chmod(0o777)
        user_temp = Path(subprocess.run(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True,
                                        text=True).stdout.strip()).resolve()
        self.reference(self.built, "whatever toolchain made it")
        with mock.patch.object(tempfile, "tempdir", str(shared)), mock.patch.dict(os.environ, {"TMPDIR": str(shared)}):
            code, out, call = self.install()
        self.assertIsNotNone(call, out)
        self.assertEqual(call[0].parent.parent.parent, user_temp)
        self.assertEqual(list(shared.iterdir()), [])

    def test_a_toolchain_that_cannot_be_named_is_never_taken_for_another_compiler(self):
        self.reference("0" * 64, "Apple clang version 1.0.0 (clang-1), ld-1, macOS SDK 1.0")
        with mock.patch.object(fl, "toolchain", return_value=None):
            code, out, call = self.install()
        self.assertEqual(code, 3)
        self.assertIn("this Mac's compiler, linker or SDK could not be named; nothing installed", out)
        self.assertIsNone(call)
        for line in ("", "# reference build: Apple clang version 1.0.0 (clang-1)\n"):  # none, or the compiler only
            (self.here / "helper.sha256").write_text("0" * 64 + "  msm-front-light-helper\n" + line)
            code, out, call = self.install()
            self.assertIn("helper.sha256 does not name the reference build's compiler, linker and SDK", out)
            self.assertIsNone(call)

    def test_other_bytes_from_the_reference_toolchain_are_refused(self):
        """Same compiler, linker and SDK as the reference but other bytes: not the compiler's doing."""
        self.reference("0" * 64, fl.toolchain())
        code, out, call = self.install()
        self.assertEqual(code, 3)
        self.assertIn("although it was built with the reference's own compiler, linker and SDK", out)
        self.assertIsNone(call)


class InstallOnThisMac(unittest.TestCase):
    """The real install from this clone, up to the admin prompt: the clean-checkout check, every file against
    sources.sha256, the build from the checked copies and the comparison with the reference build. CI runs it on
    GitHub's runner, whose compiler is not the reference's, to prove a stranger's Mac gets through."""

    def test_this_clone_gets_through_every_check_before_root(self):
        try:
            fl.install_source()
        except fl.Refused as error:
            if os.environ.get("GITHUB_ACTIONS") == "true" or "uncommitted changes" not in str(error):
                raise
            self.skipTest("uncommitted changes here; this runs on a clean checkout (CI)")
        calls = []

        def admin_prompt(script, arguments, prompt, dry_run):
            calls.append((Path(script).read_bytes(), arguments, sha256(arguments[0])))
            raise StopBeforeRoot()

        out = io.StringIO()
        with mock.patch.object(fl, "mac_from_table", return_value={"model": "Mac17,14", "name": "Mac Studio"}), \
                mock.patch.object(fl, "admin_prompt", admin_prompt), contextlib.redirect_stdout(out):
            with self.assertRaises(StopBeforeRoot):
                fl.main(["install"])
        print(f"\n{fl.toolchain()}\n{out.getvalue().strip()}")
        script, arguments, built = calls[0]
        self.assertEqual(script, (SRC / "install-helper.sh").read_bytes())
        self.assertEqual(arguments[1], built)
        self.assertEqual(arguments[3], sha256(SRC / "sources.sha256"))
        self.assertIn(f"All {len(LISTED)} files match sources.sha256", out.getvalue())
        if built == fl.read_pin():
            self.assertIn("The helper matches the reference build", out.getvalue())
        else:
            self.assertIn(f"Your toolchain reports itself as {fl.toolchain()}", out.getvalue())


class RootCommand(unittest.TestCase):
    """What the admin prompt hands to root. The same AppleScript runs here without «with administrator privileges»,
    as this account, so no password is asked; everything else is admin_prompt's own call."""

    def test_root_gets_none_of_the_callers_environment(self):
        tmp = Path(tempfile.mkdtemp(prefix="msm-front-light-root-env-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        marker, seen, script = tmp / "marker", tmp / "seen", tmp / "show-env.sh"
        script.write_text('#!/bin/sh\n/usr/bin/env > "$1"\n')
        real = subprocess.run
        calls = []

        def as_this_account(argv, **kwargs):
            calls.append(argv)
            self.assertTrue(argv[-1].endswith(" with administrator privileges"), argv)
            return real([*argv[:-1], argv[-1].split(" with prompt ")[0]], **kwargs)

        # bash 3.2, which /bin/sh is, runs PS4's command substitution for every traced line when SHELLOPTS=xtrace
        hostile = {"SHELLOPTS": "xtrace", "PS4": f"$(/usr/bin/touch {marker})", "MSM_CANARY": "reached root"}
        with mock.patch.dict(os.environ, hostile), mock.patch.object(fl.subprocess, "run", as_this_account):
            fl.admin_prompt(script, [str(seen)], "ShutEye test", False)
        self.assertEqual(len(calls), 1)
        self.assertFalse(marker.exists(), "a command from the caller's environment ran in root's shell")
        names = {line.split("=", 1)[0] for line in seen.read_text().splitlines()}
        self.assertEqual(names - {"PWD", "SHLVL", "_"}, {"PATH"}, seen.read_text())
        self.assertIn("PATH=/usr/bin:/bin:/usr/sbin:/sbin", seen.read_text().splitlines())


class Interpreter(unittest.TestCase):
    def test_the_command_line_runs_with_the_systems_python_not_the_first_on_path(self):
        """The command line decides what root runs; a python3 placed early on PATH must not be the one that runs it."""
        tmp = Path(tempfile.mkdtemp(prefix="msm-front-light-python-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        marker = tmp / "ran"
        (tmp / "python3").write_text(f"#!/bin/sh\necho ran >> '{marker}'\nexit 7\n")
        (tmp / "python3").chmod(0o755)
        result = subprocess.run([str(CLI), "--help"], capture_output=True, text=True,
                                env={"PATH": f"{tmp}:/usr/bin:/bin", "HOME": str(Path.home())})
        self.assertFalse(marker.exists(), "the python3 from PATH ran")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(CLI.read_text().splitlines()[0], "#!/usr/bin/python3 -I")

    def test_nothing_next_to_the_command_line_is_imported(self):
        """Python puts the script's folder first on the import path: a `json.py` next to the command line would run
        before any check. Isolated mode (-I) leaves that folder, PYTHONPATH and user site-packages out."""
        tmp = Path(tempfile.mkdtemp(prefix="msm-front-light-python-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        marker = tmp / "ran"
        for name in ("msm-front-light", "version.h", "models.inc"):
            shutil.copyfile(SRC / name, tmp / name)
        (tmp / "msm-front-light").chmod(0o755)
        (tmp / "json.py").write_text(f"open({str(marker)!r}, 'w').write('imported')\nraise SystemExit(7)\n")
        result = subprocess.run([str(tmp / "msm-front-light"), "--help"], capture_output=True, text=True,
                                env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home()), "PYTHONPATH": str(tmp)})
        self.assertFalse(marker.exists(), "a module next to the command line was imported")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("<string>-I</string>", (SRC / "launchd" / "msm.front-light-watch.plist").read_text())


class Ownership(unittest.TestCase):
    """The checks on who may change a file, on any Mac (CI included)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="msm-front-light-owner-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_a_root_file_with_an_access_control_list_or_a_link_is_not_roots_alone(self):
        """Owner and mode are not the whole answer: an access control list can let any account write a file, and
        for a link, owner and list would be read from different objects."""
        path = self.tmp / "root-file"
        path.write_text("")
        (self.tmp / "link").symlink_to(path)
        as_root = os.stat_result((0o100644, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        link_as_root = os.stat_result((0o120755, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        with mock.patch.object(fl.Path, "lstat", lambda self, *a, **k: link_as_root if self.name == "link" else as_root):
            self.assertTrue(fl.owned_by_root(path))
            self.assertFalse(fl.owned_by_root(self.tmp / "link"), "a link is never root's alone")
            subprocess.run(["/bin/chmod", "+a", "everyone allow write", str(path)], check=True)
            self.assertFalse(fl.owned_by_root(path))
            subprocess.run(["/bin/chmod", "-N", str(path)], check=True)
            subprocess.run(["/bin/chmod", "+a", "everyone deny delete", str(path)], check=True)
            self.assertTrue(fl.owned_by_root(path), "a deny entry takes nothing away")

    def test_the_volume_check_reads_the_mount_flags_and_fails_closed(self):
        self.assertFalse(fl.ignores_ownership(Path("/")))
        self.assertFalse(fl.ignores_ownership(self.tmp))
        self.assertTrue(fl.ignores_ownership(self.tmp / "missing"), "what cannot be told is refused")

    def test_doctor_fails_while_a_test_switch_is_set(self):
        """The MSM_FRONT_LIGHT_* switches point the tool at other files or another clock (these tests use them):
        doctor fails a row naming each one that is set, so its other rows are never taken for this Mac's."""
        env = {name: str(self.tmp / name.lower()) for name in
               ("MSM_FRONT_LIGHT_SOCKET", "MSM_FRONT_LIGHT_HELPER_BIN", "MSM_FRONT_LIGHT_READER",
                "MSM_FRONT_LIGHT_STATE_DIR", "MSM_FRONT_LIGHT_LOG", "MSM_FRONT_LIGHT_LAUNCH_AGENTS")}
        env["MSM_FRONT_LIGHT_NOW"] = "12:00"
        clean = {name: value for name, value in os.environ.items() if not name.startswith("MSM_FRONT_LIGHT_")}
        cli = load_cli(env)  # every path a test path, read once at load; nothing on this Mac is run or asked
        cli.HELPER_PLIST = self.tmp / "helper.plist"
        cli.INSTALLED_READER = self.tmp / "no-reader"
        cli.HERE = self.tmp
        for environment, row in ((dict(clean, **env), f"FAIL  test switches set: {', '.join(sorted(env))}; the tests "
                                  "use them to point this tool at other files or another clock"),
                                 (clean, "ok    no MSM_FRONT_LIGHT_* test switch is set")):
            out = io.StringIO()
            with mock.patch.dict(os.environ, environment, clear=True), contextlib.redirect_stdout(out):
                cli.main(["doctor"])
            self.assertIn(row, out.getvalue())


class RootScripts(unittest.TestCase):
    def test_root_scripts_refuse_without_root(self):
        for script, args in (("install-helper.sh", ["/x", "0" * 64, "501"]), ("uninstall-helper.sh", [])):
            result = subprocess.run(["/bin/sh", str(SRC / script), *args], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("needs the admin prompt", result.stderr)

    def sandboxed(self, name):
        """The root script with its system folders moved into a temporary folder and id, chown and launchctl replaced
        by stand-ins, so its own steps and checks run without root. stat reports this account's files as root's,
        and nothing else changes."""
        stubs = self.tmp / "stubs"
        stubs.mkdir(exist_ok=True)
        for tool, body in (("id", "echo 0"), ("chown", "exit 0"), ("launchctl", f'echo "$*" >> "{self.tmp}/launchctl"'),
                           ("stat", f'/usr/bin/stat "$@" | /usr/bin/sed "s/^{os.getuid()} /0 /"')):
            (stubs / tool).write_text(f"#!/bin/sh\n{body}\n")
            (stubs / tool).chmod(0o755)
        text = (SRC / name).read_text()
        for old, new in (("PATH=/usr/bin:", f"PATH={stubs}:/usr/bin:"),
                         ("/Library/PrivilegedHelperTools", f"{self.tmp}/tools"),
                         ("/Library/LaunchDaemons", f"{self.tmp}/daemons"), ("/var/run/", f"{self.tmp}/run/")):
            self.assertIn(old, text)
            text = text.replace(old, new)
        (self.tmp / name).write_text(text)
        return lambda *args: subprocess.run(["/bin/sh", str(self.tmp / name), *args], capture_output=True, text=True)

    def test_install_checks_its_copy_records_it_and_uninstall_removes_everything(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="msm-front-light-root-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "daemons").mkdir()
        (self.tmp / "run").mkdir()
        helper = Build.get() / "msm-front-light-helper"
        digest = sha256(helper)
        install, uninstall = self.sandboxed("install-helper.sh"), self.sandboxed("uninstall-helper.sh")
        tools = self.tmp / "tools"

        sources = sha256(SRC / "sources.sha256")
        for arguments, why in (((str(helper), "1" * 64, "501", sources), "the helper changed after it was built"),
                               ((str(helper), digest, "501"), "usage"),
                               ((str(helper), digest, "501", "not-a-sum"), "bad sources sha256")):
            result = install(*arguments)
            self.assertEqual(result.returncode, 1)
            self.assertIn(why, result.stderr)
            self.assertEqual(list(tools.iterdir()) if tools.exists() else [], [],
                             "nothing installed, no temporary file left")

        (tools / "msm-front-light-helper.sha256").mkdir(parents=True)
        result = install(str(helper), digest, "501", sources)
        self.assertEqual(result.returncode, 1)
        self.assertIn("msm-front-light-helper.sha256 is a folder; remove it first", result.stderr)
        self.assertEqual([p.name for p in tools.iterdir()], ["msm-front-light-helper.sha256"])
        self.assertFalse((self.tmp / "launchctl").exists(), "nothing booted out")
        (tools / "msm-front-light-helper.sha256").rmdir()

        result = install(str(helper), digest, "501", sources)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in tools.iterdir()),
                         ["msm-front-light-helper", "msm-front-light-helper.sha256"])
        self.assertEqual(sha256(tools / "msm-front-light-helper"), digest)
        self.assertEqual(oct((tools / "msm-front-light-helper.sha256").stat().st_mode & 0o777), oct(0o644))
        cli = load_cli({"MSM_FRONT_LIGHT_HELPER_BIN": str(tools / "msm-front-light-helper"),
                        "MSM_FRONT_LIGHT_PIN": str(self.tmp / "no-pin")})
        self.assertEqual(cli.read_record(), (digest, sources), "the CLI reads what the root script records")
        self.assertEqual(cli.installed_helper()[0], None)
        self.assertIn("bootstrap system", (self.tmp / "launchctl").read_text())
        job = cli.helper_job(501)
        for old, new in (("/Library/PrivilegedHelperTools", f"{self.tmp}/tools"), ("/var/run/", f"{self.tmp}/run/")):
            job = job.replace(old.encode(), new.encode())
        self.assertEqual((self.tmp / "daemons" / "msm.front-light-helper.plist").read_bytes(), job,
                         "doctor's expected job is exactly what the root script writes")

        result = uninstall()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(tools.iterdir()), [])
        self.assertEqual(list((self.tmp / "daemons").iterdir()), [])

    def test_install_writes_only_into_folders_root_alone_can_change(self):
        """A helper folder or job folder another account can write to, or a link in their place, would let that
        account swap what launchd runs; root refuses before it writes anything."""
        self.tmp = Path(tempfile.mkdtemp(prefix="msm-front-light-root-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        tools, daemons, elsewhere = self.tmp / "tools", self.tmp / "daemons", self.tmp / "elsewhere"
        for folder in (tools, daemons, elsewhere, self.tmp / "run"):
            folder.mkdir()
        helper = Build.get() / "msm-front-light-helper"
        install = self.sandboxed("install-helper.sh")
        library = self.tmp / "library"  # /Library itself, which holds both folders
        library.mkdir()
        script = (self.tmp / "install-helper.sh").read_text()
        self.assertIn("root_alone /Library\n", script)
        (self.tmp / "install-helper.sh").write_text(script.replace("root_alone /Library\n", f"root_alone {library}\n"))
        arguments = (str(helper), sha256(helper), "501", sha256(SRC / "sources.sha256"))
        for folder, mode in ((library, 0o777), (tools, 0o775), (tools, 0o757), (daemons, 0o777)):
            folder.chmod(mode)
            result = install(*arguments)
            folder.chmod(0o755)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(f"{folder} is not root's alone", result.stderr)
            self.assertEqual(list(tools.iterdir()) + list(daemons.iterdir()), [], "nothing written")
            self.assertFalse((self.tmp / "launchctl").exists(), "nothing booted out")
        subprocess.run(["/bin/chmod", "+a", "everyone allow add_file,delete_child", str(daemons)], check=True)
        result = install(*arguments)
        subprocess.run(["/bin/chmod", "-N", str(daemons)], check=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"{daemons} is not root's alone (an access control list allows others)", result.stderr)
        self.assertEqual(list(tools.iterdir()) + list(daemons.iterdir()), [], "nothing written")
        (self.tmp / "stubs" / "ls").write_text("#!/bin/sh\nexit 1\n")  # the list cannot be read: not taken as empty
        (self.tmp / "stubs" / "ls").chmod(0o755)
        result = install(*arguments)
        (self.tmp / "stubs" / "ls").unlink()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"cannot read the access control list of {library}", result.stderr)
        self.assertEqual(list(tools.iterdir()) + list(daemons.iterdir()), [], "nothing written")
        tools.rmdir()
        for folder in (library, daemons):  # the helper folder is not made before both are checked
            folder.chmod(0o777)
            result = install(*arguments)
            folder.chmod(0o755)
            self.assertIn(f"{folder} is not root's alone", result.stderr)
            self.assertFalse(tools.exists(), "nothing written, not even the helper folder")
        tools.symlink_to(elsewhere)
        result = install(*arguments)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"{tools} is not a folder", result.stderr)
        self.assertEqual(list(elsewhere.iterdir()), [], "nothing written through the link")
        tools.unlink()
        result = install(*arguments)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
