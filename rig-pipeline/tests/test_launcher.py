"""The launcher must clean owned descendants without touching unrelated work."""
import importlib.util
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("rig_launcher", Path(__file__).parents[1] / "start.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


def alive(pid):
    result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return bool(result.stdout.strip()) and not result.stdout.strip().startswith("Z")


class LauncherCleanupTests(unittest.TestCase):
    def test_stops_blocked_service_and_detached_child_but_not_unrelated_process(self):
        self.check_cleanup(parent_crashes=False)

    def test_remembers_detached_child_after_service_is_killed(self):
        self.check_cleanup(parent_crashes=True)

    def check_cleanup(self, parent_crashes):
        with tempfile.TemporaryDirectory() as directory:
            pidfile = Path(directory) / "child.pid"
            child = "import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(60)"
            parent = "\n".join([
                "import subprocess,signal,time,sys", "from pathlib import Path",
                "signal.signal(signal.SIGTERM,signal.SIG_IGN)",
                f"p=subprocess.Popen([sys.executable,'-c',{child!r}],start_new_session=True)",
                "Path(sys.argv[1]).write_text(str(p.pid))", "time.sleep(60)",
            ])
            service = subprocess.Popen([sys.executable, "-c", parent, str(pidfile)], start_new_session=True)
            unrelated = subprocess.Popen([sys.executable, "-c", child], start_new_session=True)
            owned = launcher.OwnedProcesses()
            nested = None
            try:
                owned.add("worker", service)
                deadline = time.monotonic() + 5
                while not pidfile.exists() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue(pidfile.exists())
                nested = int(pidfile.read_text())
                owned.refresh()
                self.assertIn(nested, owned.identities)
                self.assertNotEqual(os.getpgid(nested), os.getpgid(service.pid))
                if parent_crashes:
                    service.kill()
                    service.wait(timeout=2)
                    self.assertTrue(alive(nested))
                owned.stop(grace_seconds=.15)
                deadline = time.monotonic() + 2
                while alive(nested) and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertIsNotNone(service.poll())
                self.assertFalse(alive(nested))
                self.assertIsNone(unrelated.poll())
            finally:
                for pid in [service.pid, nested, unrelated.pid]:
                    if pid:
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                service.wait(timeout=2)
                unrelated.wait(timeout=2)

    def test_reused_pid_is_not_signalled(self):
        owned = launcher.OwnedProcesses()
        owned.identities[123] = {"parent": 1, "group": 123, "started": "old birth"}
        with patch.object(launcher, "process_table", return_value={123: {"parent": 1, "group": 123, "started": "new birth"}}), \
             patch.object(launcher.os, "kill") as kill, patch.object(launcher.os, "killpg") as killpg:
            owned.stop(grace_seconds=0)
        kill.assert_not_called()
        killpg.assert_not_called()


if __name__ == "__main__":
    unittest.main()
