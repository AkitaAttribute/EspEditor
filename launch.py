"""Open the local editor once the development server is accepting requests."""
import subprocess
import sys
import time
import urllib.request
import webbrowser

URL = "http://127.0.0.1:8000/"


def main():
    server = subprocess.Popen([sys.executable, "manage.py", "runserver",
                               "127.0.0.1:8000", "--noreload"])
    try:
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
        return server.wait()
    except KeyboardInterrupt:
        return 0
    finally:
        if server.poll() is None:
            server.terminate()
            server.wait()


if __name__ == "__main__":
    raise SystemExit(main())
