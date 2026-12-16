#!/usr/bin/env python3
"""Own a test child; stop it on controller pipe EOF, timeout, or cancellation."""
import argparse
import os
import selectors
import signal
import subprocess
import sys
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=float, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command or args.timeout <= 0:
        parser.error("A command and positive timeout are required.")
    stopped = False

    def stop(*_):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    selector = selectors.DefaultSelector()
    selector.register(sys.stdin, selectors.EVENT_READ)
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True)
    deadline = time.monotonic() + args.timeout
    try:
        while process.poll() is None:
            if stopped or time.monotonic() >= deadline or selector.select(.2):
                print("QC guard: controller disconnected, cancelled, or job timed out.", flush=True)
                for sig, timeout in [(signal.SIGINT, 20), (signal.SIGTERM, 5), (signal.SIGKILL, 5)]:
                    if process.poll() is not None:
                        break
                    try:
                        os.killpg(process.pid, sig)
                        process.wait(timeout=timeout)
                    except subprocess.TimeoutExpired:
                        continue
                return 130
        return process.returncode
    finally:
        selector.close()
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
