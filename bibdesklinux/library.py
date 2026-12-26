"""A BibDesk library: its entries and groups, and changes to them.

Everything the app shows comes from a Snapshot of the file (bibfile.py). Every
change goes through a Change: the entries and groups it touches are collected,
then written at once by commit(), which refuses to write when it isn't safe
(safety.py), checks that nothing else in the file changes, keeps a backup and
writes by compare-and-swap. Files moved or copied for the change (PDFs) are
moved back if the library can't be written."""
from __future__ import annotations

import itertools
import os
import re
import shutil
import time
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from . import bibfile, formats, groups, links, safety
from .bibfile import BibFileError, Edit, Field, Item, Snapshot, braced
from .names import Name, people
from .settings import Settings, backups_dir
from .tex import display, fold, tex, untex

KEYWORD_SPLIT = re.compile(r"\s*[,;]\s*")
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"], 1)}
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"]
NO_TEX = {"url", "doi", "eprint", "date-added", "date-modified", "isbn", "issn", "archiveprefix", "primaryclass",
          "crossref", "rating", "read", "bdsk-color"}
INTERNAL = re.compile(r"bdsk-(file|url)-\d+", re.I)

ENTRY_TYPES = ["article", "book", "booklet", "inbook", "incollection", "inproceedings", "manual", "mastersthesis",
               "misc", "phdthesis", "proceedings", "techreport", "unpublished", "conference", "online",
               "software", "patent", "electronic", "webpage"]
COMMON_FIELDS = ["author", "title", "journal", "year", "month", "volume", "number", "pages", "doi", "url",
                 "eprint", "publisher", "booktitle", "editor", "address", "edition", "chapter", "series",
                 "school", "institution", "organization", "howpublished", "note", "abstract", "annote",
                 "keywords", "isbn", "issn"]


class LibraryError(Exception):
    pass


# Publication ids: opaque, never reused in a session (see Library._adopt)
_IDS = itertools.count(1)


def new_id() -> str:
    return f"p{next(_IDS)}"


def now() -> str:
    """BibDesk's date format: 2026-12-12 11:46:58 +0100."""
    return time.strftime("%Y-%m-%d %H:%M:%S %z")


def split_concat(raw: str) -> List[str]:
    """The parts of a value joined by # (outside braces and quotes)."""
    parts, cur, depth, quoted = [], [], 0, False
    for c in raw:
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif c == '"' and depth == 0:
            quoted = not quoted
        if c == "#" and depth == 0 and not quoted:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    parts.append("".join(cur))
    return parts


def split_keywords(s: str) -> List[str]:
    return [k for k in (x.strip() for x in KEYWORD_SPLIT.split(s or "")) if k]


# ---------------------------------------------------------------- entries

class Entry:
    """One entry of the snapshot (read-only view)."""

    pending = False  # a view of the entry with changes not saved yet (scripting.Document)

    def __init__(self, lib: "Library", n: int, item: Item, id: str = ""):
        self.lib, self.n, self.item, self.id = lib, n, item, id
        self._search: Optional[str] = None
        self._people: Optional[List[Name]] = None
        # values worked out once: an Entry is a view of one snapshot, never changed
        # (a change or reload makes new Entry objects)
        self._memo: Dict[str, object] = {}

    # identity
    @property
    def key(self) -> str:
        return self.item.key

    @property
    def type(self) -> str:
        return self.item.type

    @property
    def fields(self) -> List[Field]:
        return self.item.fields

    # values
    def raw(self, name: str) -> Optional[str]:
        f = self.item.field(name)
        return f.raw if f else None

    def has(self, name: str) -> bool:
        return self.item.field(name) is not None

    def is_macro(self, name: str) -> bool:
        r = self.raw(name)
        return r is not None and not bibfile.is_delimited(r)

    def text(self, name: str) -> str:
        """The value as edited: Unicode for TeX accents, braces kept; a macro or
        concatenation as written."""
        r = self.raw(name)
        if r is None:
            return ""
        return untex(bibfile.plain(r)) if bibfile.is_delimited(r) else r.strip()

    def value(self, name: str) -> str:
        """The value as shown: macros expanded, Unicode, no braces or commands."""
        k = "v:" + name.lower()
        got = self._memo.get(k)
        if got is None:
            r = self.raw(name)
            got = self._memo[k] = "" if r is None else display(self.lib.expand(r))
        return got

    def plain_fields(self) -> Dict[str, str]:
        """Lowercase name -> value without outer braces (macros expanded), for formats and groups."""
        got = self._memo.get("plain")
        if got is None:
            got = self._memo["plain"] = {f.name.lower(): self.lib.expand(f.raw) for f in self.fields}
        return dict(got)

    @property
    def people(self) -> List[Name]:
        if self._people is None:
            src = self.lib.expand(self.raw("author") or "") or self.lib.expand(self.raw("editor") or "")
            self._people = people(src)
        return self._people

    def authors_short(self, n: int = 3) -> str:
        ps = self.people
        if not ps:
            return ""
        s = ", ".join(p.short() for p in ps[:n])
        return s + (" et al." if len(ps) > n else "")

    @property
    def year(self) -> str:
        return self.value("year")

    @property
    def title(self) -> str:
        return self.value("title")

    @property
    def container(self) -> str:
        for f in ("journal", "booktitle", "publisher", "school", "institution", "howpublished"):
            v = self.value(f)
            if v:
                return v
        if self.has("eprint"):
            return "arXiv:" + self.value("eprint")
        return ""

    @property
    def keywords(self) -> List[str]:
        got = self._memo.get("keywords")
        if got is None:
            got = self._memo["keywords"] = split_keywords(untex(self.lib.expand(self.raw("keywords") or "")))
        return list(got)

    @property
    def files(self) -> List[links.LinkedFile]:
        got = self._memo.get("files")
        if got is None:
            got = self._memo["files"] = links.files(self.fields)
        return list(got)

    def file_paths(self) -> List[str]:
        got = self._memo.get("paths")
        if got is None:
            d = self.lib.dir
            got = self._memo["paths"] = [p for p in (f.path(d) for f in self.files) if p]
        return list(got)

    @property
    def urls(self) -> List[str]:
        got = self._memo.get("urls")
        if got is None:
            got = self._memo["urls"] = links.urls(self.fields)
        return list(got)

    @property
    def date_added(self) -> str:
        return self.value("date-added")

    @property
    def date_modified(self) -> str:
        return self.value("date-modified")

    @property
    def rating(self) -> int:
        m = re.match(r"\s*(\d)", self.value("rating"))
        return int(m.group(1)) if m else 0

    def search_text(self) -> str:
        if self._search is None:
            parts = [self.key, self.type]
            for f in self.fields:
                if not INTERNAL.fullmatch(f.name):
                    parts.append(display(self.lib.expand(f.raw)))
            self._search = fold(" ".join(parts)).lower()
        return self._search

    def group_item(self) -> groups.Item:
        got = self._memo.get("group")
        if got is None:
            got = self._memo["group"] = _GroupItem(self)
        return got


class _LazyFields(Mapping):
    """An entry's plain values (as plain_fields), each worked out when a condition asks."""

    def __init__(self, e: "Entry"):
        self._e, self._got = e, {}

    def __getitem__(self, name: str) -> str:
        low = name.lower()
        if low not in self._got:
            r = self._e.raw(low)
            if r is None:
                raise KeyError(name)
            self._got[low] = self._e.lib.expand(r)
        return self._got[low]

    def __iter__(self):
        return (f.name.lower() for f in self._e.fields)

    def __len__(self) -> int:
        return len(self._e.fields)


class _GroupItem(groups.Item):
    """What a smart group reads from an entry, worked out only when a condition reads it
    (most conditions read one field: the linked files and URLs are rarely needed)."""

    def __init__(self, e: "Entry"):  # no dataclass __init__: the values come lazily
        self._e = e
        self.cite_key, self.type = e.key, e.type
        self.fields = _LazyFields(e)

    @property
    def files(self) -> List[str]:
        return self._e.file_paths()

    @property
    def urls(self) -> List[str]:
        return self._e.urls


# ---------------------------------------------------------------- the library

@dataclass
class Block:
    """One of BibDesk's group blocks: its item index and kind."""
    n: int
    kind: str


class Library:
    def __init__(self, path: str, settings: Optional[Settings] = None):
        self.path = os.path.realpath(os.path.expanduser(path))
        self.settings = settings if settings is not None else Settings()
        self.snap: Snapshot
        self.entries: List[Entry] = []
        self.static: List[groups.StaticGroup] = []
        self.smart: List[groups.SmartGroup] = []
        self.other_groups: List[str] = []      # kinds of group blocks only kept (URL, Script)
        self.blocks: List[Block] = []
        self.macros: Dict[str, str] = {}
        self.undo_stack: List["UndoStep"] = []
        self.by_id: Dict[str, Entry] = {}
        self.reload()

    @property
    def dir(self) -> str:
        return os.path.dirname(self.path)

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    # reading
    def reload(self) -> None:
        try:
            self._adopt(bibfile.read(self.path))
        except OSError as e:
            raise LibraryError(f"The library could not be read: {e}")
        except BibFileError as e:
            raise LibraryError(f"The library could not be read: {e}")

    def _adopt(self, snap: Snapshot, renamed: Optional[Dict[str, str]] = None, gone: Iterable[str] = (),
               new_ids: Optional[Dict[str, List[str]]] = None) -> None:
        """Read a new state of the file. Each entry keeps its id: matched by cite key
        (ignoring case; duplicates in order), after the renames (old key -> new key),
        without the ids gone (deleted), and new_ids (key -> ids) for entries added."""
        pool: Dict[str, List[str]] = {}
        for e in self.entries:
            if e.id in gone:
                continue
            k = e.key.lower()
            pool.setdefault((renamed or {}).get(k, k), []).append(e.id)
        for k, ids in (new_ids or {}).items():
            pool.setdefault(k.lower(), []).extend(ids)
        self.snap = snap
        self.entries, self.blocks, self.static, self.smart, self.other_groups = [], [], [], [], []
        self.macros = {}
        for n, it in enumerate(snap.items):
            if it.kind == "entry":
                ids = pool.get(it.key.lower())
                self.entries.append(Entry(self, n, it, ids.pop(0) if ids else new_id()))
            elif it.kind == "string":
                self._read_macro(it.text(snap.text))
            elif it.kind == "comment":
                got = groups.block_kind(it.text(snap.text))
                if not got:
                    continue
                kind, plist = got
                self.blocks.append(Block(n, kind))
                try:
                    if kind == groups.STATIC:
                        self.static = groups.read_static(plist)
                    elif kind == groups.SMART:
                        self.smart = groups.read_smart(plist)
                    else:
                        self.other_groups.append(kind)
                except Exception as e:  # an unreadable block: kept as it is, never written
                    raise LibraryError(f"BibDesk's {kind} Groups block could not be read: {e}")
        self.by_key: Dict[str, List[Entry]] = {}
        for e in self.entries:
            self.by_key.setdefault(e.key.lower(), []).append(e)
        self.by_id = {e.id: e for e in self.entries}
        self._mtime = self._stat()

    def _read_macro(self, text: str) -> None:
        body = text
        m = re.match(r"@\s*string\s*[{(]", body, re.I)
        if not m:
            return
        try:
            fs = bibfile._fields(body, m.end(), len(body) - 1)
        except BibFileError:
            return
        for f in fs:
            self.macros[f.name.lower()] = self.expand(f.raw)

    def expand(self, raw: str) -> str:
        """A raw value as text: braces/quotes stripped, macros and # concatenations
        expanded (unknown macros as their name, months as their full name)."""
        raw = raw.strip()
        if bibfile.is_delimited(raw):
            return raw[1:-1]
        if raw.isdigit():
            return raw
        out = []
        for part in split_concat(raw):
            p = part.strip()
            if bibfile.is_delimited(p):
                out.append(p[1:-1])
            elif p.lower() in self.macros:
                out.append(self.macros[p.lower()])
            elif p.lower() in MONTHS:
                out.append(MONTH_NAMES[MONTHS[p.lower()] - 1])
            else:
                out.append(p)
        return "".join(out)

    def _stat(self) -> Tuple[int, int]:
        try:
            st = os.stat(self.path)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return (0, 0)

    def changed_on_disk(self) -> bool:
        if self._stat() == self._mtime:
            return False
        try:
            return Path(self.path).read_bytes() != self.snap.data
        except OSError:
            return True

    def entry(self, key: str) -> Optional[Entry]:
        got = self.by_key.get(key.lower())
        return got[0] if got else None

    def keys_taken(self) -> set:
        return set(self.by_key)

    def static_group(self, name: str) -> Optional[groups.StaticGroup]:
        return next((g for g in self.static if g.name == name), None)

    def in_static(self, g: groups.StaticGroup) -> List[Entry]:
        out, seen = [], set()
        for k in g.keys:
            for e in self.by_key.get(k.lower(), []):
                if e.n not in seen:
                    seen.add(e.n)
                    out.append(e)
        return out

    def in_smart(self, g: groups.SmartGroup) -> List[Entry]:
        return [e for e in self.entries if g.matches(e.group_item())]

    def groups_of(self, e: Entry) -> List[str]:
        return [g.name for g in self.static if e.key.lower() in (k.lower() for k in g.keys)]

    def all_keywords(self) -> Counter:
        c: Counter = Counter()
        for e in self.entries:
            c.update(e.keywords)
        return c

    def duplicate_keys(self) -> List[str]:
        return [es[0].key for es in self.by_key.values() if len(es) > 1]

    # formats
    def generate_key(self, typ: str, fields: Sequence[Field], current: str = "",
                     taken: Optional[set] = None) -> str:
        src = formats.Source({f.name.lower(): self.expand(f.raw) for f in fields}, current, "", self.path)
        try:
            key = formats.generate(self.settings["citekey_format"], src, formats.CITE_KEY,
                                   self.keys_taken() if taken is None else taken, current, self.settings.options())
        except formats.FormatError as e:
            raise LibraryError(f"Cite key format: {e}")
        if not key:
            raise LibraryError("The cite key format gives an empty key for this entry")
        return key

    def papers_folder(self) -> Path:
        """Where PDFs are filed: the papers_folder setting (relative to the library's
        folder if not absolute), else the folder where most linked files are, else
        the library's folder."""
        base = Path(self.dir)
        given = (self.settings.get("papers_folder") or "").strip()
        if given:
            p = Path(os.path.expanduser(given))
            return p if p.is_absolute() else base / p
        dirs: Counter = Counter()
        for e in self.entries:
            for f in e.files:
                rel = f.relative_path
                if rel and not os.path.isabs(rel) and ".." not in rel.split("/"):
                    dirs[os.path.dirname(rel)] += 1
        for d, _ in dirs.most_common():
            if (base / d).is_dir():
                return base / d
        return base

    def file_name(self, fields: Sequence[Field], key: str, src_path: str, current_rel: str = "",
                  extra_taken: Iterable[str] = ()) -> str:
        """BibDesk's AutoFile name for a file of an entry (relative to the papers
        folder; may contain subfolders), unique in the papers folder."""
        folder = self.papers_folder()
        src = formats.Source({f.name.lower(): self.expand(f.raw) for f in fields}, key, src_path, self.path)
        try:
            base, end, u = formats.parse(self.settings["file_format"], src, formats.LOCAL_FILE,
                                         self.settings.options())
        except formats.FormatError as e:
            raise LibraryError(f"AutoFile format: {e}")
        ext = os.path.splitext(src_path)[1]
        if not re.search(r"%[eEL]", self.settings["file_format"]):
            end = end + ext  # BibDesk adds the extension unless the format has it
        if u is None:
            if not base.strip() and not end.strip(ext):
                raise LibraryError("The AutoFile format gives an empty file name for this entry")
            return base + end
        if current_rel and formats.matches(current_rel, base, end, u):
            return current_rel
        taken = {x.lower() for x in extra_taken}
        linked = set()
        for e in self.entries:
            for p in e.file_paths():
                linked.add(os.path.normcase(p).lower())

        def ok(name: str) -> bool:
            if not name or name.lower() in taken:
                return False
            p = folder / name
            if os.path.lexists(p) or str(p).lower() in linked:
                return False
            try:  # a Mac's file system ignores case
                return name.split("/")[-1].lower() not in {x.lower() for x in os.listdir(p.parent)}
            except OSError:
                return True
        return formats.unique(base, end, u, ok)

    # changing
    def change(self) -> "Change":
        return Change(self)

    def undo(self) -> None:
        """Put back the library as it was before the last change made here (and move
        filed files back), if the file is still exactly as that change left it."""
        if not self.undo_stack:
            raise LibraryError("Nothing to undo")
        step = self.undo_stack[-1]
        why = self.blocked()
        if why:
            raise LibraryError(why[0].upper() + why[1:] + ". Nothing was undone.")
        try:
            now_data = Path(self.path).read_bytes()
        except OSError as e:
            raise LibraryError(f"The library could not be read: {e}")
        if now_data != step.after:
            self.undo_stack.clear()
            raise LibraryError("The library changed since (on the Mac, or in another window): "
                               "the change can't be undone here")
        for src, dst in reversed(step.moves):
            if os.path.lexists(dst) and not os.path.lexists(src):
                try:
                    os.makedirs(os.path.dirname(src), exist_ok=True)
                    shutil.move(dst, src)
                except OSError:
                    pass
        snap = Snapshot(self.path, now_data, now_data.decode("utf-8"), [])
        try:
            bibfile.write(snap, step.before.decode("utf-8"), backups_dir())
        except BibFileError as e:
            raise LibraryError(f"Not undone: {e}")
        self.undo_stack.pop()
        self.reload()

    def blocked(self) -> Optional[str]:
        return safety.blocked(self.path, bool(self.settings.get("check_syncthing", True)))


def encode_value(name: str, text: str, old_raw: Optional[str] = None, macros: Optional[Dict[str, str]] = None) -> str:
    """A value typed by the user as a raw field value, the way BibDesk writes it."""
    low = name.lower()
    t = text.strip()
    if old_raw is not None and not bibfile.is_delimited(old_raw):
        # it was a macro or concatenation: keep that form if the text still is one
        if t.lower() in MONTHS or (macros and t.lower() in macros) or re.fullmatch(r"\d+", t):
            return t
        if "#" in t and _concat_ok(t):
            return t
    if low == "month" and t.lower() in MONTHS and old_raw is not None and not bibfile.is_delimited(old_raw):
        return t.lower()
    v = t if (low in NO_TEX or INTERNAL.fullmatch(low)) else tex(t)
    return braced(v, keep_newlines=True)


def _concat_ok(t: str) -> bool:
    try:
        return bibfile._value(t, 0, len(t)) == len(t)
    except BibFileError:
        return False


def with_fields(fields: Sequence[Field], changes: Dict[str, Optional[str]]) -> List[Field]:
    """The fields with changes applied: name -> raw value (None removes the field).
    A field that exists keeps its place and spelling; a new one goes where BibDesk
    would put it (ordinary fields alphabetically, then bdsk-file-N, then bdsk-url-N)."""
    out = [Field(f.name, f.raw) for f in fields]
    for name, raw in changes.items():
        low = name.lower()
        hit = next((f for f in out if f.name.lower() == low), None)
        if raw is None:
            if hit:
                out.remove(hit)
            continue
        if hit:
            hit.raw = raw
            continue
        new = Field(low, raw)
        at = next((i for i, f in enumerate(out) if bibfile._order(f.name) > bibfile._order(low)), len(out))
        out.insert(at, new)
    return out


@dataclass
class UndoStep:
    before: bytes
    after: bytes
    moves: List[Tuple[str, str]]


@dataclass
class _Pending:
    type: str
    key: str
    fields: List[Field]


@dataclass
class FileOp:
    src: str
    dst: str
    move: bool       # move (else copy)
    done: bool = False


class Change:
    """Changes collected, then written at once by commit()."""

    def __init__(self, lib: Library):
        self.lib = lib
        self.changed: Dict[int, _Pending] = {}
        self.deleted: set = set()
        self.added: List[_Pending] = []
        self.static: Optional[List[groups.StaticGroup]] = None
        self.smart: Optional[List[groups.SmartGroup]] = None
        self.file_ops: List[FileOp] = []
        self.trash_after: List[str] = []
        self.added_ids: List[Optional[str]] = []  # the id each added entry gets (None: a new one)

    # entries
    def _pending(self, e: Entry) -> _Pending:
        if e.n not in self.changed:
            self.changed[e.n] = _Pending(e.type, e.key, [Field(f.name, f.raw) for f in e.fields])
        return self.changed[e.n]

    def fields_of(self, e: Entry) -> List[Field]:
        return self._pending(e).fields if e.n in self.changed else e.fields

    def set_raw(self, e: Entry, changes: Dict[str, Optional[str]], touch: bool = True) -> None:
        p = self._pending(e)
        if touch:
            changes = {**changes, "date-modified": braced(now())}
        p.fields = with_fields(p.fields, changes)

    def set_text(self, e: Entry, name: str, text: Optional[str], touch: bool = True) -> None:
        """Set a field from the text the user typed (None or blank: remove it)."""
        name = name.strip().lower()
        if not re.fullmatch(r"[^\s=,{}\"#()%'@]+", name):
            raise LibraryError(f"Not a valid field name: {name!r}")
        if text is None or not text.strip():
            self.set_raw(e, {name: None}, touch)
            return
        try:
            raw = encode_value(name, text, e.raw(name), self.lib.macros)
        except BibFileError as err:
            raise LibraryError(f"{name}: {err}")
        self.set_raw(e, {name: raw}, touch)

    def set_keywords(self, e: Entry, keywords: Sequence[str]) -> None:
        seen, ks = set(), []
        for k in keywords:
            k = k.strip()
            if k and k.lower() not in seen:
                seen.add(k.lower())
                ks.append(k)
        self.set_text(e, "keywords", ", ".join(ks) if ks else None)

    def set_type(self, e: Entry, typ: str) -> None:
        typ = typ.strip().lower()
        if not re.fullmatch(r"[A-Za-z]+", typ):
            raise LibraryError(f"Not a valid entry type: {typ!r}")
        p = self._pending(e)
        p.type = typ
        p.fields = with_fields(p.fields, {"date-modified": braced(now())})

    def set_key(self, e: Entry, key: str) -> None:
        """A new cite key; static groups and crossref fields that name the old key follow."""
        key = key.strip()
        bad = re.search(r"[\s\"@',\\#{}~%()=]", key)
        if not key or bad:
            raise LibraryError(f"Not a valid cite key: {key!r}")
        if key.lower() != e.key.lower() and key.lower() in self.lib.by_key:
            raise LibraryError(f"The cite key {key} is already used")
        old = e.key
        p = self._pending(e)
        p.key = key
        p.fields = with_fields(p.fields, {"date-modified": braced(now())})
        if old == key:
            return
        if len(self.lib.by_key.get(old.lower(), [])) == 1:  # a duplicate key keeps naming the other entry
            sg = self.static_groups()
            for g in sg:
                g.keys = [key if k == old else k for k in g.keys]
        for other in self.lib.entries:
            if other.n != e.n and (other.text("crossref") or "").lower() == old.lower():
                self.set_raw(other, {"crossref": braced(key)})

    def add(self, typ: str, fields: Sequence[Field], key: str = "", id: Optional[str] = None) -> str:
        """A new entry (fields raw); its cite key generated if not given. Returns the key."""
        fields = with_fields(list(fields), {"date-added": braced(now()), "date-modified": braced(now())})
        if not key:
            key = self.lib.generate_key(typ, fields)
            taken = {p.key.lower() for p in self.added}
            if key.lower() in taken:  # two new entries in one change
                n = 2
                while f"{key}{n}".lower() in taken or f"{key}{n}".lower() in self.lib.by_key:
                    n += 1
                key = f"{key}{n}"
        elif key.lower() in self.lib.by_key or key.lower() in {p.key.lower() for p in self.added}:
            raise LibraryError(f"The cite key {key} is already used")
        self.added.append(_Pending(typ.lower(), key, bibfile.sort_fields(fields)))
        self.added_ids.append(id)
        return key

    def delete(self, e: Entry) -> None:
        self.deleted.add(e.n)
        if len(self.lib.by_key.get(e.key.lower(), [])) == 1:
            for g in self.static_groups():
                g.keys = [k for k in g.keys if k != e.key]

    # static groups
    def static_groups(self) -> List[groups.StaticGroup]:
        if self.static is None:
            self.static = [groups.StaticGroup(g.name, list(g.keys)) for g in self.lib.static]
        return self.static

    def _group(self, name: str) -> groups.StaticGroup:
        g = next((g for g in self.static_groups() if g.name == name), None)
        if g is None:
            raise LibraryError(f"No static group named {name}")
        return g

    def add_to_group(self, name: str, keys: Iterable[str]) -> None:
        g = self._group(name)
        for k in keys:
            if k not in g.keys:
                g.keys.append(k)

    def remove_from_group(self, name: str, keys: Iterable[str]) -> None:
        g = self._group(name)
        drop = set(keys)
        g.keys = [k for k in g.keys if k not in drop]

    def new_group(self, name: str) -> None:
        name = name.strip()
        if not name:
            raise LibraryError("A group needs a name")
        if any(g.name == name for g in self.static_groups()):
            raise LibraryError(f"There is already a group named {name}")
        self.static_groups().append(groups.StaticGroup(name, []))

    def rename_group(self, old: str, new: str) -> None:
        new = new.strip()
        if not new:
            raise LibraryError("A group needs a name")
        if new != old and any(g.name == new for g in self.static_groups()):
            raise LibraryError(f"There is already a group named {new}")
        self._group(old).name = new

    def delete_group(self, name: str) -> None:
        g = self._group(name)
        self.static_groups().remove(g)

    # smart groups
    def smart_groups(self) -> List[groups.SmartGroup]:
        if self.smart is None:
            self.smart = [groups.SmartGroup(g.name, g.conjunction, list(g.conditions)) for g in self.lib.smart]
        return self.smart

    def set_smart_group(self, old: Optional[str], g: groups.SmartGroup) -> None:
        """A new smart group (old None), or the group named old replaced by g."""
        g.name = g.name.strip()
        if not g.name:
            raise LibraryError("A group needs a name")
        sg = self.smart_groups()
        if g.name != old and any(x.name == g.name for x in sg):
            raise LibraryError(f"There is already a smart group named {g.name}")
        if old is None:
            sg.append(g)
            return
        i = next((i for i, x in enumerate(sg) if x.name == old), None)
        if i is None:
            raise LibraryError(f"No smart group named {old}")
        sg[i] = g

    def delete_smart_group(self, name: str) -> None:
        sg = self.smart_groups()
        g = next((g for g in sg if g.name == name), None)
        if g is None:
            raise LibraryError(f"No smart group named {name}")
        sg.remove(g)

    # files
    def copy_file(self, src: str, dst: str, move: bool) -> None:
        self.file_ops.append(FileOp(src, dst, move))

    # writing
    def empty(self) -> bool:
        return not (self.changed or self.deleted or self.added or self.file_ops
                    or (self.static is not None and self._static_changed())
                    or (self.smart is not None and self._smart_changed()))

    def _static_changed(self) -> bool:
        return [(g.name, g.keys) for g in self.static or []] != [(g.name, g.keys) for g in self.lib.static]

    def _smart_changed(self) -> bool:
        return [g.dictionary() for g in self.smart or []] != [g.dictionary() for g in self.lib.smart]

    def _block_edit(self, kind: str, text: str, keep: bool) -> Optional[Edit]:
        """The edit that writes a group block (or removes it, when not keep). A new block
        goes where BibDesk puts it: static groups first, then smart, URL and script groups."""
        lib = self.lib
        nl = lib.snap.newline
        text = text.replace("\n", nl) if nl != "\n" else text
        block = next((b for b in lib.blocks if b.kind == kind), None)
        if block is not None:
            return Edit(block.n, text if keep else None)
        if not keep:
            return None
        items = lib.snap.items
        order = [groups.STATIC, groups.SMART, "URL", "Script"]
        before = [b for b in lib.blocks if order.index(b.kind) < order.index(kind)]
        after = [b for b in lib.blocks if order.index(b.kind) > order.index(kind)]
        if before:
            return Edit(None, nl + nl + text, pos=items[before[-1].n].end)
        if after:
            return Edit(None, text + nl + nl, pos=items[after[0].n].start)
        if items:
            return Edit(None, nl + nl + text, pos=items[-1].end)
        return Edit(None, text + nl, pos=len(lib.snap.text))

    def edits(self) -> List[Edit]:
        lib = self.lib
        nl = lib.snap.newline
        edits = [Edit(n, bibfile.format_entry(p.type, p.key, p.fields, nl))
                 for n, p in self.changed.items() if n not in self.deleted]
        edits += [Edit(n, None) for n in sorted(self.deleted)]
        edits += [Edit(None, bibfile.format_entry(p.type, p.key, p.fields, nl)) for p in self.added]
        if self.static is not None and self._static_changed():
            ed = self._block_edit(groups.STATIC, groups.static_block(self.static), bool(self.static))
            if ed is not None:
                edits.append(ed)
        if self.smart is not None and self._smart_changed():
            ed = self._block_edit(groups.SMART, groups.smart_block(self.smart), bool(self.smart))
            if ed is not None:
                edits.append(ed)
        return edits

    def commit(self) -> None:
        """Write the change (LibraryError if it can't be written: nothing changed then)."""
        if self.empty():
            return
        lib = self.lib
        why = lib.blocked()
        if why:
            raise LibraryError(why[0].upper() + why[1:] + ". Nothing was written.")
        edits = self.edits()
        try:
            new = bibfile.apply(lib.snap.text, lib.snap.items, edits)
            bibfile.verify(lib.snap.text, lib.snap.items, new, edits)
        except BibFileError as e:
            raise LibraryError(f"The library was not changed: {e}")
        self._do_files()
        try:
            snap = bibfile.change(lib.snap, edits, backups_dir())
        except BibFileError as e:
            self._undo_files()
            raise LibraryError(f"The library was not changed: {e}")
        except BaseException:
            self._undo_files()
            raise
        lib.undo_stack.append(UndoStep(lib.snap.data, snap.data,
                                       [(op.src, op.dst) for op in self.file_ops if op.done and op.move]))
        del lib.undo_stack[:-20]
        by_n = {e.n: e for e in lib.entries}
        renamed = {by_n[n].key.lower(): p.key.lower() for n, p in self.changed.items()
                   if n in by_n and n not in self.deleted and by_n[n].key != p.key}
        gone = {by_n[n].id for n in self.deleted if n in by_n}
        new_ids: Dict[str, List[str]] = {}
        for p, i in zip(self.added, self.added_ids):
            if i:
                new_ids.setdefault(p.key.lower(), []).append(i)
        lib._adopt(snap, renamed, gone, new_ids)
        for p in self.trash_after:
            trash(p)

    def _do_files(self) -> None:
        for op in self.file_ops:
            dst = Path(op.dst)
            if os.path.lexists(dst):
                self._undo_files()
                raise LibraryError(f"A file named {dst.name} already exists: nothing was changed")
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                if op.move:
                    shutil.move(op.src, dst)
                else:
                    shutil.copy2(op.src, dst)
                op.done = True
            except OSError as e:
                self._undo_files()
                raise LibraryError(f"The file could not be {'moved' if op.move else 'copied'}: {e}")

    def _undo_files(self) -> None:
        for op in reversed(self.file_ops):
            if not op.done:
                continue
            try:
                if op.move:
                    shutil.move(op.dst, op.src)
                else:
                    os.unlink(op.dst)
            except OSError:
                pass
            op.done = False


def import_bibtex(text: str) -> List[Tuple[str, str, List[Field]]]:
    """The entries of a BibTeX text as BibDesk adds them: (type, key, fields), field
    names lowercase, values braced with accents in TeX, macros and months kept,
    BibDesk's field order. Raises LibraryError if nothing can be read."""
    try:
        items = [i for i in bibfile.parse(text.strip()) if i.kind == "entry"]
    except BibFileError as e:
        raise LibraryError(f"The BibTeX could not be read: {e}")
    if not items:
        raise LibraryError("No BibTeX entry found in the text")
    out = []
    for it in items:
        fields: List[Field] = []
        for f in it.fields:
            name = f.name.lower()
            raw = f.raw.strip()
            if any(g.name == name for g in fields) or name in ("date-added", "date-modified"):
                continue
            if not bibfile.is_delimited(raw):
                v = raw.lower() if name == "month" and raw.lower() in MONTHS else raw  # macro, number, concatenation
            else:
                val = bibfile.plain(raw)
                if name == "pages":
                    val = val.replace("\u2013", "--").replace("\u2014", "--")
                try:
                    v = braced(val if (name in NO_TEX or INTERNAL.fullmatch(name)) else tex(untex(val)),
                               keep_newlines=name in ("abstract", "annote", "note"))
                except BibFileError:
                    v = raw
            fields.append(Field(name, v))
        url = next((bibfile.plain(f.raw) for f in fields if f.name == "url"), "")
        if url and not links.urls(fields):
            fields.append(Field("bdsk-url-1", braced(url)))
        out.append((it.type.lower(), it.key, bibfile.sort_fields(fields)))
    return out


def trash(path: str) -> bool:
    """Move a file to the desktop's trash (Gio, else gio trash)."""
    try:
        from gi.repository import Gio
        return bool(Gio.File.new_for_path(path).trash(None))
    except Exception:
        import subprocess
        try:
            return subprocess.run(["gio", "trash", "--", path], capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False
