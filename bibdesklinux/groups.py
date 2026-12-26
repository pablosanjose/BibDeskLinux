"""BibDesk's groups, stored at the end of the library in @comment blocks.

    @comment{BibDesk Static Groups{
    <XML plist: array of {group name, keys = "key1,key2"}>}}
    @comment{BibDesk Smart Groups{
    <XML plist: array of {group name, conjunction, conditions}>}}

Static groups list cite keys; smart groups are filters, evaluated here as
BibDesk evaluates them (BDSKCondition). Static groups can be changed: the block
and smart group blocks are written with plistlib, which writes Apple's XML plists
byte for byte. URL and script groups are only read. Group names escape %{}<>@ as %XX."""
from __future__ import annotations

import datetime as dt
import plistlib
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .formats import KEYWORD_SEPARATORS
from .names import people
from .tex import display, untex

STATIC = "Static"
SMART = "Smart"
_BLOCK = re.compile(r"@comment\{BibDesk (Static|Smart|URL|Script) Groups\{\n(.*)\}\}\Z", re.S)

_ESC = [("%", "%25"), ("{", "%7B"), ("}", "%7D"), ("<", "%3C"), (">", "%3E"), ("@", "%40")]


def escape_name(s: str) -> str:
    for a, b in _ESC:
        s = s.replace(a, b)
    return s


def unescape_name(s: str) -> str:
    for a, b in reversed(_ESC):
        s = s.replace(b, a)
    return s


def block_kind(text: str) -> Optional[Tuple[str, str]]:
    """(kind, plist text) if an item's text is one of BibDesk's group blocks."""
    m = _BLOCK.match(text)
    return (m.group(1), m.group(2)) if m else None


@dataclass
class StaticGroup:
    name: str
    keys: List[str]

    def dictionary(self) -> dict:
        return {"group name": escape_name(self.name), "keys": ",".join(self.keys)}


def read_static(plist: str) -> List[StaticGroup]:
    out = []
    for d in plistlib.loads(plist.encode("utf-8")):
        keys = d.get("keys") or ""
        out.append(StaticGroup(unescape_name(d.get("group name") or ""), keys.split(",") if keys else []))
    return out


def static_block(groups: Sequence[StaticGroup]) -> str:
    """The @comment item for static groups, as BibDesk writes it."""
    data = plistlib.dumps([g.dictionary() for g in groups], fmt=plistlib.FMT_XML, sort_keys=True).decode("utf-8")
    return "@comment{BibDesk Static Groups{\n" + data + "}}"


# ---------------------------------------------------------------- smart groups

CONTAIN_GROUP, NOT_CONTAIN_GROUP, CONTAIN, NOT_CONTAIN, EQUAL, NOT_EQUAL, START, END, SMALLER, LARGER = range(10)
COUNT_EQUAL, COUNT_NOT_EQUAL, COUNT_LARGER, COUNT_SMALLER, ATT_CONTAIN, ATT_NOT_CONTAIN, ATT_START, ATT_END = range(8)
(TODAY, YESTERDAY, THIS_WEEK, LAST_WEEK, EXACTLY, IN_LAST, NOT_IN_LAST, BETWEEN, DATE, AFTER, BEFORE,
 IN_RANGE, THIS_SESSION) = range(13)

DATE_KEYS = {"date-added", "date-modified"}
ATTACHMENT_KEYS = {"local file", "remote url"}
RATING_KEYS = {"rating"}
BOOL_KEYS = {"read"}
ANY_FIELD = {"any field", "allfields"}
PERSON_FIELDS = {"author", "editor"}

STRING_COMPARISONS = {CONTAIN_GROUP: "is in group", NOT_CONTAIN_GROUP: "is not in group", CONTAIN: "contains",
                      NOT_CONTAIN: "does not contain", EQUAL: "is", NOT_EQUAL: "is not", START: "starts with",
                      END: "ends with", SMALLER: "is smaller than", LARGER: "is larger than"}
ATTACHMENT_COMPARISONS = {COUNT_EQUAL: "count is", COUNT_NOT_EQUAL: "count is not",
                          COUNT_LARGER: "count is larger than", COUNT_SMALLER: "count is smaller than",
                          ATT_CONTAIN: "contains", ATT_NOT_CONTAIN: "does not contain", ATT_START: "starts with",
                          ATT_END: "ends with"}
DATE_COMPARISONS = {TODAY: "is today", YESTERDAY: "is yesterday", THIS_WEEK: "is this week",
                    LAST_WEEK: "is last week", EXACTLY: "is exactly", IN_LAST: "is in the last",
                    NOT_IN_LAST: "is not in the last", BETWEEN: "is between", DATE: "is", AFTER: "is after",
                    BEFORE: "is before", IN_RANGE: "is in the range", THIS_SESSION: "is in this session"}
PERIODS = {1: "days", 2: "weeks", 3: "months", 4: "years"}
DATE_NUMBERS = {EXACTLY: 1, IN_LAST: 1, NOT_IN_LAST: 1, BETWEEN: 2}  # date comparisons that take numbers
DATE_DATES = {DATE: 1, AFTER: 1, BEFORE: 1, IN_RANGE: 2}             # ... that take dates
# BDSKCondition's defaults for a new condition or a key of another type
DEFAULT_COMPARISON = {"string": CONTAIN, "date": TODAY, "attachment": COUNT_NOT_EQUAL}


def key_type(key: str) -> str:
    """BDSKKeyType, as far as the comparisons go: "date", "attachment" or "string"."""
    low = key.lower()
    return "date" if low in DATE_KEYS else "attachment" if low in ATTACHMENT_KEYS else "string"


def comparisons(key: str) -> Dict[int, str]:
    return {"date": DATE_COMPARISONS, "attachment": ATTACHMENT_COMPARISONS}.get(key_type(key), STRING_COMPARISONS)


@dataclass
class Item:
    """What a smart group reads from an entry; supplied by the library."""
    cite_key: str
    type: str
    fields: Dict[str, str]        # lowercase name -> value without outer braces
    files: List[str] = field(default_factory=list)   # paths of linked files
    urls: List[str] = field(default_factory=list)

    def value(self, key: str) -> str:
        low = key.lower()
        if low == "cite key":
            return self.cite_key
        if low in ("bibtex type", "pub type"):
            return self.type
        return untex(self.fields.get(low, ""))


def parse_date(s: str) -> Optional[dt.datetime]:
    """BibDesk's date format: 2026-12-12 11:46:58 +0100 (or just a date)."""
    s = s.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            d = dt.datetime.strptime(s, fmt)
            return d if d.tzinfo else d.astimezone()
        except ValueError:
            continue
    return None


def _start(unit: str, day: dt.datetime, add: int) -> Tuple[dt.datetime, dt.datetime]:
    """NSDate rangeOfUnit:...byAdding: the period `add` units from now: (start, end)."""
    d = day.replace(hour=0, minute=0, second=0, microsecond=0)
    if unit == "day":
        s = d + dt.timedelta(days=add)
        return s, s + dt.timedelta(days=1)
    if unit == "week":
        s = d - dt.timedelta(days=(d.weekday() + 1) % 7) + dt.timedelta(weeks=add)  # weeks start on Sunday
        return s, s + dt.timedelta(weeks=1)
    if unit == "month":
        y, m = d.year, d.month + add
        y += (m - 1) // 12
        m = (m - 1) % 12 + 1
        s = d.replace(year=y, month=m, day=1)
        e = s.replace(year=y + (m == 12), month=m % 12 + 1)
        return s, e
    y = d.year + add
    s = d.replace(year=y, month=1, day=1)
    return s, s.replace(year=y + 1)


_PERIOD = {1: "day", 2: "week", 3: "month", 4: "year"}


@dataclass
class Condition:
    key: str
    comparison: int
    value: str
    raw: dict = field(default_factory=dict)

    @property
    def low(self) -> str:
        return self.key.lower()

    def date_range(self, now: Optional[dt.datetime] = None) -> Tuple[Optional[dt.datetime], Optional[dt.datetime]]:
        now = now or dt.datetime.now().astimezone()
        c = self.comparison
        nums = [int(x) for x in re.findall(r"-?\d+", self.value)] if c in (EXACTLY, IN_LAST, NOT_IN_LAST, BETWEEN) \
            else []
        if c == TODAY:
            return _start("day", now, 0)[0], None
        if c == YESTERDAY:
            return _start("day", now, -1)
        if c == THIS_WEEK:
            return _start("week", now, 0)[0], None
        if c == LAST_WEEK:
            return _start("week", now, -1)
        if c in (EXACTLY, IN_LAST, NOT_IN_LAST):
            n = nums[0] if nums else 0
            unit = _PERIOD.get(nums[1] if len(nums) > 1 else 1, "day")
            if c == EXACTLY:
                return _start(unit, now, -n)
            if c == IN_LAST:
                return _start(unit, now, 1 - n)[0], None
            return None, _start(unit, now, 1 - n)[0]
        if c == BETWEEN:
            a = nums[0] if nums else 0
            b = nums[1] if len(nums) > 1 else 0
            unit = _PERIOD.get(nums[2] if len(nums) > 2 else 1, "day")
            return _start(unit, now, -max(a, b))[0], _start(unit, now, 1 - min(a, b))[0]
        if c in (DATE, AFTER, BEFORE):
            d = parse_date(self.value)
            if not d:
                return None, None
            s, e = _start("day", d, 0)
            return (s, e) if c == DATE else (e, None) if c == AFTER else (None, s)
        if c == IN_RANGE:
            parts = self.value.split(" to ")
            a = parse_date(parts[0]) if parts else None
            b = parse_date(parts[1]) if len(parts) > 1 else None
            return (_start("day", a, 0)[0] if a else None), (_start("day", b, 0)[1] if b else None)
        return None, None  # this session: everything

    def matches(self, item: Item, now: Optional[dt.datetime] = None) -> bool:
        if not self.key:
            return True
        low = self.low
        if low in DATE_KEYS:
            start, end = self.date_range(now)
            d = parse_date(item.fields.get(low, ""))
            return (start is None or (d is not None and d >= start)) and (end is None or d is None or d < end)
        if low in ATTACHMENT_KEYS:
            vals = item.files if low == "local file" else item.urls
            c = self.comparison
            if c < ATT_CONTAIN:
                n = int(self.value) if re.fullmatch(r"-?\d+", self.value.strip() or "x") else 0
                return {COUNT_EQUAL: len(vals) == n, COUNT_NOT_EQUAL: len(vals) != n,
                        COUNT_LARGER: len(vals) > n, COUNT_SMALLER: len(vals) < n}[c]
            want = c != ATT_NOT_CONTAIN
            v = self.value.lower()
            for x in vals:
                x = x.lower()
                if (c == ATT_START and x.startswith(v)) or (c == ATT_END and x.endswith(v)) \
                        or (c in (ATT_CONTAIN, ATT_NOT_CONTAIN) and v in x):
                    return want
            return not want
        c = self.comparison
        if c in (CONTAIN_GROUP, NOT_CONTAIN_GROUP):
            fields = list(item.fields) if low in ANY_FIELD else [low]
            hit = any(self._in_group(item, f) for f in fields)
            return hit if c == CONTAIN_GROUP else not hit
        if low in ANY_FIELD:
            vals = [item.value(f) for f in item.fields] + [item.cite_key]
        else:
            vals = [item.value(self.key)]
        typed = low in RATING_KEYS or low in BOOL_KEYS
        if typed:
            if c in (START, END, CONTAIN):
                c = EQUAL
            elif c == NOT_CONTAIN:
                c = NOT_EQUAL
        want = self.value.lower()
        if low in ANY_FIELD and c in (EQUAL, NOT_EQUAL):  # whole field equal, in any field
            hit = any(v.lower() == want for v in vals)
            return hit if c == EQUAL else not hit
        v = vals[0] if vals else ""
        if low in ANY_FIELD:
            if c == NOT_CONTAIN:
                return not any(want in x.lower() for x in vals)
            if c == START:
                return any(x.lower().startswith(want) for x in vals)
            if c == END:
                return any(x.lower().endswith(want) for x in vals)
            if c == CONTAIN:
                return any(want in x.lower() for x in vals)
        if c in (EQUAL, NOT_EQUAL):
            if low in RATING_KEYS:
                r = _int(self.value) == _int(v)
            elif low in BOOL_KEYS:
                r = _bool(self.value) == _bool(v)
            else:
                r = v.lower() == want
            return r if c == EQUAL else not r
        if c in (SMALLER, LARGER):
            a, b = (_int(self.value), _int(v)) if typed else (_natural(self.value), _natural(v))
            return (a > b) if c == SMALLER else (a < b)
        if c == START:
            return v.lower().startswith(want)
        if c == END:
            return v.lower().endswith(want)
        if c == NOT_CONTAIN:
            return want not in v.lower()
        return want in v.lower()

    def _in_group(self, item: Item, f: str) -> bool:
        raw = item.fields.get(f, "")
        if not raw:
            return False
        want = self.value.strip().lower()
        if f in PERSON_FIELDS:
            return any(p.display().lower() == want or display(p.full_last).lower() == want
                       or display(f"{p.full_last}, {p.first}").lower() == want for p in people(raw))
        if f == "keywords":
            return any(k.strip().lower() == want for k in re.split("[" + KEYWORD_SEPARATORS + "]", untex(raw)))
        return untex(raw).strip().lower() == want

    def describe(self) -> str:
        c = comparisons(self.key).get(self.comparison, "?")
        v = self.value
        if key_type(self.key) == "date":
            nums = v.split()
            if self.comparison in DATE_NUMBERS and nums:
                unit = PERIODS.get(_int(nums[-1]), "days")
                v = (f"{nums[0]} and {nums[1]} {unit} ago" if self.comparison == BETWEEN and len(nums) > 2
                     else f"{nums[0]} {unit}" + (" ago" if self.comparison == EXACTLY else ""))
            elif self.comparison in DATE_DATES:
                v = " to ".join(d.strip()[:10] for d in v.split(" to "))
            else:
                v = ""
        return f"{self.key} {c} {v}".rstrip()

    def dictionary(self) -> dict:
        """BDSKCondition's dictionaryValue."""
        return {"comparison": self.comparison, "key": self.key, "value": escape_name(self.value),
                "version": "1"}


def _int(s: str) -> int:
    m = re.match(r"\s*(-?\d+)", s or "")
    return int(m.group(1)) if m else 0


def _bool(s: str) -> bool:
    return (s or "").strip().lower() in ("1", "yes", "true", "y")


def _natural(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", (s or "").lower())]


@dataclass
class SmartGroup:
    name: str
    conjunction: int  # 0: all conditions (AND), 1: any (OR)
    conditions: List[Condition]

    def matches(self, item: Item, now: Optional[dt.datetime] = None) -> bool:
        if not self.conditions:
            return True
        hits = (c.matches(item, now) for c in self.conditions)
        return any(hits) if self.conjunction == 1 else all(hits)

    def dictionary(self) -> dict:
        """BDSKSmartGroup's dictionaryValue."""
        return {"conditions": [c.dictionary() for c in self.conditions], "conjunction": self.conjunction,
                "group name": escape_name(self.name)}


def read_smart(plist: str) -> List[SmartGroup]:
    out = []
    for d in plistlib.loads(plist.encode("utf-8")):
        conds = []
        for c in d.get("conditions") or []:
            key = c.get("key") or ""
            conds.append(Condition(key, int(c.get("comparison") or 0), unescape_name(str(c.get("value") or "")), c))
        out.append(SmartGroup(unescape_name(d.get("group name") or ""), int(d.get("conjunction") or 0), conds))
    return out


def smart_block(groups: Sequence[SmartGroup]) -> str:
    """The @comment item for smart groups, as BibDesk writes it."""
    data = plistlib.dumps([g.dictionary() for g in groups], fmt=plistlib.FMT_XML, sort_keys=True).decode("utf-8")
    return "@comment{BibDesk Smart Groups{\n" + data + "}}"
