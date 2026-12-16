#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
  -h|--help)
    printf 'Usage: ./main.sh ui --launchpad|--houston|--groovebox\nOpen the selected UI in a 1560x720 desktop kiosk. Press Ctrl-C here to exit.\nRequires Gamescope, Chromium, Node.js/npm, and Python 3 (with pyserial for Launchpad).\n'
    exit 0
    ;;
esac

if [[ $# -ne 1 || ( "${1:-}" != --launchpad && "${1:-}" != --houston && "${1:-}" != --groovebox ) ]]; then
  printf 'Usage: ./main.sh ui --launchpad|--houston|--groovebox\n' >&2
  exit 2
fi

src_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../src" && pwd -P)"
if [[ "$1" != --launchpad ]]; then
  app="${1#--}"
  cd "$src_dir/$app/ui"
  exec python3 -B - "$app" <<'PY'
import functools
import http.server
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread


def stop(signum, frame):
    raise SystemExit(128 + signum)


def run():
    for program in ("node", "npm", "gamescope"):
        if shutil.which(program) is None:
            sys.exit(f"{sys.argv[1].title()} desktop kiosk requires {program} on PATH.")
    candidates = [os.environ["CHROMIUM_BIN"]] if os.environ.get("CHROMIUM_BIN") else [
        "chromium", "chromium-browser", "google-chrome", "google-chrome-stable"
    ]
    chromium = next((path for name in candidates if (path := shutil.which(name))), None)
    if chromium is None:
        sys.exit("Install Chromium or set CHROMIUM_BIN to its executable.")

    ui_dir = Path.cwd()
    vite = ui_dir / "node_modules" / ".bin" / "vite"
    if not vite.is_file():
        subprocess.run(["npm", "ci", "--no-audit"], cwd=ui_dir, check=True)

    with TemporaryDirectory(prefix=f"artemis-{sys.argv[1]}-ui-") as temp_dir:
        session = Path(temp_dir)
        dist = session / "dist"
        subprocess.run([vite, "build", "--outDir", dist, "--emptyOutDir"], cwd=ui_dir, check=True)
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(dist))
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            server_thread = Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            url = f"http://127.0.0.1:{server.server_port}/"
            if sys.argv[1] == "houston":
                url += "?desktop-preview=1"
            command = [
                "gamescope", "-b", "-w", "1560", "-h", "720", "-W", "1560", "-H", "720",
                "--", "env", "-u", "WAYLAND_DISPLAY", chromium, "--kiosk", "--no-first-run",
                "--ozone-platform=x11", f"--user-data-dir={session / 'chromium'}", url,
            ]
            try:
                print(f"{sys.argv[1].title()} kiosk is serving {url}. Press Ctrl-C to exit.", flush=True)
                with subprocess.Popen(command, start_new_session=True) as kiosk:
                    try:
                        return kiosk.wait()
                    finally:
                        if kiosk.poll() is None:
                            kiosk.terminate()
                            try:
                                kiosk.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                kiosk.kill()
            finally:
                server.shutdown()
                server_thread.join()


signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
try:
    sys.exit(run())
except (OSError, subprocess.CalledProcessError) as error:
    sys.exit(f"Could not start {sys.argv[1].title()} kiosk: {error}")
PY
fi

cd "$src_dir/launchpad"
exec "${LAUNCHPAD_PYTHON_BIN:-python3}" -B - <<'PY'
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

try:
    import serial  # Required by Launchpad's Python backend.
except ImportError:
    sys.exit("Launchpad requires pyserial. Install src/launchpad/requirements.txt into the Python environment used by ./main.sh ui.")

from main import DEFAULT_HOST, DEFAULT_PORT, LaunchpadRequestHandler, LaunchpadServer
from webkiosk.data_paths import ensure_houston_user_dirs
from webkiosk.website_catalog import DEFAULT_LAUNCHPAD_URL, build_launchpad_kiosk_command, resolve_chromium


def stop(signum, frame):
    raise SystemExit(128 + signum)


def run():
    for program in ("node", "npm", "gamescope"):
        if shutil.which(program) is None:
            sys.exit(f"Launchpad desktop kiosk requires {program} on PATH.")
    browser_override = os.environ.get("CHROMIUM_BIN")
    chromium = shutil.which(browser_override) if browser_override else resolve_chromium()
    if chromium is None:
        sys.exit("Install Chromium or set CHROMIUM_BIN to its executable.")

    ui_dir = Path.cwd() / "ui"
    vite = ui_dir / "node_modules" / ".bin" / "vite"
    if not vite.is_file():
        subprocess.run(["npm", "ci", "--no-audit"], cwd=ui_dir, check=True)

    with TemporaryDirectory(prefix="artemis-launchpad-ui-") as temp_dir:
        session = Path(temp_dir)
        dist = session / "dist"
        subprocess.run([vite, "build", "--outDir", dist, "--emptyOutDir"], cwd=ui_dir, check=True)
        os.environ.update(
            LAUNCHPAD_HOUSTON_ROOT=str(session / "houston"),
            LAUNCHPAD_HOUSTON_DATA_DIR=str(session / "houston" / "data"),
            LAUNCHPAD_USER_FILES_ROOT=str(session / "user-files"),
            LAUNCHPAD_STATE_DIR=str(session / "state"),
            LAUNCHPAD_APP_LOG_DIR=str(session / "logs"),
            LAUNCHPAD_CHROMIUM_PROFILE_DIR=str(session / "chromium"),
            LAUNCHPAD_CHROMIUM_APULSE="0",
            LAUNCHPAD_CHROMIUM_ALSA_OUTPUT_DEVICE="0",
            LAUNCHPAD_CHROMIUM_ALSA_INPUT_DEVICE="0",
            ARTEMIS_USB_TRANSFER_ENABLED="0",
        )
        ensure_houston_user_dirs()

        browser = build_launchpad_kiosk_command(chromium, DEFAULT_LAUNCHPAD_URL)
        # Gamescope supplies the nested Xwayland display. Its parent can still be Wayland.
        browser.insert(-1, "--ozone-platform=x11")
        command = [
            "gamescope", "-b", "-w", "1560", "-h", "720", "-W", "1560", "-H", "720",
            "--", "env", "-u", "WAYLAND_DISPLAY", *browser,
        ]
        with LaunchpadServer((DEFAULT_HOST, DEFAULT_PORT), LaunchpadRequestHandler, static_dir=dist) as server:
            server_thread = Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            try:
                print(f"Launchpad kiosk is serving {DEFAULT_LAUNCHPAD_URL}. Press Ctrl-C to exit.", flush=True)
                with subprocess.Popen(command, start_new_session=True) as kiosk:
                    try:
                        return kiosk.wait()
                    finally:
                        if kiosk.poll() is None:
                            kiosk.terminate()
                            try:
                                kiosk.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                kiosk.kill()
            finally:
                server.shutdown()
                server_thread.join()


signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)
try:
    sys.exit(run())
except (OSError, subprocess.CalledProcessError) as error:
    sys.exit(f"Could not start Launchpad kiosk: {error}")
PY
