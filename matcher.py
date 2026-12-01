"""Turn OCR'd tooltip lines into poe2db mods + tiers and check them against targets."""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from poe2db import ModGroup, Tier

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
# Tokens that look like a number with an OCR letter/digit mix-up, e.g. "3O%" or "+l2".
_DIGITISH_RE = re.compile(r"^[+\-(]?[0-9OoIlS|.]+%?[)]?$")
_DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1", "S": "5"})
# Words with a stray digit inside, e.g. "Co1d" or "Resistanc3".
_WORDISH_RE = re.compile(r"^[A-Za-z]*[A-Za-z]{2}[015][A-Za-z]*$|^[A-Za-z]*[015][A-Za-z]{2}[A-Za-z]*$")
_LETTER_FIX = str.maketrans({"0": "o", "1": "l", "5": "s"})
_ALT_RANGE_RE = re.compile(r"(?<=\d)\s*\(\s*-?\d+(?:\.\d+)?\s*-\s*-?\d+(?:\.\d+)?\s*\)")


def _fix_ocr_digits(text: str) -> str:
    out = []
    for tok in text.split():
        if _DIGITISH_RE.match(tok) and any(c.isdigit() for c in tok):
            tok = tok.translate(_DIGIT_FIX)
        elif _WORDISH_RE.match(tok):
            tok = tok.translate(_LETTER_FIX)
        out.append(tok)
    return " ".join(out)


def signature(text: str) -> tuple[str, list[float]]:
    """'+38% to Fire Resistance' -> ('#% to fire resistance', [38.0])

    Templates from poe2db ('+#% to Fire Resistance') reduce to the same
    signature, which is what lets us compare game text to database text.
    """
    text = _fix_ocr_digits(text.replace("–", "-").replace("—", "-"))
    # Holding Alt shows the tier range after each value: "+37(34-37) to Spirit".
    text = _ALT_RANGE_RE.sub("", text)
    values = [float(v) for v in _NUM_RE.findall(text)]
    sig = _NUM_RE.sub("#", text).lower()
    sig = re.sub(r"[^a-z0-9#% ]+", " ", sig)  # drop +, (), punctuation
    sig = re.sub(r"\s+", " ", sig).strip()
    return sig, values


@dataclass
class FoundMod:
    group: ModGroup
    values: list[float]
    tier: Tier | None  # best guess from the values
    approx: bool  # values didn't fit any single tier range exactly
    lines: list[str]  # the OCR lines that matched
    boosted: bool = False  # tier worked out with the item's catalyst quality applied


@dataclass
class Target:
    group_id: str
    max_tier: int  # accept this tier or better (T1 is best)


def format_mod(fm: "FoundMod") -> str:
    """Clean poe2db wording with the rolled numbers: '+187 to maximum Life'."""
    vals = iter(fm.values)
    out = []
    for line in fm.group.lines:
        parts = line.split("#")
        text = parts[0]
        for rest in parts[1:]:
            v = next(vals, None)
            text += ("?" if v is None else f"{v:g}") + rest
        out.append(text)
    return "  /  ".join(out)


# Only the first word in the brackets matters ("Caster" in "Caster Modifiers"),
# so OCR slips in the rest ("Nlodifiers") don't stop it being read.
_QUALITY_RE = re.compile(r"quality\s*\(\s*([a-z]+)[^)]*\)\s*[:;.]?\s*\+?\s*(\d+(?:\.\d+)?)")


def parse_quality(lines: list[str]) -> tuple[str, float] | None:
    """'Quality (Caster Modifiers): +40%' -> ('caster', 40.0). Plain 'Quality: +20%'
    (weapons/armour) only changes base stats, not mods, so it's ignored."""
    for line in lines:
        m = _QUALITY_RE.search(line.lower())
        if m:
            return m.group(1).strip(), float(m.group(2))
    return None


def quality_applies(quality: tuple[str, float] | None, g: ModGroup) -> bool:
    if not quality:
        return False
    word = quality[0]
    return bool({word, word + "s", word.rstrip("s")} & set(g.tags))


class Matcher:
    def __init__(self, groups: list[ModGroup], min_ratio: float = 0.84):
        self.groups = groups
        self.min_ratio = min_ratio
        # Every distinct template line -> groups that use it.
        self._templates: dict[str, None] = {}
        for g in groups:
            for line in g.lines:
                self._templates[signature(line)[0]] = None
        self._template_list = list(self._templates)
        self._fuzzy_cache: dict[str, tuple[str | None, float]] = {}

    def _best_template(self, sig: str) -> tuple[str | None, float]:
        if sig in self._templates:
            return sig, 1.0
        if "#" not in sig or len(sig) < 6:
            return None, 0.0
        cached = self._fuzzy_cache.get(sig)
        if cached is not None:
            return cached
        result = self._fuzzy(sig)
        if len(self._fuzzy_cache) > 5000:
            self._fuzzy_cache.clear()
        self._fuzzy_cache[sig] = result
        return result

    def _fuzzy(self, sig: str) -> tuple[str | None, float]:
        best, best_r = None, 0.0
        for t in self._template_list:
            r = SequenceMatcher(None, sig, t, autojunk=False).ratio()
            if r > best_r:
                best, best_r = t, r
        if best_r >= self.min_ratio:
            return best, best_r
        return None, best_r

    def classify_lines(self, ocr_lines: list[str]) -> list[tuple[str, str | None, list[float]]]:
        """For each OCR line (joining wrapped lines when needed) find its template.

        Returns [(ocr_text, template_sig_or_None, values)].
        """
        out = []
        i = 0
        while i < len(ocr_lines):
            text = ocr_lines[i].strip()
            sig, vals = signature(text)
            tmpl, ratio = self._best_template(sig)
            # A long mod line can wrap; try gluing the next line on.
            if i + 1 < len(ocr_lines):
                joined = text + " " + ocr_lines[i + 1].strip()
                jsig, jvals = signature(joined)
                jtmpl, jratio = self._best_template(jsig)
                if jtmpl is not None and jratio > max(ratio, self.min_ratio) + 0.02:
                    out.append((joined, jtmpl, jvals))
                    i += 2
                    continue
            out.append((text, tmpl, vals))
            i += 1
        return out

    def find_mods(self, ocr_lines: list[str], quality: tuple[str, float] | None = None) -> list[FoundMod]:
        """quality: the item's catalyst quality from :func:`parse_quality`, if any.
        Mods with a matching tag show boosted numbers, so their tier ranges are
        scaled up the same way before working out the tier."""
        self._quality = quality
        classified = self.classify_lines(ocr_lines)
        recognized = [(t, s, v) for t, s, v in classified if s is not None]
        found: list[FoundMod] = []
        claimed: set[int] = set()  # lines fully explained by a hybrid mod
        # Hybrid (multi-line) mods first. The game orders lines by stat, not
        # by mod, so the lines need not be next to each other.
        for g in sorted(self.groups, key=lambda g: -len(g.lines)):
            if len(g.lines) == 1:
                continue
            options = [
                [k for k, r in enumerate(recognized) if r[1] == signature(line)[0] and k not in claimed]
                for line in g.lines
            ]
            loose = None
            # Hybrid lines are normally next to each other on the tooltip, so
            # try the tightest combinations first.
            combos = sorted(itertools.product(*options), key=lambda c: max(c) - min(c))
            for idx in combos:
                if len(set(idx)) != len(idx):
                    continue
                vals = [v for k in idx for v in recognized[k][2]]
                if not self._values_fit(g, vals):
                    continue
                fm = self._make(g, vals, [recognized[k][0] for k in idx])
                if not fm.approx:
                    claimed.update(idx)
                    found.append(fm)
                    loose = None
                    break
                loose = loose or fm
            if loose:
                # All its lines are there but the numbers don't fit one tier -
                # could be summed with other mods. Report it as uncertain and
                # leave the lines free for single mods.
                found.append(loose)
        # Single-line mods.
        by_sig: dict[str, list[ModGroup]] = {}
        for g in self.groups:
            if len(g.lines) == 1:
                by_sig.setdefault(signature(g.lines[0])[0], []).append(g)
        for k, (text, sig, vals) in enumerate(recognized):
            if k in claimed:
                continue
            cands = [g for g in by_sig.get(sig, []) if self._values_fit(g, vals)]
            if not cands:
                continue
            # The same text can exist in several pools (prefix/suffix, base or
            # a socketable). Report every pool whose tier ranges contain the
            # value; if none do, report them all as uncertain.
            made = [self._make(g, vals, [text]) for g in cands]
            exact = [fm for fm in made if not fm.approx]
            found.extend(exact or made)
        return found

    @staticmethod
    def _values_fit(g: ModGroup, vals: list[float]) -> bool:
        return bool(g.tiers) and len(vals) == len(g.tiers[0].ranges)

    @staticmethod
    def _scaled(lo: float, hi: float, mult: float) -> tuple[float, float]:
        """The range of numbers the tooltip can show for a tier range."""
        if mult == 1.0:
            return lo - 0.051, hi + 0.051
        whole = float(lo).is_integer() and float(hi).is_integer()
        lo, hi = lo * mult, hi * mult
        if whole:
            # Quality rounds down: +3 with 20% shows +3 (3.6), with 40% shows +4 (4.2).
            return math.floor(lo + 1e-9) - 0.001, math.floor(hi + 1e-9) + 0.001
        return lo - 0.011, hi + 0.011

    @classmethod
    def _tier_for(cls, g: ModGroup, vals: list[float], mult: float = 1.0) -> tuple[Tier | None, bool]:
        if not g.tiers or len(vals) != len(g.tiers[0].ranges):
            return None, True
        for t in g.tiers:  # best tier first
            if all(a <= v <= b for v, (a, b) in zip(vals, (cls._scaled(lo, hi, mult) for lo, hi in t.ranges))):
                return t, False
        # Out of every range (e.g. summed with another mod): best tier whose
        # minimums the values reach.
        for t in g.tiers:
            if all(v >= cls._scaled(lo, hi, mult)[0] for v, (lo, hi) in zip(vals, t.ranges)):
                return t, True
        return g.tiers[-1], True

    def _make(self, g: ModGroup, vals: list[float], lines: list[str]) -> FoundMod:
        quality = getattr(self, "_quality", None)
        boosted = quality_applies(quality, g)
        mult = 1 + quality[1] / 100 if boosted else 1.0
        tier, approx = self._tier_for(g, vals, mult)
        return FoundMod(group=g, values=vals, tier=tier, approx=approx, lines=lines, boosted=boosted)

    @staticmethod
    def check(found: list[FoundMod], targets: list[Target], need: int) -> list[tuple[Target, FoundMod]]:
        """Return the (target, mod) hits if at least ``need`` targets are satisfied.

        A target mod whose tier is uncertain (numbers fit no single tier, e.g.
        summed with another mod) always counts as a hit - better to stop and
        let you look than to roll past it.
        """
        hits = []
        for tgt in targets:
            for fm in sorted(found, key=lambda f: f.approx):  # exact matches first
                if fm.group.id == tgt.group_id and fm.tier is not None and (fm.approx or fm.tier.tier <= tgt.max_tier):
                    hits.append((tgt, fm))
                    break
        return hits if hits and len(hits) >= max(1, need) else []
