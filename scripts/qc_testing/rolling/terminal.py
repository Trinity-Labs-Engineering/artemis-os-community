"""Terminal editing and readable diagnostics; no hardware access."""
import curses
import json
import os
import re
import subprocess
import textwrap

from .model import rename_session, session_name


def plain(value):
    if isinstance(value, bytes):
        value = value.decode(errors="replace")
    return re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", str(value or "")).strip()


def explain(exc):
    if isinstance(exc, subprocess.CalledProcessError):
        reason = plain(exc.stderr) or plain(exc.stdout) or f"exit status {exc.returncode}"
        return f"{exc.cmd[0]} failed: {reason}"
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"{exc.cmd[0]} did not finish within {exc.timeout:g} seconds. Check its connection and try again."
    return plain(str(exc)) or f"{type(exc).__name__}: the operation did not complete."


def wrapped(text, width):
    return [part for line in plain(text).splitlines()
            for part in (textwrap.wrap(line, max(1, width), replace_whitespace=False) or [""])]


def display_units(units, all_attempts=False):
    if all_attempts:
        return units
    latest = {unit["serial"]: unit["id"] for unit in units}
    return [unit for unit in units if unit["id"] == latest[unit["serial"]] and unit["status"] != "PASS"]


def palette():
    colours = {"title": curses.COLOR_CYAN, "pass": curses.COLOR_GREEN, "fail": curses.COLOR_RED,
               "instruction": curses.COLOR_YELLOW, "working": curses.COLOR_CYAN, "accent": curses.COLOR_MAGENTA}
    styles = {name: curses.A_BOLD for name in colours}
    styles["muted"] = curses.A_DIM
    if curses.has_colors() and not os.getenv("QC_NO_COLOR"):
        try:
            curses.use_default_colors()
            for index, (name, colour) in enumerate(colours.items(), start=1):
                curses.init_pair(index, colour, -1)
                styles[name] |= curses.color_pair(index)
        except curses.error:
            pass
    return styles


def tone(status):
    if status in {"FAIL", "INTERRUPTED", "RESET_CHECK", "UNKNOWN"}:
        return "fail"
    if status == "PASS":
        return "pass"
    if status in {"PENDING", "LEGACY"}:
        return "muted"
    if status.startswith("WAIT_") or status == "MANUAL":
        return "instruction"
    return "working"


def sessions(root):
    rows = []
    for path in root.glob("*/batch.json"):
        try:
            data = json.loads(path.read_text())
            if data.get("schema") != 1:
                continue
            units = data["units"]
            pending = display_units(units)
            rows.append((path.parent, session_name(path.parent), data["started"], len(pending),
                         len({unit['serial'] for unit in units}), pending[-1]["label"] if pending else ""))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(rows, key=lambda row: (bool(row[3]), row[2]), reverse=True)


def choose_session(screen, root):
    styles = palette()
    rows = sessions(root)
    index = 0
    editing = None
    error = ""
    while True:
        screen.erase()
        height, width = screen.getmaxyx()

        def line(row, value, style=0):
            if 0 <= row < height and width >= 2:
                screen.addnstr(row, 0, value, width-1, style)

        line(0, "Artemis  /  QC Sessions", styles["title"])
        line(1, "↑ ↓ Select   Enter Resume   R Rename   N New Session   Q Quit", styles["instruction"])
        visible = max(1, (height-6)//3)
        start = (index // visible) * visible
        if not rows:
            line(3, "No saved sessions. Press Enter to start a new batch.", styles["instruction"])
        for position, (directory, name, started, count, total, last) in enumerate(rows[start:start+visible], start):
            row = 3 + 3*(position-start)
            label = f"{count} open / {total} PCBs" + (f"   Latest: {last}" if last else "")
            line(row, (" › " if position == index else "   ") + name,
                 curses.A_REVERSE | curses.A_BOLD if position == index else styles["title"])
            line(row+1, f"   {started[:10]}   {label}   {directory.name}", styles["muted"])
        line(height-2, error or f"{len(rows)} saved  ·  Open sessions first  ·  Renaming preserves all records",
             styles["fail" if error else "muted"])
        line(height-1, "Name: " + editing if editing is not None else "", styles["instruction"])
        key = screen.get_wch()
        error = ""
        if editing is not None:
            if key == "\x1b":
                editing = None
            elif key in ("\n", "\r", curses.KEY_ENTER):
                try:
                    rename_session(rows[index][0], editing)
                    rows = sessions(root)
                    editing = None
                except (OSError, ValueError) as exc:
                    error = str(exc)
            elif key in (curses.KEY_BACKSPACE, "\b", "\x7f"):
                editing = editing[:-1]
            elif key == "\x15":
                editing = ""
            elif isinstance(key, str) and key.isprintable() and len(editing) < 64:
                editing += key
        elif key in ("q", "Q", "\x1b"):
            return False
        elif key in ("n", "N"):
            return None
        elif key in ("\n", "\r", curses.KEY_ENTER):
            return rows[index][0] if rows else None
        elif key in ("r", "R") and rows:
            editing = ""
        elif key in (curses.KEY_UP, curses.KEY_PPAGE):
            index = max(0, index - (visible if key == curses.KEY_PPAGE else 1))
        elif key in (curses.KEY_DOWN, curses.KEY_NPAGE) and rows:
            index = min(len(rows)-1, index + (visible if key == curses.KEY_NPAGE else 1))


class CommandLine:
    def __init__(self, history=()):
        self.history = list(history)[-200:]
        self.text = ""
        self.cursor = 0
        self.index = len(self.history)
        self.draft = ""

    def recall(self, direction):
        if self.index == len(self.history):
            self.draft = self.text
        self.index = max(0, min(len(self.history), self.index + direction))
        self.text = self.history[self.index] if self.index < len(self.history) else self.draft
        self.cursor = len(self.text)

    def insert(self, value):
        if len(self.text) < 500:
            self.text = self.text[:self.cursor] + value + self.text[self.cursor:]
            self.cursor += len(value)

    def backspace(self):
        if self.cursor:
            self.text = self.text[:self.cursor-1] + self.text[self.cursor:]
            self.cursor -= 1

    def delete(self):
        self.text = self.text[:self.cursor] + self.text[self.cursor+1:]

    def submit(self):
        text = self.text.strip()
        if text and (not self.history or self.history[-1] != text):
            self.history.append(text)
            self.history = self.history[-200:]
        self.text, self.cursor, self.draft = "", 0, ""
        self.index = len(self.history)
        return text
