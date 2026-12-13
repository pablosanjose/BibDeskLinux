"""The .bib file itself: read item by item, and changed surgically.

The library is BibDesk's, shared with Macs through a file sync, so every change
touches only the bytes of the items it changes. Every other byte (the header,
the other entries, @string and @preamble items, BibDesk's group blocks) stays
exactly as it was.

Before a change is written it is checked: the new text must parse into exactly
the old items, in the old order, with only the intended items replaced, deleted
or inserted, each byte for byte. The write is a compare-and-swap (refused if the
file changed since it was read), through a temporary file renamed over the
library, with a gzip copy of the old file kept first.

The parser follows BibTeX's rules: an item starts with "@" at the start of a
line; its body is delimited by balanced braces (or parentheses); a field value
is a braced or quoted string, or a bare word or number, joined by "#". Text it
can't read makes reading fail."""
from __future__ import annotations

import gzip
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

BACKUPS = 30


class BibFileError(Exception):
    pass


@dataclass
class Field:
    name: str  # as written
    raw: str   # the value as written: {...}, "...", a bare word or number, or parts joined by #


@dataclass
class Item:
    kind: str    # entry | comment | string | preamble
    type: str    # as written: "article", "comment"...
    key: str     # cite key ("" for other items)
    start: int   # the "@"
    end: int     # just past the closing delimiter
    fields: List[Field] = field(default_factory=list)

    def text(self, src: str) -> str:
        return src[self.start:self.end]

    def get(self, name: str) -> Optional[str]:
        """The field's value without its outer braces or quotes (None: no such field)."""
        f = self.field(name)
        return None if f is None else plain(f.raw)

    def field(self, name: str) -> Optional[Field]:
        low = name.lower()
        return next((f for f in self.fields if f.name.lower() == low), None)


_AT = re.compile(r"(?m)^[ \t]*@")
_HEAD = re.compile(r"@[ \t]*([A-Za-z]+)[ \t\r\n]*([{(])")
_NAME = re.compile(r"[^\s=,{}\"#()]+")
_BARE = re.compile(r"[^\s,#{}\"()]+")
_WS = re.compile(r"\s*")


def _line(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


_BRACES = re.compile(r"[{}]")
_BRACES_QUOTE = re.compile(r'[{}"]')


def _braced(text: str, i: int) -> int:
    """text[i] is "{": the index just past its matching "}"."""
    depth = 0
    for m in _BRACES.finditer(text, i):  # jumps from brace to brace (the parse's hot loop)
        if m.group() == "{":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return m.end()
    raise BibFileError("unbalanced braces")


def _quoted(text: str, i: int) -> int:
    """text[i] is '"': the index just past the closing quote (outside braces)."""
    depth = 0
    for m in _BRACES_QUOTE.finditer(text, i + 1):
        c = m.group()
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif depth == 0:
            return m.end()
    raise BibFileError("unterminated quoted value")


def _value(text: str, i: int, end: int) -> int:
    """A field value starting at i (parts joined by #): the index just past it."""
    while True:
        if i >= end:
            raise BibFileError("missing value")
        c = text[i]
        if c == "{":
            i = _braced(text, i)
        elif c == '"':
            i = _quoted(text, i)
        else:
            m = _BARE.match(text, i)
            if not m:
                raise BibFileError("unreadable value")
            i = m.end()
        if i > end:
            raise BibFileError("value runs past the entry")
        j = _WS.match(text, i).end()
        if j < end and text[j] == "#":
            i = _WS.match(text, j + 1).end()
            continue
        return i


def _fields(text: str, i: int, end: int) -> List[Field]:
    out: List[Field] = []
    while True:
        i = _WS.match(text, i).end()
        while i < end and text[i] == ",":
            i = _WS.match(text, i + 1).end()
        if i >= end:
            return out
        m = _NAME.match(text, i)
        if not m:
            raise BibFileError("unreadable field name")
        i = _WS.match(text, m.end()).end()
        if i >= end or text[i] != "=":
            raise BibFileError(f"no '=' after field {m.group(0)}")
        v = _WS.match(text, i + 1).end()
        i = _value(text, v, end)
        out.append(Field(m.group(0), text[v:i]))
        j = _WS.match(text, i).end()
        if j < end and text[j] != ",":
            raise BibFileError(f"unexpected text after field {m.group(0)}")
        i = j


def parse(text: str) -> List[Item]:
    """Every item of the file, in order. Raises BibFileError (with the line) on
    anything it can't read."""
    items: List[Item] = []
    i = 0
    while True:
        m = _AT.search(text, i)
        if not m:
            return items
        at = m.end() - 1
        h = _HEAD.match(text, at)
        if not h:
            raise BibFileError(f"unreadable item at line {_line(text, at)}")
        typ, opener = h.group(1), h.group(2)
        low = typ.lower()
        body = h.end()
        try:
            if opener == "{":
                end = _braced(text, h.end() - 1)
            else:  # (...): braces inside are balanced, the item ends at ")" outside them
                depth, j = 0, body
                while j < len(text):
                    c = text[j]
                    if c == "{":
                        depth += 1
                    elif c == "}":
                        depth -= 1
                    elif c == ")" and depth == 0:
                        break
                    j += 1
                else:
                    raise BibFileError("unbalanced parentheses")
                end = j + 1
            close = end - 1
            if low in ("comment", "string", "preamble"):
                items.append(Item(low, typ, "", at, end))
            else:
                comma = text.find(",", body, close)
                if comma < 0:
                    key, fields = text[body:close].strip(), []
                else:
                    key, fields = text[body:comma].strip(), _fields(text, comma + 1, close)
                items.append(Item("entry", typ, key, at, end, fields))
        except BibFileError as e:
            raise BibFileError(f"{e} (item at line {_line(text, at)})") from None
        i = end


def is_delimited(raw: str) -> bool:
    """The value is one braced or quoted string (not a macro, number or concatenation)."""
    v = raw.strip()
    try:
        return len(v) >= 2 and ((v[0] == "{" and v[-1] == "}" and _braced(v, 0) == len(v))
                                or (v[0] == '"' and v[-1] == '"' and _quoted(v, 0) == len(v)))
    except BibFileError:
        return False


def plain(raw: str) -> str:
    """A value without its outer braces or quotes (a bare word as it is; parts
    joined by # as written)."""
    v = raw.strip()
    return v[1:-1] if is_delimited(v) else v


def balanced(s: str) -> bool:
    depth = 0
    for c in s:
        depth += (c == "{") - (c == "}")
        if depth < 0:
            return False
    return depth == 0


def braced(value: str, keep_newlines: bool = False) -> str:
    """A value as a braced field value. Whitespace runs collapse to one space
    (line breaks kept with keep_newlines). Raises BibFileError on braces that
    don't balance: they would break the file."""
    v = str(value).replace("\r\n", "\n").replace("\r", "\n")
    if keep_newlines:
        v = "\n".join(" ".join(line.split()) for line in v.split("\n")).strip("\n")
    else:
        v = " ".join(v.split())
    if not balanced(v):
        raise BibFileError("the braces { } in the value don't balance")
    return "{" + v + "}"


# ---------------------------------------------------------------- entries the BibDesk way

def _order(name: str) -> Tuple[int, int, str]:
    low = name.lower()
    o = 1 if low.startswith("bdsk-file-") else 2 if low.startswith("bdsk-url-") else 0
    m = re.search(r"(\d+)$", low) if o else None
    return (o, int(m.group(1)) if m else 0, low)


def sort_fields(fields: Sequence[Field]) -> List[Field]:
    """BibDesk's order: ordinary fields alphabetically, then bdsk-file-N, then bdsk-url-N."""
    return sorted(fields, key=lambda f: _order(f.name))


def format_entry(typ: str, key: str, fields: Sequence[Field], nl: str = "\n") -> str:
    """An entry as BibDesk writes it."""
    if not fields:
        return f"@{typ}{{{key},{nl}}}"
    return f"@{typ}{{{key},{nl}" + f",{nl}".join(f"\t{f.name} = {f.raw}" for f in fields) + "}"


# ---------------------------------------------------------------- changing the text

@dataclass
class Edit:
    """One change to the file:
    * replace the item at index `at` by `text`;
    * delete it (`text` None; the blank lines after it go too);
    * insert `text` (`at` None) at character offset `pos` of the old text, or,
      with `pos` None, before the first entry (then followed by a blank line)."""
    at: Optional[int]
    text: Optional[str]
    pos: Optional[int] = None


def _first_pos(src: str, items: List[Item]) -> Tuple[int, bool]:
    first = next((it.start for it in items if it.kind == "entry"), None)
    if first is None:
        first = next((it.start for it in items), None)
    if first is None:
        return len(src), True
    return first, False


def apply(src: str, items: List[Item], edits: Iterable[Edit]) -> str:
    """The new text with the edits applied, only the edited spans touched."""
    edits = list(edits)
    ats = [e.at for e in edits if e.at is not None]
    if len(set(ats)) != len(ats):
        raise BibFileError("one item changed twice")
    spans: List[Tuple[int, int, int, str]] = []  # (start, end, order at the same start, text)
    for e in edits:
        if e.at is None:
            continue
        it = items[e.at]
        if e.text is None:
            end = it.end
            nl = 0
            while end < len(src) and src[end] in "\r\n" and nl < 2:
                nl += src[end] == "\n"
                end += 1
            spans.append((it.start, end, 1, ""))
        else:
            spans.append((it.start, it.end, 1, e.text))
    top = [e.text for e in edits if e.at is None and e.pos is None]
    if top:
        first, empty = _first_pos(src, items)
        block = "".join(t + "\n\n" for t in top)
        if empty:
            sep = "" if src.endswith("\n\n") or not src else "\n" if src.endswith("\n") else "\n\n"
            block = sep + block
        spans.append((first, first, 0, block))
    for e in edits:
        if e.at is None and e.pos is not None:
            spans.append((e.pos, e.pos, 0, e.text or ""))
    out, pos = [], 0
    for a, b, _, t in sorted(spans, key=lambda s: (s[0], s[2], s[1])):
        if a < pos:
            raise BibFileError("overlapping changes")
        out.append(src[pos:a])
        out.append(t)
        pos = b
    out.append(src[pos:])
    return "".join(out)


def expected_items(src: str, items: List[Item], edits: Iterable[Edit]) -> List[str]:
    """The texts of the items the changed file must hold, in order."""
    edits = list(edits)
    by_at = {e.at: e for e in edits if e.at is not None}
    first, _ = _first_pos(src, items)
    seq: List[Tuple[int, int, List[str]]] = []
    for n, it in enumerate(items):
        e = by_at.get(n)
        if e is None:
            seq.append((it.start, 1, [it.text(src)]))
        elif e.text is not None:
            seq.append((it.start, 1, [i.text(e.text) for i in parse(e.text)]))
    for e in edits:
        if e.at is None:
            pos = first if e.pos is None else e.pos
            seq.append((pos, 0, [i.text(e.text or "") for i in parse(e.text or "")]))
    return [t for _, _, ts in sorted(seq, key=lambda s: (s[0], s[1])) for t in ts]


def verify(old: str, old_items: List[Item], new: str, edits: Iterable[Edit]) -> List[Item]:
    """Check a change before it is written: the new text parses; the text before
    the first item is the same; and its items are exactly the old ones with the
    edits applied, in order, byte for byte. Returns the new items; raises
    BibFileError otherwise."""
    edits = list(edits)
    new_items = parse(new)
    if old_items and new_items and old[:old_items[0].start] != new[:new_items[0].start]:
        raise BibFileError("the file's header would change")
    if [i.text(new) for i in new_items] != expected_items(old, old_items, edits):
        raise BibFileError("the change would touch other items of the library")
    return new_items


# ---------------------------------------------------------------- reading and writing the file

@dataclass
class Snapshot:
    """The file as read: its bytes (for the compare-and-swap), text and items."""
    path: str
    data: bytes
    text: str
    items: List[Item]

    @property
    def newline(self) -> str:
        return "\r\n" if "\r\n" in self.text[:65536] else "\n"


def read(path: str) -> Snapshot:
    data = Path(path).read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise BibFileError("the library is not UTF-8 (BibDeskLinux edits only UTF-8 libraries)")
    return Snapshot(path, data, text, parse(text))


def backup(snap: Snapshot, folder: Path, keep: int = BACKUPS) -> Path:
    """A gzip copy of the file as read, before it is changed; only the last `keep` are kept."""
    folder.mkdir(parents=True, exist_ok=True)
    stem = Path(snap.path).stem
    out = folder / f"{stem}-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000:06d}.bib.gz"
    with gzip.open(out, "wb", compresslevel=6) as f:
        f.write(snap.data)
    old = sorted(folder.glob(f"{stem}-*.bib.gz"))
    for p in old[:-keep] if keep else []:
        try:
            p.unlink()
        except OSError:
            pass
    return out


CHANGED_ON_DISK = "the library changed on disk meanwhile (a sync, or BibDesk): nothing was written"


def write(snap: Snapshot, new_text: str, backups: Optional[Path]) -> None:
    """Replace the file by new_text if it is still as read (else BibFileError):
    a backup first, then a temporary file in the same folder renamed over it.
    The temporary file's name is one Syncthing ignores (.syncthing.*.tmp)."""
    path = Path(snap.path)
    if path.read_bytes() != snap.data:
        raise BibFileError(CHANGED_ON_DISK)
    if backups is not None:
        backup(snap, backups)
    tmp = path.parent / f".syncthing.{path.name}.bibdesklinux-{os.getpid()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(new_text.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, os.stat(path).st_mode & 0o7777)
        except OSError:
            pass
        if path.read_bytes() != snap.data:  # one more look, just before the swap
            raise BibFileError(CHANGED_ON_DISK)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def change(snap: Snapshot, edits: List[Edit], backups: Optional[Path]) -> Snapshot:
    """Apply, verify and write edits; returns the file as now written."""
    new = apply(snap.text, snap.items, edits)
    items = verify(snap.text, snap.items, new, edits)
    write(snap, new, backups)
    return Snapshot(snap.path, new.encode("utf-8"), new, items)
