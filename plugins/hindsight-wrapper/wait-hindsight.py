"""Wait for the exact Hindsight unit's verified, local memory endpoint."""

import http.client
import json
import os
import sys
import time
from pathlib import Path


class UnexpectedListener(RuntimeError):
    pass


def check_ready(expected_pid, port, connect=http.client.HTTPConnection):
    connection = connect("127.0.0.1", port, timeout=1)
    try:
        connection.request("GET", "/session-memory/v1/status")
        response = connection.getresponse()
        if (
            response.getheader("x-hindsight-session-memory") != "no-llm-v1"
            or response.getheader("x-hindsight-session-pid") != str(expected_pid)
        ):
            raise UnexpectedListener("Hindsight listener policy or process identity is unverified")
        if response.status != 200:
            return False
        body = json.loads(response.read(32_768))
        return isinstance(body, dict) and body.get("status") == "healthy" and body.get("database") == "connected"
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def wait_ready(expected_pid, port, timeout=75):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(expected_pid, 0)
        except OSError:
            raise RuntimeError("Hindsight service process exited before readiness") from None
        if check_ready(expected_pid, port):
            return True
        time.sleep(0.5)
    return False


def remaining_cgroup_processes(root=Path("/sys/fs/cgroup"), membership=Path("/proc/self/cgroup")):
    """Read only this unit's cgroup; never terminate or inspect peer contents."""
    relative = next((line[3:] for line in membership.read_text().splitlines() if line.startswith("0::")), None)
    if not relative:
        raise RuntimeError("Could not verify the service control group")
    root = root.resolve(strict=True)
    current = (root / relative.lstrip("/")).resolve(strict=True)
    if not current.is_relative_to(root):
        raise RuntimeError("Hindsight control group is outside the local cgroup hierarchy")
    group = next((path for path in (current, *current.parents)
                  if path.is_relative_to(root) and path.name == "hindsight-session-memory.service"), None)
    if group is None:
        raise RuntimeError("Control-group drain is only available inside the Hindsight unit")
    processes = {int(value) for value in (group / "cgroup.procs").read_text().split()}
    for file in group.rglob("cgroup.procs"):
        if file.parent == group:
            continue
        try:
            processes.update(int(value) for value in file.read_text().split())
        except FileNotFoundError:
            continue
    if os.getpid() not in processes:
        raise RuntimeError("Hindsight control-group verifier identity could not be established")
    processes.remove(os.getpid())
    return processes


def wait_drained(timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not remaining_cgroup_processes():
            return True
        time.sleep(0.25)
    return False


def main():
    try:
        if sys.argv[1:] == ["--wait-drain"]:
            if not wait_drained():
                raise RuntimeError("Hindsight control group did not drain; no forced termination")
            print("Hindsight service control group drained")
            return 0
        if len(sys.argv) != 3:
            raise ValueError("Usage: wait-hindsight.py PID PORT | --wait-drain")
        pid, port = map(int, sys.argv[1:])
        if pid < 2 or not 1 <= port <= 65535:
            raise ValueError("Invalid Hindsight service PID or port")
        if not wait_ready(pid, port):
            raise RuntimeError("Hindsight service did not become ready within the startup deadline")
        print("Hindsight local no-LLM policy, process identity, and database verified")
        return 0
    except (ValueError, RuntimeError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
