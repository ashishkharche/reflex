"""Unit tests for the runner’s host checks: a host that was never built, a crash cause, kit warnings, state that never changes,
Unix sockets under the guard, hosts that start a child and main actor work on the main thread."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reflex_runner as rr  # noqa: E402


class MissingInputs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        (self.root / "lib").mkdir()
        (self.root / "lib" / "app.jar").write_text("")
        (self.root / "empty").mkdir()
        (self.root / "cp.txt").write_text("-cp\n.\n")
        (self.root / "host.js").write_text("")

    def tearDown(self):
        self.dir.cleanup()

    def path(self, name):
        return str(self.root / name)

    def test_built_hosts_pass(self):
        self.assertIsNone(rr.missing_inputs(["java", "-cp", self.path("lib/*"), "app.MainKt", "default"]))
        self.assertIsNone(rr.missing_inputs(["java", "@" + self.path("cp.txt"), "app.MainKt"]))
        self.assertIsNone(rr.missing_inputs(["node", self.path("host.js"), "default"]))
        self.assertIsNone(rr.missing_inputs([self.path("cli"), "default"]))

    def test_classpath_folder_without_jars(self):
        self.assertEqual(rr.missing_inputs(["java", "-cp", self.path("empty/*"), "app.MainKt"]), self.path("empty/*"))
        self.assertEqual(rr.missing_inputs(["java", "-cp", self.path("gone/*"), "app.MainKt"]), self.path("gone/*"))

    def test_classpath_list_reports_the_first_missing_entry(self):
        cp = os.pathsep.join([self.path("lib/app.jar"), self.path("classes")])
        self.assertEqual(rr.missing_inputs(["java", "-cp", cp, "app.MainKt"]), self.path("classes"))

    def test_argfile_jar_and_script(self):
        self.assertEqual(rr.missing_inputs(["java", "@" + self.path("none.txt"), "app.MainKt"]), self.path("none.txt"))
        self.assertEqual(rr.missing_inputs(["java", "-jar", self.path("none.jar")]), self.path("none.jar"))
        self.assertEqual(rr.missing_inputs(["node", self.path("none.js")]), self.path("none.js"))

    def test_fixture_names_and_main_classes_are_not_paths(self):
        self.assertIsNone(rr.missing_inputs(["java", "-cp", self.path("lib/*"), "app.MainKt", "empty.js"]))


class HostOutput(unittest.TestCase):
    TRACE = ('Picked up JAVA_TOOL_OPTIONS: -Dreflex=1\n'
             'Exception in thread "main" java.lang.NullPointerException: getString(...) must not be null\n'
             '\tat org.example.Calculator.equals(Calculator.kt:203)\n'
             '\tat reflexcli.MainKt.main(Main.kt)')

    def test_crash_keeps_the_cause_line(self):
        summary = rr.crash_summary(self.TRACE)
        self.assertTrue(summary.startswith('Exception in thread "main" java.lang.NullPointerException'))
        self.assertTrue(summary.endswith("at reflexcli.MainKt.main(Main.kt)"))

    def test_plain_stderr_is_a_tail(self):
        self.assertEqual(rr.crash_summary("x" * 300), "x" * 200)

    def test_jvm_option_note_is_not_host_output(self):
        self.assertEqual(rr.host_stderr("Picked up JAVA_TOOL_OPTIONS: -Dx\n\nreal line\n"), ["real line"])

    def test_kit_warning_prefix_matches_the_kotlin_kit(self):
        kit = Path(__file__).resolve().parent.parent / "kit/kotlin/src/main/kotlin/reflex/kit/MainDispatcher.kt"
        self.assertIn(f'"{rr.KIT_WARNING} Dispatchers.Main is missing', kit.read_text(encoding="utf-8"))


class FrozenState(unittest.TestCase):
    DO = '{"action":"Add","op":"do"}'
    LS = '{"op":"ls"}'
    MISS = "$.node.state.count expected=1 (integer) actual=0 (integer) response={}"

    @staticmethod
    def record(step, wire, count, problems=(), action="Add", polls=None):
        record = {"step": step, "wire": wire, "action": action, "problems": list(problems),
                  "resp": {"ok": True, "node": {"name": "List", "state": {"count": count}}}}
        if polls is not None:
            record["polls"] = polls
        return record

    def test_action_that_left_state_alone_warns(self):
        records = [self.record(0, self.LS, 0, action="ls"), self.record(1, self.DO, 0, [self.MISS])]
        self.assertEqual(rr.frozen_state(records), (1, "action Add"))

    def test_polls_that_never_saw_a_change_warn(self):
        miss = "eventually not met within 2000 ms after 85 ls poll(s), action not re-sent: $.node.state.objects expected=2 items actual=0 items"
        records = [self.record(0, self.LS, 0, action="hello"), self.record(1, self.LS, 0, [miss], "eventually", 85)]
        self.assertEqual(rr.frozen_state(records), (1, "85 ls polls"))

    def test_state_that_moved_does_not_warn(self):
        records = [self.record(0, self.LS, 0, action="ls"),
                   self.record(1, self.DO, 1, ["$.node.state.count expected=2 (integer) actual=1 (integer)"])]
        self.assertIsNone(rr.frozen_state(records))

    def test_passing_steps_and_other_failures_do_not_warn(self):
        self.assertIsNone(rr.frozen_state([self.record(0, self.LS, 5, action="ls"), self.record(1, self.DO, 5)]))
        self.assertIsNone(rr.frozen_state([self.record(0, self.LS, 0, action="ls"), self.record(1, self.DO, 0, ["$.error.code expected=x"])]))
        self.assertIsNone(rr.frozen_state([self.record(0, self.LS, 0, action="ls"), self.record(1, self.LS, 0, [self.MISS], "ls")]))
        self.assertIsNone(rr.frozen_state([self.record(0, self.DO, 0, [self.MISS])]))

    def test_runner_prints_the_warning(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "host.py").write_text(
                "import json, sys\n"
                "for line in sys.stdin:\n"
                "    op = json.loads(line).get('op')\n"
                "    reply = {'ok': True, 'node': {'name': 'List', 'state': {'count': 0}}}\n"
                "    if op == 'hello':\n"
                "        reply.update(protocol=1, sample='frozen')\n"
                "    print(json.dumps(reply), flush=True)\n")
            (root / "j.json").write_text(json.dumps({"name": "add", "steps": [
                {"ls": True, "expect": {"node": {"state": {"count": 0}}}},
                {"do": "Add", "expect": {"node": {"state": {"count": 1}}}}]}))
            (root / "reflex.json").write_text(json.dumps({
                "sample": "frozen", "protocol": 1, "root": ".", "defaultFixture": "default",
                "platforms": {"py": {"command": [sys.executable, "{root}/host.py"]}}, "journeys": ["j.json"]}))
            run = subprocess.run([sys.executable, str(Path(rr.__file__)), str(root / "reflex.json"), "--no-guard", "--allow-unguarded"],
                                 capture_output=True, text=True, timeout=60)
            self.assertIn("WARN platform=py journey=j.json#add step=2 node.state never changed over action Add", run.stdout)
            self.assertIn("no Main dispatcher", run.stdout)


HOST = ("import json, sys\n"
        "{setup}"
        "for line in sys.stdin:\n"
        "    reply = {{'ok': True, 'node': {{'name': 'Plain', 'state': {{}}}}}}\n"
        "    if json.loads(line).get('op') == 'hello':\n"
        "        reply.update(protocol=1, sample='plain')\n"
        "    print(json.dumps(reply), flush=True)\n")


def run_host(folder, setup, *flags):
    root = Path(folder)
    (root / "host.py").write_text(HOST.format(setup=setup))
    (root / "j.json").write_text(json.dumps({"name": "ls", "steps": [{"ls": True, "expect": {"ok": True}}]}))
    (root / "reflex.json").write_text(json.dumps({
        "sample": "plain", "protocol": 1, "root": ".", "defaultFixture": "default",
        "platforms": {"py": {"command": [sys.executable, "{root}/host.py"]}}, "journeys": ["j.json"]}))
    return subprocess.run([sys.executable, str(Path(rr.__file__)), str(root / "reflex.json"), *flags],
                          capture_output=True, text=True, timeout=120)


class ChildProcesses(unittest.TestCase):
    def test_unix_socket_connect_works_under_the_guard(self):
        # tsx talks to its worker over a Unix socket. The guard must only stop Internet sockets.
        if sys.platform not in ("darwin", "linux"):
            self.skipTest("no guard on this OS")
        setup = ("import os, socket, tempfile\n"
                 "path = os.path.join(tempfile.mkdtemp(dir=os.environ.get('HOME')), 's')\n"
                 "server = socket.socket(socket.AF_UNIX); server.bind(path); server.listen(1)\n"
                 "client = socket.socket(socket.AF_UNIX); client.connect(path)\n")
        with tempfile.TemporaryDirectory() as folder:
            run = run_host(folder, setup)
        self.assertIn("GUARD PASS", run.stdout)
        self.assertIn("JOURNEY PASS platform=py journey=j.json#ls steps=2 exit=0 network=clean", run.stdout)

    def test_a_child_holding_stdout_does_not_hang_the_runner(self):
        setup = ("import subprocess, time\n"
                 "subprocess.Popen(['sleep', '600'])\n"
                 "time.sleep(600)\n")
        with tempfile.TemporaryDirectory() as folder:
            run = run_host(folder, setup, "--no-guard", "--allow-unguarded")
        self.assertIn("no response in", run.stdout)
        self.assertIn("RESULT FAIL", run.stdout)


class MainThread(unittest.TestCase):
    def test_serve_on_main_runs_main_actor_work_on_the_main_thread(self):
        # App code often checks Thread.isMainThread. dispatchMain() would drain the main queue on another thread.
        if sys.platform != "darwin" or not shutil.which("swift"):
            self.skipTest("needs Swift on macOS")
        kit = Path(rr.__file__).resolve().parent.parent / "kit"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "Sources" / "probe").mkdir(parents=True)
            (root / "Package.swift").write_text(
                "// swift-tools-version: 6.0\nimport PackageDescription\n"
                "let package = Package(name: \"Probe\", platforms: [.macOS(.v13)],\n"
                f"  dependencies: [.package(name: \"ReflexKit\", path: {json.dumps(str(kit))})],\n"
                "  targets: [.executableTarget(name: \"probe\", dependencies: [\"ReflexKit\"])],\n"
                "  swiftLanguageModes: [.v5])\n")
            (root / "Sources" / "probe" / "main.swift").write_text(
                "import Foundation\nimport ReflexKit\n"
                "@MainActor final class Probe: Node {\n"
                "  var main = false\n"
                "  var name: String { \"Probe\" }\n"
                "  var state: JSONValue { [\"main\": .bool(main)] }\n"
                "  var actions: [String: NodeAction] { [\"Check\": NodeAction { _ in Task { @MainActor in self.main = Thread.isMainThread } }] }\n"
                "}\n"
                "MainActor.assumeIsolated {\n"
                "  let probe = Probe()\n"
                "  Session(sample: \"probe\", root: { probe }).serveStandardIOOnMain()\n"
                "}\n")
            subprocess.run(["swift", "build", "--package-path", str(root)], check=True, capture_output=True, timeout=600)
            run = subprocess.run([str(root / ".build" / "debug" / "probe")], capture_output=True, text=True, timeout=30,
                                 input='{"op":"hello","protocol":1}\n{"op":"do","action":"Check"}\n')
        replies = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual(replies[1]["node"]["state"], {"main": True})


class VacuousGuards(unittest.TestCase):
    def test_non_object_json_reply_fails(self):
        for payload in ("null", "[]", "123", "true"):
            with self.subTest(payload=payload), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / "host.py").write_text(
                    "import json, sys\n"
                    "for line in sys.stdin:\n"
                    "    if json.loads(line).get('op') == 'hello':\n"
                    "        print(json.dumps({'ok': True, 'protocol': 1, 'sample': 'bad'}), flush=True)\n"
                    "    else:\n"
                    f"        print({payload!r}, flush=True)\n")
                (root / "j.json").write_text(json.dumps({"name": "bad", "steps": [{"ls": True, "expect": {"ok": True}}]}))
                (root / "reflex.json").write_text(json.dumps({
                    "sample": "bad", "protocol": 1, "root": ".", "defaultFixture": "default",
                    "platforms": {"py": {"command": [sys.executable, "{root}/host.py"]}}, "journeys": ["j.json"]}))
                run = subprocess.run([sys.executable, str(Path(rr.__file__)), str(root / "reflex.json"), "--no-guard", "--allow-unguarded"],
                                     capture_output=True, text=True, timeout=60)
                self.assertEqual(run.returncode, 1)
                self.assertIn("response is not an object", run.stdout)
                self.assertIn("RESULT FAIL", run.stdout)

    def test_empty_journeys_and_zero_repeat_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "host.py").write_text("import sys\n")
            (root / "reflex.json").write_text(json.dumps({
                "sample": "empty", "protocol": 1, "root": ".", "defaultFixture": "default",
                "platforms": {"py": {"command": [sys.executable, "{root}/host.py"]}}, "journeys": ["missing/*.json"]}))
            empty = subprocess.run([sys.executable, str(Path(rr.__file__)), str(root / "reflex.json"), "--no-guard", "--allow-unguarded"],
                                   capture_output=True, text=True, timeout=60)
            self.assertEqual(empty.returncode, 2)
            self.assertIn("no journeys matched", empty.stdout)

            (root / "j.json").write_text(json.dumps({"name": "empty-steps", "steps": []}))
            (root / "reflex.json").write_text(json.dumps({
                "sample": "empty", "protocol": 1, "root": ".", "defaultFixture": "default",
                "platforms": {"py": {"command": [sys.executable, "{root}/host.py"]}}, "journeys": ["j.json"]}))
            no_steps = subprocess.run([sys.executable, str(Path(rr.__file__)), str(root / "reflex.json"), "--no-guard", "--allow-unguarded"],
                                      capture_output=True, text=True, timeout=60)
            self.assertEqual(no_steps.returncode, 2)
            self.assertIn("journey has no steps", no_steps.stdout)

            zero_repeat = subprocess.run([sys.executable, str(Path(rr.__file__)), str(root / "reflex.json"), "--repeat", "0"],
                                         capture_output=True, text=True, timeout=60)
            self.assertEqual(zero_repeat.returncode, 2)
            self.assertIn("--repeat must be at least 1", zero_repeat.stderr)


if __name__ == "__main__":
    unittest.main()
