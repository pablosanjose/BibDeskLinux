"""Scripting: what other programs can do with an open library, after BibDesk's
AppleScript dictionary. No D-Bus and no GTK here: dbus.py is a thin layer over
this module, and the tests call it directly.

A Document is a library open in a window. Its publications are named by ids
(library.Entry.id) that survive reloads, cite key changes and re-filing.

Changes made through a Document are pending until save(), as in BibDesk: a
script makes several changes, then saves them together, so a half-made entry
never reaches the file. A pending change to an entry of the file is kept as the
entry's state when the change began (base) and the state wanted (want); what is
shown and saved is the file's current entry with the differences between the two
applied, field by field. So the library can be reloaded at any time (it changed
on the Mac), and a field changed both on disk and here is a conflict, found by
save(). Keywords changed on both sides are merged as sets.

save() writes everything at once through library.Change: surgical, verified,
compare-and-swap, with a backup and the Syncthing and conflict-copy guards. A
failed save discards the pending changes: a document left modified would block
every later script. Files filed by auto_file() are moved by the save itself (and
moved back if the write fails); until then their new names are reserved."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import bibfile, links
from .bibfile import BibFileError, Field, braced
from .library import (INTERNAL, MONTHS, NO_TEX, Entry, Library, LibraryError, encode_value, import_bibtex,
                      new_id, now, split_keywords, with_fields)
from .tex import tex

ERROR_PREFIX = "io.github.pablosanjose.BibDeskLinux.Error."
FIELD_NAME = re.compile(r"[^\s=,{}\"#()%'@]+")
BAD_KEY = re.compile(r"[\s\"@',\\#{}~%()=]")
PSEUDO = ("id", "cite key", "type")


class ScriptError(Exception):
    """An error for the caller: name is one of NoSuchDocument, NoSuchPublication,
    NotWritable, Conflict, ImportFailed, Failed."""

    def __init__(self, name: str, message: str):
        super().__init__(message)
        self.name = name


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


@dataclass
class State:
    """An entry as it is or as it is wanted: type, cite key and fields (raw values)."""
    type: str
    key: str
    fields: List[Field]

    def copy(self) -> "State":
        return State(self.type, self.key, [Field(f.name, f.raw) for f in self.fields])

    def raw(self, name: str) -> Optional[str]:
        low = name.lower()
        return next((f.raw for f in self.fields if f.name.lower() == low), None)


def state(e: Entry) -> State:
    return State(e.type, e.key, [Field(f.name, f.raw) for f in e.fields])


def _values(fields: Sequence[Field]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for f in fields:
        out.setdefault(f.name.lower(), f.raw)
    return out


def diff(base: Sequence[Field], want: Sequence[Field]) -> Dict[str, Optional[str]]:
    """Field changes (lowercase name -> raw value, None: removed) from base to want."""
    b, w = _values(base), _values(want)
    return {k: w.get(k) for k in sorted(b.keys() | w.keys()) if b.get(k) != w.get(k)}


def _keyword_merge(base: Optional[str], want: Optional[str], now_: Optional[str]) -> Optional[str]:
    """Keywords changed here and on disk: the disk's, less those removed here, plus those added here."""
    def ks(raw):
        return split_keywords(bibfile.plain(raw)) if raw else []
    b, w, n = ks(base), ks(want), ks(now_)
    bl, wl = {k.lower() for k in b}, {k.lower() for k in w}
    out = [k for k in n if not (k.lower() in bl and k.lower() not in wl)]
    for k in w:
        if k.lower() not in bl and k.lower() not in {x.lower() for x in out}:
            out.append(k)
    return braced(", ".join(out)) if out else None


@dataclass
class Touch:
    base: State   # the entry in the file when the change began (or at the last rebase)
    want: State   # as the script wants it


def merge(t: Touch, cur: State) -> Tuple[State, List[str], Dict[str, Optional[str]]]:
    """The entry now in the file (cur) with the touch's differences applied: (the
    result, the names changed on both sides, the field changes applied)."""
    changes = diff(t.base.fields, t.want.fields)
    b, c = _values(t.base.fields), _values(cur.fields)
    conflicts: List[str] = []
    for k, v in list(changes.items()):
        if k == "date-modified" or c.get(k) in (b.get(k), v):
            continue
        if k == "keywords":
            changes[k] = _keyword_merge(b.get(k), v, c.get(k))
            continue
        conflicts.append(k)
    key, typ = cur.key, cur.type
    if t.want.key != t.base.key:
        if cur.key not in (t.base.key, t.want.key):
            conflicts.append("cite key")
        key = t.want.key
    if t.want.type != t.base.type:
        if cur.type.lower() not in (t.base.type.lower(), t.want.type.lower()):
            conflicts.append("type")
        typ = t.want.type
    return State(typ, key, with_fields(cur.fields, changes)), conflicts, changes


@dataclass
class Move:
    """A file filed by auto_file, moved when the document is saved."""
    id: str
    src: str
    dst: str


class Document:
    """A library open in a window, as other programs see it."""

    def __init__(self, lib: Library, on_change: Optional[Callable[[], None]] = None):
        self.lib = lib
        self.on_change = on_change  # after the view changed (pending changes, a reload, a save)
        self.touched: Dict[str, Touch] = {}
        self.added: Dict[str, State] = {}
        self.deleted: Dict[str, State] = {}
        self.moves: List[Move] = []

    @property
    def path(self) -> str:
        return self.lib.path

    def _changed(self) -> None:
        if self.on_change:
            self.on_change()

    # ------------------------------------------------------------ state
    def modified(self) -> bool:
        """Changes made through the interface are waiting for save() (an edit in the
        app's own editor doesn't count: it is written at once)."""
        return bool(self.touched or self.added or self.deleted or self.moves)

    def why_not_writable(self) -> str:
        why = self.lib.blocked()
        return _cap(why) if why else ""

    def refresh(self) -> bool:
        """Read the file again if it changed on disk (pending changes stay, by id).
        True if it was read again."""
        if not self.lib.changed_on_disk():
            return False
        try:
            self.lib.reload()
        except LibraryError as e:
            raise ScriptError("Failed", str(e))
        self._changed()
        return True

    # ------------------------------------------------------------ the view
    def view(self, pid: str) -> Optional[State]:
        """The publication as the interface shows it (pending changes included), or None."""
        if pid in self.added:
            return self.added[pid]
        if pid in self.deleted:
            return None
        e = self.lib.by_id.get(pid)
        if e is None:
            return None
        t = self.touched.get(pid)
        return merge(t, state(e))[0] if t else state(e)

    def _need(self, pid: str) -> State:
        st = self.view(pid)
        if st is None:
            raise ScriptError("NoSuchPublication", f"No publication {pid} in {self.lib.name} (deleted, or never "
                                                   "there)")
        return st

    def ids(self) -> List[str]:
        """Every publication, in file order (new ones first, where the save puts them)."""
        return list(self.added) + [e.id for e in self.lib.entries if e.id not in self.deleted]

    def entries(self) -> List[Entry]:
        """The entries to show in the window: the file's, with the pending changes
        applied (Entry.pending set on those changed or new)."""
        if not self.modified():
            return list(self.lib.entries)
        out: List[Entry] = []
        for i, (pid, st) in enumerate(self.added.items()):
            out.append(_pending_entry(self.lib, -1 - i, pid, st))
        for e in self.lib.entries:
            if e.id in self.deleted:
                continue
            t = self.touched.get(e.id)
            if t is not None or any(m.id == e.id for m in self.moves):
                st = merge(t, state(e))[0] if t else state(e)
                out.append(_pending_entry(self.lib, e.n, e.id, st))
            else:
                out.append(e)
        return out

    def keys(self, but: Optional[str] = None) -> set:
        """The cite keys in use (lowercase), pending changes included, except but's."""
        out = set()
        for pid in self.ids():
            if pid != but:
                st = self.view(pid)
                if st is not None:
                    out.add(st.key.lower())
        return out

    # ------------------------------------------------------------ reading
    def publications(self, names: Sequence[str]) -> List[Dict[str, str]]:
        names = [n.strip().lower() for n in names]
        want = [n for n in names if n not in PSEUDO]
        out = []
        modified = self.modified()
        for pid in self.ids():
            if modified:
                st = self.view(pid)
                if st is None:
                    continue
                typ, key, item = st.type, st.key, None
                fields = _values(st.fields)
            else:
                e = self.lib.by_id[pid]
                typ, key, item = e.type, e.key, e.item
            d = {"id": pid, "cite key": key, "type": typ}
            for n in want:
                if item is not None:
                    v = item.get(n)
                else:
                    r = fields.get(n)
                    v = None if r is None else bibfile.plain(r)
                d[n] = v or ""
            out.append(d)
        return out

    def get_field(self, pid: str, name: str) -> str:
        st = self._need(pid)
        low = name.strip().lower()
        if low == "cite key":
            return st.key
        if low == "type":
            return st.type
        if low == "id":
            return pid
        r = st.raw(low)
        return "" if r is None else bibfile.plain(r)

    def linked_files(self, pid: str) -> List[str]:
        st = self._need(pid)
        return [p for p in (f.path(self.lib.dir) for f in links.files(st.fields)) if p]

    def linked_urls(self, pid: str) -> List[str]:
        return links.urls(self._need(pid).fields)

    def generated_cite_key(self, pid: str) -> str:
        """The cite key the format in Preferences gives, unique in the document."""
        st = self._need(pid)
        try:
            return self.lib.generate_key(st.type, st.fields, st.key, taken=self.keys(but=pid))
        except LibraryError as e:
            raise ScriptError("Failed", str(e))

    # ------------------------------------------------------------ changing
    def _edit(self, pid: str, changes: Optional[Dict[str, Optional[str]]] = None, key: Optional[str] = None,
              typ: Optional[str] = None) -> None:
        """Apply changes (computed on the view) to what the script wants of pid."""
        if pid in self.added:
            st = self.added[pid]
        else:
            e = self.lib.by_id[pid]
            t = self.touched.get(pid)
            if t is None:
                t = self.touched[pid] = Touch(state(e), state(e))
            elif t.base != state(e):  # the file changed since: start again from it, if no conflict
                merged, conflicts, _ = merge(t, state(e))
                if not conflicts:
                    t.base, t.want = state(e), merged
            st = t.want
        changes = dict(changes or {})
        changes["date-modified"] = braced(now())
        st.fields = with_fields(st.fields, changes)
        if key is not None:
            st.key = key
        if typ is not None:
            st.type = typ
        self._prune(pid)
        self._changed()

    def _prune(self, pid: str) -> None:
        t = self.touched.get(pid)
        if t is None:
            return
        d = diff(t.base.fields, t.want.fields)
        d.pop("date-modified", None)
        if not d and t.base.key == t.want.key and t.base.type == t.want.type:
            del self.touched[pid]

    def set_field(self, pid: str, name: str, value: str) -> None:
        low = name.strip().lower()
        if low == "cite key":
            return self.set_cite_key(pid, value)
        if low == "type":
            return self.set_type(pid, value)
        st = self._need(pid)
        if not FIELD_NAME.fullmatch(low) or low == "id":
            raise ScriptError("Failed", f"Not a valid field name: {name!r}")
        if INTERNAL.fullmatch(low) or low in ("date-added", "date-modified"):
            raise ScriptError("Failed", f"The field {low} is set by the app (use the linked file and URL "
                                        "methods for bdsk-file and bdsk-url)")
        old = st.raw(low)
        if not value.strip():
            if old is not None:
                self._edit(pid, {low: None})
            return
        try:
            raw = encode(low, value, old, self.lib.macros)
        except (BibFileError, LibraryError) as e:
            raise ScriptError("Failed", f"{low}: {e}")
        if raw != old:
            self._edit(pid, {low: raw})

    def set_type(self, pid: str, typ: str) -> None:
        st = self._need(pid)
        typ = typ.strip().lower()
        if not re.fullmatch(r"[a-z]+", typ):
            raise ScriptError("Failed", f"Not a valid entry type: {typ!r}")
        if typ != st.type.lower():
            self._edit(pid, typ=typ)

    def set_cite_key(self, pid: str, key: str) -> None:
        st = self._need(pid)
        key = key.strip()
        if not key or BAD_KEY.search(key):
            raise ScriptError("Failed", f"Not a valid cite key: {key!r}")
        if key == st.key:
            return
        if key.lower() in self.keys(but=pid):
            raise ScriptError("Failed", f"The cite key {key} is already used in {self.lib.name}")
        self._edit(pid, key=key)

    def delete(self, pid: str) -> None:
        """Delete the publication; its linked files stay where they are."""
        self._need(pid)
        self.moves = [m for m in self.moves if m.id != pid]
        if pid in self.added:
            del self.added[pid]
        else:
            t = self.touched.pop(pid, None)
            self.deleted[pid] = t.base if t else state(self.lib.by_id[pid])
        self._changed()

    def import_bibtex(self, text: str) -> List[str]:
        """Add the BibTeX entries in text (as the app's paste does); their ids. Nothing
        that parses: an empty list."""
        try:
            got = import_bibtex(text)
        except LibraryError:
            return []
        return self.add_entries(got)

    def add_entries(self, entries: Iterable[Tuple[str, str, List[Field]]], temp: str = "") -> List[str]:
        """New publications (type, cite key, raw fields). A missing, invalid or taken
        cite key is replaced by a temporary one (temp, else "import"), made unique."""
        taken = self.keys()
        ids = []
        for typ, key, fields in entries:
            if not key or BAD_KEY.search(key) or key.lower() in taken:
                key = _unique(temp or (key if key and not BAD_KEY.search(key) else "import"), taken)
            stamp = braced(now())
            fields = with_fields(list(fields), {"date-added": stamp, "date-modified": stamp})
            pid = new_id()
            self.added[pid] = State(typ.lower(), key, bibfile.sort_fields(fields))
            taken.add(key.lower())
            ids.append(pid)
        if ids:
            self._changed()
        return ids

    def import_arxiv(self, parsed) -> List[str]:
        """Add the entries of arxiv.parse() (temporary cite keys arXiv:<id>)."""
        ids = []
        for typ, values, urls in parsed:
            fields = []
            for name, v in values:
                v = v if name in NO_TEX else tex(v)
                fields.append(Field(name, braced(v, keep_newlines=name == "abstract")))
            fields += [Field(f"bdsk-url-{i}", braced(u)) for i, u in enumerate(urls, 1)]
            eprint = dict(values).get("eprint", "")
            ids += self.add_entries([(typ, "", fields)], temp="arXiv:" + eprint if eprint else "arXiv")
        return ids

    # linked files and URLs
    def _renumber(self, st: State, pattern, prefix: str, raws: List[str]) -> Dict[str, Optional[str]]:
        changes: Dict[str, Optional[str]] = {f.name.lower(): None for f in st.fields if pattern.fullmatch(f.name)}
        changes.update({f"{prefix}{i}": r for i, r in enumerate(raws, 1)})
        return changes

    def add_linked_file(self, pid: str, path: str, at_start: bool) -> None:
        st = self._need(pid)
        p = os.path.abspath(os.path.expanduser(path))
        if not os.path.isfile(p):
            raise ScriptError("Failed", f"No file {path} (BibDesk Linux sees only files in your home folder)")
        fs = links.files(st.fields)
        have = {os.path.realpath(q) for q in (f.path(self.lib.dir) for f in fs) if q}
        if os.path.realpath(p) in have or any(m.id == pid and os.path.realpath(m.src) == os.path.realpath(p)
                                              for m in self.moves):
            return
        raws = [st.raw(f.field) or "" for f in fs]
        new = links.encode_file(links.relative_to(p, self.lib.path))
        raws = [new] + raws if at_start else raws + [new]
        self._edit(pid, self._renumber(st, links.FILE_FIELD, "bdsk-file-", raws))

    def auto_file(self, pid: str, index: int) -> str:
        """File the linked file number index (from 0) with the AutoFile format: its new
        absolute path. The file is moved when the document is saved."""
        st = self._need(pid)
        fs = links.files(st.fields)
        if not 0 <= index < len(fs):
            raise ScriptError("Failed", f"{st.key} has no linked file {index + 1}")
        f = fs[index]
        p = f.path(self.lib.dir)
        if not p:
            raise ScriptError("Failed", f"The linked file {index + 1} of {st.key} can't be read on Linux")
        mv = next((m for m in self.moves if m.id == pid and os.path.realpath(m.dst) == os.path.realpath(p)), None)
        src = mv.src if mv else p
        if not os.path.exists(src):
            raise ScriptError("Failed", f"The linked file {os.path.basename(p)} of {st.key} is missing")
        folder = str(self.lib.papers_folder())
        rel_now = os.path.relpath(os.path.realpath(p), os.path.realpath(folder))
        inside = not rel_now.startswith("..")
        reserved = [os.path.relpath(m.dst, folder).lower() for m in self.moves if m is not mv]
        try:
            fname = self.lib.file_name(st.fields, st.key, src, current_rel=rel_now if inside else "",
                                       extra_taken=reserved)
        except LibraryError as e:
            raise ScriptError("Failed", str(e))
        dst = os.path.normpath(os.path.join(folder, fname))
        if os.path.realpath(dst) == os.path.realpath(src):
            if mv is not None:  # filed back where it is
                self.moves.remove(mv)
                self._edit(pid, {f.field.lower(): links.encode_file(links.relative_to(src, self.lib.path))})
            return dst
        if mv is not None and os.path.realpath(dst) == os.path.realpath(mv.dst):
            return dst
        if os.path.lexists(dst):
            raise ScriptError("Failed", f"A file named {os.path.basename(dst)} is already in the papers folder")
        if mv is not None:
            mv.dst = dst
        else:
            self.moves.append(Move(pid, src, dst))
        self._edit(pid, {f.field.lower(): links.encode_file(links.relative_to(dst, self.lib.path))})
        return dst

    def add_linked_url(self, pid: str, url: str, at_start: bool) -> None:
        st = self._need(pid)
        url = url.strip()
        if not url:
            raise ScriptError("Failed", "An empty URL")
        try:
            new = braced(url)
        except BibFileError as e:
            raise ScriptError("Failed", f"URL: {e}")
        raws = [braced(u) for u in links.urls(st.fields)]
        raws = [new] + raws if at_start else raws + [new]
        self._edit(pid, self._renumber(st, links.URL_FIELD, "bdsk-url-", raws))

    def remove_linked_url(self, pid: str, index: int) -> None:
        st = self._need(pid)
        us = links.urls(st.fields)
        if not 0 <= index < len(us):
            raise ScriptError("Failed", f"{st.key} has no linked URL {index + 1}")
        raws = [braced(u) for i, u in enumerate(us) if i != index]
        self._edit(pid, self._renumber(st, links.URL_FIELD, "bdsk-url-", raws))

    # ------------------------------------------------------------ saving
    def revert(self) -> None:
        """Discard the pending changes (no file was moved yet: nothing to move back)."""
        self._discard()
        self._changed()

    def _discard(self) -> None:
        self.touched.clear()
        self.added.clear()
        self.deleted.clear()
        self.moves.clear()

    def save(self) -> None:
        """Write every pending change as one checked write. On any failure the
        pending changes are discarded, and ScriptError says why."""
        if not self.modified():
            return
        try:
            self.refresh()
            why = self.why_not_writable()
            if why:
                raise ScriptError("NotWritable", why)
            for attempt in (1, 2):
                ch = self._change()
                try:
                    ch.commit()
                    break
                except LibraryError as e:
                    if attempt == 1 and self.lib.changed_on_disk():  # changed in the meantime: once more
                        self.lib.reload()
                        continue
                    if self.lib.blocked():
                        raise ScriptError("NotWritable", str(e))
                    raise ScriptError("Failed", str(e))
        except ScriptError:
            self._discard()
            self._changed()
            raise
        except (LibraryError, BibFileError, OSError) as e:
            self._discard()
            self._changed()
            raise ScriptError("Failed", f"Not saved: {e}")
        self._discard()
        self._changed()

    def _change(self):
        """The pending changes as a library.Change on the file as it is now."""
        lib = self.lib
        ch = lib.change()
        conflicts: List[str] = []
        try:
            for pid, t in self.touched.items():
                e = lib.by_id.get(pid)
                if e is None:
                    conflicts.append(f"{t.want.key} was deleted on disk")
                    continue
                st, bad, changes = merge(t, state(e))
                conflicts += [f"{e.key}: {n} changed on disk too" for n in bad]
                if changes:
                    ch.set_raw(e, changes, touch=False)
                if st.type != e.type:
                    ch.set_type(e, st.type)
                if st.key != e.key:
                    try:
                        ch.set_key(e, st.key)
                    except LibraryError as err:
                        conflicts.append(str(err))
            for pid, base in self.deleted.items():
                e = lib.by_id.get(pid)
                if e is None:
                    continue
                if state(e) != base:
                    conflicts.append(f"{e.key} changed on disk, so it was not deleted")
                    continue
                ch.delete(e)
            for pid, st in self.added.items():
                try:
                    ch.add(st.type, st.fields, st.key, id=pid)
                except LibraryError as err:
                    conflicts.append(str(err))
            for m in self.moves:
                ch.copy_file(m.src, m.dst, move=True)
        except LibraryError as err:
            raise ScriptError("Failed", str(err))
        if conflicts:
            raise ScriptError("Conflict", "; ".join(conflicts) + ". Nothing was saved, and the pending changes "
                                                                 "were discarded.")
        return ch


def encode(name: str, value: str, old_raw: Optional[str], macros: Dict[str, str]) -> str:
    """A value set by a script as a raw field value, the way the editor writes it
    (accents in TeX, braces added; TeX given is kept; a month abbreviation as BibTeX's
    month macro)."""
    t = value.strip()
    if name == "month" and t.lower() in MONTHS:
        return t.lower()
    return encode_value(name, t, old_raw, macros)


def _unique(base: str, taken: set) -> str:
    if base.lower() not in taken:
        return base
    n = 2
    while f"{base}-{n}".lower() in taken:
        n += 1
    return f"{base}-{n}"


def _pending_entry(lib: Library, n: int, pid: str, st: State) -> Entry:
    e = Entry(lib, n, bibfile.Item("entry", st.type, st.key, 0, 0, st.fields), pid)
    e.pending = True
    return e
