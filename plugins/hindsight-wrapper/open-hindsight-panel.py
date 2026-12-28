"""Open the local dashboard once per desktop login, never on service restart."""
import http.client
import json
import subprocess
import sys
import time


URL = "http://127.0.0.1:9999/dashboard"


def ready():
    connection = http.client.HTTPConnection("127.0.0.1", 9999, timeout=4)
    try:
        connection.request("GET", "/api/banks?limit=1")
        response = connection.getresponse()
        if response.status != 200:
            return False
        data = json.loads(response.read(4 * 1024 * 1024))
        return isinstance(data, dict) and isinstance(data.get("banks"), list)
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def main(args):
    if args not in (["--open"], ["--wait-ready"]):
        return 2
    launch = args == ["--open"]
    deadline = time.monotonic() + (180 if launch else 45)
    while time.monotonic() < deadline:
        if (not launch or subprocess.run(
            ["/usr/bin/systemctl", "--user", "is-active", "--quiet", "hindsight-control-plane.service"],
            timeout=5,
        ).returncode == 0) and ready():
            if launch:
                return subprocess.call(["/usr/bin/xdg-open", URL])
            return 0
        time.sleep(1)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
