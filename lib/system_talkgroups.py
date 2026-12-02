# lib/system_talkgroups.py
"""
Talkgroup lists on radio systems.

Several systems can share a System ID and API key (one RDIO downstream feeding several counties, or Fire and EMS
kept as separate systems). Each can list the talkgroups it takes, e.g. "100, 101, 2001-2010". An upload goes to every
system whose list has the call's talkgroup; if none lists it, to every system with no list. So two systems listing
the same talkgroup (or both with no list) both get the call.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

Range = Tuple[int, int]
MAX_TG = 2_147_483_647


def parse_talkgroups(text: Any) -> List[Range]:
    """'100, 101 2001-2010' -> [(100, 100), (101, 101), (2001, 2010)], merged and sorted. Raises ValueError."""
    if text is None:
        return []
    parts = [p for p in re.split(r"[,\s;]+", str(text).strip()) if p]
    out: List[Range] = []
    for p in parts:
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", p)
        if not m:
            raise ValueError(f'"{p}" isn\'t a talkgroup number or range (use e.g. 100, 101, 2001-2010)')
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) else lo
        if lo > hi:
            raise ValueError(f'"{p}": the first number of a range must be the smaller one')
        if hi > MAX_TG:
            raise ValueError(f'"{p}" is too big for a talkgroup')
        out.append((lo, hi))
    out.sort()
    merged: List[Range] = []
    for lo, hi in out:
        if merged and lo <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
        else:
            merged.append((lo, hi))
    return merged


def format_talkgroups(ranges: Iterable[Range]) -> str:
    return ", ".join(str(lo) if lo == hi else f"{lo}-{hi}" for lo, hi in ranges)


def normalize_talkgroups(text: Any) -> Optional[str]:
    """Clean form of a typed list, or None for an empty one. Raises ValueError."""
    ranges = parse_talkgroups(text)
    return format_talkgroups(ranges) if ranges else None


def has_talkgroup(ranges: List[Range], tg: int) -> bool:
    return any(lo <= tg <= hi for lo, hi in ranges)


def shared_talkgroups(a: List[Range], b: List[Range]) -> List[Range]:
    out = []
    for alo, ahi in a:
        for blo, bhi in b:
            lo, hi = max(alo, blo), min(ahi, bhi)
            if lo <= hi:
                out.append((lo, hi))
    return out


def pick_systems(rows: List[Dict[str, Any]], talkgroup: Any) -> List[Dict[str, Any]]:
    """The systems (of those sharing a System ID + API key) that take this talkgroup: every one listing it, else
    every one with no list. Empty if none takes it."""
    try:
        tg = int(str(talkgroup).strip())
    except (TypeError, ValueError):
        tg = None
    listing, open_ = [], []
    for r in rows:
        try:
            ranges = parse_talkgroups(r.get("system_talkgroups"))
        except ValueError:
            ranges = []
        if not ranges:
            open_.append(r)
        elif tg is not None and has_talkgroup(ranges, tg):
            listing.append(r)
    return listing or open_
