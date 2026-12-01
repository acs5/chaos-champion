"""Download and parse modifier data from poe2db.tw.

Every item class on poe2db has a "Modifiers Calc" tab. The page embeds the
whole modifier table as a JSON argument to ``new ModsView({...})``; we pull
that out, keep the regular prefix/suffix pool (what Chaos Orbs roll from) and
group the mods into tiers the same way poe2db displays them.
"""

from __future__ import annotations

import html
import os
import json
import re
import urllib.request
from dataclasses import dataclass, field, asdict
from pathlib import Path

BASE_URL = "https://poe2db.tw/us/"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ChaosChampion/1.0"
# Running from source: data/ next to the code. Packaged exe: a per-user
# folder, since the exe's own folder may be read-only or temporary.
if "__compiled__" in globals():
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ChaosChampion"
else:
    DATA_DIR = Path(__file__).resolve().parent / "data"
CACHE_DIR = DATA_DIR / "mods_v3"
CLASSES_FILE = DATA_DIR / "item_classes.json"

# Mod pools on the ModifiersCalc page that a Chaos Orb can roll from.
ROLLABLE_POOLS = ("normal",)
# Socketables that add a random mod from their own pool (Expedition runes etc).
# Pool key on poe2db -> fallback name if the page has no title for it.
SOCKETABLE_POOLS = {
    "decay": "Katla's Gloom",
    "marksman": "Kolr's Hunt",
    "soul": "Medved's Tending",
    "destruction": "Thrud's Might",
    "berserking": "Vorana's Carnage",
    "chronomancy": "Uhtred's Sidereus",
    "rotmother": "Rotmother's Ducat",
}
BASE_SOURCE = "Base"

AFFIX_NAMES = {"1": "Prefix", "2": "Suffix"}

_NUM = r"-?\d+(?:\.\d+)?"
_BR_RE = re.compile(r"<br\s*/?>", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_DATA_TAG_RE = re.compile(r'data-tag="([^"]+)"')


@dataclass
class Tier:
    tier: int
    name: str
    level: int
    ranges: list[list[float]]  # one [lo, hi] per number, across all lines
    text: str  # display text, e.g. "+(190-199) to maximum Life"
    weight: int


@dataclass
class ModGroup:
    id: str
    affix: str  # "Prefix" / "Suffix"
    family: list[str]
    lines: list[str]  # templates, numbers replaced with '#'
    tiers: list[Tier] = field(default_factory=list)
    source: str = BASE_SOURCE  # "Base" or the socketable that grants it
    tags: list[str] = field(default_factory=list)  # e.g. caster, life, attack - what quality boosts

    @property
    def label(self) -> str:
        return " / ".join(self.lines)

    def tier_label(self, t: Tier) -> str:
        return f"T{t.tier}  ilvl {t.level}  {t.text}"


def _fetch(url: str, timeout: float = 30.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def pretty_class_name(slug: str) -> str:
    """Body_Armours_str_dex -> Body Armours (Str/Dex)"""
    attrs = []
    parts = slug.split("_")
    while parts and parts[-1] in ("str", "dex", "int"):
        attrs.insert(0, parts.pop().capitalize())
    name = " ".join(parts)
    return f"{name} ({'/'.join(attrs)})" if attrs else name


def list_item_classes(refresh: bool = False) -> list[dict]:
    """Return [{"slug": ..., "name": ...}] for every craftable item class."""
    if CLASSES_FILE.exists() and not refresh:
        return json.loads(CLASSES_FILE.read_text(encoding="utf-8"))
    page = _fetch(BASE_URL + "Modifiers")
    slugs = sorted(set(re.findall(r'href="/us/([^"#]+)#ModifiersCalc"', page)))
    if not slugs:
        raise RuntimeError("Could not find any item classes on poe2db.tw/us/Modifiers")
    classes = [{"slug": s, "name": pretty_class_name(s)} for s in slugs]
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CLASSES_FILE.write_text(json.dumps(classes, indent=1), encoding="utf-8")
    return classes


def _extract_modsview_json(page: str) -> dict:
    i = page.find("new ModsView(")
    if i < 0:
        raise RuntimeError("poe2db page has no modifier data (ModsView not found)")
    start = page.find("(", i) + 1
    obj, _ = json.JSONDecoder().raw_decode(page, start)
    return obj


def clean_html(s: str) -> str:
    s = _TAG_RE.sub("", s)
    s = html.unescape(s)
    return s.replace("–", "-").replace("—", "-").strip()


def parse_stat_line(line: str) -> tuple[str, list[list[float]], str]:
    """'+(5-8) to Strength' -> ('+# to Strength', [[5, 8]], '+(5-8) to Strength')"""
    text = clean_html(line)
    ranges: list[list[float]] = []
    out = []
    pos = 0
    # Walk the string, turning "(lo-hi)" and bare numbers into '#'.
    token_re = re.compile(rf"\(({_NUM})\s*-\s*({_NUM})\)|({_NUM})")
    for m in token_re.finditer(text):
        out.append(text[pos:m.start()])
        if m.group(1) is not None:
            ranges.append([float(m.group(1)), float(m.group(2))])
        else:
            v = float(m.group(3))
            ranges.append([v, v])
        out.append("#")
        pos = m.end()
    out.append(text[pos:])
    template = re.sub(r"\s+", " ", "".join(out)).strip()
    return template, ranges, text


def _build_groups(data: dict) -> list[ModGroup]:
    groups: dict[str, ModGroup] = {}
    raw_tiers: dict[str, list[dict]] = {}
    config = data.get("config") or {}
    pools = [(p, BASE_SOURCE) for p in ROLLABLE_POOLS]
    for p, fallback in SOCKETABLE_POOLS.items():
        title = clean_html((config.get(p) or {}).get("title") or "") if isinstance(config.get(p), dict) else ""
        pools.append((p, title or fallback))
    for pool, source in pools:
        for mod in data.get(pool) or []:
            gen = str(mod.get("ModGenerationTypeID"))
            if gen not in AFFIX_NAMES:
                continue
            try:
                weight = int(mod.get("DropChance") or 0)
            except (TypeError, ValueError):
                weight = 0
            if weight <= 0:
                continue
            lines = [l for l in _BR_RE.split(mod.get("str") or "") if clean_html(l)]
            if not lines:
                continue
            templates, ranges, texts = [], [], []
            for l in lines:
                t, r, txt = parse_stat_line(l)
                templates.append(t)
                ranges.extend(r)
                texts.append(txt)
            affix = AFFIX_NAMES[gen]
            gid = affix + "|" + " / ".join(templates)
            if source != BASE_SOURCE:
                gid = source + "|" + gid
            if gid not in groups:
                groups[gid] = ModGroup(
                    id=gid,
                    affix=affix,
                    family=list(mod.get("ModFamilyList") or []),
                    lines=templates,
                    source=source,
                )
                raw_tiers[gid] = []
            # poe2db's mod tags (caster, life, attack, defences...) decide which
            # mods a catalyst quality like "Quality (Caster Modifiers)" boosts.
            tags = set(mod.get("fossil_no") or [])
            for badge in mod.get("mod_no") or []:
                tags.update(_DATA_TAG_RE.findall(badge))
            groups[gid].tags = sorted(set(groups[gid].tags) | tags)
            raw_tiers[gid].append(
                {
                    "name": clean_html(mod.get("Name") or ""),
                    "level": int(mod.get("Level") or 0),
                    "ranges": ranges,
                    "text": " / ".join(texts),
                    "weight": weight,
                }
            )
    for gid, tiers in raw_tiers.items():
        # Best tier first: highest required level, then highest values.
        tiers.sort(key=lambda t: (t["level"], [r[1] for r in t["ranges"]]), reverse=True)
        groups[gid].tiers = [Tier(tier=i + 1, **t) for i, t in enumerate(tiers)]
    return sorted(
        groups.values(),
        key=lambda g: (g.source != BASE_SOURCE, g.source, g.affix != "Prefix", g.label.lower()),
    )


def load_item_class(slug: str, refresh: bool = False) -> list[ModGroup]:
    cache = CACHE_DIR / f"{slug}.json"
    if cache.exists() and not refresh:
        raw = json.loads(cache.read_text(encoding="utf-8"))
        return [
            ModGroup(
                id=g["id"],
                affix=g["affix"],
                family=g["family"],
                lines=g["lines"],
                tiers=[Tier(**t) for t in g["tiers"]],
                source=g.get("source", BASE_SOURCE),
                tags=g.get("tags", []),
            )
            for g in raw
        ]
    page = _fetch(BASE_URL + slug)
    groups = _build_groups(_extract_modsview_json(page))
    if not groups:
        raise RuntimeError(f"No rollable modifiers found for {slug}")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps([asdict(g) for g in groups], indent=1), encoding="utf-8")
    return groups


if __name__ == "__main__":
    import sys

    slug = sys.argv[1] if len(sys.argv) > 1 else "Body_Armours_str"
    for g in load_item_class(slug, refresh=True):
        print(f"[{g.affix}] {g.label}  ({len(g.tiers)} tiers)")
        for t in g.tiers:
            print("     ", g.tier_label(t))
