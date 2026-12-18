"""Supervise the local server and restart it after an application update."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import uuid
import webbrowser

ROOT = Path(__file__).resolve().parent
URL = "http://127.0.0.1:8000/"
MARKER = ROOT / ".update" / "restart.json"
STAMP = ROOT / ".venv" / "requirements.sha256"


def refresh_dependencies():
    requirements = ROOT / "requirements.txt"
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
    if STAMP.exists() and STAMP.read_text().strip() == digest:
        return True
    print("Installing updated ESPeditor dependencies...", flush=True)
    result = subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(requirements)],
                            cwd=ROOT)
    if result.returncode:
        return False
    if STAMP.parent.exists():
        STAMP.write_text(digest)
    return True


def restart_requested(token):
    try:
        data = json.loads(MARKER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if data.get("token") != token:
        return False
    MARKER.unlink(missing_ok=True)
    return True


def stop_server(server):
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


def main():
    if os.name == "nt":
        from backend.git_tools import ensure_git, GitError
        try:
            ensure_git(ROOT)
        except (GitError, OSError, ValueError) as exc:
            print("Git setup could not complete; Update from Git can retry: " + str(exc), flush=True)
    token = uuid.uuid4().hex
    env = os.environ.copy()
    env["ESPEDITOR_RESTART_TOKEN"] = token
    open_browser = True
    while True:
        server = subprocess.Popen([sys.executable, "manage.py", "runserver",
                                   "127.0.0.1:8000", "--noreload"], cwd=ROOT, env=env)
        restart = False
        try:
            if open_browser:
                for _ in range(100):
                    if server.poll() is not None:
                        return server.returncode or 1
                    try:
                        with urllib.request.urlopen(URL, timeout=0.5) as response:
                            if b"ESPeditor" in response.read(4096):
                                webbrowser.open(URL)
                                break
                    except OSError:
                        pass
                    time.sleep(0.15)
                open_browser = False
            while server.poll() is None:
                if restart_requested(token):
                    # Allow the update HTTP response to reach the browser.
                    time.sleep(1)
                    restart = True
                    break
                time.sleep(0.25)
            if not restart:
                return server.returncode or 0
        except KeyboardInterrupt:
            return 0
        finally:
            stop_server(server)
        if not refresh_dependencies():
            print("Dependency installation failed. Run start.bat again after resolving the error.", flush=True)
            return 1
        print("Restarting updated ESPeditor...", flush=True)
        # Start the updated Django code in the existing launcher session.


if __name__ == "__main__":
    # The browser already has an open tab after an update.
    raise SystemExit(main())
