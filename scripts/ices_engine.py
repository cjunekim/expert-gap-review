#!/usr/bin/env python3
"""
ices_engine.py — Single-file deterministic engine for ICES Year-in-Review Skill.

Architecture (Hexagonal / Sans-IO style inside a single portable file):
  1. Zero external dependencies (Python 3.9+ stdlib only, zero network imports).
  2. Platform Adapters -> CanonicalThread IR:
       - ChatGPT export (mapping tree traversal from current_node + branch detection)
       - Claude export (conversations.json + projects.json join)
       - Gemini Google Takeout (English & localized JSON / HTML + time-gap sessionizer)
       - Local Markdown notes (.md frontmatter / filename date)
       - Pre-prepared compact bundle (ices_bundle.json)
  3. Pure Domain Services:
       - Period filtering (including older chats continued in period, cutoff enforcement)
       - Deterministic deduplication & gap detection
       - Seeded month-stratified sampling with cap + split-half assignment
       - Turn-boundary chunking & strict read-status state transitions
  4. CLI Shell:
       inspect | catalogue | sample | prepare | read | verify | build
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as dt
import hashlib
import html as html_mod
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import random
import re
import sys
import time
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
import zipfile
import zlib

try:
    from zoneinfo import ZoneInfo  # Python 3.9+
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore

ENGINE_VERSION = "1.3.3"
SCHEMA_VERSION = "1.0"

# The open sentence of an option's self-image line is the same in every report and stands in every option and under
# the closing proposal: the user finishes it, the engine never does.
SELF_IMAGE_SENTENCE = {
    "ko": "이것을 하면 나는 더 이상 나에 대해 ______라고 말할 수 없다.",
    "en": "If I do this, I can no longer say ______ about myself.",
}
# The note after every first action, in every option, is what "first time only" means: that part is done once, to
# make the user's self-image significantly better at once, and from the second time on only the action repeats
# (SKILL.md Step 4.1b, rule 2). It is the same whether or not the option offers an ending for the open sentence.
FIRST_ACTION_NOTE = {
    "ko": "이 부분은 한 번만 합니다. 이 한 번으로 내가 나를 보는 눈(자기 이미지)이 눈에 띄게 좋아지도록 고른 행동입니다. 그렇게 되면 그다음부터 계속하기가 쉬워진다고 보기 때문입니다. 두 번째부터는 위의 행동만 반복합니다. 그 행동은 계속할 수 있도록 고른 것입니다.",
    "en": "This part is done once. It is meant to make my self-image significantly better at once, so that keeping the action up gets easier. From the second time on, only the action above repeats, chosen so that I can sustain it.",
}
# An option that stands on life outside work links to this literal instead of a practiced or aspired expert.
NON_WORK_LINK = "non_work_life"
# The line under the open sentence where the record holds no words of the user about themselves: no endings are
# offered, and the blank of the open sentence stays the user's.
SELF_IMAGE_NO_WORDS = {
    "ko": "이 상황의 나에 대해 내가 직접 쓴 말이 기록에 없어 후보를 적지 않았습니다.",
    "en": "The record holds no words of mine about myself in this situation, so no endings are offered.",
}

BINARY_SKIP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".svg", ".heic",
    ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac",
    ".mp4", ".mov", ".avi", ".mkv", ".webm",
    ".pdf", ".docx", ".xlsx", ".pptx", ".bin", ".exe", ".dll", ".so", ".dylib",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
}

COMMON_TZ_OFFSETS = {
    "UTC": 0,
    "GMT": 0,
    "CET": 60,
    "MEZ": 60,
    "CEST": 2 * 60,
    "MESZ": 2 * 60,
    "Z": 0,
    "ASIA/SEOUL": 9 * 60,
    "KST": 9 * 60,
    "ASIA/TOKYO": 9 * 60,
    "JST": 9 * 60,
    "ASIA/SHANGHAI": 8 * 60,
    "ASIA/SINGAPORE": 8 * 60,
    "ASIA/TAIPEI": 8 * 60,
    "EUROPE/LONDON": 0,
    "EUROPE/PARIS": 60,
    "EUROPE/BERLIN": 60,
    "AMERICA/NEW_YORK": -5 * 60,
    "EST": -5 * 60,
    "EDT": -4 * 60,
    "AMERICA/CHICAGO": -6 * 60,
    "CST": -6 * 60,
    "CDT": -5 * 60,
    "AMERICA/DENVER": -7 * 60,
    "MST": -7 * 60,
    "MDT": -6 * 60,
    "AMERICA/LOS_ANGELES": -8 * 60,
    "PST": -8 * 60,
    "PDT": -7 * 60,
}

# Ensure UTF-8 stdout/stderr on Windows (cp949 defense)
def _configure_stdio_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


# =============================================================================
# 1. Timezone & Timestamp Utilities
# =============================================================================

def resolve_timezone(tz_name: str) -> dt.tzinfo:
    """Resolve IANA timezone or fixed offset safely (works on Windows without tzdata)."""
    name = (tz_name or "UTC").strip()
    if name.upper() in ("UTC", "Z", "GMT"):
        return dt.timezone.utc

    # Offset like +09:00 or -0500
    m = re.match(r"^([+-])(\d{2}):?(\d{2})$", name)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        minutes = sign * (int(m.group(2)) * 60 + int(m.group(3)))
        return dt.timezone(dt.timedelta(minutes=minutes), name=name)

    if ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:
            pass

    key = name.upper()
    if key in COMMON_TZ_OFFSETS:
        return dt.timezone(dt.timedelta(minutes=COMMON_TZ_OFFSETS[key]), name=name)

    raise ValueError(f"Unsupported timezone '{tz_name}'. Use IANA name or offset like '+09:00'.")


def parse_timestamp(value: Any, default_tz: Optional[dt.tzinfo] = None) -> Optional[dt.datetime]:
    """Parse unix epoch, ISO-8601, or English/Korean Takeout timestamps into UTC datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        if math.isnan(value) or math.isinf(value) or value <= 0:
            return None
        # Heuristic: milliseconds vs seconds
        ts = value / 1000.0 if value > 1e12 else float(value)
        try:
            return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None

    if not isinstance(value, str):
        return None

    s = value.strip()
    if not s:
        return None

    # ISO-8601
    iso_candidate = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        parsed = dt.datetime.fromisoformat(iso_candidate)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=default_tz or dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except ValueError:
        pass

    # Date-only YYYY-MM-DD
    m_date = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", s)
    if m_date:
        y, mo, d = map(int, m_date.groups())
        local_dt = dt.datetime(y, mo, d, 0, 0, 0, tzinfo=default_tz or dt.timezone.utc)
        return local_dt.astimezone(dt.timezone.utc)

    # Korean Takeout format: "2026. 3. 14. 오후 5:15:00 KST" or "2026년 3월 14일 오후 5:15:00"
    m_ko = re.match(
        r"^(\d{4})[.\s년]+\s*(\d{1,2})[.\s월]+\s*(\d{1,2})[.\s일]*"
        r"(오전|오후)?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s+([A-Z]{2,5}|GMT[+-]\d{1,2}(?::\d{2})?))?$",
        s,
    )
    if m_ko:
        y, mo, d = int(m_ko.group(1)), int(m_ko.group(2)), int(m_ko.group(3))
        ampm = m_ko.group(4)
        hh, mm, ss = int(m_ko.group(5)), int(m_ko.group(6)), int(m_ko.group(7) or 0)
        tz_tok = m_ko.group(8)
        if ampm == "오후" and hh < 12:
            hh += 12
        elif ampm == "오전" and hh == 12:
            hh = 0
        tz = _parse_tz_token(tz_tok, default_tz)
        return dt.datetime(y, mo, d, hh, mm, ss, tzinfo=tz).astimezone(dt.timezone.utc)

    # English Takeout format: "Mar 14, 2026, 5:15:00 PM KST" or "Mar 14, 2026, 17:15:00 UTC"
    m_en = re.match(
        r"^([A-Za-z]{3,9})\s+(\d{1,2}),\s*(\d{4}),?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)?(?:\s+([A-Z]{2,5}|GMT[+-]\d{1,2}(?::\d{2})?))?$",
        s,
        re.IGNORECASE,
    )
    if m_en:
        mon_str = m_en.group(1)[:3].lower()
        months = {
            "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
            "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
        }
        if mon_str in months:
            mo = months[mon_str]
            d, y = int(m_en.group(2)), int(m_en.group(3))
            hh, mm, ss = int(m_en.group(4)), int(m_en.group(5)), int(m_en.group(6) or 0)
            ampm = (m_en.group(7) or "").upper()
            tz_tok = m_en.group(8)
            if ampm == "PM" and hh < 12:
                hh += 12
            elif ampm == "AM" and hh == 12:
                hh = 0
            tz = _parse_tz_token(tz_tok, default_tz)
            return dt.datetime(y, mo, d, hh, mm, ss, tzinfo=tz).astimezone(dt.timezone.utc)

    return _parse_local_timestamp(s, default_tz)


# Month names as Takeout pages write them, short and long, without their final dot: English, German, French, Spanish,
# Italian, Portuguese, Dutch, Polish, Russian, Turkish, Indonesian, Swedish, Danish.
_MONTH_WORDS = {
    word: number
    for number, words in enumerate((
        "jan januar january janv janvier ene enero gen gennaio janeiro januari sty stycznia янв января oca ocak",
        "feb februar february févr février febrero febbraio fev fevereiro februari lut lutego февр февраля şub şubat",
        "mar march mär märz mrz mars marzo março mrt maart marca мар марта mart maret",
        "apr april avr avril abr abril aprile kwi kwietnia апр апреля nis nisan",
        "may mai mayo mag maggio maio mei maj maja мая mayıs",
        "jun june juni juin junio giu giugno junho cze czerwca июн июня haz haziran",
        "jul july juli juil juillet julio lug luglio julho lip lipca июл июля tem temmuz",
        "aug august août ago agosto augustus sie sierpnia авг августа ağu ağustos agu agustus augusti",
        "sep sept september septembre septiembre set settembre setembro wrz września сент сентября eyl eylül",
        "oct october okt oktober octobre octubre ott ottobre out outubro paź października окт октября eki ekim",
        "nov november novembre noviembre novembro lis listopada нояб ноября kas kasım",
        "dec december dez dezember déc décembre dic diciembre dicembre dez dezembro gru grudnia дек декабря ara aralık des desember",
    ), start=1)
    for word in words.split()
}
_CLOCK = re.compile(
    r"(?P<before>AM|PM|[ap]\.\s?m\.|上午|下午|午前|午後|오전|오후)?\s*(?<!\d)(?P<h>\d{1,2})[:.](?P<m>\d{2})[:.](?P<s>\d{2})(?!\d)\s*(?P<after>AM|PM|[ap]\.\s?m\.)?",
    re.IGNORECASE,
)
_AFTERNOON = ("p", "下午", "午後", "오후")


def _parse_local_timestamp(s: str, default_tz: Optional[dt.tzinfo]) -> Optional[dt.datetime]:
    """Parse the timestamp line of a Takeout page written in another language or order: '14 Mar 2026, 17:15:00 GMT',
    '14.03.2026, 17:15:00 MEZ', '2026/03/14 17:15:00 JST', '14 de mar. de 2026, 17:15:00 BRT'.

    The line must be a date and a time to the second and nothing else. A date such as 03/04/2026, which can be read two
    ways, is left undated: a wrong month would do more harm than a gap that is reported."""
    if len(s) > 60:
        return None
    clock = _CLOCK.search(s)
    if not clock:
        return None
    date_part, rest = s[:clock.start()].strip(" ,"), s[clock.end():].strip(" ,")
    if not date_part:  # Vietnamese and others put the time first; the zone then ends the line
        m_zone = re.search(r"\s([A-Z]{2,5}|GMT[+-][\d:]+)$", rest)
        date_part, rest = (rest[:m_zone.start()], m_zone.group(1)) if m_zone else (rest, "")
    if rest and not re.match(r"^(?:[A-Z]{2,5}|(?:GMT|UTC)?[+-][\d:]+|GMT[+-][\d:]+|\[[^\]]+\])$", rest):
        return None

    year = month = day = None
    m_ymd = re.match(r"^(\d{4})\s*[年/.\-년]\s*(\d{1,2})\s*[月/.\-월]\s*(\d{1,2})\s*[日.일]?$", date_part)
    m_dotted = re.match(r"^(\d{1,2})[.\-]\s?(\d{1,2})[.\-]\s?(\d{4})(?:\s?г\.?)?$", date_part)
    m_slashed = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", date_part)
    if m_ymd:
        year, month, day = map(int, m_ymd.groups())
    elif m_dotted:
        day, month, year = map(int, m_dotted.groups())
    elif m_slashed:
        first, second, year = map(int, m_slashed.groups())
        if first > 12 or first == second:
            day, month = first, second
        elif second > 12:
            month, day = first, second
        else:
            return None
    else:
        words = [w for w in re.split(r"[\s,.]+", unicodedata.normalize("NFC", date_part).lower()) if w not in ("", "de", "г", "thg")]
        numbers = [int(w) for w in words if w.isdigit()]
        months = [_MONTH_WORDS[w] for w in words if w in _MONTH_WORDS]
        if len(words) == 3 and len(numbers) == 2 and len(months) == 1 and max(numbers) >= 1000:
            year, month, day = max(numbers), months[0], min(numbers)
        elif "thg" in date_part and len(numbers) == 3:
            day, month, year = numbers
        else:
            return None

    hour, minute, second_ = int(clock["h"]), int(clock["m"]), int(clock["s"])
    half = (clock["before"] or clock["after"] or "").lower()
    if half:
        hour = hour % 12 + (12 if half.startswith(_AFTERNOON) else 0)
    # CST on a Chinese page is China's time, not Chicago's.
    zone = None if rest == "CST" and re.search("[年月日]", date_part) else rest
    try:
        return dt.datetime(year, month, day, hour, minute, second_, tzinfo=_parse_tz_token(zone, default_tz)).astimezone(dt.timezone.utc)
    except ValueError:
        return None


def _parse_tz_token(tok: Optional[str], fallback: Optional[dt.tzinfo]) -> dt.tzinfo:
    if not tok:
        return fallback or dt.timezone.utc
    t = tok.strip().upper()
    if t in COMMON_TZ_OFFSETS:
        return dt.timezone(dt.timedelta(minutes=COMMON_TZ_OFFSETS[t]), name=t)
    m_gmt = re.match(r"^GMT([+-])(\d{1,2})(?::?(\d{2}))?$", t)
    if m_gmt:
        sign = 1 if m_gmt.group(1) == "+" else -1
        hh = int(m_gmt.group(2))
        mm = int(m_gmt.group(3) or 0)
        return dt.timezone(dt.timedelta(minutes=sign * (hh * 60 + mm)), name=t)
    return fallback or dt.timezone.utc


def to_iso_utc(ts: Optional[dt.datetime]) -> Optional[str]:
    if ts is None:
        return None
    return ts.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class UsageError(Exception):
    """A mistake in how the engine was called or in what it was given: printed as one JSON message, exit code 2."""


def default_review_year(today: Optional[dt.date] = None) -> int:
    """The review year IS the current year from July on, and the previous year in the first half of a year."""
    d = today or dt.date.today()
    return d.year if d.month >= 7 else d.year - 1


def resolve_period_args(args: argparse.Namespace) -> dt.tzinfo:
    """Fill in args.start and args.end for the review year and check them. The year is the one given (--year, or the
    year of --start, --end or --cutoff), or default_review_year()."""
    try:
        tz = resolve_timezone(args.tz)
    except ValueError as e:
        raise UsageError(str(e)) from None
    for name in ("start", "end", "cutoff"):
        value = getattr(args, name)
        if value:
            try:
                dt.date.fromisoformat(value)
            except ValueError:
                raise UsageError(f"--{name} must be a date like 2026-12-31, got '{value}'.") from None
    given = args.start or args.end or args.cutoff
    year = args.year or (int(given[:4]) if given else default_review_year(dt.datetime.now(tz).date()))
    args.start = args.start or f"{year}-01-01"
    args.end = args.end or f"{max(year, int(args.start[:4]))}-12-31"
    last_day = min(args.cutoff or dt.datetime.now(tz).date().isoformat(), args.end)
    if last_day < args.start:
        raise UsageError(f"The review period starts on {args.start} but stops on {last_day}. Check --year, --start, --end and --cutoff.")
    return tz


def review_period(state: Dict[str, Any], episodes: Sequence[Dict[str, Any]] = ()) -> Tuple[str, str]:
    """The (start, end) dates of the review: the state's period, or the calendar year of the latest dated scene when
    the state holds none."""
    period = state.get("period") or {}
    start = period.get("start")
    if start:
        return start, period.get("end") or period.get("cutoff") or f"{start[:4]}-12-31"
    years = [str(ep.get("date"))[:4] for ep in episodes if re.match(r"^\d{4}-", str(ep.get("date") or ""))]
    year = max(years) if years else str(default_review_year())
    return f"{year}-01-01", f"{year}-12-31"


def year_label(start: str, end: str) -> str:
    return start[:4] if start[:4] == end[:4] else f"{start[:4]}–{end[:4]}"


MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def end_label(end: str, is_ko: bool, years_later: int = 0) -> str:
    """The name of the moment the period ends (or that many years later): 'End of 2026', or 'Jun 2027' for a period
    that does not end in December."""
    year, month = int(end[:4]) + years_later, int(end[5:7])
    if month == 12:
        return f"{year}년 말" if is_ko else f"End of {year}"
    return f"{year}년 {month}월" if is_ko else f"{MONTHS_EN[month - 1]} {year}"


def make_period_bounds(
    start_date: str, end_date: str, cutoff_date: Optional[str], tz: dt.tzinfo
) -> Tuple[dt.datetime, dt.datetime, str]:
    """Return (start_utc, cutoff_end_utc, effective_cutoff_str) inclusive of full calendar days in tz."""
    s_y, s_m, s_d = map(int, start_date.split("-"))
    e_y, e_m, e_d = map(int, end_date.split("-"))
    start_local = dt.datetime(s_y, s_m, s_d, 0, 0, 0, tzinfo=tz)
    end_local_date = dt.date(e_y, e_m, e_d)

    if cutoff_date:
        c_y, c_m, c_d = map(int, cutoff_date.split("-"))
        eff_date = min(dt.date(c_y, c_m, c_d), end_local_date)
    else:
        today_local = dt.datetime.now(tz).date()
        eff_date = min(today_local, end_local_date)

    cutoff_local = dt.datetime(eff_date.year, eff_date.month, eff_date.day, 23, 59, 59, 999999, tzinfo=tz)
    return start_local.astimezone(dt.timezone.utc), cutoff_local.astimezone(dt.timezone.utc), eff_date.isoformat()


# =============================================================================
# 2. Canonical Data Structures (IR)
# =============================================================================

@dataclasses.dataclass
class CanonicalMessage:
    turn_idx: int
    role: str  # user | assistant | system | tool | note
    timestamp: Optional[str]  # ISO-8601 UTC or None
    text: str


@dataclasses.dataclass
class CanonicalThread:
    platform: str  # chatgpt | claude | gemini | local_notes
    thread_id: str
    thread_type: str  # ordinary | project | estimated_session | document
    project_name: Optional[str]
    title: str
    created_at: Optional[str]
    updated_at: Optional[str]
    messages: List[CanonicalMessage]
    source_meta: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "platform": self.platform,
            "thread_id": self.thread_id,
            "thread_type": self.thread_type,
            "project_name": self.project_name,
            "title": self.title,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "messages": [dataclasses.asdict(m) for m in self.messages],
            "source_meta": self.source_meta,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "CanonicalThread":
        return cls(
            platform=d["platform"],
            thread_id=d["thread_id"],
            thread_type=d.get("thread_type", "ordinary"),
            project_name=d.get("project_name"),
            title=d.get("title", "(untitled)"),
            created_at=d.get("created_at"),
            updated_at=d.get("updated_at"),
            messages=[CanonicalMessage(**m) for m in d.get("messages", [])],
            source_meta=dict(d.get("source_meta", {})),
        )


# =============================================================================
# 3. HTML Cleaning & Gemini HTML Parser
# =============================================================================

class _SimpleHTMLToText(HTMLParser):
    BLOCK_TAGS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "pre", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in ("script", "style"):
            self._skip_depth += 1
        elif t in self.BLOCK_TAGS and self._skip_depth == 0:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style") and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t in self.BLOCK_TAGS and self._skip_depth == 0:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self.parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self.parts)
        raw = re.sub(r"[ \t]+\n", "\n", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


def html_to_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    parser = _SimpleHTMLToText()
    parser.feed(raw_html)
    parser.close()
    return parser.get_text()


class _GeminiTakeoutHTMLParser(HTMLParser):
    """Extract outer-cell entries (header + content cells) from Google Takeout MyActivity.html."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.entries: List[Dict[str, Any]] = []
        self._in_outer = False
        self._outer_depth = 0
        self._cell_kind: Optional[str] = None  # "header" | "content"
        self._cell_depth = 0
        self._current_header: List[str] = []
        self._current_cells: List[str] = []
        self._buf: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""
        t = tag.lower()

        if not self._in_outer and t == "div" and "outer-cell" in cls:
            self._in_outer = True
            self._outer_depth = 1
            self._current_header = []
            self._current_cells = []
            self._cell_kind = None
            return

        if self._in_outer:
            if t == "div":
                self._outer_depth += 1
            if self._cell_kind is None and t == "div":
                if "header-cell" in cls:
                    self._cell_kind = "header"
                    self._cell_depth = 1
                    self._buf = []
                    return
                if "content-cell" in cls:
                    self._cell_kind = "content"
                    self._cell_depth = 1
                    self._buf = []
                    return
            if self._cell_kind is not None:
                if t == "div":
                    self._cell_depth += 1
                if t in ("br", "p", "li", "div", "h1", "h2", "h3", "pre"):
                    self._buf.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if not self._in_outer:
            return
        if self._cell_kind is not None:
            if t in ("p", "li", "h1", "h2", "h3", "pre"):
                self._buf.append("\n")
            if t == "div":
                self._cell_depth -= 1
                if self._cell_depth <= 0:
                    text = "".join(self._buf)
                    text = re.sub(r"[ \t]+\n", "\n", text)
                    text = re.sub(r"\n{3,}", "\n\n", text).strip()
                    if text:
                        if self._cell_kind == "header":
                            self._current_header.append(text)
                        else:
                            self._current_cells.append(text)
                    self._cell_kind = None
                    self._buf = []
        if t == "div":
            self._outer_depth -= 1
            if self._outer_depth <= 0:
                if self._current_cells:
                    self.entries.append({
                        "header": " ".join(self._current_header),
                        "cells": self._current_cells,
                    })
                self._in_outer = False
                self._current_header = []
                self._current_cells = []

    def handle_data(self, data: str) -> None:
        if self._cell_kind is not None:
            self._buf.append(data)


# =============================================================================
# 4. Input Discovery & Schema Probe
# =============================================================================

def mask_schema(obj: Any, max_depth: int = 4) -> Any:
    """Return a value-masked schema probe (keys and types only, zero private text)."""
    if max_depth <= 0:
        return type(obj).__name__
    if isinstance(obj, dict):
        out = {}
        for k in list(obj.keys())[:25]:
            out[str(k)] = mask_schema(obj[k], max_depth - 1)
        if len(obj) > 25:
            out["__extra_keys__"] = len(obj) - 25
        return out
    if isinstance(obj, list):
        if not obj:
            return ["empty"]
        return [mask_schema(obj[0], max_depth - 1), f"__len__:{len(obj)}"]
    return type(obj).__name__


def _extract_chatgpt_content(content: Any) -> str:
    if not isinstance(content, dict):
        return str(content) if content else ""
    ctype = content.get("content_type", "")
    parts = content.get("parts")
    if isinstance(parts, list):
        rendered: List[str] = []
        for p in parts:
            if isinstance(p, str):
                if p.strip():
                    rendered.append(p)
            elif isinstance(p, dict):
                if isinstance(p.get("text"), str) and p["text"].strip():
                    rendered.append(p["text"])
                else:
                    pct = p.get("content_type", "object")
                    rendered.append(f"[attachment: {pct}]")
        if rendered:
            return "\n".join(rendered).strip()
    if isinstance(content.get("text"), str) and content["text"].strip():
        return content["text"].strip()
    if ctype and ctype not in ("text", "multimodal_text"):
        return f"[{ctype}]"
    return ""


def parse_chatgpt_conversations(
    data: List[Dict[str, Any]], origin: str
) -> List[CanonicalThread]:
    threads: List[CanonicalThread] = []
    for idx, conv in enumerate(data):
        if not isinstance(conv, dict) or "mapping" not in conv:
            continue
        mapping = conv.get("mapping") or {}
        if not isinstance(mapping, dict):
            continue

        conv_id = str(conv.get("id") or conv.get("conversation_id") or f"chatgpt-{idx}")
        title = str(conv.get("title") or "(untitled)").strip()
        created_dt = parse_timestamp(conv.get("create_time"))
        updated_dt = parse_timestamp(conv.get("update_time"))

        # Check alternative branches among user/assistant nodes
        has_alt_branches = False
        for node in mapping.values():
            if not isinstance(node, dict):
                continue
            children = node.get("children") or []
            if len(children) > 1:
                non_empty_children = 0
                for cid in children:
                    cnode = mapping.get(cid)
                    if isinstance(cnode, dict) and isinstance(cnode.get("message"), dict):
                        role = (cnode["message"].get("author") or {}).get("role")
                        if role in ("user", "assistant"):
                            non_empty_children += 1
                if non_empty_children > 1:
                    has_alt_branches = True
                    break

        # Trace active branch from current_node back to root
        chain_nodes: List[Dict[str, Any]] = []
        cur = conv.get("current_node")
        visited = set()
        while cur and cur in mapping and cur not in visited:
            visited.add(cur)
            node = mapping[cur]
            if isinstance(node, dict):
                chain_nodes.append(node)
                cur = node.get("parent")
            else:
                break
        chain_nodes.reverse()

        # Fallback if current_node missing or yielded no messages
        if not chain_nodes:
            nodes_with_msg = [
                n for n in mapping.values()
                if isinstance(n, dict) and isinstance(n.get("message"), dict)
            ]
            nodes_with_msg.sort(key=lambda n: float((n["message"].get("create_time") or 0)))
            chain_nodes = nodes_with_msg

        messages: List[CanonicalMessage] = []
        turn_idx = 0
        for node in chain_nodes:
            msg = node.get("message")
            if not isinstance(msg, dict):
                continue
            meta = msg.get("metadata") or {}
            if meta.get("is_visually_hidden_from_conversation"):
                continue
            role = (msg.get("author") or {}).get("role") or "unknown"
            if role == "system":
                continue
            if role not in ("user", "assistant", "tool"):
                role = "assistant" if role == "model" else "tool"
            text = _extract_chatgpt_content(msg.get("content"))
            if not text:
                continue
            msg_dt = parse_timestamp(msg.get("create_time"))
            messages.append(CanonicalMessage(
                turn_idx=turn_idx,
                role=role,
                timestamp=to_iso_utc(msg_dt),
                text=text,
            ))
            turn_idx += 1

        # Detect project / gizmo association
        gizmo_id = conv.get("gizmo_id") or conv.get("conversation_template_id")
        project_name = conv.get("project_name") or (f"gizmo:{gizmo_id}" if gizmo_id else None)
        thread_type = "project" if project_name else "ordinary"

        threads.append(CanonicalThread(
            platform="chatgpt",
            thread_id=conv_id,
            thread_type=thread_type,
            project_name=project_name,
            title=title,
            created_at=to_iso_utc(created_dt),
            updated_at=to_iso_utc(updated_dt),
            messages=messages,
            source_meta={
                "origin_file": origin,
                "truncated_or_missing_branches": has_alt_branches,
            },
        ))
    return threads


def _extract_claude_msg_text(msg: Dict[str, Any]) -> str:
    parts: List[str] = []
    content = msg.get("content")
    if isinstance(content, list) and content:
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type", "text")
            if btype == "text" and isinstance(block.get("text"), str) and block["text"].strip():
                parts.append(block["text"].strip())
            elif btype == "tool_use":
                tname = block.get("name", "tool")
                parts.append(f"[tool_use: {tname}]")
    if not parts and isinstance(msg.get("text"), str) and msg["text"].strip():
        parts.append(msg["text"].strip())

    # Note attachment filenames without dumping binaries
    for key in ("attachments", "files"):
        items = msg.get(key)
        if isinstance(items, list):
            for it in items:
                if isinstance(it, dict):
                    fname = it.get("file_name") or it.get("name")
                    if fname:
                        parts.append(f"[attachment: {fname}]")
    return "\n".join(parts).strip()


def parse_claude_conversations(
    data: List[Dict[str, Any]],
    projects_map: Dict[str, str],
    origin: str,
) -> List[CanonicalThread]:
    threads: List[CanonicalThread] = []
    for idx, conv in enumerate(data):
        if not isinstance(conv, dict) or "chat_messages" not in conv:
            continue
        conv_id = str(conv.get("uuid") or conv.get("id") or f"claude-{idx}")
        title = str(conv.get("name") or conv.get("title") or "(untitled)").strip()
        created_dt = parse_timestamp(conv.get("created_at"))
        updated_dt = parse_timestamp(conv.get("updated_at"))

        proj_uuid = conv.get("project_uuid")
        proj_obj = conv.get("project") if isinstance(conv.get("project"), dict) else None
        project_name = None
        if proj_obj and proj_obj.get("name"):
            project_name = str(proj_obj["name"])
        elif proj_uuid and str(proj_uuid) in projects_map:
            project_name = projects_map[str(proj_uuid)]
        elif proj_uuid:
            project_name = f"project:{proj_uuid}"
        thread_type = "project" if project_name else "ordinary"

        raw_msgs = conv.get("chat_messages") or []
        messages: List[CanonicalMessage] = []
        for turn_idx, m in enumerate(raw_msgs):
            if not isinstance(m, dict):
                continue
            sender = (m.get("sender") or m.get("role") or "").lower()
            role = "user" if sender in ("human", "user") else "assistant"
            text = _extract_claude_msg_text(m)
            if not text:
                continue
            msg_dt = parse_timestamp(m.get("created_at") or m.get("updated_at"))
            messages.append(CanonicalMessage(
                turn_idx=len(messages),
                role=role,
                timestamp=to_iso_utc(msg_dt),
                text=text,
            ))

        threads.append(CanonicalThread(
            platform="claude",
            thread_id=conv_id,
            thread_type=thread_type,
            project_name=project_name,
            title=title,
            created_at=to_iso_utc(created_dt),
            updated_at=to_iso_utc(updated_dt),
            messages=messages,
            source_meta={
                "origin_file": origin,
                "truncated_or_missing_branches": False,
            },
        ))
    return threads


def _strip_gemini_prompt_prefix(title: str) -> str:
    s = title.strip()
    prefixes = [
        "Prompted ",
        "Prompted:",
        "프롬프트 입력:",
        "프롬프트 입력 ",
        "입력한 프롬프트:",
        "Gemini 앱에서 ",
    ]
    for p in prefixes:
        if s.startswith(p):
            return s[len(p):].strip()
    return s


def _sessionize_gemini_events(
    events: List[Dict[str, Any]],
    tz: dt.tzinfo,
    session_gap_minutes: int,
    origin: str,
) -> List[CanonicalThread]:
    """Group prompt-level Gemini Takeout events into estimated sessions by local day + time gap."""
    # Sort chronologically; put undated events last
    dated = [e for e in events if e.get("dt_utc") is not None]
    undated = [e for e in events if e.get("dt_utc") is None]
    dated.sort(key=lambda e: (e["dt_utc"], e.get("prompt", "")))

    sessions: List[List[Dict[str, Any]]] = []
    gap_delta = dt.timedelta(minutes=session_gap_minutes)

    for ev in dated:
        if not sessions:
            sessions.append([ev])
            continue
        prev = sessions[-1][-1]
        same_local_day = prev["dt_utc"].astimezone(tz).date() == ev["dt_utc"].astimezone(tz).date()
        within_gap = (ev["dt_utc"] - prev["dt_utc"]) <= gap_delta
        if same_local_day and within_gap:
            sessions[-1].append(ev)
        else:
            sessions.append([ev])

    threads: List[CanonicalThread] = []
    for sess in sessions:
        first_dt = sess[0]["dt_utc"]
        last_dt = sess[-1]["dt_utc"]
        first_prompt = sess[0]["prompt"]
        seed_str = f"gemini|{to_iso_utc(first_dt)}|{first_prompt[:120]}"
        tid = "gem-" + hashlib.sha256(seed_str.encode("utf-8")).hexdigest()[:16]
        title = (first_prompt.splitlines()[0][:80] if first_prompt else "(untitled)").strip()

        messages: List[CanonicalMessage] = []
        for ev in sess:
            ts_iso = to_iso_utc(ev["dt_utc"])
            if ev.get("prompt"):
                messages.append(CanonicalMessage(
                    turn_idx=len(messages),
                    role="user",
                    timestamp=ts_iso,
                    text=ev["prompt"],
                ))
            if ev.get("response"):
                messages.append(CanonicalMessage(
                    turn_idx=len(messages),
                    role="assistant",
                    timestamp=ts_iso,
                    text=ev["response"],
                ))

        threads.append(CanonicalThread(
            platform="gemini",
            thread_id=tid,
            thread_type="estimated_session",
            project_name=None,
            title=title,
            created_at=to_iso_utc(first_dt),
            updated_at=to_iso_utc(last_dt),
            messages=messages,
            source_meta={
                "origin_file": origin,
                "estimated_session_gap_minutes": session_gap_minutes,
                "source_event_count": len(sess),
                "truncated_or_missing_branches": False,
            },
        ))

    # Undated events kept separate so they never pollute dated periods silently
    for idx, ev in enumerate(undated):
        seed_str = f"gemini-undated|{idx}|{ev.get('prompt', '')[:120]}"
        tid = "gem-u-" + hashlib.sha256(seed_str.encode("utf-8")).hexdigest()[:12]
        messages = []
        if ev.get("prompt"):
            messages.append(CanonicalMessage(0, "user", None, ev["prompt"]))
        if ev.get("response"):
            messages.append(CanonicalMessage(len(messages), "assistant", None, ev["response"]))
        threads.append(CanonicalThread(
            platform="gemini",
            thread_id=tid,
            thread_type="estimated_session",
            project_name=None,
            title=(ev.get("prompt", "(undated)")[:80]).strip(),
            created_at=None,
            updated_at=None,
            messages=messages,
            source_meta={
                "origin_file": origin,
                "undated": True,
                "truncated_or_missing_branches": False,
            },
        ))

    return threads


def extract_gemini_json_events(
    data: List[Dict[str, Any]],
    tz: dt.tzinfo,
    origin: str,
) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        header = str(item.get("header") or "")
        products = item.get("products") or []
        prod_str = " ".join(str(p) for p in products) if isinstance(products, list) else ""
        if "gemini" not in header.lower() and "gemini" not in prod_str.lower():
            continue
        prompt = _strip_gemini_prompt_prefix(str(item.get("title") or ""))
        resp_parts: List[str] = []
        for sh in item.get("safeHtmlItem") or []:
            if isinstance(sh, dict) and isinstance(sh.get("html"), str):
                cleaned = html_to_text(sh["html"])
                if cleaned:
                    resp_parts.append(cleaned)
        response = "\n\n".join(resp_parts).strip()
        if not prompt and not response:
            continue
        ev_dt = parse_timestamp(item.get("time"), default_tz=tz)
        events.append({"dt_utc": ev_dt, "prompt": prompt, "response": response, "origin": origin})
    return events


def extract_gemini_html_events(
    raw_html: str,
    tz: dt.tzinfo,
    origin: str,
) -> List[Dict[str, Any]]:
    parser = _GeminiTakeoutHTMLParser()
    parser.feed(raw_html)
    parser.close()

    events: List[Dict[str, Any]] = []
    for entry in parser.entries:
        header = entry.get("header", "")
        cells = entry.get("cells", [])
        if not cells:
            continue
        # Guard against mixed Takeout HTML: if header or caption explicitly names a non-Gemini product, skip
        meta_blob = (header + " " + " ".join(cells[1:])).lower()
        if header and "gemini" not in meta_blob:
            continue

        main = cells[0]
        lines = [ln.strip() for ln in main.splitlines() if ln.strip()]
        if not lines:
            continue

        ts_idx = None
        ev_dt = None
        for i, ln in enumerate(lines):
            parsed = parse_timestamp(ln, default_tz=tz)
            if parsed is not None:
                ts_idx = i
                ev_dt = parsed
                break

        if ts_idx is not None:
            prompt_lines = lines[:ts_idx]
            resp_lines = lines[ts_idx + 1:]
        else:
            prompt_lines = lines[:1]
            resp_lines = lines[1:]

        prompt = _strip_gemini_prompt_prefix("\n".join(prompt_lines))
        response = "\n".join(resp_lines).strip()
        if not prompt and not response:
            continue
        events.append({"dt_utc": ev_dt, "prompt": prompt, "response": response, "origin": origin})

    return events


def parse_gemini_json(
    data: List[Dict[str, Any]],
    tz: dt.tzinfo,
    session_gap_minutes: int,
    origin: str,
) -> List[CanonicalThread]:
    events = extract_gemini_json_events(data, tz, origin)
    return _sessionize_gemini_events(events, tz, session_gap_minutes, origin)


def parse_gemini_html(
    raw_html: str,
    tz: dt.tzinfo,
    session_gap_minutes: int,
    origin: str,
) -> List[CanonicalThread]:
    events = extract_gemini_html_events(raw_html, tz, origin)
    return _sessionize_gemini_events(events, tz, session_gap_minutes, origin)


def parse_markdown_note(
    text: str,
    origin: str,
    filename: str,
    mtime_utc: Optional[dt.datetime],
    tz: dt.tzinfo,
) -> CanonicalThread:
    title = Path(filename).stem
    body = text.strip()
    note_dt: Optional[dt.datetime] = None
    date_source = "unknown"

    # YAML frontmatter extraction (lightweight, zero dependency)
    fm_match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", body, re.DOTALL)
    if fm_match:
        fm_raw, body = fm_match.group(1), fm_match.group(2).strip()
        for line in fm_raw.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            k = k.strip().lower()
            v = v.strip().strip('"').strip("'")
            if k == "title" and v:
                title = v
            elif k in ("date", "created", "created_at", "updated", "updated_at") and note_dt is None:
                parsed = parse_timestamp(v, default_tz=tz)
                if parsed is not None:
                    note_dt = parsed
                    date_source = f"frontmatter:{k}"

    # Fallback: YYYY-MM-DD in filename
    if note_dt is None:
        m = re.search(r"(\d{4}-\d{2}-\d{2})", filename)
        if m:
            note_dt = parse_timestamp(m.group(1), default_tz=tz)
            date_source = "filename"

    # Fallback: mtime
    if note_dt is None and mtime_utc is not None:
        note_dt = mtime_utc
        date_source = "mtime"

    tid = "note-" + hashlib.sha256(origin.encode("utf-8")).hexdigest()[:16]
    ts_iso = to_iso_utc(note_dt)
    return CanonicalThread(
        platform="local_notes",
        thread_id=tid,
        thread_type="document",
        project_name=None,
        title=title,
        created_at=ts_iso,
        updated_at=ts_iso,
        messages=[CanonicalMessage(0, "note", ts_iso, body)] if body else [],
        source_meta={
            "origin_file": origin,
            "date_source": date_source,
            "truncated_or_missing_branches": False,
        },
    )


def _detect_json_format(obj: Any) -> str:
    """Identify JSON export type by structure rather than filename."""
    if isinstance(obj, dict) and obj.get("bundle_type") == "ices_prepared_bundle":
        return "ices_bundle"
    if isinstance(obj, list):
        if not obj:
            return "empty_list"
        sample = next((x for x in obj if isinstance(x, dict)), None)
        if sample is None:
            return "unknown"
        if "mapping" in sample and ("current_node" in sample or "create_time" in sample):
            return "chatgpt_conversations"
        if "chat_messages" in sample and ("uuid" in sample or "created_at" in sample):
            return "claude_conversations"
        if "uuid" in sample and "prompt_template" in sample or ("uuid" in sample and "docs" in sample and "name" in sample):
            return "claude_projects"
        if "header" in sample and "time" in sample and (
            "gemini" in str(sample.get("header", "")).lower()
            or any("gemini" in str(p).lower() for p in (sample.get("products") or []))
        ):
            return "gemini_takeout_json"
    return "unknown"


@dataclasses.dataclass
class LoadResult:
    threads: List[CanonicalThread]
    diagnostics: List[Dict[str, Any]]
    exclusions: List[str]
    bundle_state: Optional[Dict[str, Any]] = None


def load_inputs(
    input_paths: Sequence[str],
    tz: dt.tzinfo,
    session_gap_minutes: int = 30,
) -> LoadResult:
    """Load ZIPs, JSONs, HTMLs, Markdown files, directories, or ices_bundle.json."""
    raw_threads: List[CanonicalThread] = []
    gemini_events_pool: List[Dict[str, Any]] = []
    diagnostics: List[Dict[str, Any]] = []
    exclusions: List[str] = []
    binary_skipped_count = 0
    bundle_state: Optional[Dict[str, Any]] = None

    # Collect virtual files: (origin_label, ext, loader_fn, mtime_utc)
    sources: List[Tuple[str, str, Any, Optional[dt.datetime]]] = []

    def _collect_path(p: Path) -> None:
        nonlocal binary_skipped_count
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file():
                    _collect_path(child)
            return

        ext = p.suffix.lower()
        if ext in BINARY_SKIP_EXTENSIONS:
            binary_skipped_count += 1
            return

        if ext == ".zip":
            try:
                zf = zipfile.ZipFile(p, "r")
            except zipfile.BadZipFile:
                diagnostics.append({"source": str(p), "status": "error", "reason": "bad_zip_file"})
                return
            with zf:
                for info in sorted(zf.infolist(), key=lambda i: i.filename):
                    if info.is_dir():
                        continue
                    inner_ext = Path(info.filename).suffix.lower()
                    if inner_ext in BINARY_SKIP_EXTENSIONS:
                        binary_skipped_count += 1
                        continue
                    if inner_ext not in (".json", ".html", ".htm", ".md", ".markdown"):
                        continue
                    try:
                        raw_bytes = zf.read(info.filename)
                    except (zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError, EOFError, OSError) as e:
                        diagnostics.append({"source": f"{p.name}::{info.filename}", "status": "error", "reason": f"unreadable_file: {e}"})
                        continue
                    info_dt = dt.datetime(*info.date_time, tzinfo=dt.timezone.utc)
                    origin = f"{p.name}::{info.filename}"
                    sources.append((origin, inner_ext, raw_bytes, info_dt))
            return

        if ext in (".json", ".html", ".htm", ".md", ".markdown"):
            mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, tz=dt.timezone.utc)
            sources.append((str(p), ext, p.read_bytes(), mtime))

    for inp in input_paths:
        p = Path(inp)
        if not p.exists():
            diagnostics.append({"source": inp, "status": "error", "reason": "file_not_found"})
            continue
        _collect_path(p)

    # First pass: collect Claude projects.json maps across all sources
    claude_projects: Dict[str, str] = {}
    parsed_json_cache: Dict[str, Tuple[str, Any]] = {}

    for origin, ext, raw_bytes, _mtime in sources:
        if ext != ".json":
            continue
        try:
            obj = json.loads(raw_bytes.decode("utf-8-sig"))
        except Exception as e:
            diagnostics.append({"source": origin, "status": "error", "reason": f"json_decode_error: {e}"})
            continue
        fmt = _detect_json_format(obj)
        parsed_json_cache[origin] = (fmt, obj)
        if fmt == "claude_projects" and isinstance(obj, list):
            for proj in obj:
                if isinstance(proj, dict) and proj.get("uuid"):
                    claude_projects[str(proj["uuid"])] = str(proj.get("name") or proj["uuid"])
            diagnostics.append({"source": origin, "detected_format": fmt, "projects_indexed": len(obj)})

    # Second pass: parse conversations & notes
    for origin, ext, raw_bytes, mtime in sources:
        if ext == ".json":
            if origin not in parsed_json_cache:
                continue
            fmt, obj = parsed_json_cache[origin]
            if fmt == "claude_projects":
                continue
            elif fmt == "ices_bundle":
                threads = [CanonicalThread.from_dict(t) for t in obj.get("threads", [])]
                raw_threads.extend(threads)
                bundle_state = obj.get("state")
                diagnostics.append({"source": origin, "detected_format": fmt, "threads_loaded": len(threads)})
            elif fmt == "chatgpt_conversations":
                threads = parse_chatgpt_conversations(obj, origin)
                raw_threads.extend(threads)
                diagnostics.append({"source": origin, "detected_format": fmt, "threads_loaded": len(threads)})
            elif fmt == "claude_conversations":
                threads = parse_claude_conversations(obj, claude_projects, origin)
                raw_threads.extend(threads)
                diagnostics.append({"source": origin, "detected_format": fmt, "threads_loaded": len(threads)})
            elif fmt == "gemini_takeout_json":
                evs = extract_gemini_json_events(obj, tz, origin)
                gemini_events_pool.extend(evs)
                diagnostics.append({
                    "source": origin,
                    "detected_format": fmt,
                    "raw_events": len(evs),
                })
            elif fmt == "empty_list":
                diagnostics.append({"source": origin, "detected_format": fmt, "threads_loaded": 0})
            else:
                diagnostics.append({
                    "source": origin,
                    "detected_format": "unknown_json",
                    "masked_schema": mask_schema(obj),
                })
        elif ext in (".html", ".htm"):
            text = raw_bytes.decode("utf-8-sig", errors="replace")
            if "outer-cell" in text and "gemini" in text.lower():
                evs = extract_gemini_html_events(text, tz, origin)
                gemini_events_pool.extend(evs)
                diagnostics.append({
                    "source": origin,
                    "detected_format": "gemini_takeout_html",
                    "raw_events": len(evs),
                })
            else:
                diagnostics.append({"source": origin, "detected_format": "ignored_html"})
        elif ext in (".md", ".markdown"):
            text = raw_bytes.decode("utf-8-sig", errors="replace")
            fname = origin.split("::")[-1]
            thread = parse_markdown_note(text, origin, fname, mtime, tz)
            raw_threads.append(thread)
            diagnostics.append({"source": origin, "detected_format": "local_markdown", "threads_loaded": 1})

    # Merge & deduplicate Gemini raw events across split Takeout archives before sessionizing
    if gemini_events_pool:
        seen_ev = set()
        dedup_gem_events: List[Dict[str, Any]] = []
        gem_dup_count = 0
        for ev in gemini_events_pool:
            ev_key = (
                to_iso_utc(ev.get("dt_utc")),
                (ev.get("prompt") or "").strip(),
                (ev.get("response") or "")[:160].strip(),
            )
            if ev_key in seen_ev:
                gem_dup_count += 1
                continue
            seen_ev.add(ev_key)
            dedup_gem_events.append(ev)
        if gem_dup_count > 0:
            exclusions.append(f"duplicate_gemini_events_merged:{gem_dup_count}")
        origins_used = sorted({ev.get("origin", "gemini") for ev in dedup_gem_events})
        origin_summary = origins_used[0] if len(origins_used) == 1 else f"merged:{len(origins_used)}_files"
        gem_threads = _sessionize_gemini_events(dedup_gem_events, tz, session_gap_minutes, origin_summary)
        raw_threads.extend(gem_threads)

    if binary_skipped_count > 0:
        exclusions.append(f"binary_media_skipped:{binary_skipped_count}")

    # Deduplicate by (platform, thread_id) across split ZIPs
    dedup: Dict[Tuple[str, str], CanonicalThread] = {}
    dup_count = 0
    for th in raw_threads:
        key = (th.platform, th.thread_id)
        if key not in dedup:
            dedup[key] = th
        else:
            dup_count += 1
            existing = dedup[key]
            # Keep whichever has more messages or newer updated_at
            if len(th.messages) > len(existing.messages) or (
                len(th.messages) == len(existing.messages)
                and (th.updated_at or "") > (existing.updated_at or "")
            ):
                dedup[key] = th

    if dup_count > 0:
        exclusions.append(f"duplicate_threads_merged:{dup_count}")

    return LoadResult(
        threads=list(dedup.values()),
        diagnostics=diagnostics,
        exclusions=exclusions,
        bundle_state=bundle_state,
    )


def input_problems(res: LoadResult, input_paths: Sequence[str]) -> List[str]:
    """What keeps the inputs from being used: a file that is missing or damaged, or no conversation at all. A damaged
    file inside an export counts when it is one that holds conversations."""
    given = {str(p) for p in input_paths}
    problems = []
    for d in res.diagnostics:
        if d.get("status") == "error":
            name = re.split(r"::|/|\\\\", d["source"])[-1].lower()
            if d["source"] in given or re.match(r"^(conversations.*|myactivity)\.(json|html?)$", name):
                problems.append(f"{d['source']}: {d['reason']}")
    if not res.threads and not problems:
        problems.append("no ChatGPT, Claude or Gemini conversations and no notes were found in: " + ", ".join(input_paths))
    return problems


def load_checked_inputs(args: argparse.Namespace, tz: dt.tzinfo) -> LoadResult:
    res = load_inputs(args.inputs, tz=tz, session_gap_minutes=args.gemini_session_gap)
    problems = input_problems(res, args.inputs)
    if problems:
        raise UsageError("These files cannot be used, so nothing was written. " + " | ".join(problems))
    return res


def input_warnings(res: LoadResult) -> List[Dict[str, Any]]:
    undated = sum(1 for th in res.threads if th.platform == "gemini" and th.source_meta.get("undated"))
    return [{
        "code": "GEMINI_DATES_NOT_READ",
        "records": undated,
        "message": f"{undated} Gemini record(s) carry a date this engine cannot read and are left out of the review. Export My Activity again and choose JSON instead of HTML.",
    }] if undated else []


# =============================================================================
# 5. Period Filtering, Gap Detection & Month-Stratified Sampling
# =============================================================================

def analyze_thread_period(
    th: CanonicalThread,
    start_utc: dt.datetime,
    cutoff_utc: dt.datetime,
    tz: dt.tzinfo,
) -> Dict[str, Any]:
    """Check whether thread has activity in [start_utc, cutoff_utc] (including older chats continued in period)."""
    in_period_turns = 0
    pre_period_turns = 0
    post_cutoff_turns = 0
    in_period_dates: List[dt.date] = []

    for m in th.messages:
        m_dt = parse_timestamp(m.timestamp)
        if m_dt is None:
            continue
        if m_dt < start_utc:
            pre_period_turns += 1
        elif m_dt <= cutoff_utc:
            in_period_turns += 1
            in_period_dates.append(m_dt.astimezone(tz).date())
        else:
            post_cutoff_turns += 1

    # Fallback when messages lack timestamps: rely on updated_at / created_at
    fallback_in_period = False
    if in_period_turns == 0 and pre_period_turns == 0 and post_cutoff_turns == 0:
        ref_dt = parse_timestamp(th.updated_at) or parse_timestamp(th.created_at)
        if ref_dt is not None and start_utc <= ref_dt <= cutoff_utc:
            fallback_in_period = True
            in_period_dates.append(ref_dt.astimezone(tz).date())

    is_in_period = (in_period_turns > 0) or fallback_in_period
    rep_month = None
    rep_date = None
    if in_period_dates:
        in_period_dates.sort()
        rep_date = in_period_dates[0].isoformat()
        rep_month = in_period_dates[0].strftime("%Y-%m")

    return {
        "in_period": is_in_period,
        "continued_from_prior_period": is_in_period and pre_period_turns > 0,
        "in_period_turns": in_period_turns if in_period_turns > 0 else (len(th.messages) if fallback_in_period else 0),
        "pre_period_turns": pre_period_turns,
        "post_cutoff_turns": post_cutoff_turns,
        "rep_date": rep_date,
        "rep_month": rep_month,
        "active_dates": sorted({d.isoformat() for d in in_period_dates}),
    }


def detect_date_gaps(
    active_dates_iso: Iterable[str],
    start_date_iso: str,
    cutoff_date_iso: str,
    min_gap_days: int = 14,
) -> List[str]:
    """Return contiguous inactivity spans >= min_gap_days within [start_date, cutoff_date]."""
    start_d = dt.date.fromisoformat(start_date_iso)
    end_d = dt.date.fromisoformat(cutoff_date_iso)
    dates = sorted({dt.date.fromisoformat(d) for d in active_dates_iso if start_date_iso <= d <= cutoff_date_iso})
    if not dates:
        if (end_d - start_d).days + 1 >= min_gap_days:
            return [f"{start_date_iso}..{cutoff_date_iso}"]
        return []

    gaps: List[str] = []
    # Gap before first active date
    if (dates[0] - start_d).days >= min_gap_days:
        gaps.append(f"{start_d.isoformat()}..{(dates[0] - dt.timedelta(days=1)).isoformat()}")
    # Internal gaps
    for prev_d, curr_d in zip(dates, dates[1:]):
        span = (curr_d - prev_d).days - 1
        if span >= min_gap_days:
            g_start = prev_d + dt.timedelta(days=1)
            g_end = curr_d - dt.timedelta(days=1)
            gaps.append(f"{g_start.isoformat()}..{g_end.isoformat()}")
    # Gap after last active date
    if (end_d - dates[-1]).days >= min_gap_days:
        gaps.append(f"{(dates[-1] + dt.timedelta(days=1)).isoformat()}..{end_d.isoformat()}")
    return gaps


def allocate_stratified_counts(
    month_counts: Dict[str, int],
    target_k: int,
    tie_seed: Optional[str] = None,
) -> Dict[str, int]:
    """Hamilton / Largest Remainder proportional allocation with seeded unbiased tie-breaking."""
    total = sum(month_counts.values())
    if target_k <= 0 or total <= 0:
        return {m: 0 for m in month_counts}
    if target_k >= total:
        return dict(month_counts)

    exact = {m: (cnt * target_k) / total for m, cnt in month_counts.items()}
    alloc = {m: int(math.floor(val)) for m, val in exact.items()}
    remainder = target_k - sum(alloc.values())

    # Break equal-remainder ties with a seeded shuffle to avoid systematic early-month bias
    months = sorted(month_counts.keys())
    if tie_seed is not None:
        rng = random.Random(tie_seed)
        tie_order = {m: rng.random() for m in months}
    else:
        tie_order = {m: idx for idx, m in enumerate(months)}

    ranked = sorted(
        months,
        key=lambda m: (-round(exact[m] - alloc[m], 12), tie_order[m]),
    )
    for m in ranked:
        if remainder <= 0:
            break
        if alloc[m] < month_counts[m]:
            alloc[m] += 1
            remainder -= 1
    return alloc


def build_catalogue_state(
    threads: List[CanonicalThread],
    input_paths: Sequence[str],
    start_date: str,
    end_date: str,
    cutoff_date: Optional[str],
    tz_name: str,
    exclusions: List[str],
    diagnostics: List[Dict[str, Any]],
) -> Dict[str, Any]:
    tz = resolve_timezone(tz_name)
    start_utc, cutoff_utc, eff_cutoff = make_period_bounds(start_date, end_date, cutoff_date, tz)

    by_platform: Dict[str, List[Tuple[CanonicalThread, Dict[str, Any]]]] = {}
    for th in threads:
        pinfo = analyze_thread_period(th, start_utc, cutoff_utc, tz)
        by_platform.setdefault(th.platform, []).append((th, pinfo))

    platforms_summary: Dict[str, Any] = {}
    catalogue_items: List[Dict[str, Any]] = []

    for plat in sorted(by_platform.keys()):
        entries = by_platform[plat]
        in_period_entries = [(th, pi) for th, pi in entries if pi["in_period"]]
        ordinary_cnt = sum(1 for th, _ in in_period_entries if th.thread_type == "ordinary")
        project_cnt = sum(1 for th, _ in in_period_entries if th.thread_type == "project")
        est_sess_cnt = sum(1 for th, _ in in_period_entries if th.thread_type == "estimated_session")
        doc_cnt = sum(1 for th, _ in in_period_entries if th.thread_type == "document")
        continued_cnt = sum(1 for _, pi in in_period_entries if pi["continued_from_prior_period"])
        undated_cnt = sum(1 for th, _ in entries if th.source_meta.get("undated") or (th.created_at is None and th.updated_at is None))

        all_active_dates: List[str] = []
        month_dist: Dict[str, int] = {}
        for th, pi in in_period_entries:
            all_active_dates.extend(pi["active_dates"])
            m = pi["rep_month"] or "unknown"
            month_dist[m] = month_dist.get(m, 0) + 1
            catalogue_items.append({
                "platform": plat,
                "thread_id": th.thread_id,
                "thread_type": th.thread_type,
                "project_name": th.project_name,
                "title": th.title,
                "rep_date": pi["rep_date"],
                "month": m,
                "in_period_turns": pi["in_period_turns"],
                "pre_period_turns": pi["pre_period_turns"],
                "post_cutoff_turns": pi["post_cutoff_turns"],
                "origin_file": th.source_meta.get("origin_file"),
                "truncated_or_missing_branches": bool(th.source_meta.get("truncated_or_missing_branches")),
            })

        gaps = detect_date_gaps(all_active_dates, start_date, eff_cutoff, min_gap_days=14)
        platforms_summary[plat] = {
            "population_total_in_export": len(entries),
            "in_period_total": len(in_period_entries),
            "ordinary_count": ordinary_cnt,
            "project_count": project_cnt,
            "estimated_session_count": est_sess_cnt,
            "document_count": doc_cnt,
            "continued_from_prior_period_count": continued_cnt,
            "undated_excluded_count": undated_cnt,
            "month_distribution": dict(sorted(month_dist.items())),
            "gaps_detected": gaps,
            "exclusions": list(exclusions),
            "sampling_unit": "estimated_session" if plat == "gemini" else ("document" if plat == "local_notes" else "conversation"),
        }

    catalogue_items.sort(key=lambda x: (x["platform"], x["rep_date"] or "", x["thread_id"]))

    return {
        "schema_version": SCHEMA_VERSION,
        "engine_version": ENGINE_VERSION,
        "stage": "S1_CATALOGUE",
        "method": "A_EXPORT",
        "inputs": [str(p) for p in input_paths],
        "period": {
            "start": start_date,
            "end": end_date,
            "cutoff": eff_cutoff,
            "tz": tz_name,
        },
        "sampling": None,
        "platforms": platforms_summary,
        "catalogue": catalogue_items,
        "manifest": [],
        "diagnostics": diagnostics,
    }


def freeze_sample_manifest(
    state: Dict[str, Any],
    seed: Optional[int] = None,
    ratio: float = 0.33,
    max_sample_per_platform: int = 36,
    force: bool = False,
) -> Dict[str, Any]:
    """Deterministically draw month-stratified sample per platform and freeze manifest."""
    if state.get("manifest") and not force:
        raise RuntimeError(
            "Sample manifest is already frozen. Refusing to resample without --force."
        )

    if seed is None:  # the review year, so that each year draws its own sample
        seed = int(review_period(state)[0][:4])

    cat_by_plat: Dict[str, List[Dict[str, Any]]] = {}
    for item in state.get("catalogue", []):
        cat_by_plat.setdefault(item["platform"], []).append(item)

    manifest: List[Dict[str, Any]] = []
    sampling_report: Dict[str, Any] = {}
    seq = 1

    for plat in sorted(state.get("platforms", {}).keys()):
        items = cat_by_plat.get(plat, [])
        n_pop = len(items)
        raw_target = int(math.floor(n_pop * ratio))
        target_k = min(raw_target, max_sample_per_platform) if max_sample_per_platform > 0 else raw_target

        by_month: Dict[str, List[Dict[str, Any]]] = {}
        for it in items:
            by_month.setdefault(it["month"], []).append(it)

        month_counts = {m: len(lst) for m, lst in by_month.items()}
        alloc = allocate_stratified_counts(month_counts, target_k, tie_seed=f"{seed}:{plat}:alloc")

        chosen: List[Dict[str, Any]] = []
        for m in sorted(by_month.keys()):
            k_m = alloc.get(m, 0)
            if k_m <= 0:
                continue
            pool = sorted(by_month[m], key=lambda x: x["thread_id"])
            rng = random.Random(f"{seed}:{plat}:{m}")
            rng.shuffle(pool)
            chosen.extend(pool[:k_m])

        # Sort chosen chronologically for split-half assignment
        chosen.sort(key=lambda x: (x["rep_date"] or "", x["thread_id"]))
        for idx, it in enumerate(chosen):
            manifest.append({
                "sample_id": f"S-{seq:03d}",
                "platform": plat,
                "thread_id": it["thread_id"],
                "thread_type": it["thread_type"],
                "project_name": it["project_name"],
                "title": it["title"],
                "rep_date": it["rep_date"],
                "month": it["month"],
                "split_half_group": "A" if idx % 2 == 0 else "B",
                "total_chunks": None,
                "chunks_read": [],
                "read_status": "unread",
                "replacement_reason": None,
            })
            seq += 1

        sampling_report[plat] = {
            "population_in_period": n_pop,
            "raw_ratio_target": raw_target,
            "capped_target": target_k,
            "selected_count": len(chosen),
            "zero_selection_explicit": len(chosen) == 0,
            "month_allocation": alloc,
        }

    state["stage"] = "S2_READ"
    state["sampling"] = {
        "seed": seed,
        "ratio": ratio,
        "max_sample_per_platform": max_sample_per_platform,
        "per_platform": sampling_report,
    }
    state["manifest"] = manifest
    return state


# =============================================================================
# 6. Deterministic Chunking & Read Tracking
# =============================================================================

def format_thread_through_cutoff(
    th: CanonicalThread,
    cutoff_utc: dt.datetime,
    tz: dt.tzinfo,
) -> Tuple[List[str], int]:
    """Format thread messages chronologically from beginning through cutoff (inclusive)."""
    blocks: List[str] = []
    omitted_post_cutoff = 0
    for m in th.messages:
        m_dt = parse_timestamp(m.timestamp)
        if m_dt is not None and m_dt > cutoff_utc:
            omitted_post_cutoff += 1
            continue
        ts_label = m_dt.astimezone(tz).strftime("%Y-%m-%d %H:%M") if m_dt else "undated"
        header = f"[Turn {m.turn_idx} | {ts_label} | {m.role}]"
        blocks.append(f"{header}\n{m.text.strip()}")
    return blocks, omitted_post_cutoff


def chunk_formatted_blocks(blocks: List[str], max_chars: int = 14000) -> List[str]:
    """Split formatted turn blocks into deterministic chunks without dropping characters."""
    if not blocks:
        return ["(empty thread within cutoff)"]
    chunks: List[str] = []
    buf: List[str] = []
    buf_len = 0

    def _flush() -> None:
        nonlocal buf, buf_len
        if buf:
            chunks.append("\n\n".join(buf))
            buf = []
            buf_len = 0

    for blk in blocks:
        if len(blk) <= max_chars:
            added = len(blk) + (2 if buf else 0)
            if buf and buf_len + added > max_chars:
                _flush()
            buf.append(blk)
            buf_len += len(blk) + (2 if len(buf) > 1 else 0)
        else:
            # Oversized single turn: split cleanly at paragraph/line or hard boundary
            _flush()
            start = 0
            while start < len(blk):
                end = min(start + max_chars, len(blk))
                if end < len(blk):
                    nl = blk.rfind("\n", start + max_chars // 2, end)
                    if nl > start:
                        end = nl
                chunks.append(blk[start:end])
                start = end
    _flush()
    return chunks


def read_sample_chunk(
    state: Dict[str, Any],
    threads_by_key: Dict[Tuple[str, str], CanonicalThread],
    sample_id: str,
    chunk_idx: int,
    max_chars: int = 14000,
) -> Dict[str, Any]:
    entry = next((m for m in state.get("manifest", []) if m["sample_id"] == sample_id), None)
    if entry is None:
        raise KeyError(f"Unknown sample_id: {sample_id}")

    key = (entry["platform"], entry["thread_id"])
    th = threads_by_key.get(key)
    if th is None:
        entry["read_status"] = "inaccessible"
        return {
            "sample_id": sample_id,
            "status": "inaccessible",
            "error": "Thread not found in supplied inputs/bundle.",
        }

    period = state["period"]
    tz = resolve_timezone(period["tz"])
    _, cutoff_utc, _ = make_period_bounds(period["start"], period["end"], period["cutoff"], tz)
    blocks, omitted_post = format_thread_through_cutoff(th, cutoff_utc, tz)
    chunks = chunk_formatted_blocks(blocks, max_chars=max_chars)

    if chunk_idx < 0 or chunk_idx >= len(chunks):
        raise IndexError(f"chunk {chunk_idx} out of range (total_chunks={len(chunks)})")

    entry["total_chunks"] = len(chunks)
    read_set = set(entry.get("chunks_read") or [])
    read_set.add(chunk_idx)
    entry["chunks_read"] = sorted(read_set)
    if len(read_set) >= len(chunks):
        entry["read_status"] = "full"
    else:
        entry["read_status"] = "partial"

    return {
        "sample_id": sample_id,
        "platform": th.platform,
        "thread_id": th.thread_id,
        "thread_type": th.thread_type,
        "project_name": th.project_name,
        "title": th.title,
        "chunk_index": chunk_idx,
        "total_chunks": len(chunks),
        "remaining_chunks": [i for i in range(len(chunks)) if i not in read_set],
        "read_status": entry["read_status"],
        "post_cutoff_turns_omitted": omitted_post,
        "truncated_or_missing_branches": bool(th.source_meta.get("truncated_or_missing_branches")),
        "text": chunks[chunk_idx],
    }


# =============================================================================
# 7. State I/O Helpers
# =============================================================================

def save_json(path: Path, data: Any) -> None:
    """Write the file whole or not at all: a reader never meets half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    draft.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(draft, path)


@contextlib.contextmanager
def state_lock(path: Path, wait_seconds: float = 30.0) -> Iterable[None]:
    """One process at a time updates the state file, so that chunks read side by side are all recorded."""
    lock = path.with_name(path.name + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            os.close(os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except (FileExistsError, PermissionError):
            if time.monotonic() > deadline:
                raise UsageError(f"'{path}' is being updated by another command. If none is running, delete '{lock}'.") from None
            time.sleep(0.02)
    try:
        yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(lock)


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


# =============================================================================
# 8. CLI Commands
# =============================================================================

def cmd_inspect(args: argparse.Namespace) -> int:
    tz = resolve_period_args(args)
    res = load_inputs(args.inputs, tz=tz, session_gap_minutes=args.gemini_session_gap)
    start_utc, cutoff_utc, eff_cutoff = make_period_bounds(args.start, args.end, args.cutoff, tz)

    summary_by_platform: Dict[str, Dict[str, Any]] = {}
    for th in res.threads:
        pinfo = analyze_thread_period(th, start_utc, cutoff_utc, tz)
        p = summary_by_platform.setdefault(th.platform, {
            "total": 0, "in_period": 0, "ordinary": 0, "project": 0, "estimated_session": 0, "document": 0
        })
        p["total"] += 1
        if pinfo["in_period"]:
            p["in_period"] += 1
            if th.thread_type in p:
                p[th.thread_type] += 1

    out = {
        "engine_version": ENGINE_VERSION,
        "period_checked": {"start": args.start, "end": args.end, "cutoff": eff_cutoff, "tz": args.tz},
        "platforms": summary_by_platform,
        "problems": input_problems(res, args.inputs),
        "warnings": input_warnings(res),
        "exclusions": res.exclusions,
        "diagnostics": res.diagnostics,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_catalogue(args: argparse.Namespace) -> int:
    tz = resolve_period_args(args)
    res = load_checked_inputs(args, tz)
    state = build_catalogue_state(
        threads=res.threads,
        input_paths=args.inputs,
        start_date=args.start,
        end_date=args.end,
        cutoff_date=args.cutoff,
        tz_name=args.tz,
        exclusions=res.exclusions,
        diagnostics=res.diagnostics,
    )
    save_json(Path(args.state), state)
    print(json.dumps({
        "status": "ok",
        "state_file": args.state,
        "period": state["period"],
        "platforms": state["platforms"],
        "catalogue_count": len(state["catalogue"]),
        "warnings": input_warnings(res),
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_sample(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    state = load_json(state_path)
    state = freeze_sample_manifest(
        state=state,
        seed=args.seed,
        ratio=args.ratio,
        max_sample_per_platform=args.max_sample,
        force=args.force,
    )
    save_json(state_path, state)
    print(json.dumps({
        "status": "ok",
        "state_file": args.state,
        "sampling": state["sampling"],
        "manifest_count": len(state["manifest"]),
        "sample_ids": [m["sample_id"] for m in state["manifest"]],
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_prepare(args: argparse.Namespace) -> int:
    """One-line local preprocessor: catalogue + sample + export compact sampled-only ices_bundle.json."""
    tz = resolve_period_args(args)
    res = load_checked_inputs(args, tz)
    state = build_catalogue_state(
        threads=res.threads,
        input_paths=args.inputs,
        start_date=args.start,
        end_date=args.end,
        cutoff_date=args.cutoff,
        tz_name=args.tz,
        exclusions=res.exclusions,
        diagnostics=res.diagnostics,
    )
    if not state["catalogue"]:
        raise UsageError(f"None of the {len(res.threads)} conversations found is dated {args.start} to {state['period']['cutoff']}, so no bundle was written. Check --year.")
    state = freeze_sample_manifest(
        state=state,
        seed=args.seed,
        ratio=args.ratio,
        max_sample_per_platform=args.max_sample,
        force=True,
    )

    # Keep ONLY sampled threads (trimmed at cutoff) in the portable bundle
    _, cutoff_utc, _ = make_period_bounds(
        state["period"]["start"], state["period"]["end"], state["period"]["cutoff"], tz
    )
    selected_keys = {(m["platform"], m["thread_id"]) for m in state["manifest"]}
    sampled_threads_dicts: List[Dict[str, Any]] = []
    for th in res.threads:
        if (th.platform, th.thread_id) not in selected_keys:
            continue
        trimmed_msgs = [
            m for m in th.messages
            if (parse_timestamp(m.timestamp) is None) or (parse_timestamp(m.timestamp) <= cutoff_utc)
        ]
        th_copy = dataclasses.replace(th, messages=trimmed_msgs)
        sampled_threads_dicts.append(th_copy.to_dict())

    bundle = {
        "bundle_type": "ices_prepared_bundle",
        "schema_version": SCHEMA_VERSION,
        "engine_version": ENGINE_VERSION,
        "state": state,
        "threads": sampled_threads_dicts,
    }
    out_path = Path(args.out)
    save_json(out_path, bundle)
    if args.state:
        save_json(Path(args.state), state)

    print(json.dumps({
        "status": "ok",
        "bundle_file": str(out_path),
        "bundle_bytes": out_path.stat().st_size,
        "sampling": state["sampling"],
        "threads_embedded": len(sampled_threads_dicts),
        "warnings": input_warnings(res),
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_read(args: argparse.Namespace) -> int:
    state_path = Path(args.state)
    if state_path.exists():
        state = load_json(state_path)
        tz = resolve_timezone(state["period"]["tz"])
        input_list = list(args.inputs) if args.inputs else list(state.get("inputs") or [])
        if args.bundle:
            input_list = [args.bundle]
        res = load_inputs(input_list, tz=tz, session_gap_minutes=args.gemini_session_gap)
    elif args.bundle:
        res = load_inputs([args.bundle], tz=dt.timezone.utc, session_gap_minutes=args.gemini_session_gap)
        if not res.bundle_state:
            raise RuntimeError("Supplied bundle does not contain embedded state.")
        state = res.bundle_state
    else:
        raise FileNotFoundError(f"State file not found: {state_path}")
    threads_by_key = {(th.platform, th.thread_id): th for th in res.threads}

    with state_lock(state_path):
        if state_path.exists():  # another read may have recorded a chunk since this one started
            state = load_json(state_path)
        state["read_inputs"] = [str(p) for p in ([args.bundle] if args.bundle else input_list)]
        result = read_sample_chunk(
            state=state,
            threads_by_key=threads_by_key,
            sample_id=args.sample_id,
            chunk_idx=args.chunk,
            max_chars=args.max_chars,
        )
        save_json(state_path, state)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


# =============================================================================
# 9. Deterministic Invariant Verification Engine (Fail-Closed)
# =============================================================================

VALID_VALENCES = {"beneficial", "neutral", "self_undermining", "ambivalent"}
VALID_RELATIONS = {"aligned", "partly_aligned", "diverging", "undermining", "unrelated", "insufficient"}
VALID_DOMAINS = {"work", "non_work", "mixed"}
VALID_EVIDENCE_BASIS = {"stated_at_time", "inferred_from_tradeoff", "confirmed_in_review", "mixed"}
VALID_EVIDENCE_STATUS = {"observed_outcome", "intention_only", "analysis_request_only", "unobserved_outcome"}
VALID_PAYOFFS = {
    "progress", "relief_escape", "control_illusion", "conflict_avoidance",
    "self_protection", "enjoyment", "social_approval", "obligation_creation", "unknown",
}
VALID_SOURCES = {"ai_chat", "calendar", "mail", "user_account", "other_record"}
SOURCE_LABELS = {
    "calendar": ("캘린더", "calendar"),
    "mail": ("메일", "mail"),
    "user_account": ("직접 말씀하신 것", "told by the user in this review"),
    "other_record": ("그 밖의 기록", "other record"),
}


def _episode_source(ep: Dict[str, Any]) -> str:
    """The source of a scene IS where it was read: an AI conversation, unless the scene names another record."""
    return ep.get("source") or "ai_chat"


def _source_label(ep: Dict[str, Any], samp: Dict[str, Any], is_ko: bool, fallback: str) -> str:
    """The source label of a scene IS the platform of its sampled conversation, or the name of its other record."""
    labels = SOURCE_LABELS.get(_episode_source(ep))
    return (labels[0] if is_ko else labels[1]) if labels else samp.get("platform", fallback)

REQUIRED_HTML_ANCHORS = [
    "first-move",
    "q1-practiced",
    "q2-aspired",
    "q3-matrix",
    "non-work",
    "year-story",
    "options",
    "one-year-later",
    "closing",
    "appendix",
]


def load_episodes_jsonl(path: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Load episodes.jsonl and return (episodes, parse_errors)."""
    episodes: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    if not path.exists():
        errors.append({"code": "EPISODES_FILE_MISSING", "path": str(path), "message": "episodes.jsonl not found."})
        return episodes, errors
    raw_lines = path.read_text(encoding="utf-8-sig").splitlines()
    for lineno, line in enumerate(raw_lines, start=1):
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except Exception as e:
            errors.append({"code": "EPISODES_JSON_ERROR", "line": lineno, "message": str(e)})
            continue
        if not isinstance(obj, dict):
            errors.append({"code": "EPISODES_TYPE_ERROR", "line": lineno, "message": "Episode line must be a JSON object."})
            continue
        episodes.append(obj)
    return episodes, errors


def load_redaction_terms(
    redact_path: Optional[Path] = None,
    extra_terms: Optional[Sequence[str]] = None,
) -> List[str]:
    """Load forbidden PII / real-name strings from JSON dict/list, text file, and CLI flags.

    A list that was asked for and cannot be used stops the build: a report must never go out unchecked in silence."""
    terms: List[str] = []
    if redact_path is not None and not redact_path.exists():
        raise UsageError(f"The name list '{redact_path}' does not exist, so no name could be checked. Correct the path given to --redact.")
    if redact_path is not None:
        raw = redact_path.read_text(encoding="utf-8-sig").strip()
        if raw:
            parsed = None
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = None
            if isinstance(parsed, dict):
                terms.extend(str(k).strip() for k in parsed.keys() if str(k).strip())
            elif isinstance(parsed, list):
                terms.extend(str(x).strip() for x in parsed if str(x).strip())
            else:
                for ln in raw.splitlines():
                    ln = ln.strip()
                    if not ln or ln.startswith("#"):
                        continue
                    left = ln.split("=", 1)[0].strip()
                    if left:
                        terms.append(left)
    if extra_terms:
        for t in extra_terms:
            left = str(t).split("=", 1)[0].strip()
            if left:
                terms.append(left)

    seen = set()
    cleaned: List[str] = []
    for t in terms:
        norm = re.sub(r"\s+", "", _match_form(t))
        if len(norm) < 2:
            raise UsageError(f"'{t}' in the name list is too short to check. Write the full name, or leave it out of the list.")
        if norm in seen:
            continue
        seen.add(norm)
        cleaned.append(t)
    if redact_path is not None and not cleaned:
        raise UsageError(f"The name list '{redact_path}' holds no names, so nothing could be checked.")
    return cleaned


_QUOTE_MARKS = str.maketrans({"\u2018": "'", "\u2019": "'", "\u02bc": "'", "\u201c": '"', "\u201d": '"'})


def _match_form(text: str) -> str:
    """Text as it is compared: one Unicode form, lower case, straight quote marks, no invisible characters."""
    s = unicodedata.normalize("NFC", text).translate(_QUOTE_MARKS)
    return re.sub("[\u200b-\u200d\u2060\ufeff\u00ad]", "", s).lower()


def _find_pii_hits_in_text(text: str, terms: Sequence[str]) -> List[str]:
    if not text or not terms:
        return []
    hits: List[str] = []
    lower_text = _match_form(text)
    collapsed_text = re.sub(r"\s+", "", lower_text)
    for term in terms:
        t_low = _match_form(term)
        t_col = re.sub(r"\s+", "", t_low)
        if not t_col:
            continue
        is_ascii = all(ord(ch) < 128 for ch in t_low)
        if is_ascii and len(t_low) <= 4:
            if re.search(r"\b" + re.escape(t_low) + r"\b", lower_text):
                hits.append(term)
        else:
            if t_low in lower_text or t_col in collapsed_text:
                hits.append(term)
    return hits


def _scan_object_for_pii(obj: Any, terms: Sequence[str], path: str = "$") -> List[Dict[str, Any]]:
    violations: List[Dict[str, Any]] = []
    if not terms:
        return violations
    if isinstance(obj, str):
        for hit in _find_pii_hits_in_text(obj, terms):
            masked = hit[0] + ("*" * max(1, len(hit) - 1))
            violations.append({
                "code": "PII_LEAK_DETECTED",
                "path": path,
                "message": f"Unredacted term matching '{masked}' (len={len(hit)}) found at {path}.",
            })
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            violations.extend(_scan_object_for_pii(item, terms, f"{path}[{idx}]"))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            violations.extend(_scan_object_for_pii(v, terms, f"{path}.{k}"))
    return violations


def one_year_later(ir: Dict[str, Any]) -> Tuple[str, Any]:
    """The conditional view of one year after the period, with the key it was found under. Files written before v1.3.2
    name the year in the key (end_of_2027_conditional)."""
    key = "one_year_later_conditional"
    if key not in ir:
        key = next((k for k in ir if re.match(r"^end_of_\d{4}_conditional$", str(k))), key)
    return key, ir.get(key)


def _is_non_empty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def verify_report(
    state: Dict[str, Any],
    episodes: List[Dict[str, Any]],
    ir: Dict[str, Any],
    redact_terms: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Run all deterministic invariants across state, episodes, and report_ir."""
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    def err(code: str, path: str, msg: str) -> None:
        errors.append({"code": code, "path": path, "message": msg})

    def warn(code: str, path: str, msg: str) -> None:
        warnings.append({"code": code, "path": path, "message": msg})

    if not isinstance(state, dict):
        err("STATE_INVALID", "state", "ices_state.json must be a JSON object.")
        return {"ok": False, "errors": errors, "warnings": warnings, "stats": {}}
    if not isinstance(ir, dict):
        err("IR_INVALID", "ir", "report_ir.json must be a JSON object.")
        return {"ok": False, "errors": errors, "warnings": warnings, "stats": {}}

    manifest_by_id: Dict[str, Dict[str, Any]] = {}
    for m in state.get("manifest") or []:
        if isinstance(m, dict) and m.get("sample_id"):
            manifest_by_id[m["sample_id"]] = m

    method = state.get("method", "A_EXPORT")
    period = state.get("period") or {}
    p_start, p_end = review_period(state, episodes)
    p_cutoff = period.get("cutoff") or p_end

    # 1. Validate episodes.jsonl
    ep_by_id: Dict[str, Dict[str, Any]] = {}
    for idx, ep in enumerate(episodes):
        ep_path = f"episodes[{idx}]"
        sid = ep.get("scene_id")
        if not _is_non_empty_str(sid):
            err("EPISODE_MISSING_ID", ep_path, "Episode missing non-empty scene_id.")
            continue
        if sid in ep_by_id:
            err("EPISODE_DUPLICATE_ID", ep_path, f"Duplicate scene_id '{sid}'.")
            continue
        ep_by_id[sid] = ep

        sample_id = ep.get("sample_id")
        source = _episode_source(ep)
        if source not in VALID_SOURCES:
            err("EPISODE_BAD_SOURCE", f"{ep_path}.source", f"Invalid source '{source}'. Must be one of {sorted(VALID_SOURCES)}.")
        elif source != "ai_chat" and not _is_non_empty_str(ep.get("source_note")):
            err("EPISODE_SOURCE_NOTE_MISSING", f"{ep_path}.source_note", f"scene_id '{sid}' comes from '{source}', not from an AI conversation: source_note must say how it is known.")
        if method == "A_EXPORT" and source == "ai_chat":
            if not _is_non_empty_str(sample_id) or sample_id not in manifest_by_id:
                err("EPISODE_UNKNOWN_SAMPLE", f"{ep_path}.sample_id", f"scene_id '{sid}' references unknown sample_id '{sample_id}'.")

        ep_date = ep.get("date")
        if not (_is_non_empty_str(ep_date) and re.match(r"^\d{4}-\d{2}-\d{2}$", ep_date)):
            err("EPISODE_BAD_DATE", f"{ep_path}.date", f"scene_id '{sid}' has invalid date '{ep_date}'. Expected YYYY-MM-DD.")
        elif ep_date > p_cutoff:
            err("EPISODE_AFTER_CUTOFF", f"{ep_path}.date", f"scene_id '{sid}' date '{ep_date}' is after cutoff '{p_cutoff}'.")
        elif ep_date < p_start:
            warn("EPISODE_BEFORE_START", f"{ep_path}.date", f"scene_id '{sid}' date '{ep_date}' precedes period start '{p_start}' (ensure it is labeled as prior context).")

        dom = ep.get("domain")
        if dom not in VALID_DOMAINS:
            err("EPISODE_BAD_DOMAIN", f"{ep_path}.domain", f"Invalid domain '{dom}'. Must be one of {sorted(VALID_DOMAINS)}.")

        if not isinstance(ep.get("attribution"), dict):
            err("EPISODE_MISSING_ATTRIBUTION", f"{ep_path}.attribution", f"scene_id '{sid}' missing attribution object.")
        if not _is_non_empty_str(ep.get("rehearsed_behavior")):
            err("EPISODE_MISSING_BEHAVIOR", f"{ep_path}.rehearsed_behavior", f"scene_id '{sid}' missing rehearsed_behavior.")
        if ep.get("payoff_mechanism") not in VALID_PAYOFFS:
            warn("EPISODE_UNUSUAL_PAYOFF", f"{ep_path}.payoff_mechanism", f"Unexpected payoff_mechanism '{ep.get('payoff_mechanism')}'.")
        if ep.get("evidence_status") not in VALID_EVIDENCE_STATUS:
            err("EPISODE_BAD_STATUS", f"{ep_path}.evidence_status", f"Invalid evidence_status '{ep.get('evidence_status')}'.")

    referenced_scenes: List[Tuple[str, str]] = []

    def check_scene_ref(scene_id: Any, path: str, allow_null: bool = False) -> None:
        if scene_id is None and allow_null:
            return
        if not _is_non_empty_str(scene_id):
            err("SCENE_REF_EMPTY", path, "scene_id must be a non-empty string.")
            return
        referenced_scenes.append((path, scene_id))
        ep = ep_by_id.get(scene_id)
        if ep is None:
            err("SCENE_NOT_FOUND", path, f"Referenced scene_id '{scene_id}' does not exist in episodes.jsonl.")
            return
        if method == "A_EXPORT" and _episode_source(ep) == "ai_chat":
            samp = manifest_by_id.get(ep.get("sample_id", ""))
            if samp is None:
                err("SAMPLE_NOT_FOUND", path, f"scene_id '{scene_id}' links to missing sample_id '{ep.get('sample_id')}'.")
            elif samp.get("read_status") != "full":
                err(
                    "UNREAD_OR_PARTIAL_SAMPLE_CITED",
                    path,
                    f"scene_id '{scene_id}' comes from sample '{samp['sample_id']}' with read_status='{samp.get('read_status')}' (must be 'full').",
                )

    # 2. Opening scene
    opening = ir.get("opening_scene")
    if not isinstance(opening, dict):
        err("OPENING_MISSING", "opening_scene", "opening_scene object is required.")
    else:
        check_scene_ref(opening.get("scene_id"), "opening_scene.scene_id")
        if not _is_non_empty_str(opening.get("narrative")):
            err("OPENING_NARRATIVE_EMPTY", "opening_scene.narrative", "opening_scene.narrative must be non-empty.")
        # The paired scene is optional: null, or a second existing scene that stands beside the opening scene.
        paired = opening.get("paired_scene_id")
        check_scene_ref(paired, "opening_scene.paired_scene_id", allow_null=True)
        if paired is not None and paired == opening.get("scene_id"):
            err("OPENING_PAIR_SAME", "opening_scene.paired_scene_id", "paired_scene_id must be a scene other than opening_scene.scene_id.")

    # 2b. Key findings (optional): at most three, each one sentence resting on two existing scenes or on a figure.
    findings = ir.get("key_findings")
    if findings is not None:
        if not isinstance(findings, list):
            err("FINDINGS_TYPE", "key_findings", "key_findings must be a list (or null / absent).")
        else:
            if len(findings) > 3:
                err("FINDINGS_TOO_MANY", "key_findings", f"Expected at most 3 key_findings, got {len(findings)}.")
            for idx, fnd in enumerate(findings):
                base = f"key_findings[{idx}]"
                if not isinstance(fnd, dict):
                    err("FINDING_TYPE", base, "Finding must be an object.")
                    continue
                if not _is_non_empty_str(fnd.get("finding")):
                    err("FINDING_EMPTY", f"{base}.finding", "finding must be a non-empty sentence.")
                f_sids = fnd.get("scene_ids") if isinstance(fnd.get("scene_ids"), list) else []
                for si, sid in enumerate(f_sids):
                    check_scene_ref(sid, f"{base}.scene_ids[{si}]")
                existing_scenes = {sid for sid in f_sids if _is_non_empty_str(sid) and sid in ep_by_id}
                if len(existing_scenes) < 2 and not _is_non_empty_str(fnd.get("figure")):
                    err("FINDING_NO_BASIS", base, "A finding rests on at least two existing scene_ids or on a non-empty figure.")
                if fnd.get("question") is not None and not _is_non_empty_str(fnd.get("question")):
                    err("FINDING_QUESTION", f"{base}.question", "question must be a non-empty string or null.")

    # 3. Practiced experts (value-neutral valence + reinforcement_loop + counterexample)
    practiced = ir.get("practiced_experts")
    p_ids: List[str] = []
    if not isinstance(practiced, list) or len(practiced) == 0:
        err("PRACTICED_EMPTY", "practiced_experts", "practiced_experts must be a non-empty list (1..3 items).")
    else:
        if len(practiced) > 3:
            err("PRACTICED_TOO_MANY", "practiced_experts", f"Expected at most 3 practiced_experts, got {len(practiced)}.")
        for idx, item in enumerate(practiced):
            base = f"practiced_experts[{idx}]"
            if not isinstance(item, dict):
                err("PRACTICED_TYPE", base, "Item must be an object.")
                continue
            pid = item.get("id")
            if not _is_non_empty_str(pid):
                err("PRACTICED_MISSING_ID", f"{base}.id", "Missing id.")
            elif pid in p_ids:
                err("PRACTICED_DUP_ID", f"{base}.id", f"Duplicate practiced id '{pid}'.")
            else:
                p_ids.append(pid)

            if not _is_non_empty_str(item.get("label")):
                err("PRACTICED_MISSING_LABEL", f"{base}.label", "Missing descriptive heading label.")
            if item.get("valence") not in VALID_VALENCES:
                err("PRACTICED_BAD_VALENCE", f"{base}.valence", f"Invalid valence '{item.get('valence')}'. Must be one of {sorted(VALID_VALENCES)}.")
            if not _is_non_empty_str(item.get("one_line_summary")):
                err("PRACTICED_MISSING_SUMMARY", f"{base}.one_line_summary", "Missing one_line_summary.")

            rl = item.get("reinforcement_loop")
            if isinstance(rl, dict):
                for fkey in ("cue", "behavior", "immediate_payoff", "accumulated_skill"):
                    if not _is_non_empty_str(rl.get(fkey)):
                        err("LOOP_FIELD_MISSING", f"{base}.reinforcement_loop.{fkey}", f"Structured reinforcement_loop requires non-empty '{fkey}'.")
            elif _is_non_empty_str(rl):
                warn("LOOP_UNSTRUCTURED", f"{base}.reinforcement_loop", "String reinforcement_loop accepted, but structured {cue, behavior, immediate_payoff, accumulated_skill} enables SVG/Mermaid diagrams.")
            else:
                err("LOOP_MISSING", f"{base}.reinforcement_loop", "reinforcement_loop is required.")

            sids = item.get("scene_ids")
            if not isinstance(sids, list) or len(sids) == 0:
                err("PRACTICED_NO_SCENES", f"{base}.scene_ids", "At least one scene_id is required.")
            else:
                for si, sid in enumerate(sids):
                    check_scene_ref(sid, f"{base}.scene_ids[{si}]")

            ce = item.get("counterexample")
            if not isinstance(ce, dict) or not _is_non_empty_str(ce.get("note")):
                err("PRACTICED_NO_COUNTEREXAMPLE", f"{base}.counterexample", "counterexample.note is required.")
            else:
                check_scene_ref(ce.get("scene_id"), f"{base}.counterexample.scene_id", allow_null=True)

    # 4. Aspired experts (value-neutral valence allowed here too!)
    aspired = ir.get("aspired_experts")
    a_ids: List[str] = []
    if not isinstance(aspired, list) or len(aspired) == 0:
        err("ASPIRED_EMPTY", "aspired_experts", "aspired_experts must be a non-empty list (1..3 items).")
    else:
        if len(aspired) > 3:
            err("ASPIRED_TOO_MANY", "aspired_experts", f"Expected at most 3 aspired_experts, got {len(aspired)}.")
        for idx, item in enumerate(aspired):
            base = f"aspired_experts[{idx}]"
            if not isinstance(item, dict):
                err("ASPIRED_TYPE", base, "Item must be an object.")
                continue
            aid = item.get("id")
            if not _is_non_empty_str(aid):
                err("ASPIRED_MISSING_ID", f"{base}.id", "Missing id.")
            elif aid in a_ids:
                err("ASPIRED_DUP_ID", f"{base}.id", f"Duplicate aspired id '{aid}'.")
            else:
                a_ids.append(aid)

            if not _is_non_empty_str(item.get("label")):
                err("ASPIRED_MISSING_LABEL", f"{base}.label", "Missing descriptive heading label.")
            if item.get("valence") not in VALID_VALENCES:
                err("ASPIRED_BAD_VALENCE", f"{base}.valence", f"Invalid valence '{item.get('valence')}'. Must be one of {sorted(VALID_VALENCES)}.")
            if not _is_non_empty_str(item.get("one_line_summary")):
                err("ASPIRED_MISSING_SUMMARY", f"{base}.one_line_summary", "Missing one_line_summary.")
            if item.get("evidence_basis") not in VALID_EVIDENCE_BASIS:
                err("ASPIRED_BAD_BASIS", f"{base}.evidence_basis", f"Invalid evidence_basis '{item.get('evidence_basis')}'.")

            sids = item.get("scene_ids")
            if not isinstance(sids, list) or len(sids) == 0:
                err("ASPIRED_NO_SCENES", f"{base}.scene_ids", "At least one scene_id is required.")
            else:
                for si, sid in enumerate(sids):
                    check_scene_ref(sid, f"{base}.scene_ids[{si}]")

            if not _is_non_empty_str(item.get("competing_reading")):
                err("ASPIRED_NO_COMPETING", f"{base}.competing_reading", "competing_reading is required.")

    # 5. Matrix completeness across all (p_id, a_id) pairs
    matrix = ir.get("matrix_3x3")
    if not isinstance(matrix, list):
        err("MATRIX_MISSING", "matrix_3x3", "matrix_3x3 must be a list of cell objects.")
    else:
        seen_pairs = set()
        expected_pairs = {(pid, aid) for pid in p_ids for aid in a_ids}
        for idx, cell in enumerate(matrix):
            base = f"matrix_3x3[{idx}]"
            if not isinstance(cell, dict):
                err("MATRIX_CELL_TYPE", base, "Matrix cell must be an object.")
                continue
            pid, aid = cell.get("practice_id"), cell.get("aspiration_id")
            pair = (pid, aid)
            if pair not in expected_pairs:
                err("MATRIX_DANGLING_PAIR", base, f"Cell references unknown pair ({pid}, {aid}).")
            elif pair in seen_pairs:
                err("MATRIX_DUPLICATE_PAIR", base, f"Duplicate cell for pair ({pid}, {aid}).")
            else:
                seen_pairs.add(pair)

            if cell.get("relation") not in VALID_RELATIONS:
                err("MATRIX_BAD_RELATION", f"{base}.relation", f"Invalid relation '{cell.get('relation')}'. Must be one of {sorted(VALID_RELATIONS)}.")
            if not _is_non_empty_str(cell.get("reason")):
                err("MATRIX_MISSING_REASON", f"{base}.reason", "Matrix cell requires non-empty reason.")
            if not _is_non_empty_str(cell.get("limit")):
                err("MATRIX_MISSING_LIMIT", f"{base}.limit", "Matrix cell requires non-empty limit.")

        missing_pairs = sorted(expected_pairs - seen_pairs)
        if missing_pairs:
            err("MATRIX_INCOMPLETE", "matrix_3x3", f"Missing matrix pairings: {missing_pairs}")

    # 6. Non-work life independent anchor
    non_work = ir.get("non_work_life")
    if not isinstance(non_work, dict) or not _is_non_empty_str(non_work.get("summary")):
        err("NON_WORK_MISSING", "non_work_life", "non_work_life with non-empty summary is required.")
    else:
        nw_sids = non_work.get("scene_ids")
        if isinstance(nw_sids, list) and len(nw_sids) > 0:
            for si, sid in enumerate(nw_sids):
                check_scene_ref(sid, f"non_work_life.scene_ids[{si}]")
        elif not _is_non_empty_str(non_work.get("gap_note")):
            err("NON_WORK_NO_EVIDENCE_OR_GAP", "non_work_life", "non_work_life must cite >=1 scene_id or provide an explicit gap_note explaining absence.")

    # 7. Year narrative draft
    yn = ir.get("year_narrative_draft")
    if not isinstance(yn, dict):
        err("NARRATIVE_MISSING", "year_narrative_draft", "year_narrative_draft object is required.")
    else:
        if yn.get("labeled_as_draft") is not True:
            err("NARRATIVE_NOT_LABELED_DRAFT", "year_narrative_draft.labeled_as_draft", "labeled_as_draft must be true.")
        if not any(_is_non_empty_str(yn.get(k)) for k in ("early", "mid", "late")):
            err("NARRATIVE_EMPTY", "year_narrative_draft", "At least one of early/mid/late narrative must be non-empty.")

    # 8. Options (up to three alternatives + exactly one recommendation)
    options = ir.get("options")
    all_valid_ids = set(p_ids) | set(a_ids) | {NON_WORK_LINK}
    if not isinstance(options, list) or len(options) == 0:
        err("OPTIONS_EMPTY", "options", "options must be a non-empty list.")
    else:
        if len(options) != 3:
            warn("OPTIONS_COUNT", "options", f"Up to 3 distinct options are expected, got {len(options)}. Fewer is right when a further option would be padding.")
        rec_count = 0
        opt_ids = set()
        for idx, opt in enumerate(options):
            base = f"options[{idx}]"
            if not isinstance(opt, dict):
                err("OPTION_TYPE", base, "Option must be an object.")
                continue
            oid = opt.get("id")
            if not _is_non_empty_str(oid) or oid in opt_ids:
                err("OPTION_ID", f"{base}.id", f"Invalid or duplicate option id '{oid}'.")
            else:
                opt_ids.add(oid)
            for req_str in ("heading_judgment", "why_care", "practice_mechanism"):
                if not _is_non_empty_str(opt.get(req_str)):
                    err("OPTION_FIELD_MISSING", f"{base}.{req_str}", f"Missing {req_str}.")
            lids = opt.get("linked_ids")
            if not isinstance(lids, list) or not lids:
                err("OPTION_NO_LINKS", f"{base}.linked_ids", "linked_ids must list related P*/A* ids, or 'non_work_life' for an option that stands on life outside work.")
            else:
                bad_lids = [x for x in lids if x not in all_valid_ids]
                if bad_lids:
                    err("OPTION_BAD_LINKS", f"{base}.linked_ids", f"Unknown linked_ids: {bad_lids}")
            if isinstance(opt.get("scene_ids"), list):
                for si, sid in enumerate(opt["scene_ids"]):
                    check_scene_ref(sid, f"{base}.scene_ids[{si}]")
            ntm = opt.get("next_time_move")
            if not isinstance(ntm, dict):
                err("OPTION_MOVE_MISSING", f"{base}.next_time_move", "next_time_move object is required.")
            else:
                for k in ("trigger", "observable_action", "first_action", "before_after"):
                    if not _is_non_empty_str(ntm.get(k)):
                        err("OPTION_MOVE_FIELD", f"{base}.next_time_move.{k}", f"Missing {k}.")
            wtw = opt.get("what_to_watch")
            if not isinstance(wtw, dict):
                err("OPTION_WATCH_MISSING", f"{base}.what_to_watch", "what_to_watch object is required.")
            else:
                for k in ("early_sign", "a_miss_means", "cannot_prove", "stop_or_adjust_rule"):
                    if not _is_non_empty_str(wtw.get(k)):
                        err("OPTION_WATCH_FIELD", f"{base}.what_to_watch.{k}", f"Missing {k}.")
            # A seed scene is a dated scene where the user already did something of this kind, or null with a note.
            seed = opt.get("seed_scene")
            if not isinstance(seed, dict):
                err("OPTION_SEED_MISSING", f"{base}.seed_scene", "seed_scene object is required: a scene where the user already did something of this kind, or scene_id null with a note saying none was found.")
            else:
                check_scene_ref(seed.get("scene_id"), f"{base}.seed_scene.scene_id", allow_null=True)
                if not _is_non_empty_str(seed.get("note")):
                    err("OPTION_SEED_NOTE", f"{base}.seed_scene.note", "seed_scene.note is required.")
            # The self-image line holds the user's own words about themselves and endings that restate them, or nothing.
            self_img = opt.get("self_image")
            if not isinstance(self_img, dict):
                err("OPTION_SELF_IMAGE_MISSING", f"{base}.self_image", "self_image object is required: user_words, source, candidate_endings.")
            else:
                endings = self_img.get("candidate_endings")
                if not (isinstance(endings, list) and len(endings) <= 3 and all(_is_non_empty_str(e) for e in endings)):
                    err("OPTION_SELF_IMAGE_ENDINGS", f"{base}.self_image.candidate_endings", "candidate_endings must be a list of at most 3 non-empty strings.")
                si_source = self_img.get("source")
                if _is_non_empty_str(self_img.get("user_words")):
                    if si_source != "review_reply":
                        if _is_non_empty_str(si_source) and si_source in ep_by_id:
                            check_scene_ref(si_source, f"{base}.self_image.source")
                        else:
                            err("OPTION_SELF_IMAGE_SOURCE", f"{base}.self_image.source", "source must be 'review_reply' or the scene_id where the user said user_words.")
                elif self_img.get("user_words") or endings or si_source is not None:
                    err("OPTION_SELF_IMAGE_NOT_USERS", f"{base}.self_image", "user_words is the user's own words as a string, or null with candidate_endings [] and source null: the report may not say what an act means about the user.")
            # Sustainability is the second scale: what the act asks at the cue, and how often the cue came.
            sustain = opt.get("sustainability")
            if not isinstance(sustain, dict):
                err("OPTION_SUSTAIN_MISSING", f"{base}.sustainability", "sustainability object is required: effort_at_cue, occasions_in_record.")
            else:
                for k in ("effort_at_cue", "occasions_in_record"):
                    if not _is_non_empty_str(sustain.get(k)):
                        err("OPTION_SUSTAIN_FIELD", f"{base}.sustainability.{k}", f"Missing {k}.")
            if opt.get("is_recommended") is True:
                rec_count += 1
                if len(options) > 1 and not _is_non_empty_str(opt.get("tradeoff_vs_others")):
                    err("OPTION_MISSING_TRADEOFF", f"{base}.tradeoff_vs_others", "Recommended option must explain tradeoff_vs_others.")
                if not (isinstance(seed, dict) and _is_non_empty_str(seed.get("scene_id"))):
                    warn("OPTION_REC_UNGROUNDED", f"{base}.seed_scene.scene_id", "No scene shows the user doing the recommended act; tradeoff_vs_others must say so.")
        if rec_count != 1:
            err("OPTIONS_REC_COUNT", "options", f"Exactly 1 option must have is_recommended=true, got {rec_count}.")

    # 9. Conditional view of one year later & closing proposal
    later_key, later = one_year_later(ir)
    if not isinstance(later, dict):
        err("LATER_MISSING", later_key, f"{later_key} object is required.")
    else:
        if later.get("labeled_hypothetical") is not True:
            err("LATER_NOT_HYPOTHETICAL", f"{later_key}.labeled_hypothetical", "labeled_hypothetical must be true.")
        for k in ("if_unchanged", "if_changed", "what_could_invalidate"):
            if not _is_non_empty_str(later.get(k)):
                err("LATER_FIELD", f"{later_key}.{k}", f"Missing {k}.")

    cp = ir.get("closing_proposal")
    if not isinstance(cp, dict):
        err("CLOSING_MISSING", "closing_proposal", "closing_proposal object is required.")
    else:
        if cp.get("framed_as_proposal_not_commitment") is not True:
            err("CLOSING_NOT_PROPOSAL", "closing_proposal.framed_as_proposal_not_commitment", "framed_as_proposal_not_commitment must be true.")
        for k in ("return_to_opening_cue", "first_person_draft"):
            if not _is_non_empty_str(cp.get(k)):
                err("CLOSING_FIELD", f"closing_proposal.{k}", f"Missing {k}.")

    # 10. Optional custom_visuals[] validation
    custom_visuals = ir.get("custom_visuals")
    if custom_visuals is not None:
        if not isinstance(custom_visuals, list):
            err("CUSTOM_VISUALS_TYPE", "custom_visuals", "custom_visuals must be a list.")
        else:
            for idx, vis in enumerate(custom_visuals):
                base = f"custom_visuals[{idx}]"
                if not isinstance(vis, dict):
                    err("VISUAL_TYPE", base, "Visual entry must be an object.")
                    continue
                kind = vis.get("kind")
                if kind not in ("flow", "quadrant_2x2", "table"):
                    err("VISUAL_BAD_KIND", f"{base}.kind", f"Unsupported visual kind '{kind}'.")
                if not _is_non_empty_str(vis.get("title")):
                    err("VISUAL_NO_TITLE", f"{base}.title", "Visual title is required.")
                if not _is_non_empty_str(vis.get("caption")):
                    err("VISUAL_NO_CAPTION", f"{base}.caption", "Visual caption explaining the insight is required.")
                lsids = vis.get("linked_scene_ids")
                if not isinstance(lsids, list) or not lsids:
                    err("VISUAL_NO_SCENES", f"{base}.linked_scene_ids", "linked_scene_ids must reference >=1 scene.")
                else:
                    for si, sid in enumerate(lsids):
                        check_scene_ref(sid, f"{base}.linked_scene_ids[{si}]")
                spec = vis.get("spec")
                if not isinstance(spec, dict):
                    err("VISUAL_NO_SPEC", f"{base}.spec", "Visual spec object is required.")
                elif kind == "flow":
                    nodes = spec.get("nodes")
                    edges = spec.get("edges")
                    if not isinstance(nodes, list) or len(nodes) < 2:
                        err("FLOW_NODES", f"{base}.spec.nodes", "flow requires >=2 nodes.")
                    else:
                        nids = {n.get("id") for n in nodes if isinstance(n, dict) and _is_non_empty_str(n.get("id"))}
                        if len(nids) != len(nodes):
                            err("FLOW_NODE_IDS", f"{base}.spec.nodes", "Every flow node needs a unique non-empty id.")
                        if not isinstance(edges, list) or not edges:
                            err("FLOW_EDGES", f"{base}.spec.edges", "flow requires >=1 edge.")
                        else:
                            for ei, ed in enumerate(edges):
                                if not isinstance(ed, dict) or ed.get("from") not in nids or ed.get("to") not in nids:
                                    err("FLOW_EDGE_REF", f"{base}.spec.edges[{ei}]", "Edge references unknown node id.")
                elif kind == "quadrant_2x2":
                    qs = spec.get("quadrants")
                    pts = spec.get("points")
                    if not isinstance(qs, dict) or not all(_is_non_empty_str(qs.get(k)) for k in ("tl", "tr", "bl", "br")):
                        err("QUAD_LABELS", f"{base}.spec.quadrants", "quadrant_2x2 requires tl, tr, bl, br labels.")
                    if not isinstance(pts, list) or not pts:
                        err("QUAD_POINTS", f"{base}.spec.points", "quadrant_2x2 requires >=1 point.")
                    else:
                        for pi, pt in enumerate(pts):
                            if not isinstance(pt, dict) or not _is_non_empty_str(pt.get("label")):
                                err("QUAD_POINT_LABEL", f"{base}.spec.points[{pi}]", "Point missing label.")
                                continue
                            x, y = pt.get("x"), pt.get("y")
                            if not (isinstance(x, (int, float)) and isinstance(y, (int, float)) and 0 <= x <= 100 and 0 <= y <= 100):
                                err("QUAD_POINT_COORD", f"{base}.spec.points[{pi}]", "Point x and y must be numbers in 0..100.")
                elif kind == "table":
                    headers = spec.get("headers")
                    rows = spec.get("rows")
                    if not isinstance(headers, list) or len(headers) < 2:
                        err("TABLE_HEADERS", f"{base}.spec.headers", "table requires >=2 headers.")
                    elif not isinstance(rows, list) or not rows:
                        err("TABLE_ROWS", f"{base}.spec.rows", "table requires >=1 row.")
                    else:
                        for ri, row in enumerate(rows):
                            if not isinstance(row, list) or len(row) != len(headers):
                                err("TABLE_ROW_LEN", f"{base}.spec.rows[{ri}]", f"Row length must equal header count ({len(headers)}).")

    # 11. PII / Redaction check across report_ir.json AND cited episodes
    if redact_terms:
        errors.extend(_scan_object_for_pii(ir, redact_terms, "ir"))
        cited_ep_ids = sorted({sid for _, sid in referenced_scenes if sid in ep_by_id})
        for sid in cited_ep_ids:
            ep = ep_by_id[sid]
            errors.extend(_scan_object_for_pii(ep, redact_terms, f"cited_episode[{sid}]"))
            # The appendix prints the conversation's title (cut short) where the scene has no source_note.
            title = (manifest_by_id.get(ep.get("sample_id") or "") or {}).get("title")
            if title and not ep.get("source_note"):
                for hit in _scan_object_for_pii(title, redact_terms, f"title of the conversation behind {sid}"):
                    hit["message"] += " Give the scene a source_note: it is printed in place of the title."
                    errors.append(hit)

    full_count = sum(1 for m in manifest_by_id.values() if m.get("read_status") == "full")
    partial_count = sum(1 for m in manifest_by_id.values() if m.get("read_status") == "partial")
    unread_count = sum(1 for m in manifest_by_id.values() if m.get("read_status") == "unread")
    inacc_count = sum(1 for m in manifest_by_id.values() if m.get("read_status") == "inaccessible")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "manifest_total": len(manifest_by_id),
            "full_read": full_count,
            "partial_read": partial_count,
            "unread": unread_count,
            "inaccessible": inacc_count,
            "episodes_total": len(ep_by_id),
            "distinct_scenes_cited": len({sid for _, sid in referenced_scenes}),
        },
    }


def _quote_form(text: str) -> str:
    """A passage as it is compared with a quote: _match_form without Markdown emphasis, each run of spaces one space."""
    return re.sub(r"\s+", " ", re.sub(r"[*_`]", "", _match_form(text))).strip()


def quote_in_message(quote: str, message: str) -> bool:
    """A quote IS in a message when its words stand there in this order without a break; '...' or '…' may stand for
    words left out between two parts, each long enough to be recognised."""
    said = _quote_form(message)
    form = _quote_form(quote).strip("\"' ")
    whole = form.rstrip(".!?。 ")
    if whole and whole in said:
        return True
    parts = [p.strip() for p in re.split(r"\[?(?:\.{3,}|…)\]?", form) if p.strip()]
    if len(parts) < 2 or any(len(p) < 6 for p in parts):
        return False
    at = 0
    for part in parts:
        found = said.find(part.rstrip(".!?。 "), at)
        if found < 0:
            return False
        at = found + len(part.rstrip(".!?。 "))
    return True


def check_quotes(
    state: Dict[str, Any],
    episodes: List[Dict[str, Any]],
    ir: Dict[str, Any],
    inputs: Optional[Sequence[str]] = None,
) -> Tuple[Dict[str, bool], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Look up each quote from an AI conversation in the conversation it is said to come from.

    Returns ({scene_id: True for a quote found there}, errors, warnings). A quote that is not there is an error. A quote
    whose conversation cannot be opened (Method B, or the export is gone) is a warning, and the report says so."""
    if state.get("method", "A_EXPORT") != "A_EXPORT":
        return {}, [], []
    manifest = {m["sample_id"]: m for m in state.get("manifest") or [] if isinstance(m, dict) and m.get("sample_id")}
    claims: List[Tuple[str, str, Any, str]] = []  # (scene_id, path, sample_id, quote)
    sample_of = {}
    for idx, ep in enumerate(episodes):
        if _episode_source(ep) == "ai_chat" and ep.get("sample_id") in manifest:
            sample_of[ep.get("scene_id")] = ep["sample_id"]
            if _is_non_empty_str(ep.get("quote_verified")):
                claims.append((ep.get("scene_id"), f"episodes[{idx}].quote_verified", ep["sample_id"], ep["quote_verified"]))
    for idx, opt in enumerate(ir.get("options") or [] if isinstance(ir, dict) else []):
        self_img = opt.get("self_image") if isinstance(opt, dict) else None
        if isinstance(self_img, dict) and _is_non_empty_str(self_img.get("user_words")) and self_img.get("source") in sample_of:
            claims.append((self_img["source"], f"options[{idx}].self_image.user_words", sample_of[self_img["source"]], self_img["user_words"]))
    if not claims:
        return {}, [], []

    paths = [str(p) for p in (inputs or state.get("read_inputs") or state.get("inputs") or []) if Path(p).exists()]
    period = state.get("period") or {}
    tz = resolve_timezone(period.get("tz") or "UTC")
    threads = {(th.platform, th.thread_id): th for th in load_inputs(paths, tz=tz).threads} if paths else {}
    p_start, p_end = review_period(state, episodes)
    _, cutoff_utc, _ = make_period_bounds(p_start, p_end, period.get("cutoff"), tz)

    found: Dict[str, bool] = {}
    errors: List[Dict[str, Any]] = []
    unchecked: List[str] = []
    for scene_id, path, sample_id, quote in claims:
        entry = manifest[sample_id]
        th = threads.get((entry.get("platform"), entry.get("thread_id")))
        if th is None:
            unchecked.append(path)
            continue
        about_self = not path.startswith("episodes")  # user_words are the user's own, never the assistant's
        said = [
            m.text for m in th.messages
            if (parse_timestamp(m.timestamp) or cutoff_utc) <= cutoff_utc and (m.role in ("user", "note") or not about_self)
        ]
        if any(quote_in_message(quote, text) for text in said):
            if not about_self:
                found[scene_id] = True
        else:
            errors.append({
                "code": "QUOTE_NOT_IN_CONVERSATION",
                "path": path,
                "message": f"These words of scene '{scene_id}' are not in conversation {sample_id}{' as the user wrote it' if about_self else ''}. Copy the words as they stand there (… may mark words left out), or set the quote to null.",
            })
    warnings = [{
        "code": "QUOTES_NOT_CHECKED",
        "path": ", ".join(unchecked[:5]) + (", …" if len(unchecked) > 5 else ""),
        "message": f"{len(unchecked)} quote(s) could not be compared with the original, and the report says so beside them. Give the export (or ices_bundle.json) with --inputs to check them.",
    }] if unchecked else []
    return found, errors, warnings


class _ReadableHTML(HTMLParser):
    """What a reader can meet in a page: its text, and the attributes that are shown, read aloud or followed."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        self.parts.extend(v for k, v in attrs if v and k in ("title", "alt", "aria-label", "href", "id", "content"))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def readable_html_text(html_text: str) -> str:
    parser = _ReadableHTML()
    parser.feed(html_text)
    parser.close()
    return "\n".join(parser.parts)


def verify_html_offline(
    html_text: str,
    redact_terms: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Verify rendered HTML has zero external requests, zero PII leaks, and all required anchors."""
    errors: List[Dict[str, Any]] = []

    external_patterns = [
        (r"<script[^>]+src\s*=\s*['\"]\s*(?:https?:)?//", "EXTERNAL_SCRIPT"),
        (r"<link[^>]+href\s*=\s*['\"]\s*(?:https?:)?//", "EXTERNAL_LINK"),
        (r"<img[^>]+src\s*=\s*['\"]\s*(?:https?:)?//", "EXTERNAL_IMAGE"),
        (r"@import\s+(?:url\()?['\"]?\s*(?:https?:)?//", "EXTERNAL_CSS_IMPORT"),
        (r"url\(\s*['\"]?\s*(?:https?:)?//", "EXTERNAL_CSS_URL"),
    ]
    for pat, code in external_patterns:
        if re.search(pat, html_text, re.IGNORECASE):
            errors.append({"code": code, "path": "html", "message": f"External network reference matched {code}."})

    for anchor in REQUIRED_HTML_ANCHORS:
        if f'id="{anchor}"' not in html_text:
            errors.append({"code": "MISSING_HTML_ANCHOR", "path": "html", "message": f"Missing section anchor id='{anchor}'."})

    if redact_terms:
        for hit in _find_pii_hits_in_text(readable_html_text(html_text), redact_terms):
            masked = hit[0] + ("*" * max(1, len(hit) - 1))
            errors.append({
                "code": "HTML_PII_LEAK",
                "path": "html",
                "message": f"Unredacted term matching '{masked}' found in rendered HTML.",
            })

    return errors


# =============================================================================
# 10. Pure Inline SVG & Derived Mermaid Visual Builders
# =============================================================================

VALENCE_STYLES = {
    "beneficial": {"fg": "#1B5E3F", "bg": "#E9F5EE", "border": "#9CD3B4", "ko": "유익한 숙련", "en": "Beneficial"},
    "neutral": {"fg": "#3E4C59", "bg": "#F1F5F9", "border": "#CBD5E1", "ko": "중립적 숙련", "en": "Neutral"},
    "self_undermining": {"fg": "#9B2C2C", "bg": "#FDF2F2", "border": "#F2B8B5", "ko": "자기방해적 숙련", "en": "Self-undermining"},
    "ambivalent": {"fg": "#8A530B", "bg": "#FEF7E7", "border": "#EED08E", "ko": "양가적 숙련", "en": "Ambivalent"},
}

RELATION_STYLES = {
    "aligned": {"fg": "#1B5E3F", "bg": "#E9F5EE", "border": "#9CD3B4", "ko": "일치", "en": "Aligned"},
    "partly_aligned": {"fg": "#2C5E6B", "bg": "#EAF4F6", "border": "#A5CED8", "ko": "부분 일치", "en": "Partly aligned"},
    "diverging": {"fg": "#8A530B", "bg": "#FEF7E7", "border": "#EED08E", "ko": "어긋남", "en": "Diverging"},
    "undermining": {"fg": "#9B2C2C", "bg": "#FDF2F2", "border": "#F2B8B5", "ko": "목표 잠식", "en": "Undermining"},
    "unrelated": {"fg": "#52606D", "bg": "#F3F4F6", "border": "#D1D5DB", "ko": "무관", "en": "Unrelated"},
    "insufficient": {"fg": "#6B7280", "bg": "#F9FAFB", "border": "#E5E7EB", "ko": "근거 부족", "en": "Insufficient"},
}

PLATFORM_COLORS = {
    "chatgpt": "#2E6F62",
    "claude": "#B86B43",
    "gemini": "#3B66A8",
    "local_notes": "#7B618C",
}


def _esc(val: Any) -> str:
    return html_mod.escape("" if val is None else str(val), quote=True)


def _paragraphs_html(val: Any) -> str:
    """The paragraphs of a prose field ARE its parts between blank lines, each escaped in its own <p>;
    a field without a blank line is one <p>, printed as it is."""
    parts = [part.strip() for part in re.split(r"\n[ \t]*\n", "" if val is None else str(val)) if part.strip()]
    return "".join(f"<p>{_esc(part)}</p>" for part in parts) if len(parts) > 1 else f"<p>{_esc(val)}</p>"


def _char_visual_width(ch: str) -> float:
    return 1.8 if ord(ch) > 0x2E80 else 1.0


def _wrap_svg_lines(text: str, max_units: float = 20.0, max_lines: int = 3) -> List[str]:
    """CJK-aware wrapping for clean SVG labels without horizontal overflow."""
    s = re.sub(r"\s+", " ", (text or "").strip())
    if not s:
        return [""]
    lines: List[str] = []
    cur: List[str] = []
    cur_w = 0.0
    i = 0
    while i < len(s):
        ch = s[i]
        cw = _char_visual_width(ch)
        if cur and cur_w + cw > max_units:
            joined = "".join(cur)
            sp = joined.rfind(" ")
            if sp >= len(joined) // 2 and sp > 0:
                lines.append(joined[:sp].rstrip())
                rest = joined[sp + 1:]
                cur = list(rest) + [ch]
                cur_w = sum(_char_visual_width(c) for c in cur)
            else:
                lines.append(joined.rstrip())
                cur = [ch] if ch != " " else []
                cur_w = cw if ch != " " else 0.0
            if len(lines) == max_lines - 1:
                rem = ("".join(cur) + s[i + 1:]).strip()
                out_last: List[str] = []
                w_last = 0.0
                truncated = False
                for rc in rem:
                    rw = _char_visual_width(rc)
                    if w_last + rw > max_units - 1.5:
                        truncated = True
                        break
                    out_last.append(rc)
                    w_last += rw
                lines.append("".join(out_last).rstrip() + ("…" if truncated else ""))
                return lines
        else:
            if not (not cur and ch == " "):
                cur.append(ch)
                cur_w += cw
        i += 1
    if cur:
        lines.append("".join(cur).rstrip())
    return lines[:max_lines]


def _svg_multiline_text(
    x: float,
    y: float,
    lines: List[str],
    font_size: int = 12,
    line_height: float = 16.0,
    fill: str = "#1F2421",
    anchor: str = "middle",
    weight: str = "500",
) -> str:
    start_y = y - ((len(lines) - 1) * line_height) / 2.0
    parts = [f'<text x="{x:.1f}" y="{start_y:.1f}" text-anchor="{anchor}" font-size="{font_size}" font-weight="{weight}" fill="{fill}">']
    for idx, ln in enumerate(lines):
        dy = "0" if idx == 0 else f"{line_height:.1f}"
        parts.append(f'<tspan x="{x:.1f}" dy="{dy}">{_esc(ln)}</tspan>')
    parts.append("</text>")
    return "".join(parts)


def _mermaid_escape(text: str, max_len: int = 64) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    if len(s) > max_len:
        s = s[: max_len - 1].rstrip() + "…"
    s = s.replace('"', "'").replace("[", "(").replace("]", ")").replace("{", "(").replace("}", ")")
    return s


def render_activity_timeline_svg(
    state: Dict[str, Any],
    episodes: List[Dict[str, Any]],
    is_ko: bool,
) -> str:
    """Render stacked platform activity for each month of the period + gap bands + cited episode density SVG.

    The timeline IS empty ('') where it has no counts to draw: no sources, or every source's count in the period's
    months zero."""
    start, end = review_period(state, episodes)
    first = int(start[:4]) * 12 + int(start[5:7]) - 1
    last = int(end[:4]) * 12 + int(end[5:7]) - 1
    months = [f"{i // 12}-{i % 12 + 1:02d}" for i in range(first, last + 1)]
    platforms = sorted((state.get("platforms") or {}).keys())

    totals = {m: 0 for m in months}
    plat_month: Dict[str, Dict[str, int]] = {}
    gap_months = set()
    for plat in platforms:
        md = (state["platforms"][plat].get("month_distribution") or {})
        plat_month[plat] = {m: int(md.get(m, 0)) for m in months}
        for m in months:
            totals[m] += plat_month[plat][m]
        for g in (state["platforms"][plat].get("gaps_detected") or []):
            if ".." in g:
                gs, ge = g.split("..", 1)
                for m in months:
                    if gs[:7] <= m <= ge[:7] and plat_month[plat][m] == 0:
                        gap_months.add(m)

    if not any(totals.values()):
        return ""

    ep_per_month = {m: 0 for m in months}
    for ep in episodes:
        d = str(ep.get("date") or "")[:7]
        if d in ep_per_month:
            ep_per_month[d] += 1

    max_val = max(max(totals.values(), default=0), 1)
    width, height = 720, 230
    pad_l, pad_r, pad_t, pad_b = 42, 20, 34, 52
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    col_w = plot_w / len(months)
    bar_w = min(32.0, col_w * 0.62)

    svg: List[str] = [
        f'<svg viewBox="0 0 {width} {height}" class="ices-svg" role="img" aria-label="{_esc("월별 활동 및 기록 공백 분포" if is_ko else "Monthly Activity & Coverage Gaps")}">',
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="10" fill="#FFFFFF" stroke="#E4E2DC"/>',
    ]

    for frac in (0.0, 0.5, 1.0):
        gy = pad_t + plot_h * (1.0 - frac)
        val_lbl = int(round(max_val * frac))
        svg.append(f'<line x1="{pad_l}" y1="{gy:.1f}" x2="{width - pad_r}" y2="{gy:.1f}" stroke="#ECEAE4" stroke-dasharray="3,3"/>')
        svg.append(f'<text x="{pad_l - 8}" y="{gy + 4:.1f}" text-anchor="end" font-size="10" fill="#6B7280">{val_lbl}</text>')

    for idx, m in enumerate(months):
        cx = pad_l + (idx + 0.5) * col_w
        bx = cx - bar_w / 2.0
        if m in gap_months and totals[m] == 0:
            svg.append(f'<rect x="{bx - 3:.1f}" y="{pad_t}" width="{bar_w + 6:.1f}" height="{plot_h}" rx="4" fill="#FEF7E7"/>')

        y_cursor = pad_t + plot_h
        for plat in platforms:
            cnt = plat_month[plat][m]
            if cnt <= 0:
                continue
            bh = (cnt / max_val) * plot_h
            y_cursor -= bh
            color = PLATFORM_COLORS.get(plat, "#64748B")
            svg.append(f'<rect x="{bx:.1f}" y="{y_cursor:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" fill="{color}" rx="2"><title>{_esc(plat)} {m}: {cnt}</title></rect>')

        if totals[m] > 0:
            svg.append(f'<text x="{cx:.1f}" y="{max(pad_t - 4, y_cursor - 5):.1f}" text-anchor="middle" font-size="10" fill="#374151">{totals[m]}</text>')

        ep_c = ep_per_month[m]
        if ep_c > 0:
            svg.append(f'<circle cx="{cx:.1f}" cy="{pad_t + plot_h + 28:.1f}" r="{min(6.5, 3.2 + ep_c * 0.9):.1f}" fill="#1F2421"><title>{m}: {ep_c} episodes</title></circle>')

        month_no = int(m[5:])
        m_lbl = f"{month_no}월" if is_ko else MONTHS_EN[month_no - 1]
        if start[:4] != end[:4] and (idx == 0 or month_no == 1):
            m_lbl += f" ’{m[2:4]}"
        if idx % math.ceil(len(months) / 14) == 0:
            svg.append(f'<text x="{cx:.1f}" y="{pad_t + plot_h + 15:.1f}" text-anchor="middle" font-size="10.5" fill="#4B5563">{m_lbl}</text>')

    lx = pad_l
    for plat in platforms:
        color = PLATFORM_COLORS.get(plat, "#64748B")
        svg.append(f'<rect x="{lx}" y="11" width="10" height="10" rx="2" fill="{color}"/>')
        svg.append(f'<text x="{lx + 14}" y="20" font-size="10.5" fill="#374151">{_esc(plat)}</text>')
        lx += 14 + len(plat) * 7 + 16
    ep_leg = "검증 장면(●)" if is_ko else "Cited scenes (●)"
    svg.append(f'<circle cx="{lx + 5}" cy="16" r="4" fill="#1F2421"/>')
    svg.append(f'<text x="{lx + 13}" y="20" font-size="10.5" fill="#374151">{_esc(ep_leg)}</text>')
    svg.append("</svg>")
    return "".join(svg)


def render_reinforcement_loop_visual(expert: Dict[str, Any], is_ko: bool) -> Tuple[str, str]:
    """Render 4-stage cycle SVG + derived copyable Mermaid for a practiced expert."""
    rl = expert.get("reinforcement_loop")
    if not isinstance(rl, dict):
        return "", ""
    v_style = VALENCE_STYLES.get(expert.get("valence", "neutral"), VALENCE_STYLES["neutral"])
    accent = v_style["fg"]
    tint = v_style["bg"]
    border = v_style["border"]

    titles = (
        ("① 촉발 상황", "② 반복 행동", "③ 즉각 보상", "④ 축적된 숙련")
        if is_ko else
        ("1. Cue", "2. Rehearsed Move", "3. Immediate Payoff", "4. Accumulated Skill")
    )
    texts = (
        rl.get("cue", ""),
        rl.get("behavior", ""),
        rl.get("immediate_payoff", ""),
        rl.get("accumulated_skill", ""),
    )
    mid = f"arr-{re.sub(r'[^a-zA-Z0-9]', '', str(expert.get('id', 'p')))}"

    w, h = 680, 238
    boxes = [
        (20, 18, 290, 82),
        (370, 18, 290, 82),
        (370, 136, 290, 82),
        (20, 136, 290, 82),
    ]
    svg = [
        f'<svg viewBox="0 0 {w} {h}" class="ices-svg" role="img" aria-label="{_esc(expert.get("label", ""))}">',
        f'<defs><marker id="{mid}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
        f'<path d="M 0 1 L 10 5 L 0 9 z" fill="{accent}"/></marker></defs>',
        f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#FFFFFF" stroke="#E4E2DC"/>',
    ]

    for (bx, by, bw, bh), ttl, txt in zip(boxes, titles, texts):
        svg.append(f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" rx="8" fill="{tint}" stroke="{border}" stroke-width="1.2"/>')
        svg.append(f'<text x="{bx + 12}" y="{by + 19}" font-size="10.5" font-weight="700" fill="{accent}">{_esc(ttl)}</text>')
        wrapped = _wrap_svg_lines(txt, max_units=28.0, max_lines=3)
        svg.append(_svg_multiline_text(bx + 12, by + 48, wrapped, font_size=11.5, line_height=15.0, fill="#1F2421", anchor="start", weight="400"))

    svg.append(f'<line x1="312" y1="59" x2="365" y2="59" stroke="{accent}" stroke-width="2" marker-end="url(#{mid})"/>')
    svg.append(f'<line x1="515" y1="102" x2="515" y2="131" stroke="{accent}" stroke-width="2" marker-end="url(#{mid})"/>')
    svg.append(f'<line x1="368" y1="177" x2="315" y2="177" stroke="{accent}" stroke-width="2" marker-end="url(#{mid})"/>')
    svg.append(f'<line x1="165" y1="134" x2="165" y2="105" stroke="{accent}" stroke-width="2" stroke-dasharray="4,3" marker-end="url(#{mid})"/>')
    svg.append("</svg>")

    mmd = "\n".join([
        "flowchart LR",
        f'    C["{_mermaid_escape(titles[0] + ": " + texts[0])}"] --> B["{_mermaid_escape(titles[1] + ": " + texts[1])}"]',
        f'    B --> R["{_mermaid_escape(titles[2] + ": " + texts[2])}"]',
        f'    R --> S["{_mermaid_escape(titles[3] + ": " + texts[3])}"]',
        "    S -.-> C",
    ])
    return "".join(svg), mmd


def render_matrix_mermaid(ir: Dict[str, Any], is_ko: bool) -> str:
    """Derive a clean Mermaid diagram from matrix_3x3."""
    lines = ["flowchart LR"]
    for p in ir.get("practiced_experts") or []:
        v_lbl = VALENCE_STYLES.get(p.get("valence", "neutral"), VALENCE_STYLES["neutral"])["ko" if is_ko else "en"]
        lines.append(f'    {p["id"]}["{_mermaid_escape(p["id"] + " (" + v_lbl + "): " + p["label"], 52)}"]')
    for a in ir.get("aspired_experts") or []:
        v_lbl = VALENCE_STYLES.get(a.get("valence", "neutral"), VALENCE_STYLES["neutral"])["ko" if is_ko else "en"]
        lines.append(f'    {a["id"]}(["{_mermaid_escape(a["id"] + " (" + v_lbl + "): " + a["label"], 52)}"])')
    for cell in ir.get("matrix_3x3") or []:
        rel = cell.get("relation", "insufficient")
        if rel == "unrelated":
            continue
        r_lbl = RELATION_STYLES.get(rel, RELATION_STYLES["insufficient"])["ko" if is_ko else "en"]
        arrow = "==>" if rel in ("aligned", "undermining") else ("-.->" if rel in ("diverging", "insufficient") else "-->")
        lines.append(f'    {cell["practice_id"]} {arrow}|"{_mermaid_escape(r_lbl, 20)}"| {cell["aspiration_id"]}')
    return "\n".join(lines)


def render_one_year_later_visual(ir: Dict[str, Any], end: str, is_ko: bool) -> Tuple[str, str]:
    """Render the two conditional paths from the end of the period to one year later: SVG + derived Mermaid."""
    later = one_year_later(ir)[1] or {}
    rec_opt = next((o for o in (ir.get("options") or []) if o.get("is_recommended")), None)
    move_short = (rec_opt.get("heading_judgment") if rec_opt else ("추천 실험 반복" if is_ko else "Repeat recommended move"))

    w, h = 680, 246
    badge = "가정 시나리오 (HYPOTHETICAL)" if is_ko else "HYPOTHETICAL SCENARIOS"
    root_lbl = f"{end_label(end, is_ko)} " + ("분기점" if is_ko else "Fork")
    p_a_ttl = "경로 A · 현재 패턴 유지 시" if is_ko else "Path A · If Current Pattern Continues"
    move_disp = (move_short[:21].rstrip() + "…") if len(move_short) > 22 else move_short
    p_b_ttl = f"경로 B · 추천 실험 반복 시 ({move_disp})" if is_ko else f"Path B · If Move Repeated ({move_disp})"

    svg = [
        f'<svg viewBox="0 0 {w} {h}" class="ices-svg" role="img" aria-label="{_esc(badge)}">',
        '<defs>'
        '<marker id="arr-a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M 0 1 L 10 5 L 0 9 z" fill="#8A530B"/></marker>'
        '<marker id="arr-b" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M 0 1 L 10 5 L 0 9 z" fill="#1B5E3F"/></marker>'
        '</defs>',
        f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#FFFFFF" stroke="#E4E2DC"/>',
        f'<rect x="18" y="12" width="190" height="22" rx="11" fill="#F3F4F6"/>',
        f'<text x="113" y="27" text-anchor="middle" font-size="10" font-weight="700" fill="#4B5563">{_esc(badge)}</text>',
        '<rect x="20" y="95" width="150" height="64" rx="8" fill="#F8FAFC" stroke="#94A3B8" stroke-width="1.4"/>',
        _svg_multiline_text(95, 127, _wrap_svg_lines(root_lbl, 14, 2), font_size=12, line_height=16, fill="#1F2421", weight="700"),
        '<path d="M 170 116 C 215 116, 215 74, 260 74" fill="none" stroke="#8A530B" stroke-width="2" stroke-dasharray="4,3" marker-end="url(#arr-a)"/>',
        '<path d="M 170 138 C 215 138, 215 180, 260 180" fill="none" stroke="#1B5E3F" stroke-width="2" marker-end="url(#arr-b)"/>',
        '<rect x="266" y="34" width="394" height="86" rx="8" fill="#FEF7E7" stroke="#EED08E" stroke-width="1.2"/>',
        f'<text x="280" y="54" font-size="11" font-weight="700" fill="#8A530B">{_esc(p_a_ttl)}</text>',
        _svg_multiline_text(280, 84, _wrap_svg_lines(later.get("if_unchanged", ""), 40, 3), font_size=11.5, line_height=15, fill="#1F2421", anchor="start", weight="400"),
        '<rect x="266" y="138" width="394" height="86" rx="8" fill="#E9F5EE" stroke="#9CD3B4" stroke-width="1.2"/>',
        f'<text x="280" y="158" font-size="11" font-weight="700" fill="#1B5E3F">{_esc(p_b_ttl)}</text>',
        _svg_multiline_text(280, 188, _wrap_svg_lines(later.get("if_changed", ""), 40, 3), font_size=11.5, line_height=15, fill="#1F2421", anchor="start", weight="400"),
        "</svg>",
    ]

    mmd = "\n".join([
        "flowchart LR",
        f'    NOW["{_mermaid_escape(root_lbl)}"] -.->|"{_mermaid_escape("유지" if is_ko else "Unchanged")}"| A["{_mermaid_escape(later.get("if_unchanged", ""), 64)}"]',
        f'    NOW ==>|"{_mermaid_escape("실험 반복" if is_ko else "Repeat move")}"| B["{_mermaid_escape(later.get("if_changed", ""), 64)}"]',
    ])
    return "".join(svg), mmd


def render_custom_visual(vis: Dict[str, Any], idx: int, is_ko: bool) -> Tuple[str, str]:
    """Render LLM-declared custom visual (flow | quadrant_2x2 | table) into offline SVG/HTML + Mermaid."""
    kind = vis.get("kind")
    spec = vis.get("spec") or {}

    if kind == "table":
        headers = spec.get("headers") or []
        rows = spec.get("rows") or []
        th_html = "".join(f"<th>{_esc(h)}</th>" for h in headers)
        tr_html = "".join(
            "<tr>" + "".join(f"<td>{_esc(cell)}</td>" for cell in row) + "</tr>"
            for row in rows
        )
        return f'<div class="table-wrap"><table class="ices-table"><thead><tr>{th_html}</tr></thead><tbody>{tr_html}</tbody></table></div>', ""

    if kind == "quadrant_2x2":
        w, h = 640, 340
        pad_l, pad_r, pad_t, pad_b = 54, 24, 26, 44
        pw, ph = w - pad_l - pad_r, h - pad_t - pad_b
        mx, my = pad_l + pw / 2.0, pad_t + ph / 2.0
        qs = spec.get("quadrants") or {}
        svg = [
            f'<svg viewBox="0 0 {w} {h}" class="ices-svg" role="img" aria-label="{_esc(vis.get("title", ""))}">',
            f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#FFFFFF" stroke="#E4E2DC"/>',
            f'<rect x="{pad_l}" y="{pad_t}" width="{pw/2:.1f}" height="{ph/2:.1f}" fill="#FEF7E7" opacity="0.65"/>',
            f'<rect x="{mx:.1f}" y="{pad_t}" width="{pw/2:.1f}" height="{ph/2:.1f}" fill="#E9F5EE" opacity="0.65"/>',
            f'<rect x="{pad_l}" y="{my:.1f}" width="{pw/2:.1f}" height="{ph/2:.1f}" fill="#F3F4F6" opacity="0.7"/>',
            f'<rect x="{mx:.1f}" y="{my:.1f}" width="{pw/2:.1f}" height="{ph/2:.1f}" fill="#FDF2F2" opacity="0.65"/>',
            f'<rect x="{pad_l}" y="{pad_t}" width="{pw}" height="{ph}" fill="none" stroke="#CBD5E1"/>',
            f'<line x1="{mx:.1f}" y1="{pad_t}" x2="{mx:.1f}" y2="{pad_t + ph}" stroke="#94A3B8" stroke-dasharray="4,3"/>',
            f'<line x1="{pad_l}" y1="{my:.1f}" x2="{pad_l + pw}" y2="{my:.1f}" stroke="#94A3B8" stroke-dasharray="4,3"/>',
            f'<text x="{pad_l + 10}" y="{pad_t + 18}" font-size="11" font-weight="700" fill="#8A530B">{_esc(qs.get("tl", ""))}</text>',
            f'<text x="{pad_l + pw - 10}" y="{pad_t + 18}" text-anchor="end" font-size="11" font-weight="700" fill="#1B5E3F">{_esc(qs.get("tr", ""))}</text>',
            f'<text x="{pad_l + 10}" y="{pad_t + ph - 10}" font-size="11" font-weight="700" fill="#52606D">{_esc(qs.get("bl", ""))}</text>',
            f'<text x="{pad_l + pw - 10}" y="{pad_t + ph - 10}" text-anchor="end" font-size="11" font-weight="700" fill="#9B2C2C">{_esc(qs.get("br", ""))}</text>',
            f'<text x="{pad_l + pw/2:.1f}" y="{h - 14}" text-anchor="middle" font-size="11" font-weight="600" fill="#374151">{_esc(spec.get("x_label", "X"))} →</text>',
            f'<text x="18" y="{pad_t + ph/2:.1f}" text-anchor="middle" font-size="11" font-weight="600" fill="#374151" transform="rotate(-90 18 {pad_t + ph/2:.1f})">{_esc(spec.get("y_label", "Y"))} →</text>',
        ]
        mmd = [
            "quadrantChart",
            f'    title "{_mermaid_escape(vis.get("title", ""), 48)}"',
            f'    x-axis "Low" --> "{_mermaid_escape(spec.get("x_label", "High"), 24)}"',
            f'    y-axis "Low" --> "{_mermaid_escape(spec.get("y_label", "High"), 24)}"',
            f'    quadrant-1 "{_mermaid_escape(qs.get("tr", ""), 28)}"',
            f'    quadrant-2 "{_mermaid_escape(qs.get("tl", ""), 28)}"',
            f'    quadrant-3 "{_mermaid_escape(qs.get("bl", ""), 28)}"',
            f'    quadrant-4 "{_mermaid_escape(qs.get("br", ""), 28)}"',
        ]
        for pt in spec.get("points") or []:
            px = pad_l + (float(pt["x"]) / 100.0) * pw
            py = pad_t + (1.0 - float(pt["y"]) / 100.0) * ph
            anchor = "end" if float(pt["x"]) > 72 else "start"
            dx = -8 if anchor == "end" else 8
            svg.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="5.5" fill="#1F2421" stroke="#FFFFFF" stroke-width="1.5"/>')
            svg.append(f'<text x="{px + dx:.1f}" y="{py + 4:.1f}" text-anchor="{anchor}" font-size="11" font-weight="600" fill="#1F2421">{_esc(pt["label"])}</text>')
            mmd.append(f'    "{_mermaid_escape(pt["label"], 26)}": [{float(pt["x"])/100.0:.2f}, {float(pt["y"])/100.0:.2f}]')
        svg.append("</svg>")
        return "".join(svg), "\n".join(mmd)

    if kind == "flow":
        nodes = spec.get("nodes") or []
        edges = spec.get("edges") or []
        cols = min(3, max(2, len(nodes)))
        rows_n = math.ceil(len(nodes) / cols)
        box_w, box_h = 180, 66
        gap_x, gap_y = 48, 52
        pad_x, pad_y = 24, 24
        w = pad_x * 2 + cols * box_w + (cols - 1) * gap_x
        h = pad_y * 2 + rows_n * box_h + (rows_n - 1) * gap_y
        mid = f"cflow-{idx}"
        coords: Dict[str, Tuple[float, float]] = {}
        svg = [
            f'<svg viewBox="0 0 {w} {h}" class="ices-svg" role="img" aria-label="{_esc(vis.get("title", ""))}">',
            f'<defs><marker id="{mid}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">'
            f'<path d="M 0 1 L 10 5 L 0 9 z" fill="#3B66A8"/></marker></defs>',
            f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#FFFFFF" stroke="#E4E2DC"/>',
        ]
        for ni, nd in enumerate(nodes):
            r = ni // cols
            c = ni % cols
            bx = pad_x + c * (box_w + gap_x)
            by = pad_y + r * (box_h + gap_y)
            coords[nd["id"]] = (bx + box_w / 2.0, by + box_h / 2.0)

        mmd = ["flowchart LR"]
        for nd in nodes:
            safe_id = re.sub(r"[^a-zA-Z0-9_]", "_", str(nd["id"]))
            mmd.append(f'    {safe_id}["{_mermaid_escape(nd.get("label", nd["id"]), 44)}"]')
        grid_pos: Dict[str, Tuple[int, int]] = {
            nd["id"]: (ni // cols, ni % cols) for ni, nd in enumerate(nodes)
        }
        has_skip_arc = any(
            grid_pos[ed["from"]][0] == grid_pos[ed["to"]][0]
            and abs(grid_pos[ed["from"]][1] - grid_pos[ed["to"]][1]) > 1
            for ed in edges
        )
        if has_skip_arc:
            y_shift = 28.0
            h = h + int(y_shift)
            svg[0] = f'<svg viewBox="0 0 {w} {h}" class="ices-svg" role="img" aria-label="{_esc(vis.get("title", ""))}">'
            svg[2] = f'<rect x="0" y="0" width="{w}" height="{h}" rx="10" fill="#FFFFFF" stroke="#E4E2DC"/>'
            coords = {k: (cx, cy + y_shift) for k, (cx, cy) in coords.items()}
        else:
            y_shift = 0.0

        for ed in edges:
            x1, y1 = coords[ed["from"]]
            x2, y2 = coords[ed["to"]]
            r1, c1 = grid_pos[ed["from"]]
            r2, c2 = grid_pos[ed["to"]]
            if r1 == r2 and abs(c2 - c1) > 1:
                sx, sy = x1, y1 - box_h / 2.0
                ex, ey = x2, y2 - box_h / 2.0 - 4.0
                ctrl_x, ctrl_y = (sx + ex) / 2.0, min(sy, ey) - 42.0
                svg.append(f'<path d="M {sx:.1f} {sy:.1f} Q {ctrl_x:.1f} {ctrl_y:.1f} {ex:.1f} {ey:.1f}" fill="none" stroke="#3B66A8" stroke-width="1.8" marker-end="url(#{mid})"/>')
                if ed.get("label"):
                    svg.append(f'<text x="{ctrl_x:.1f}" y="{ctrl_y + 14:.1f}" text-anchor="middle" font-size="10" fill="#4B5563">{_esc(ed["label"])}</text>')
            else:
                dx, dy = x2 - x1, y2 - y1
                dist = math.hypot(dx, dy) or 1.0
                sx, sy = x1 + (dx / dist) * (box_w / 2.0), y1 + (dy / dist) * (box_h / 2.0)
                ex, ey = x2 - (dx / dist) * (box_w / 2.0 + 4.0), y2 - (dy / dist) * (box_h / 2.0 + 4.0)
                svg.append(f'<line x1="{sx:.1f}" y1="{sy:.1f}" x2="{ex:.1f}" y2="{ey:.1f}" stroke="#3B66A8" stroke-width="1.8" marker-end="url(#{mid})"/>')
                if ed.get("label"):
                    svg.append(f'<text x="{(sx + ex)/2:.1f}" y="{(sy + ey)/2 - 6:.1f}" text-anchor="middle" font-size="10" fill="#4B5563">{_esc(ed["label"])}</text>')
            sf = re.sub(r"[^a-zA-Z0-9_]", "_", str(ed["from"]))
            st = re.sub(r"[^a-zA-Z0-9_]", "_", str(ed["to"]))
            if ed.get("label"):
                mmd.append(f'    {sf} -->|"{_mermaid_escape(ed["label"], 24)}"| {st}')
            else:
                mmd.append(f"    {sf} --> {st}")

        for ni, nd in enumerate(nodes):
            r = ni // cols
            c = ni % cols
            bx = pad_x + c * (box_w + gap_x)
            by = pad_y + y_shift + r * (box_h + gap_y)
            svg.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{box_w}" height="{box_h}" rx="8" fill="#F8FAFC" stroke="#94A3B8" stroke-width="1.2"/>')
            svg.append(_svg_multiline_text(bx + box_w / 2.0, by + box_h / 2.0 + 3, _wrap_svg_lines(nd.get("label", ""), 18, 3), font_size=11.5, line_height=14.5))

        svg.append("</svg>")
        return "".join(svg), "\n".join(mmd)

    return "", ""


# =============================================================================
# 11. Offline Mobile-First Single-File HTML Renderer
# =============================================================================

REPORT_CSS = r"""
:root {
  --bg: #FAF9F6;
  --surface: #FFFFFF;
  --ink: #1F2421;
  --muted: #5A6260;
  --border: #E4E2DC;
  --accent: #244C5A;
  --accent-soft: #EEF4F6;
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font-family: "Pretendard", "Apple SD Gothic Neo", "Malgun Gothic", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  line-height: 1.68;
  font-size: 16px;
}
.container { max-width: 840px; margin: 0 auto; padding: 28px 18px 72px; }
header.hero { border-bottom: 2px solid var(--ink); padding-bottom: 20px; margin-bottom: 28px; }
.eyebrow { font-size: 12px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted); font-weight: 700; }
h1 { font-size: clamp(1.65rem, 4vw, 2.25rem); line-height: 1.25; margin: 8px 0 10px; letter-spacing: -0.02em; }
h2 { font-size: 1.35rem; line-height: 1.35; margin: 42px 0 14px; padding-bottom: 8px; border-bottom: 1px solid var(--border); letter-spacing: -0.015em; }
h3 { font-size: 1.08rem; margin: 0 0 8px; line-height: 1.4; }
p { margin: 0 0 12px; }
.meta-strip { display: flex; flex-wrap: wrap; gap: 8px 16px; font-size: 13px; color: var(--muted); margin-top: 8px; }
.toc { display: flex; flex-wrap: wrap; gap: 8px; margin: 18px 0 24px; }
.toc a { text-decoration: none; font-size: 13px; font-weight: 600; color: var(--accent); background: var(--accent-soft); padding: 6px 11px; border-radius: 999px; border: 1px solid #D3E2E7; }
.toc a:hover { background: #DFECEF; }
.card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 18px 20px; margin-bottom: 16px; }
.card.opening { border-left: 4px solid var(--ink); }
.card.recommended { border: 2px solid #1B5E3F; background: #FBFDFC; }
.card.nonwork { border-left: 4px solid #7B618C; }
.badge-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-bottom: 8px; }
.badge { display: inline-block; font-size: 12px; font-weight: 700; padding: 2px 9px; border-radius: 999px; border: 1px solid transparent; line-height: 1.5; }
.badge-neutral { background: #F1F5F9; color: #3E4C59; border-color: #CBD5E1; }
.badge-draft { background: #FEF7E7; color: #8A530B; border-color: #EED08E; }
.scene-pill { display: inline-block; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; text-decoration: none; color: var(--accent); background: var(--accent-soft); border: 1px solid #D3E2E7; padding: 2px 8px; border-radius: 6px; margin: 2px 4px 2px 0; }
.scene-pill:hover { text-decoration: underline; }
.scene-list { margin: 12px 0; padding-left: 0; list-style: none; }
.scene-list li { background: #FAF9F6; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-bottom: 8px; font-size: 14px; }
.scene-quote { margin: 6px 0 0; padding: 6px 10px; border-left: 3px solid #CBD5E1; color: #374151; font-size: 13.5px; background: #FFFFFF; }
.scales-box { margin: 10px 0; padding: 10px 12px; border-radius: 8px; background: #F3F6FA; border: 1px solid #D3DCE8; font-size: 14px; color: #2F3A45; }
.scales-box p { margin: 0 0 6px; }
.scales-box p:last-child { margin-bottom: 0; }
.doubt-box { margin-top: 10px; padding: 10px 12px; border-radius: 8px; background: #F8F7F4; border: 1px dashed #C7C3B8; font-size: 14px; color: #3F4745; }
.ices-svg { width: 100%; height: auto; display: block; margin: 12px 0 8px; }
details.mmd-box { margin: 8px 0 12px; font-size: 13px; }
details.mmd-box summary { cursor: pointer; color: var(--muted); font-weight: 600; user-select: none; }
.mmd-wrap { position: relative; margin-top: 8px; }
pre.mmd-code { margin: 0; padding: 12px; border-radius: 8px; background: #1E2428; color: #E6EDF3; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; overflow-x: auto; line-height: 1.5; }
.copy-btn { margin-top: 6px; padding: 4px 10px; font-size: 12px; border-radius: 6px; border: 1px solid var(--border); background: #FFFFFF; color: var(--ink); cursor: pointer; }
.table-wrap { overflow-x: auto; margin: 12px 0; }
table.ices-table { width: 100%; border-collapse: collapse; background: #FFFFFF; font-size: 13.5px; }
table.ices-table th, table.ices-table td { border: 1px solid var(--border); padding: 10px 11px; vertical-align: top; text-align: left; }
table.ices-table th { background: #F3F1EC; font-weight: 700; }
.matrix-mobile { display: none; }
.overview-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin: 14px 0; }
.proposal-quote { font-size: 1.05rem; font-weight: 600; padding: 14px 16px; border-left: 4px solid #1B5E3F; background: #F3FAF6; border-radius: 0 8px 8px 0; margin: 12px 0; }
.small-muted { font-size: 13px; color: var(--muted); }
.field-label { font-weight: 700; color: var(--ink); }
@media (max-width: 720px) {
  .overview-grid { grid-template-columns: 1fr; }
  .matrix-desktop { display: none; }
  .matrix-mobile { display: block; }
  .container { padding: 18px 14px 56px; }
  .card { padding: 15px 15px; }
}
@media print {
  body { background: #FFFFFF; font-size: 11pt; }
  .toc, .copy-btn, details.mmd-box { display: none; }
  .card { break-inside: avoid; }
}
"""

COPY_JS = """
<script>
document.addEventListener("click", function(e) {
  if (!e.target.classList.contains("copy-btn")) return;
  var pre = e.target.previousElementSibling;
  if (!pre || !navigator.clipboard) return;
  navigator.clipboard.writeText(pre.textContent).then(function() {
    var orig = e.target.textContent;
    e.target.textContent = "Copied";
    setTimeout(function() { e.target.textContent = orig; }, 1400);
  });
});
</script>
"""


def _badge_html(style_map: Dict[str, Dict[str, str]], key: str, is_ko: bool) -> str:
    st = style_map.get(key, {"fg": "#374151", "bg": "#F3F4F6", "border": "#D1D5DB", "ko": key, "en": key})
    lbl = st["ko" if is_ko else "en"]
    return f'<span class="badge" style="color:{st["fg"]};background:{st["bg"]};border-color:{st["border"]};">{_esc(lbl)}</span>'


def _mermaid_details_html(mmd: str, is_ko: bool) -> str:
    if not mmd.strip():
        return ""
    summary = "Mermaid 소스 코드 보기 / 복사 (Obsidian·Markdown용)" if is_ko else "View / Copy Mermaid Source"
    btn = "복사" if is_ko else "Copy"
    return (
        f'<details class="mmd-box"><summary>{_esc(summary)}</summary>'
        f'<div class="mmd-wrap"><pre class="mmd-code">{_esc(mmd)}</pre>'
        f'<button type="button" class="copy-btn">{_esc(btn)}</button></div></details>'
    )


def _scene_pill_html(scene_id: str, ep_by_id: Dict[str, Dict[str, Any]], anchor: str = "scene") -> str:
    """A scene pill IS the scene's date, id and sample as a link: to its row of the appendix scene index (anchor
    'scene'), or to its card (anchor 'card')."""
    ep = ep_by_id.get(scene_id)
    if not ep:
        return f'<span class="scene-pill">{_esc(scene_id)}</span>'
    date = ep.get("date", "")
    samp = ep.get("sample_id") or ""
    tail = f" ({_esc(samp)})" if samp else ""
    return f'<a class="scene-pill" href="#{anchor}-{_esc(scene_id)}">{_esc(date)} · {_esc(scene_id)}{tail}</a>'


def _first_action_note(is_ko: bool) -> str:
    """The note after a first action IS FIRST_ACTION_NOTE in the report's language, for every option."""
    return FIRST_ACTION_NOTE["ko" if is_ko else "en"]


def _key_findings(ir: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The key findings of a report ARE the objects of its key_findings list: none where the key is absent, null or
    not a list."""
    raw = ir.get("key_findings")
    return [f for f in raw if isinstance(f, dict)] if isinstance(raw, list) else []


def _finding_scene_ids(finding: Dict[str, Any]) -> List[Any]:
    """The scenes of a finding ARE its scene_ids list, or none where that is not a list."""
    sids = finding.get("scene_ids")
    return sids if isinstance(sids, list) else []


def _findings_html(findings: Sequence[Dict[str, Any]], ep_by_id: Dict[str, Dict[str, Any]], is_ko: bool) -> str:
    """The findings card IS the report's key findings in their order, each its sentence, the pills of its scenes, its
    figure and its question where present. With no findings it IS empty: no card, no anchor, no heading."""
    heading = "발견 — 기록을 나란히 놓으니 보이는 것" if is_ko else "Findings — What the Records Show Side by Side"
    figure_label = "수치" if is_ko else "Figure"
    question_label = "남는 질문" if is_ko else "A question it leaves"

    def item_html(f: Dict[str, Any]) -> str:
        """A finding's item IS its sentence, then the pills of its scenes, its figure and its question where present."""
        pills = "".join(_scene_pill_html(sid, ep_by_id) for sid in _finding_scene_ids(f))
        pills_html = f'<div>{pills}</div>' if pills else ""
        figure_html = (
            f'<div class="small-muted"><span class="field-label">{_esc(figure_label)}:</span> {_esc(f["figure"])}</div>'
            if _is_non_empty_str(f.get("figure")) else ""
        )
        question_html = (
            f'<div><span class="field-label">{_esc(question_label)}:</span> <em>{_esc(f["question"])}</em></div>'
            if _is_non_empty_str(f.get("question")) else ""
        )
        return f'<li style="margin-bottom:10px;"><strong>{_esc(f.get("finding", ""))}</strong>{pills_html}{figure_html}{question_html}</li>'

    return (
        f'<div id="findings" class="card findings"><h3>{_esc(heading)}</h3>'
        f'<ol style="margin:0;padding-left:20px;">{"".join(item_html(f) for f in findings)}</ol></div>'
        if findings else ""
    )


def _first_move_html(opt: Dict[str, Any], is_ko: bool) -> str:
    """The first-move card is the recommended option's move as shown under the opening scene: why it matters,
    the if-then, the first action and the adjust rule. The evidence and the other options stay further down."""
    ntm = opt.get("next_time_move") or {}
    wtw = opt.get("what_to_watch") or {}
    rec_label = "★ 추천 실험" if is_ko else "★ Recommended"
    draft_label = "제안 · 근거와 다른 대안은 아래에" if is_ko else "Proposal · evidence and the other options below"
    why_label = "왜 내게 중요한가" if is_ko else "Why would I care?"
    move_label = "다음번에 할 한 가지 행동" if is_ko else "What would I do next time?"
    if_label = "신호" if is_ko else "Trigger"
    then_label = "행동" if is_ko else "Action"
    first_label = "처음 한 번은" if is_ko else "First time only"
    adjust_label = "조정/중단 기준" if is_ko else "Adjust/Stop"
    more_label = "전체 카드와 다른 대안 보기" if is_ko else "Full card and the other options"
    first_html = (
        f'<p><span class="field-label">{first_label}:</span> {_esc(ntm.get("first_action"))} <span class="small-muted">{_esc(_first_action_note(is_ko))}</span></p>'
        if ntm.get("first_action") else ""
    )
    return (
        f'<div id="first-move" class="card recommended">'
        f'<div class="badge-row"><span class="badge" style="color:#1B5E3F;background:#E9F5EE;border-color:#9CD3B4;">{rec_label}</span> '
        f'<span class="badge badge-draft">{draft_label}</span></div>'
        f'<h3>{_esc(opt.get("heading_judgment", ""))}</h3>'
        f'<p><span class="field-label">{why_label}:</span> {_esc(opt.get("why_care", ""))}</p>'
        f'<p><span class="field-label">{move_label}:</span> <strong>[{if_label}]</strong> {_esc(ntm.get("trigger", ""))} → '
        f'<strong>[{then_label}]</strong> {_esc(ntm.get("observable_action", ""))}</p>'
        f'{first_html}'
        f'<p class="small-muted">{adjust_label}: {_esc(wtw.get("stop_or_adjust_rule", ""))} · <a href="#options">{more_label}</a></p>'
        f'</div>'
    )


def _option_scales_html(self_img: Dict[str, Any], sustain: Dict[str, Any], ep_by_id: Dict[str, Dict[str, Any]], is_ko: bool) -> str:
    """The scales box is an option's two separate readings: what the act might say about the user, as an open
    sentence beside the user's own words, and what the act asks at the cue with how often the cue came."""
    lang = "ko" if is_ko else "en"
    source = self_img.get("source")
    source_html = (
        _scene_pill_html(source, ep_by_id) if _is_non_empty_str(source) and source in ep_by_id
        else _esc("이번 회고에서 한 말" if is_ko else "said in this review") if source == "review_reply"
        else ""
    )
    endings = [e for e in (self_img.get("candidate_endings") or []) if _is_non_empty_str(e)]
    endings_label = "후보" if is_ko else "Possible endings"
    endings_html = f" · {endings_label}: " + " / ".join(_esc(e) for e in endings) if endings else ""
    words_label = "내가 쓴 말" if is_ko else "My own words"
    words_html = (
        f"{words_label}: “{_esc(self_img.get('user_words'))}” {source_html}{endings_html}"
        if _is_non_empty_str(self_img.get("user_words")) else _esc(SELF_IMAGE_NO_WORDS[lang])
    )
    say_label = "이 행동으로 달라질 수 있는, 내가 나를 보는 눈 · 내가 완성할 문장" if is_ko else "How it could change the way I see myself · mine to finish"
    effort_label = "그때마다 드는 노력" if is_ko else "What it asks each time"
    often_label = "이 상황이 온 횟수" if is_ko else "How often the situation came up"
    return (
        f'<div class="scales-box">'
        f'<p><span class="field-label">{say_label}:</span> <em>{_esc(SELF_IMAGE_SENTENCE[lang])}</em><br>'
        f'<span class="small-muted">{words_html}</span></p>'
        f'<p><span class="field-label">{effort_label}:</span> {_esc(sustain.get("effort_at_cue", ""))}<br>'
        f'<span class="field-label">{often_label}:</span> {_esc(sustain.get("occasions_in_record", ""))}</p>'
        f'</div>'
    )


def _scene_card_places(ir: Dict[str, Any]) -> Dict[Any, str]:
    """The card place of a scene IS the first place in reading order whose list holds it. The places in reading order
    ARE the practiced experts in list order, the aspired experts in list order, and life outside work."""
    reading_order = (
        [(f"practiced_experts[{i}]", p.get("scene_ids") or []) for i, p in enumerate(ir.get("practiced_experts") or []) if isinstance(p, dict)]
        + [(f"aspired_experts[{i}]", a.get("scene_ids") or []) for i, a in enumerate(ir.get("aspired_experts") or []) if isinstance(a, dict)]
        + [("non_work_life", (ir.get("non_work_life") or {}).get("scene_ids") or [])]
    )
    return {
        sid: next(place for place, sids in reading_order if sid in sids)
        for _, listed in reading_order for sid in listed
    }


def _scene_card_html(sid: str, ep_by_id: Dict[str, Dict[str, Any]], manifest_by_id: Dict[str, Dict[str, Any]], is_ko: bool) -> str:
    """A scene card IS the scene's pill, source, behaviour, observed feedback and quote, anchored 'card-<id>'."""
    ep = ep_by_id[sid]
    samp = manifest_by_id.get(ep.get("sample_id", ""), {})
    plat = _source_label(ep, samp, is_ko, "source")
    attr = ep.get("attribution") or {}
    attr_txt = f'who_acted={attr.get("who_acted", "?")} · response={attr.get("user_response", "?")}'
    quote_html = f'<blockquote class="scene-quote">“{_esc(ep["quote_verified"])}”</blockquote>' if ep.get("quote_verified") else ""
    fb_lbl = "관찰된 결과" if is_ko else "Observed"
    pay_lbl = "보상 기제" if is_ko else "Payoff"
    return (
        f'<li id="card-{_esc(sid)}">'
        f'<div>{_scene_pill_html(sid, ep_by_id)} <span class="small-muted">[{_esc(plat)} · {_esc(ep.get("domain", ""))} · {_esc(ep.get("evidence_status", ""))}]</span></div>'
        f'<div style="margin-top:4px;"><strong>{_esc(ep.get("rehearsed_behavior", ""))}</strong></div>'
        f'<div class="small-muted" style="margin-top:3px;">{_esc(fb_lbl)}: {_esc(ep.get("observed_feedback", "-"))} | {_esc(pay_lbl)}: {_esc(ep.get("payoff_mechanism", "-"))} | {_esc(attr_txt)}</div>'
        f'{quote_html}'
        f'</li>'
    )


def _scene_cards_html(
    place: str,
    scene_ids: Sequence[str],
    card_places: Dict[Any, str],
    ep_by_id: Dict[str, Dict[str, Any]],
    manifest_by_id: Dict[str, Dict[str, Any]],
    is_ko: bool,
) -> str:
    """The scene cards of a place ARE one card for each scene whose card place it is (a scene listed twice is one
    card), and under them one line of links to the cards of its other scenes, which stand at an earlier place."""
    listed = [sid for sid in dict.fromkeys(scene_ids) if sid in ep_by_id]
    here = [sid for sid in listed if card_places.get(sid) == place]
    above = [sid for sid in listed if card_places.get(sid) != place]
    above_label = "앞에서 본 장면:" if is_ko else "Shown above:"
    cards_html = f'<ul class="scene-list">{"".join(_scene_card_html(sid, ep_by_id, manifest_by_id, is_ko) for sid in here)}</ul>' if here else ""
    above_html = f'<p class="small-muted">{above_label} {" ".join(_scene_pill_html(sid, ep_by_id, anchor="card") for sid in above)}</p>' if above else ""
    return cards_html + above_html


def render_report_html(
    state: Dict[str, Any],
    episodes: List[Dict[str, Any]],
    ir: Dict[str, Any],
    quotes_found: Optional[Dict[str, bool]] = None,
) -> str:
    """Render the report. quotes_found holds the scenes whose quote check_quotes() found in the conversation."""
    lang = str(ir.get("language") or "ko").lower()
    is_ko = lang.startswith("ko")
    period = state.get("period") or {}
    p_start, p_end = review_period(state, episodes)
    year = year_label(p_start, p_end)
    ep_by_id = {ep["scene_id"]: ep for ep in episodes if isinstance(ep, dict) and ep.get("scene_id")}
    manifest_by_id = {m["sample_id"]: m for m in (state.get("manifest") or []) if isinstance(m, dict) and m.get("sample_id")}

    cited_order: List[str] = []

    def _track(sid: Optional[str]) -> None:
        if sid and sid in ep_by_id and sid not in cited_order:
            cited_order.append(sid)

    _track((ir.get("opening_scene") or {}).get("scene_id"))
    _track((ir.get("opening_scene") or {}).get("paired_scene_id"))
    for fnd in _key_findings(ir):
        for sid in _finding_scene_ids(fnd):
            _track(sid)
    for p in ir.get("practiced_experts") or []:
        for sid in p.get("scene_ids") or []:
            _track(sid)
        _track((p.get("counterexample") or {}).get("scene_id"))
    for a in ir.get("aspired_experts") or []:
        for sid in a.get("scene_ids") or []:
            _track(sid)
    for sid in (ir.get("non_work_life") or {}).get("scene_ids") or []:
        _track(sid)
    for o in ir.get("options") or []:
        for sid in o.get("scene_ids") or []:
            _track(sid)
        _track((o.get("seed_scene") or {}).get("scene_id"))
        _track((o.get("self_image") or {}).get("source"))
    for v in ir.get("custom_visuals") or []:
        for sid in v.get("linked_scene_ids") or []:
            _track(sid)

    cell_map = {(c["practice_id"], c["aspiration_id"]): c for c in (ir.get("matrix_3x3") or [])}

    t_title = f"{year}년 한 해 회고 · ICES 리포트" if is_ko else f"{year} Year in Review · ICES Report"
    t_eyebrow = "PRIVATE · OFFLINE SELF-CONTAINED REPORT"
    t_q1 = "1. 실제로 나는 어떤 전문가가 되어가고 있었는가?" if is_ko else "1. What kind of expert was I actually becoming?"
    t_q2 = "2. 나는 어떤 전문가가 되길 원했는가?" if is_ko else "2. What kind of expert did I want to become?"
    t_q3 = "3. 두 흐름은 어디서 만나고 어디서 어긋났는가?" if is_ko else "3. Where did the two meet or differ?"
    t_nw = "전문가 프레임 바깥에서 온전히 살아낸 삶" if is_ko else "Life Outside the Expert Frame"
    t_story = f"{year}년 나의 한 해 되짚기 (수정 가능한 초안)" if is_ko else f"Recognizing {year} (Draft to Revise)"
    t_opts = "다음 한 해를 위한 하나의 작은 변화 — 대안" if is_ko else "Alternatives for One Small Change"
    later_lbl = end_label(p_end, is_ko, years_later=1)
    t_later = f"{later_lbl}의 조건부 전망 (가정 시나리오)" if is_ko else f"A Conditional View of {later_lbl.replace('End of', 'the End of')} (Hypothetical)"
    t_close = "하나의 결정으로 이야기 닫기" if is_ko else "End the Story with One Decision"
    t_app = "부록 · 자료 범위, 표집 완결성 및 근거 장면 색인" if is_ko else "Appendix · Coverage, Completion & Scene Index"

    p_over_lis = "".join(
        f'<li>{_badge_html(VALENCE_STYLES, p["valence"], is_ko)} <strong>{_esc(p["id"])} · {_esc(p["label"])}</strong> — {_esc(p["one_line_summary"])}</li>'
        for p in (ir.get("practiced_experts") or [])
    )
    a_over_lis = "".join(
        f'<li>{_badge_html(VALENCE_STYLES, a["valence"], is_ko)} <strong>{_esc(a["id"])} · {_esc(a["label"])}</strong> — {_esc(a["one_line_summary"])}</li>'
        for a in (ir.get("aspired_experts") or [])
    )

    op = ir.get("opening_scene") or {}
    paired_pill = (" " + _scene_pill_html(op["paired_scene_id"], ep_by_id)) if _is_non_empty_str(op.get("paired_scene_id")) else ""
    opening_html = (
        f'<div class="card opening">'
        f'<div class="badge-row"><span class="badge badge-neutral">{"오프닝 장면" if is_ko else "Opening Scene"}</span> {_scene_pill_html(op.get("scene_id", ""), ep_by_id)}{paired_pill}</div>'
        f'{_paragraphs_html(op.get("narrative", ""))}'
        f'</div>'
    )
    findings_html = _findings_html(_key_findings(ir), ep_by_id, is_ko)

    timeline_svg = render_activity_timeline_svg(state, episodes, is_ko)
    card_places = _scene_card_places(ir)

    q1_cards: List[str] = []
    for p_idx, p in enumerate(ir.get("practiced_experts") or []):
        loop_svg, loop_mmd = render_reinforcement_loop_visual(p, is_ko)
        ce = p.get("counterexample") or {}
        ce_pill = (" " + _scene_pill_html(ce["scene_id"], ep_by_id)) if ce.get("scene_id") else ""
        rl_fallback = f'<p class="small-muted"><strong>{"강화 루프" if is_ko else "Reinforcement loop"}:</strong> {_esc(p["reinforcement_loop"])}</p>' if isinstance(p.get("reinforcement_loop"), str) else ""
        q1_cards.append(
            f'<article class="card">'
            f'<div class="badge-row"><span class="badge badge-neutral">{_esc(p["id"])}</span> {_badge_html(VALENCE_STYLES, p["valence"], is_ko)}</div>'
            f'<h3>{_esc(p["label"])}</h3>'
            f'<p>{_esc(p["one_line_summary"])}</p>'
            f'{rl_fallback}{loop_svg}{_mermaid_details_html(loop_mmd, is_ko)}'
            f'{_scene_cards_html(f"practiced_experts[{p_idx}]", p.get("scene_ids") or [], card_places, ep_by_id, manifest_by_id, is_ko)}'
            f'<div class="doubt-box"><strong>{"반례 및 불확실성" if is_ko else "Counterexample & Doubt"}:</strong> {_esc(ce.get("note", ""))}{ce_pill}</div>'
            f'</article>'
        )

    q2_cards: List[str] = []
    for a_idx, a in enumerate(ir.get("aspired_experts") or []):
        q2_cards.append(
            f'<article class="card">'
            f'<div class="badge-row"><span class="badge badge-neutral">{_esc(a["id"])}</span> {_badge_html(VALENCE_STYLES, a["valence"], is_ko)} '
            f'<span class="badge badge-neutral">{_esc(a.get("evidence_basis", ""))}</span></div>'
            f'<h3>{_esc(a["label"])}</h3>'
            f'<p>{_esc(a["one_line_summary"])}</p>'
            f'{_scene_cards_html(f"aspired_experts[{a_idx}]", a.get("scene_ids") or [], card_places, ep_by_id, manifest_by_id, is_ko)}'
            f'<div class="doubt-box"><strong>{"가장 유력한 대안 해석" if is_ko else "Competing Reading"}:</strong> {_esc(a.get("competing_reading", ""))}</div>'
            f'</article>'
        )

    p_list = ir.get("practiced_experts") or []
    a_list = ir.get("aspired_experts") or []
    m_headers = "".join(f'<th>{_esc(a["id"])} · {_esc(a["label"])}<br>{_badge_html(VALENCE_STYLES, a["valence"], is_ko)}</th>' for a in a_list)
    m_rows: List[str] = []
    for p in p_list:
        tds: List[str] = []
        for a in a_list:
            cell = cell_map.get((p["id"], a["id"]), {})
            rel = cell.get("relation", "insufficient")
            tds.append(
                f'<td>{_badge_html(RELATION_STYLES, rel, is_ko)}'
                f'<div style="margin-top:6px;">{_esc(cell.get("reason", ""))}</div>'
                f'<div class="small-muted" style="margin-top:4px;"><em>{"한계" if is_ko else "Limit"}: {_esc(cell.get("limit", ""))}</em></div></td>'
            )
        m_rows.append(
            f'<tr><th>{_esc(p["id"])} · {_esc(p["label"])}<br>{_badge_html(VALENCE_STYLES, p["valence"], is_ko)}</th>{"".join(tds)}</tr>'
        )
    matrix_desktop = (
        f'<div class="table-wrap matrix-desktop"><table class="ices-table">'
        f'<thead><tr><th>{"실제 연습 ↓ / 지향 →" if is_ko else "Practiced ↓ / Aspired →"}</th>{m_headers}</tr></thead>'
        f'<tbody>{"".join(m_rows)}</tbody></table></div>'
    )

    mobile_cards: List[str] = ['<div class="matrix-mobile">']
    for a in a_list:
        mobile_cards.append(f'<div class="card"><h3>{_esc(a["id"])} · {_esc(a["label"])}</h3>')
        for p in p_list:
            cell = cell_map.get((p["id"], a["id"]), {})
            rel = cell.get("relation", "insufficient")
            mobile_cards.append(
                f'<div style="padding:8px 0;border-top:1px solid var(--border);">'
                f'<div class="badge-row"><strong>{_esc(p["id"])} · {_esc(p["label"])}</strong> {_badge_html(RELATION_STYLES, rel, is_ko)}</div>'
                f'<div>{_esc(cell.get("reason", ""))}</div>'
                f'<div class="small-muted">{"한계" if is_ko else "Limit"}: {_esc(cell.get("limit", ""))}</div>'
                f'</div>'
            )
        mobile_cards.append("</div>")
    mobile_cards.append("</div>")
    matrix_mmd = render_matrix_mermaid(ir, is_ko)

    custom_vis_html = ""
    cvis = ir.get("custom_visuals") or []
    if cvis:
        cv_parts = [f'<h3>{"추가 통찰 도식" if is_ko else "Supporting Insight Visuals"}</h3>']
        for idx, vis in enumerate(cvis):
            v_html, v_mmd = render_custom_visual(vis, idx, is_ko)
            pills = "".join(_scene_pill_html(sid, ep_by_id) for sid in (vis.get("linked_scene_ids") or []))
            cv_parts.append(
                f'<div class="card"><h3>{_esc(vis.get("title", ""))}</h3>'
                f'<p class="small-muted">{_esc(vis.get("caption", ""))}</p>'
                f'{v_html}{_mermaid_details_html(v_mmd, is_ko)}'
                f'<div style="margin-top:6px;">{pills}</div></div>'
            )
        custom_vis_html = "".join(cv_parts)

    nw = ir.get("non_work_life") or {}
    nw_scenes = _scene_cards_html("non_work_life", nw.get("scene_ids") or [], card_places, ep_by_id, manifest_by_id, is_ko) if nw.get("scene_ids") else ""
    nw_gap = f'<div class="doubt-box">{_esc(nw["gap_note"])}</div>' if nw.get("gap_note") else ""
    non_work_html = f'<div class="card nonwork">{_paragraphs_html(nw.get("summary", ""))}{nw_scenes}{nw_gap}</div>'

    yn = ir.get("year_narrative_draft") or {}
    story_blocks = []
    for k, ko_l, en_l in (("early", "초반 (Early)", "Early"), ("mid", "중반 (Mid)", "Mid"), ("late", "후반 (Late)", "Late")):
        if _is_non_empty_str(yn.get(k)):
            story_blocks.append(f'<p><span class="field-label">{_esc(ko_l if is_ko else en_l)}:</span> {_esc(yn[k])}</p>')
    story_html = (
        f'<div class="card">'
        f'<div class="badge-row"><span class="badge badge-draft">{"1인칭 초안 · 직접 고쳐 쓰세요" if is_ko else "First-person draft · Revise freely"}</span></div>'
        f'{"".join(story_blocks)}</div>'
    )

    opt_cards: List[str] = []
    for opt in ir.get("options") or []:
        is_rec = bool(opt.get("is_recommended"))
        cls = "card recommended" if is_rec else "card"
        rec_badge = (
            f'<span class="badge" style="color:#1B5E3F;background:#E9F5EE;border-color:#9CD3B4;">{"★ 추천 실험" if is_ko else "★ Recommended"}</span>'
            if is_rec else
            f'<span class="badge badge-neutral">{"대안" if is_ko else "Alternative"}</span>'
        )
        non_work_label = "비업무 삶" if is_ko else "Life outside work"
        link_badges = "".join(
            f'<a class="badge badge-neutral" href="#non-work" style="text-decoration:none;">{non_work_label}</a>' if lid == NON_WORK_LINK
            else f'<span class="badge badge-neutral">{_esc(lid)}</span>'
            for lid in (opt.get("linked_ids") or [])
        )
        ntm = opt.get("next_time_move") or {}
        wtw = opt.get("what_to_watch") or {}
        seed = opt.get("seed_scene") or {}
        self_img = opt.get("self_image") or {}
        sustain = opt.get("sustainability") or {}
        first_label = "처음 한 번은" if is_ko else "First time only"
        first_action_html = (
            f'<p><span class="field-label">{first_label}:</span> {_esc(ntm.get("first_action"))} <span class="small-muted">{_esc(_first_action_note(is_ko))}</span></p>'
            if ntm.get("first_action") else ""
        )
        seed_label = (
            ("이미 해 본 장면" if is_ko else "I have done this before") if seed.get("scene_id")
            else ("아직 해 본 장면 없음" if is_ko else "No scene of this yet")
        )
        seed_pill = (" " + _scene_pill_html(seed["scene_id"], ep_by_id)) if seed.get("scene_id") else ""
        seed_html = (
            f'<p style="margin-top:10px;"><span class="field-label">{seed_label}:</span> {_esc(seed.get("note", ""))}{seed_pill}</p>'
            if seed else ""
        )
        scales_html = _option_scales_html(self_img, sustain, ep_by_id, is_ko) if (self_img or sustain) else ""
        miss_label = "한 번 놓쳤다면" if is_ko else "If I miss once"
        miss_html = (
            f'<p><span class="field-label">{miss_label}:</span> {_esc(wtw.get("a_miss_means"))}</p>'
            if wtw.get("a_miss_means") else ""
        )
        tradeoff_html = (
            f'<div class="doubt-box"><strong>{"다른 대안과의 트레이드오프" if is_ko else "Trade-off vs. Alternatives"}:</strong> {_esc(opt["tradeoff_vs_others"])}</div>'
            if opt.get("tradeoff_vs_others") else ""
        )
        opt_cards.append(
            f'<article class="{cls}">'
            f'<div class="badge-row"><span class="badge badge-neutral">{_esc(opt["id"])}</span> {rec_badge} {link_badges}</div>'
            f'<h3>{_esc(opt["heading_judgment"])}</h3>'
            f'<p><span class="field-label">{"왜 내게 중요한가" if is_ko else "Why would I care?"}:</span> {_esc(opt["why_care"])}</p>'
            f'<p><span class="field-label">{"다음번에 할 한 가지 행동" if is_ko else "What would I do next time?"}:</span> '
            f'<strong>[{"신호" if is_ko else "Trigger"}]</strong> {_esc(ntm.get("trigger", ""))} → '
            f'<strong>[{"행동" if is_ko else "Action"}]</strong> {_esc(ntm.get("observable_action", ""))}</p>'
            f'{first_action_html}'
            f'<div class="scene-quote"><strong>{"전/후 예시" if is_ko else "Before / After"}:</strong> {_esc(ntm.get("before_after", ""))}</div>'
            f'{seed_html}'
            f'<p style="margin-top:10px;"><span class="field-label">{"이 행동이 길러주는 판단력" if is_ko else "How it helps me practice"}:</span> {_esc(opt["practice_mechanism"])}</p>'
            f'{scales_html}'
            f'<p><span class="field-label">{"무엇을 지켜볼 것인가" if is_ko else "What to watch for"}:</span> '
            f'{_esc(wtw.get("early_sign", ""))} '
            f'<span class="small-muted">({"증명할 수 없는 것" if is_ko else "Cannot prove"}: {_esc(wtw.get("cannot_prove", ""))} · '
            f'{"조정/중단 기준" if is_ko else "Adjust/Stop"}: {_esc(wtw.get("stop_or_adjust_rule", ""))})</span></p>'
            f'{miss_html}'
            f'{tradeoff_html}'
            f'</article>'
        )

    rec_opt = next((o for o in (ir.get("options") or []) if isinstance(o, dict) and o.get("is_recommended")), None)
    first_move_html = _first_move_html(rec_opt, is_ko) if rec_opt else ""

    later = one_year_later(ir)[1] or {}
    svg_later, mmd_later = render_one_year_later_visual(ir, p_end, is_ko)
    later_html = (
        f'<div class="card">'
        f'<div class="badge-row"><span class="badge badge-draft">{"가정 시나리오 · 예측이 아님" if is_ko else "Hypothetical · Not a prediction"}</span></div>'
        f'{svg_later}{_mermaid_details_html(mmd_later, is_ko)}'
        f'<p><span class="field-label">{"현재 패턴이 이어진다면" if is_ko else "If current pattern continues"}:</span> {_esc(later.get("if_unchanged", ""))}</p>'
        f'<p><span class="field-label">{"추천 실험을 반복한다면" if is_ko else "If recommended change is repeated"}:</span> {_esc(later.get("if_changed", ""))}</p>'
        f'<div class="doubt-box"><strong>{"이 비교를 무효화할 수 있는 변수" if is_ko else "What could invalidate this comparison"}:</strong> {_esc(later.get("what_could_invalidate", ""))}</div>'
        f'</div>'
    )

    cp = ir.get("closing_proposal") or {}
    closing_note = (
        "위 문장은 초안입니다. 내 말로 고쳐 써야 내 계획이 됩니다. 그리고 나만 완성할 수 있는 문장 하나:" if is_ko
        else "The line above is a draft: it becomes my plan when I rewrite it in my own words. And one sentence only I can finish:"
    )
    closing_html = (
        f'<div class="card">'
        f'<div class="badge-row"><span class="badge badge-draft">{"제안 초안 · 받아들일지, 고칠지, 버릴지는 직접 정하시면 됩니다" if is_ko else "Proposal draft · Adopt, modify, or decline"}</span></div>'
        f'<p><span class="field-label">{"오프닝 장면으로 돌아가며" if is_ko else "Returning to the opening scene"}:</span> {_esc(cp.get("return_to_opening_cue", ""))}</p>'
        f'<div class="proposal-quote">{_esc(cp.get("first_person_draft", ""))}</div>'
        f'<p class="small-muted">{_esc(closing_note)} <em>{_esc(SELF_IMAGE_SENTENCE["ko" if is_ko else "en"])}</em></p>'
        f'</div>'
    )

    samp_meta = (state.get("sampling") or {})
    per_plat_samp = samp_meta.get("per_platform") or {}
    app_rows: List[str] = []
    manifest = state.get("manifest") or []
    for plat in sorted((state.get("platforms") or {}).keys()):
        pinfo = state["platforms"][plat]
        sp = per_plat_samp.get(plat, {})
        pm = [m for m in manifest if m.get("platform") == plat]
        c_full = sum(1 for m in pm if m.get("read_status") == "full")
        c_part = sum(1 for m in pm if m.get("read_status") == "partial")
        c_unrd = sum(1 for m in pm if m.get("read_status") == "unread")
        c_inac = sum(1 for m in pm if m.get("read_status") == "inaccessible")
        sh_a = sum(1 for m in pm if m.get("split_half_group") == "A")
        sh_b = sum(1 for m in pm if m.get("split_half_group") == "B")
        gaps_txt = ", ".join(pinfo.get("gaps_detected") or []) or ("없음" if is_ko else "None")
        unit_note = pinfo.get("sampling_unit", "conversation")
        if plat == "gemini":
            unit_note += " (time-gap estimated, no native thread ID)"
        app_rows.append(
            f'<tr>'
            f'<td><strong>{_esc(plat)}</strong><br><span class="small-muted">{_esc(unit_note)}</span></td>'
            f'<td>{pinfo.get("in_period_total", 0)} / {pinfo.get("population_total_in_export", 0)}<br>'
            f'<span class="small-muted">ord:{pinfo.get("ordinary_count", 0)} · proj:{pinfo.get("project_count", 0)} · cont:{pinfo.get("continued_from_prior_period_count", 0)}</span></td>'
            f'<td>{sp.get("selected_count", 0)} <span class="small-muted">(cap:{sp.get("capped_target", 0)}, A:{sh_a}/B:{sh_b})</span></td>'
            f'<td>full:{c_full} · partial:{c_part}<br>unread:{c_unrd} · inacc:{c_inac}</td>'
            f'<td class="small-muted">{_esc(gaps_txt)}</td>'
            f'</tr>'
        )
    # The coverage table IS its per-source rows; with none it is one sentence saying so, and no table.
    no_counts_note = "이 실행의 상태 파일에는 소스별 집계가 없습니다." if is_ko else "This run's state file holds no per-source counts."
    coverage_html = (
        f'<div class="table-wrap"><table class="ices-table">'
        f'<thead><tr>'
        f'<th>{"소스 / 단위" if is_ko else "Source / Unit"}</th>'
        f'<th>{"기간 내 / 전체" if is_ko else "In-Period / Export"}</th>'
        f'<th>{"표본 (Split-Half)" if is_ko else "Sampled (Split-Half)"}</th>'
        f'<th>{"원문 읽기 상태" if is_ko else "Original Read Counts"}</th>'
        f'<th>{"14일 이상 공백" if is_ko else "Gaps (>=14d)"}</th>'
        f'</tr></thead>'
        f'<tbody>{"".join(app_rows)}</tbody></table></div>'
        if app_rows else
        f'<p class="small-muted">{_esc(no_counts_note)}</p>'
    )

    scene_idx_rows: List[str] = []
    for sid in cited_order:
        ep = ep_by_id[sid]
        samp = manifest_by_id.get(ep.get("sample_id", ""), {})
        attr = ep.get("attribution") or {}
        if (quotes_found or {}).get(sid):
            quote_note = "대화 원문에 있음" if is_ko else "found in the conversation"
        else:
            quote_note = "엔진이 원문과 대조하지 않음" if is_ko else "not compared with the original by the engine"
        scene_idx_rows.append(
            f'<tr id="scene-{_esc(sid)}">'
            f'<td><code>{_esc(sid)}</code><br><span class="small-muted">{_esc(ep.get("date", ""))}</span></td>'
            f'<td>{_esc(_source_label(ep, samp, is_ko, "-"))} / <code>{_esc(ep.get("sample_id") or "-")}</code><br>'
            f'<span class="small-muted">{_esc(ep.get("source_note") or samp.get("title", "")[:48])}</span></td>'
            f'<td>{_esc(ep.get("rehearsed_behavior", ""))}'
            f'{("<div class=small-muted>“" + _esc(ep["quote_verified"]) + "” (" + quote_note + ")</div>") if ep.get("quote_verified") else ""}</td>'
            f'<td class="small-muted">{_esc(ep.get("evidence_status", ""))}<br>acted:{_esc(attr.get("who_acted", "-"))}</td>'
            f'</tr>'
        )

    skill_note_html = ""
    sn = ir.get("next_review_skill_note")
    if isinstance(sn, dict) and _is_non_empty_str(sn.get("instruction")):
        sn_text = (
            f"Cue: {sn.get('cue', '')}\n"
            f"Instruction: {sn.get('instruction', '')}\n"
            f"Example: {sn.get('anonymous_example', '')}\n"
            f"Exception: {sn.get('exception', '')}\n"
            f"Testing limits: {sn.get('testing_limits', 'provisional')}"
        )
        skill_note_html = (
            f'<div class="card"><h3>{"다음 회고를 위한 개인용 지침 메모 (선택)" if is_ko else "Private Note for Next Review (Optional)"}</h3>'
            f'<div class="mmd-wrap"><pre class="mmd-code">{_esc(sn_text)}</pre>'
            f'<button type="button" class="copy-btn">{"복사" if is_ko else "Copy"}</button></div></div>'
        )

    return f"""<!DOCTYPE html>
<html lang="{_esc('ko' if is_ko else 'en')}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{_esc(t_title)}</title>
  <style>{REPORT_CSS}</style>
</head>
<body>
  <main class="container">
    <header class="hero">
      <div class="eyebrow">{t_eyebrow}</div>
      <h1>{_esc(t_title)}</h1>
      <div class="meta-strip">
        <span><strong>{"기간" if is_ko else "Period"}:</strong> {_esc(p_start)} ~ {_esc(period.get("cutoff") or p_end)} ({_esc(period.get("tz", "UTC"))})</span>
        <span><strong>{"방법" if is_ko else "Method"}:</strong> {_esc(state.get("method", "A_EXPORT"))} · seed={_esc(samp_meta.get("seed", "-"))}</span>
        <span><strong>{"엔진" if is_ko else "Engine"}:</strong> ices_engine {_esc(ENGINE_VERSION)}</span>
      </div>
      <nav class="toc" aria-label="Sections">
        <a href="#q1-practiced">{"1. 실제 전문성" if is_ko else "1. Practiced"}</a>
        <a href="#q2-aspired">{"2. 지향 전문성" if is_ko else "2. Aspired"}</a>
        <a href="#q3-matrix">{"3. 3×3 대조" if is_ko else "3. Matrix"}</a>
        <a href="#non-work">{"비업무 삶" if is_ko else "Life Outside Work"}</a>
        <a href="#year-story">{"한 해 서사" if is_ko else "Year Narrative"}</a>
        <a href="#options">{"대안" if is_ko else "Options"}</a>
        <a href="#one-year-later">{_esc(later_lbl)}{" 전망" if is_ko else ""}</a>
        <a href="#closing">{"하나의 결정" if is_ko else "One Decision"}</a>
        <a href="#appendix">{"부록·근거" if is_ko else "Appendix"}</a>
      </nav>
    </header>

    {opening_html}

    {findings_html}

    {first_move_html}

    <section class="card" aria-label="Overview">
      <h3>{"한눈에 보기" if is_ko else "At a Glance"}</h3>
      <div class="overview-grid">
        <div>
          <div class="small-muted" style="font-weight:700;margin-bottom:6px;">{"실제로 되어가던 전문가 (긍정·중립·자기방해 포함)" if is_ko else "Actually Becoming (Beneficial, Neutral, Self-undermining)"}</div>
          <ul style="margin:0;padding-left:18px;font-size:14px;">{p_over_lis}</ul>
        </div>
        <div>
          <div class="small-muted" style="font-weight:700;margin-bottom:6px;">{"되고 싶었던 전문가 (긍정·중립·자기방해 포함)" if is_ko else "Wanted to Become (Beneficial, Neutral, Self-undermining)"}</div>
          <ul style="margin:0;padding-left:18px;font-size:14px;">{a_over_lis}</ul>
        </div>
      </div>
      {timeline_svg}
    </section>

    <section id="q1-practiced">
      <h2>{_esc(t_q1)}</h2>
      {"".join(q1_cards)}
    </section>

    <section id="q2-aspired">
      <h2>{_esc(t_q2)}</h2>
      {"".join(q2_cards)}
    </section>

    <section id="q3-matrix">
      <h2>{_esc(t_q3)}</h2>
      {matrix_desktop}
      {"".join(mobile_cards)}
      {_mermaid_details_html(matrix_mmd, is_ko)}
      {custom_vis_html}
    </section>

    <section id="non-work">
      <h2>{_esc(t_nw)}</h2>
      {non_work_html}
    </section>

    <section id="year-story">
      <h2>{_esc(t_story)}</h2>
      {story_html}
    </section>

    <section id="options">
      <h2>{_esc(t_opts)}</h2>
      {"".join(opt_cards)}
    </section>

    <section id="one-year-later">
      <h2>{_esc(t_later)}</h2>
      {later_html}
    </section>

    <section id="closing">
      <h2>{_esc(t_close)}</h2>
      {closing_html}
    </section>

    <section id="appendix">
      <h2>{_esc(t_app)}</h2>
      <div class="card">
        <h3>{"플랫폼별 모수·표집·완독 집계 (엔진 자동 계산)" if is_ko else "Source Coverage & Read Completion (Engine-Computed)"}</h3>
        {coverage_html}
      </div>

      <div class="card">
        <h3>{"인용 장면 근거 색인" if is_ko else "Cited Scene Source Index"}</h3>
        <div class="table-wrap">
          <table class="ices-table">
            <thead>
              <tr>
                <th>{"장면 ID / 날짜" if is_ko else "Scene ID / Date"}</th>
                <th>{"플랫폼 / 표본" if is_ko else "Platform / Sample"}</th>
                <th>{"관찰된 행동과 인용" if is_ko else "Behavior & Quote"}</th>
                <th>{"증거 상태 / 귀속" if is_ko else "Evidence / Actor"}</th>
              </tr>
            </thead>
            <tbody>{"".join(scene_idx_rows)}</tbody>
          </table>
        </div>
      </div>
      {skill_note_html}
    </section>
  </main>
  {COPY_JS}
</body>
</html>
"""


# =============================================================================
# 12. Phase 3 CLI Handlers (verify & build)
# =============================================================================

def cmd_verify(args: argparse.Namespace) -> int:
    state = load_json(Path(args.state))
    episodes, ep_errs = load_episodes_jsonl(Path(args.episodes))
    ir = load_json(Path(args.ir))
    redact_terms = load_redaction_terms(
        Path(args.redact) if args.redact else None,
        args.redact_term,
    )

    result = verify_report(state, episodes, ir, redact_terms=redact_terms)
    if ep_errs:
        result["errors"] = ep_errs + result["errors"]
        result["ok"] = False
    _, quote_errs, quote_warns = check_quotes(state, episodes, ir, args.inputs)
    result["errors"].extend(quote_errs)
    result["warnings"].extend(quote_warns)
    result["ok"] = result["ok"] and not quote_errs

    if args.html:
        html_path = Path(args.html)
        if not html_path.exists():
            result["errors"].append({"code": "HTML_NOT_FOUND", "path": str(html_path), "message": "HTML file not found."})
            result["ok"] = False
        else:
            html_errs = verify_html_offline(html_path.read_text(encoding="utf-8"), redact_terms=redact_terms)
            if html_errs:
                result["errors"].extend(html_errs)
                result["ok"] = False

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 2


def cmd_build(args: argparse.Namespace) -> int:
    state = load_json(Path(args.state))
    episodes, ep_errs = load_episodes_jsonl(Path(args.episodes))
    ir = load_json(Path(args.ir))
    redact_terms = load_redaction_terms(
        Path(args.redact) if args.redact else None,
        args.redact_term,
    )

    vrep = verify_report(state, episodes, ir, redact_terms=redact_terms)
    if ep_errs:
        vrep["errors"] = ep_errs + vrep["errors"]
        vrep["ok"] = False
    quotes_found, quote_errs, quote_warns = check_quotes(state, episodes, ir, args.inputs)
    vrep["errors"].extend(quote_errs)
    vrep["warnings"].extend(quote_warns)
    vrep["ok"] = vrep["ok"] and not quote_errs
    vrep["stats"]["quotes_found_in_conversations"] = len(quotes_found)

    if not vrep["ok"]:
        print(json.dumps({
            "status": "build_blocked_by_verify",
            "errors": vrep["errors"],
            "warnings": vrep["warnings"],
        }, ensure_ascii=False, indent=2))
        return 2

    rendered = render_report_html(state, episodes, ir, quotes_found)

    html_errs = verify_html_offline(rendered, redact_terms=redact_terms)
    if html_errs:
        print(json.dumps({
            "status": "build_blocked_by_html_check",
            "errors": html_errs,
        }, ensure_ascii=False, indent=2))
        return 2

    out_path = Path(args.out or f"report_{year_label(*review_period(state, episodes)).replace('–', '-')}.html")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(rendered, encoding="utf-8")

    state["stage"] = "S4_BUILD"
    save_json(Path(args.state), state)

    print(json.dumps({
        "status": "ok",
        "output_html": str(out_path),
        "bytes": out_path.stat().st_size,
        "warnings": vrep["warnings"],
        "stats": vrep["stats"],
    }, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ices_engine.py",
        description="Deterministic engine for ICES Year-in-Review Skill (ChatGPT, Claude, Gemini, Notes).",
    )
    sub = p.add_subparsers(dest="command", required=True)

    def _add_period_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--year", type=int, default=None, help="Year to review (default: this year from July on, last year before that)")
        sp.add_argument("--start", default=None, help="Period start date YYYY-MM-DD (default: January 1 of the year)")
        sp.add_argument("--end", default=None, help="Period end date YYYY-MM-DD (default: December 31 of the year)")
        sp.add_argument("--cutoff", default=None, help="Cutoff date YYYY-MM-DD (default: min(today, end))")
        sp.add_argument("--tz", default="Asia/Seoul", help="Timezone IANA name or offset (e.g. Asia/Seoul, +09:00)")
        sp.add_argument("--gemini-session-gap", type=int, default=30, help="Minutes gap for Gemini Takeout sessionizer")

    sp_ins = sub.add_parser("inspect", help="Detect formats, counts, and masked schema probes.")
    sp_ins.add_argument("inputs", nargs="+", help="ZIP, JSON, HTML, MD files or directories")
    _add_period_args(sp_ins)
    sp_ins.set_defaults(func=cmd_inspect)

    sp_cat = sub.add_parser("catalogue", help="Catalogue full population and write ices_state.json.")
    sp_cat.add_argument("inputs", nargs="+")
    sp_cat.add_argument("--state", default="ices_state.json")
    _add_period_args(sp_cat)
    sp_cat.set_defaults(func=cmd_catalogue)

    sp_smp = sub.add_parser("sample", help="Draw seeded month-stratified sample and freeze manifest.")
    sp_smp.add_argument("--state", default="ices_state.json")
    sp_smp.add_argument("--seed", type=int, default=None, help="Sampling seed (default: the review year)")
    sp_smp.add_argument("--ratio", type=float, default=0.33)
    sp_smp.add_argument("--max-sample", type=int, default=36)
    sp_smp.add_argument("--force", action="store_true", help="Overwrite an already frozen manifest")
    sp_smp.set_defaults(func=cmd_sample)

    sp_prep = sub.add_parser("prepare", help="One-line local preprocessor producing compact ices_bundle.json.")
    sp_prep.add_argument("inputs", nargs="+")
    sp_prep.add_argument("--out", default="ices_bundle.json")
    sp_prep.add_argument("--state", default=None, help="Optional state file output path")
    sp_prep.add_argument("--seed", type=int, default=None, help="Sampling seed (default: the review year)")
    sp_prep.add_argument("--ratio", type=float, default=0.33)
    sp_prep.add_argument("--max-sample", type=int, default=25)
    _add_period_args(sp_prep)
    sp_prep.set_defaults(func=cmd_prepare)

    sp_rd = sub.add_parser("read", help="Read one deterministic chunk and update read_status.")
    sp_rd.add_argument("--state", default="ices_state.json")
    sp_rd.add_argument("--bundle", default=None, help="Optional prepared ices_bundle.json")
    sp_rd.add_argument("--inputs", nargs="*", default=None, help="Override input paths")
    sp_rd.add_argument("--sample-id", required=True)
    sp_rd.add_argument("--chunk", type=int, default=0)
    sp_rd.add_argument("--max-chars", type=int, default=14000)
    sp_rd.add_argument("--gemini-session-gap", type=int, default=30)
    sp_rd.set_defaults(func=cmd_read)

    sp_ver = sub.add_parser("verify", help="Verify report_ir, episodes, state, PII redaction, and optional HTML.")
    sp_ver.add_argument("--state", required=True)
    sp_ver.add_argument("--episodes", required=True)
    sp_ver.add_argument("--ir", required=True)
    sp_ver.add_argument("--inputs", nargs="*", default=None, help="Exports or bundle to compare the quotes with (default: those read)")
    sp_ver.add_argument("--redact", default=None, help="Optional redaction map/list file (JSON or lines)")
    sp_ver.add_argument("--redact-term", action="append", default=None, help="Additional forbidden term (repeatable)")
    sp_ver.add_argument("--html", default=None, help="Optional HTML file to check for offline integrity & PII")
    sp_ver.set_defaults(func=cmd_verify)

    sp_bld = sub.add_parser("build", help="Verify (fail-closed) and build offline single-file HTML report.")
    sp_bld.add_argument("--state", required=True)
    sp_bld.add_argument("--episodes", required=True)
    sp_bld.add_argument("--ir", required=True)
    sp_bld.add_argument("--out", default=None, help="Output file (default: report_<year>.html)")
    sp_bld.add_argument("--inputs", nargs="*", default=None, help="Exports or bundle to compare the quotes with (default: those read)")
    sp_bld.add_argument("--redact", default=None, help="Optional redaction map/list file (JSON or lines)")
    sp_bld.add_argument("--redact-term", action="append", default=None, help="Additional forbidden term (repeatable)")
    sp_bld.set_defaults(func=cmd_build)

    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_stdio_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except UsageError as e:
        print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
