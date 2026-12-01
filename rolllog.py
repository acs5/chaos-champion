"""Per-session roll log in plain text form.

Each session writes data/logs/<session start>/rolls.csv - one row per roll
with the time, result, mods read (with tiers) and the raw OCR text.
"""

from __future__ import annotations

import csv
import time
from pathlib import Path

from matcher import format_mod
from poe2db import BASE_SOURCE, DATA_DIR

LOG_DIR = DATA_DIR / "logs"
FIELDS = ["roll", "time", "result", "ms", "mods", "raw_ocr"]


def mod_summary(fm) -> str:
    tier = "T?" if fm.approx or not fm.tier else f"T{fm.tier.tier}"
    if getattr(fm, "boosted", False):
        tier += "q"  # tier judged with the item's catalyst quality
    src = fm.group.affix[0] if fm.group.source == BASE_SOURCE else fm.group.source
    return f"{tier} [{src}] {format_mod(fm)}"


def format_entry(entry: dict, raw: bool = False) -> str:
    """One roll as a few readable lines of text."""
    if not entry.get("roll"):  # a note, e.g. a blocked click
        return f"      {entry['time']}  {entry['result']}\n"
    head = f"#{entry['roll']:<5} {entry['time']}  {entry['result']:<20} {entry['ms']} ms\n"
    body = "".join(f"         {m}\n" for m in entry["mods"]) or "         (no modifiers recognised)\n"
    if raw and entry.get("raw"):
        body += "".join(f"           | {l}\n" for l in entry["raw"])
    return head + body


def list_sessions() -> list[Path]:
    """Session folders with a log, newest first."""
    if not LOG_DIR.exists():
        return []
    return sorted((d for d in LOG_DIR.iterdir() if (d / "rolls.csv").exists()), reverse=True)


def read_session(folder: Path) -> list[dict]:
    entries = []
    with open(folder / "rolls.csv", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            entries.append({
                "roll": int(row["roll"]) if row.get("roll") else 0,
                "time": row.get("time", ""),
                "result": row.get("result", ""),
                "ms": row.get("ms", ""),
                "mods": [m for m in (row.get("mods") or "").split(" ; ") if m],
                "raw": [l for l in (row.get("raw_ocr") or "").split(" | ") if l],
            })
    return entries


class RollLog:
    def __init__(self):
        self.dir = LOG_DIR / time.strftime("%Y-%m-%d_%H%M%S")
        self._file = None
        self._writer = None

    def _open(self):
        if self._file:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        self._file = open(self.dir / "rolls.csv", "a", newline="", encoding="utf-8")
        self._writer = csv.writer(self._file)
        self._writer.writerow(FIELDS)

    def add(self, roll: int, result: str, elapsed_s: float, found, lines) -> dict:
        """Write one roll; returns the entry for the in-app log."""
        self._open()
        entry = {
            "roll": roll,
            "time": time.strftime("%H:%M:%S"),
            "result": result,
            "ms": round(elapsed_s * 1000),
            "mods": [mod_summary(fm) for fm in found],
            "raw": list(lines),
        }
        self._writer.writerow([roll, entry["time"], result, entry["ms"], " ; ".join(entry["mods"]),
                               " | ".join(entry["raw"])])
        self._file.flush()
        return entry

    def note(self, text: str) -> dict:
        self._open()
        entry = {"roll": 0, "time": time.strftime("%H:%M:%S"), "result": text, "ms": "", "mods": [], "raw": []}
        self._writer.writerow(["", entry["time"], text, "", "", ""])
        self._file.flush()
        return entry

    def close(self):
        if self._file:
            self._file.close()
            self._file = None
