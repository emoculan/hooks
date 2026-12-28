import fcntl
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("wait_hindsight", ROOT / "wait-hindsight.py")
ready = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ready)


class ReadinessTests(unittest.TestCase):
    def check(self, *, policy="no-llm-v1", pid="1234", status=200, body=None):
        connection = mock.Mock()
        response = connection.getresponse.return_value
        response.getheader.side_effect = {
            "x-hindsight-session-memory": policy,
            "x-hindsight-session-pid": pid,
        }.get
        response.status = status
        response.read.return_value = json.dumps(body if body is not None else {
            "status": "healthy", "database": "connected",
        }).encode()

        connect = mock.Mock(return_value=connection)
        try:
            return ready.check_ready(1234, 8888, connect)
        finally:
            connect.assert_called_once_with("127.0.0.1", 8888, timeout=1)
            connection.request.assert_called_once_with("GET", "/session-memory/v1/status")
            connection.close.assert_called_once()

    def test_correct_process_policy_and_health(self):
        self.assertTrue(self.check())

    def test_different_or_missing_pid_or_policy_fails_closed(self):
        for options in [{"pid": "1235"}, {"pid": None}, {"policy": None}, {"policy": "old"}]:
            with self.subTest(options=options), self.assertRaises(ready.UnexpectedListener):
                self.check(**options)

    def test_unhealthy_database_and_bad_body_are_not_ready(self):
        self.assertFalse(self.check(status=503))
        self.assertFalse(self.check(body={"status": "healthy", "database": "disconnected"}))
        self.assertFalse(self.check(body=[]))

    def test_redirect_is_not_followed(self):
        self.assertFalse(self.check(status=302))

    def test_transport_failure_is_retryable(self):
        # A real HTTPConnection is constructed before connect(); failure is on request().
        connection = mock.Mock()
        connection.request.side_effect = OSError("fixture connection refused")
        self.assertFalse(ready.check_ready(1234, 8888, mock.Mock(return_value=connection)))

    def test_dead_service_process_stops_waiting(self):
        with mock.patch.object(ready.os, "kill", side_effect=ProcessLookupError):
            with self.assertRaisesRegex(RuntimeError, "process exited"):
                ready.wait_ready(1234, 8888)


class DrainTests(unittest.TestCase):
    def test_cgroup_checks_contents_and_excludes_verifier(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            group = root / "hindsight-session-memory.service"
            child = group / "nested"
            child.mkdir(parents=True)
            membership = root / "membership"
            membership.write_text("0::/hindsight-session-memory.service\n")
            (group / "cgroup.procs").write_text(f"{os.getpid()}\n1234\n")
            (child / "cgroup.procs").write_text("1235\n")
            self.assertEqual(ready.remaining_cgroup_processes(root, membership), {1234, 1235})
            (group / "cgroup.procs").write_text(f"{os.getpid()}\n")
            (child / "cgroup.procs").write_text("")
            self.assertEqual(ready.remaining_cgroup_processes(root, membership), set())

    def test_control_subgroup_verifier_still_checks_service_root(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            group = root / "hindsight-session-memory.service"
            control = group / ".control"
            control.mkdir(parents=True)
            membership = root / "membership"
            membership.write_text("0::/hindsight-session-memory.service/.control\n")
            (group / "cgroup.procs").write_text("1234\n")
            (control / "cgroup.procs").write_text(f"{os.getpid()}\n")
            self.assertEqual(ready.remaining_cgroup_processes(root, membership), {1234})

    def test_drain_rejects_unrelated_control_group(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            group = root / "other.service"
            group.mkdir()
            membership = root / "membership"
            membership.write_text("0::/other.service\n")
            with self.assertRaisesRegex(RuntimeError, "only available"):
                ready.remaining_cgroup_processes(root, membership)

    def test_persistent_peer_times_out_without_forced_signal(self):
        with mock.patch.object(ready, "remaining_cgroup_processes", return_value={1234}), \
             mock.patch.object(ready.time, "monotonic", side_effect=[0, 0, 16]), \
             mock.patch.object(ready.time, "sleep"), mock.patch.object(ready.os, "kill") as kill:
            self.assertFalse(ready.wait_drained())
            kill.assert_not_called()

    def test_drain_waits_for_peers_to_exit_without_signals(self):
        with mock.patch.object(ready, "remaining_cgroup_processes", side_effect=[{1234}, set()]), \
             mock.patch.object(ready.time, "sleep"), mock.patch.object(ready.os, "kill") as kill:
            self.assertTrue(ready.wait_drained())
            kill.assert_not_called()


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.venv = self.home / "venv"
        (self.venv / "bin").mkdir(parents=True)
        python = self.venv / "bin" / "python"
        python.write_text("#!/usr/bin/env bash\nprintf 'fixture-python:%s\\n' \"$*\"\n"
                          "printf 'offline:%s:%s\\n' \"$HF_HUB_OFFLINE\" \"$TRANSFORMERS_OFFLINE\"\n")
        python.chmod(0o700)
        self.env = {
            "HOME": str(self.home), "PATH": os.environ["PATH"], "HINDSIGHT_VENV": str(self.venv),
            "HINDSIGHT_ENV_FILE": str(self.home / "env"), "HINDSIGHT_API_PORT": "08888",
        }
        self.state = self.home / ".local/state/hindsight"

    def launch(self, *arguments):
        return subprocess.run(["bash", str(ROOT / "start-hindsight.example.sh"), *arguments],
                              env=self.env, text=True, capture_output=True, timeout=5)

    def test_config_and_readiness_use_same_local_port_policy(self):
        check = self.launch("--check-config")
        self.assertEqual(check.returncode, 0)
        self.assertIn("memory_api_session.py --check-config", check.stdout)
        wait = self.launch("--wait-ready", "1234")
        self.assertEqual(wait.returncode, 0)
        self.assertIn("wait-hindsight.py 1234 8888", wait.stdout)
        self.assertIn("offline:1:1", wait.stdout)
        self.env["HINDSIGHT_API_PORT"] = "65536"
        self.assertNotEqual(self.launch("--check-config").returncode, 0)

    def test_service_uses_private_log_and_existing_lock_fails_closed(self):
        start = self.launch("--service")
        self.assertEqual(start.returncode, 0)
        log = self.state / "session-memory-systemd.log"
        lock = self.state / "start.lock"
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)
        self.assertIn("memory_api_session.py --host 127.0.0.1 --port 8888 --workers 1", log.read_text())
        original_launches = log.read_text().count("fixture-python:")
        with lock.open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            second = self.launch("--service")
        self.assertEqual(second.returncode, 73)
        self.assertEqual(log.read_text().count("fixture-python:"), original_launches)

    def test_service_rejects_log_symlink(self):
        self.state.mkdir(parents=True)
        outside = self.home / "outside"
        outside.write_text("fixture")
        outside.chmod(0o644)
        (self.state / "session-memory-systemd.log").symlink_to(outside)
        result = self.launch("--service")
        self.assertEqual(result.returncode, 73)
        self.assertEqual(outside.read_text(), "fixture")
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o644)


if __name__ == "__main__":
    unittest.main()
