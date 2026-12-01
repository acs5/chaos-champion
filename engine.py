"""Background scanner: after each click into the game, read the tooltip and
check it against the target mods. Talks to the GUI through ``out`` queue."""

from __future__ import annotations

import queue
import threading
import time
import traceback
from dataclasses import dataclass, field

from matcher import FoundMod, Matcher, Target, parse_quality
from mouseblock import MouseGate
from ocr import Capturer, WindowsOcr, auto_scale, find_separators, masks_differ, preprocess, text_mask
from rolllog import RollLog

Box = tuple[float, float, float, float]


@dataclass
class Read:
    img: object
    lines: list[str]  # everything OCR read, top to bottom
    found: list[FoundMod]
    boxes: dict[str, Box] = field(default_factory=dict)  # OCR text -> box in region pixels
    skipped: int = 0  # leading lines above the mod section (runes, base stats...)
    cut_off: bool = False  # tooltip text runs into the left/right edge of the region
    quality: tuple | None = None  # catalyst quality read off the tooltip, e.g. ("caster", 40.0)


def _pairs(found: list[FoundMod]) -> set:
    return {(f.group.id, tuple(f.values)) for f in found}


def _union(a: Box, b: Box) -> Box:
    x0, y0 = min(a[0], b[0]), min(a[1], b[1])
    x1, y1 = max(a[0] + a[2], b[0] + b[2]), max(a[1] + a[3], b[1] + b[3])
    return (x0, y0, x1 - x0, y1 - y0)


class Scanner(threading.Thread):
    def __init__(self, gate: MouseGate, out: queue.Queue):
        super().__init__(name="scanner", daemon=True)
        self.gate = gate
        self.out = out
        # Set from the GUI thread.
        self.region: tuple[int, int, int, int] | None = None
        self.matcher: Matcher | None = None
        self.targets: list[Target] = []
        self.need = 1
        self.timeout_s = 1.2  # max wait for the tooltip to show the new roll
        self.settle_s = 0.01  # wait after the tooltip changes before reading
        self.confirm_s = 0.0  # gap before the second (confirming) read
        self.poll_s = 0.012
        self._quit = threading.Event()
        self._last_pairs: set = set()
        self._last_mask = None  # text pixels of the last roll we read
        # Hits you chose to keep rolling past; they don't stop you again.
        self.ignored: set = set()
        self.rolls = 0
        self.log = RollLog()
        self._last_note = 0.0

    def stop(self):
        self._quit.set()
        self.gate.events.put(("quit", time.monotonic()))

    def request_test(self):
        self.gate.events.put(("test", time.monotonic()))

    def ignore_hits(self, hits):
        self.ignored |= {(fm.group.id, tuple(fm.values)) for _t, fm in hits}

    def clear_ignored(self):
        self.ignored = set()

    def forget_gone_ignores(self, found):
        """A kept-rolling-past hit only stays ignored while it's still on the item.
        Once a Chaos Orb removes it, rolling the same mod again is a new hit."""
        self.ignored &= _pairs(found)

    def _check(self, found, targets, need):
        return Matcher.check([f for f in found if (f.group.id, tuple(f.values)) not in self.ignored],
                             targets, need)

    def reset_baseline(self):
        self._last_pairs = set()
        self._last_mask = None

    # ------------------------------------------------------------------
    def run(self):
        try:
            self._cap = Capturer()
            self._ocr = WindowsOcr()
        except Exception as e:
            self.out.put(("error", f"Could not start OCR: {e}"))
            return
        while not self._quit.is_set():
            kind, ts = self.gate.events.get()
            if kind == "quit":
                break
            try:
                if kind == "click":
                    # If several clicks queued up (gate off), only the newest matters.
                    kind, ts = self._drain_clicks(kind, ts)
                    self._handle_click(ts)
                elif kind == "test":
                    self._handle_test()
                elif kind in ("blocked_lock", "blocked_gate"):
                    self.out.put((kind,))
                    # One note per burst of blocked clicks, not one per click.
                    if kind == "blocked_lock" and time.monotonic() - self._last_note > 2.0:
                        self._last_note = time.monotonic()
                        self.out.put(("note", self.log.note("click into game blocked - target hit, waiting for you")))
            except Exception:
                self.gate.release_gate()
                self.out.put(("error", traceback.format_exc()))
        self.log.close()
        self._cap.close()
        self._ocr.close()

    def _drain_clicks(self, kind, ts):
        while True:
            try:
                k, t = self.gate.events.get_nowait()
            except queue.Empty:
                return kind, ts
            if k == "click":
                ts = t
            elif k == "quit":
                self._quit.set()
                self.gate.events.put((k, t))
                return kind, ts
            else:
                self.out.put((k,))

    def _read(self, img) -> Read:
        scale = auto_scale(img.width)
        raw = self._ocr.recognize_lines(preprocess(img, scale))
        lines, boxes = [], {}
        for i, (text, b) in enumerate(raw):
            text = text.strip()
            box = (b[0] / scale, b[1] / scale, b[2] / scale, b[3] / scale)
            lines.append(text)
            boxes[text] = box
            if i:  # the matcher may glue a wrapped line onto the previous one
                prev = lines[i - 1]
                boxes[prev + " " + text] = _union(boxes[prev], box)
        # Rolled mods sit in the lowest section of the tooltip that has mods.
        # Sections above it (runes, base stats, implicit) are ignored, so a
        # rune's "+18% to Fire Resistance" can't count as a hit. Some items
        # have a text-only section below the mods (jewel instructions, flavour
        # text), so walk up from the bottom until a section has mods in it.
        # "Quality (Caster Modifiers): +40%" boosts the numbers on caster mods,
        # so tiers are worked out against boosted ranges for those.
        quality = parse_quality(lines)
        find = (lambda part: self.matcher.find_mods(part, quality)) if self.matcher else (lambda _lines: [])
        skipped, found = 0, None
        for sep in reversed(find_separators(img)):
            below = [i for i, l in enumerate(lines) if boxes[l][1] + boxes[l][3] / 2 > sep]
            if not below:
                continue
            section = find(lines[below[0]:])
            if found is None:
                skipped, found = below[0], section  # bottom section, if nothing better
            if section:
                skipped, found = below[0], section
                break
        if found is None:  # no separators visible: the region holds just the mods
            found = find(lines)
        # Text touching the region's sides means the box is cutting the tooltip.
        w = img.width
        cut = sum(1 for l in lines[skipped:] if boxes[l][2] > 0 and
                  (boxes[l][0] <= 2 or boxes[l][0] + boxes[l][2] >= w - 3))
        return Read(img, lines, found, boxes, skipped, cut_off=cut >= 2, quality=quality)

    def _handle_click(self, click_ts: float):
        region, matcher, targets, need = self.region, self.matcher, list(self.targets), self.need
        if not self.gate.armed or not region or not matcher or not targets:
            self.gate.release_gate()
            return
        # What the tooltip showed when you clicked. The server hasn't answered
        # yet, so this is the old roll; anything not in it is the new roll.
        pre = self._cap.grab(region)
        prev_mask = text_mask(pre)
        if masks_differ(prev_mask, self._last_mask):
            # Not the tooltip we read last time (another item, or first click):
            # read it now. This overlaps with waiting for the server anyway.
            baseline = _pairs(self._read(pre).found) | self._last_pairs
        else:
            baseline = set(self._last_pairs)
        had_tooltip = bool(find_separators(pre))
        deadline = click_ts + self.timeout_s
        final: list[Read] = []
        hits = []
        timed_out = False
        img = pre
        while True:
            img = self._cap.grab(region)
            mask = text_mask(img)
            if masks_differ(prev_mask, mask):
                time.sleep(self.settle_s)
                img = self._cap.grab(region)
                prev_mask = text_mask(img)
                if had_tooltip and not find_separators(img):
                    # The game blanks the tooltip for one frame while it swaps
                    # in the new roll - nothing to read yet.
                    continue
                r = self._read(img)
                hits = self._check(r.found, targets, need)
                if hits:  # a target is on screen - stop right away
                    final = [r]
                    break
                if _pairs(r.found) - baseline:
                    # Something new appeared: this is the new roll. Read it once
                    # more and combine, so a line OCR fumbled once isn't missed.
                    time.sleep(self.confirm_s)
                    final = [r, self._read(self._cap.grab(region))]
                    break
                # Still the old roll (the see-through tooltip makes reads of it
                # vary a little); remember everything seen as "old".
                baseline |= _pairs(r.found)
            if time.monotonic() > deadline:
                timed_out = True
                final = [self._read(img)]
                break
            time.sleep(self.poll_s)

        found = self._merge([r.found for r in final])
        if not hits:
            hits = self._check(found, targets, need)
        if hits:
            self.gate.lock()  # lock before opening the gate - no click slips through
        if found:
            self._last_pairs = _pairs(found)
            self.forget_gone_ignores(found)
        self._last_mask = text_mask(final[-1].img)
        self.rolls += 1
        self.gate.release_gate()
        elapsed = time.monotonic() - click_ts

        last = final[-1]
        boxes = {}
        for r in final:
            boxes.update(r.boxes)
        result = "HIT" if hits else ("no change (timeout)" if timed_out else "miss")
        entry = self.log.add(self.rolls, result, elapsed, found, last.lines[last.skipped:])
        hit_boxes = self._screen_boxes(region, boxes, hits)
        if hits:
            self.out.put(("match", hits, hit_boxes))
        self.out.put(("scan", entry, found, hits, timed_out, last.img, last.skipped, last.cut_off,
                      last.quality))

    @staticmethod
    def _merge(found_lists: list[list[FoundMod]]) -> list[FoundMod]:
        seen, out = set(), []
        for fl in found_lists:
            for f in fl:
                key = (f.group.id, tuple(f.values))
                if key not in seen:
                    seen.add(key)
                    out.append(f)
        return out

    @staticmethod
    def _screen_boxes(region, boxes, hits) -> list[tuple[int, int, int, int]]:
        """Screen rectangles of the OCR lines that made up the hits."""
        out = []
        for _tgt, fm in hits:
            for line in fm.lines:
                b = boxes.get(line)
                if b and b[2] > 0:
                    out.append((int(region[0] + b[0]), int(region[1] + b[1]), int(b[2]), int(b[3])))
        return out

    def _handle_test(self):
        if not self.region:
            self.out.put(("error", "Select the tooltip region first."))
            return
        img = self._cap.grab(self.region)
        t = time.perf_counter()
        r = self._read(img)
        hits = self._check(r.found, self.targets, self.need) if r.found and self.targets else []
        self.out.put(("test", r.lines, r.found, hits, time.perf_counter() - t, img, r.skipped, r.cut_off, r.quality))
