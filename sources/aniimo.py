# -*- coding: utf-8 -*-
"""Aniimo: events from the official update notices (no banner source)."""

import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from bs4 import BeautifulSoup

from news_scraper import aniimo_detail, aniimo_list
from sources.common import Item, SourceResult, parse_local, parse_offset

SOURCE_NAME = "aniimo.com"
SOURCE_URL = "https://aniimo.com/en/newslist"
DETAIL_URL = "https://aniimo.com/en/newslist/detail/{}"
TITLE_RE = re.compile(r"Update Notice", re.I)
MAX_NOTICES = 6
PREFERRED_REGION = "Americas"

_HEADER_RE = re.compile(r"^[「\[](?:Event Period|Opening Time)[」\]]$|^\[(?:Event Period|Opening Time)\]$", re.I)
# Region lines seen so far (the publisher keeps changing the notation):
#   「Aniimo-Europe」2026/09/28 04:00 - 2026/10/05 03:59 UTC            (Sep/Oct 2026)
#   "Aniimo-Europe" After the update ~ 2026/12/17 03:59 UTC+0           (Nov 2026)
#   Aniimo-Europe: December 18, 2026, 10:00 – March 4, 2027, 07:59 (UTC+0)   (Dec 2026)
_REGION_PREFIX_RE = re.compile(r"^[「\[\"“]?Aniimo-(?P<region>\w+)[」\]\"”]?:?(?=\s|\d|$)")
_TZ_RE = re.compile(r"\(?\s*(?P<tz>UTC(?:\s*[+-]\s*\d+(?:\.\d+)?)?)\s*\)?\s*$", re.I)
_RANGE_SEP_RE = re.compile(r"\s*[~–—]\s*|\s+-\s+")
_AFTER_UPDATE_RE = re.compile(r"^After\b.*\bupdate$", re.I)
_PHASE_RE = re.compile(r"^(Phase \d+)\b", re.I)
_MONTH_NAME_FORMAT = "%B %d, %Y, %H:%M"


def _parse_region_line(line: str) -> Optional[Tuple[str, str, str, str]]:
    """'<region marker> <start> <sep> <end> <tz>' -> (region, start, end, tz) raw strings, else None."""
    head = _REGION_PREFIX_RE.match(line)
    if not head:
        return None
    rest = line[head.end():].strip()
    tz = _TZ_RE.search(rest)
    if not tz:
        return None
    parts = _RANGE_SEP_RE.split(rest[: tz.start()].strip())
    if len(parts) != 2 or not all(parts):
        return None  # start-only / unlock-only lines
    return head["region"], parts[0], parts[1], re.sub(r"\s+", "", tz["tz"])


def _parse_when(value: str, offset: float) -> datetime:
    try:
        return parse_local(value, offset)
    except ValueError:
        naive = datetime.strptime(value, _MONTH_NAME_FORMAT)
        return (naive - timedelta(hours=offset)).replace(tzinfo=timezone.utc)


def _lines(content_html: str) -> List[str]:
    soup = BeautifulSoup(content_html or "", "html.parser")
    return [ln.strip() for ln in soup.get_text("\n").split("\n") if ln.strip()]


def _is_prose(line: str) -> bool:
    return len(line) > 100 or line.endswith((".", "!", "?", "。"))


def _title_before(lines: List[str], idx: int) -> Optional[str]:
    """Nearest previous line not starting with '[' or '>>', skipping flavour prose when a title exists."""
    candidates = [ln for ln in reversed(lines[:idx]) if not ln.startswith("[") and not ln.startswith(">")]
    for ln in candidates:
        if not _is_prose(ln):
            return ln
    return candidates[0] if candidates else None


def aniimo_parse_events(content_html: str) -> List[Item]:
    lines = _lines(content_html)
    items: List[Item] = []
    for idx, line in enumerate(lines):
        if not _HEADER_RE.match(line):
            continue
        name = _title_before(lines, idx)
        # groups of (subtitle, region matches); a plain line right before region lines names a sub-block
        groups: List[tuple] = []
        j = idx + 1
        while j < len(lines):
            cur = lines[j]
            if _REGION_PREFIX_RE.match(cur):
                m = _parse_region_line(cur)
                if not groups:
                    groups.append((None, []))
                if m:
                    groups[-1][1].append(m)
            elif cur.startswith("[") or not (
                j + 1 < len(lines) and _REGION_PREFIX_RE.match(lines[j + 1])
            ):
                break
            else:
                groups.append((cur, []))
            j += 1
        for subtitle, regions in groups:
            if not regions:
                continue  # recurring, unlock-only or start-only blocks
            _, start_s, end_s, tz = next((m for m in regions if m[0] == PREFERRED_REGION), regions[0])
            phase = _PHASE_RE.match(subtitle or "")
            if phase and name:
                label = f"{name}: {phase.group(1)}"  # 'Phase 1: <dates>' is not a name by itself
            else:
                label = subtitle or name
            if not label:
                continue
            try:
                offset = parse_offset(tz, default=0)
                # 'After the update ~ <end>': already running, only the end is known
                start = None if _AFTER_UPDATE_RE.match(start_s) else _parse_when(start_s, offset)
                items.append(Item(label=label, start=start, end=_parse_when(end_s, offset)))
            except ValueError:
                continue
    return items


def aniimo_events(now: datetime) -> SourceResult:
    notices = [a for a in aniimo_list() if TITLE_RE.search(a.get("title") or "")]
    notices.sort(key=lambda a: a.get("publishTime") or "", reverse=True)
    by_label: Dict[str, Item] = {}
    for art in notices[:MAX_NOTICES]:  # newest first: the first sighting wins
        try:
            found = aniimo_parse_events(aniimo_detail(art["id"]).get("content") or "")
        except Exception:
            continue
        link = DETAIL_URL.format(art["id"])
        for it in found:
            by_label.setdefault(it.label, Item(label=it.label, start=it.start, end=it.end, link=link))
    return SourceResult(items=list(by_label.values()), source_name=SOURCE_NAME, source_url=SOURCE_URL)
