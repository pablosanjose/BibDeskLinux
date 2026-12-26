"""Editing: the entry editor, and the actions that change the library.

Every change is one Change, written at once (library.py checks it, keeps a
backup and refuses to write when it isn't safe). When the file changed on disk
meanwhile, the library is reloaded and the edit is applied again to the new
version, field by field: a change from the Mac to another field is kept."""
from __future__ import annotations

import os
import re
from typing import Callable, Dict, List, Optional

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from . import bibfile
from .bibfile import Field
from .library import (COMMON_FIELDS, ENTRY_TYPES, INTERNAL, Entry, LibraryError, encode_value, import_bibtex,
                      split_keywords)
from .tex import fold

TYPE_FIELDS = {
    "article": ["author", "title", "journal", "year", "volume", "number", "pages", "month", "doi", "url", "eprint"],
    "book": ["author", "editor", "title", "publisher", "year", "address", "edition", "volume", "series", "isbn",
             "doi", "url"],
    "inproceedings": ["author", "title", "booktitle", "year", "pages", "editor", "publisher", "address",
                      "organization", "doi", "url"],
    "incollection": ["author", "title", "booktitle", "publisher", "year", "editor", "pages", "chapter", "address",
                     "doi", "url"],
    "inbook": ["author", "editor", "title", "chapter", "pages", "publisher", "year", "address", "doi", "url"],
    "phdthesis": ["author", "title", "school", "year", "address", "month", "url"],
    "techreport": ["author", "title", "institution", "year", "number", "address", "month", "url"],
    "misc": ["author", "title", "howpublished", "year", "month", "note", "url", "eprint"],
    "unpublished": ["author", "title", "note", "year", "month", "url", "eprint"],
}
TYPE_FIELDS["conference"] = TYPE_FIELDS["inproceedings"]
TYPE_FIELDS["mastersthesis"] = TYPE_FIELDS["phdthesis"]
LONG_FIELDS = {"abstract", "annote", "note"}
READ_ONLY = {"date-added", "date-modified"}


def _err(win, e: Exception, title: str = "Not saved"):
    win.error(title, str(e))


# ---------------------------------------------------------------- committing with retry

def commit(win, build: Callable[[], object]) -> bool:
    """Build a Change (build() reads the library afresh) and write it. If the file
    changed on disk meanwhile, reload and build it once more on the new version."""
    lib = win.lib
    for attempt in (1, 2):
        try:
            ch = build()
            if ch is None:
                return False
            ch.commit()
            win.offer_undo = True
            return True
        except (LibraryError, bibfile.BibFileError) as e:
            if attempt == 1 and lib.changed_on_disk():
                try:
                    lib.reload()
                except LibraryError as e2:
                    _err(win, e2)
                    return False
                continue
            _err(win, e)
            win.update_banner()
            return False
    return False


# ---------------------------------------------------------------- the editor

# px: a multi-line field (abstract, note) is as tall as its text within these, and scrolls beyond
MIN_TEXT_HEIGHT, MAX_TEXT_HEIGHT = 110, 250


class _Text:
    """A field's widget: an Adw.EntryRow or a multi-line TextView."""

    def __init__(self, name: str, text: str, multiline: bool):
        self.name = name
        self.removed = False
        self.multiline = multiline
        if multiline:
            self.view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=8, bottom_margin=8,
                                     left_margin=10, right_margin=10, accepts_tab=False)
            self.view.get_buffer().set_text(text)
            # as tall as the text, up to a limit, then it scrolls (as BibDesk's long fields).
            # The height comes from the scroll range: GTK's own measure of a text view is
            # taken before the view has its width and kept until some other part of the
            # pane changes, and then the field grew under the user.
            sw = Gtk.ScrolledWindow(child=self.view, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    min_content_height=MIN_TEXT_HEIGHT)
            frame = self.frame = Gtk.Frame(child=sw)

            def fit(adj):
                h = int(min(max(adj.get_upper(), MIN_TEXT_HEIGHT), MAX_TEXT_HEIGHT))
                if h != sw.get_min_content_height():
                    sw.set_min_content_height(h)
            sw.get_vadjustment().connect("changed", fit)
            # the range is an estimate until the view is laid out again at its width
            self.view.connect("map", lambda v: GLib.timeout_add(20, lambda: v.queue_resize() and False))
            self.widget = frame
            self.focus = self.view
        else:
            self.row = Adw.EntryRow(title=name, text=text)
            self.widget = self.row
            self.focus = self.row

    def get(self) -> str:
        if self.multiline:
            return self.view.get_buffer().get_property("text")
        return self.row.get_text()


class Editor(Gtk.Box):
    def __init__(self, win, entry: Optional[Entry], new_type: Optional[str] = None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_start=14, margin_end=14,
                         margin_top=12, margin_bottom=20)
        self.win, self.lib, self.entry = win, win.lib, entry
        e = entry
        self.orig_type = e.type if e else (new_type or win.settings["default_type"])
        self.orig_key = e.key if e else ""
        self.orig: Dict[str, str] = {}
        if e:
            for f in e.fields:
                low = f.name.lower()
                if INTERNAL.fullmatch(low) or low in READ_ONLY or low == "keywords":
                    continue
                self.orig[low] = e.text(low)
        self.orig_keywords = e.keywords if e else []
        self.keywords = list(self.orig_keywords)
        self.orig_groups = set(self.lib.groups_of(e)) if e else set()
        new_groups = {win.group[1]} if (not e and win.group[0] == "static") else set()
        self.fields: Dict[str, _Text] = {}

        # buttons: the pane shows them in its top row, which does not scroll
        bar = Gtk.Box(spacing=8)
        cancel = Gtk.Button(label="Cancel", tooltip_text="Discard the changes (Escape)")
        cancel.connect("clicked", lambda *_: self.cancel())
        save = Gtk.Button(label="Save", tooltip_text="Write the entry to the library (Ctrl+S)")
        save.add_css_class("suggested-action")
        save.connect("clicked", lambda *_: self.save())
        title = Gtk.Label(label="New entry" if e is None else e.key, hexpand=True, ellipsize=3,
                          tooltip_text="New entry" if e is None else f"Editing {e.key}")
        title.add_css_class("key-label")
        bar.append(cancel)
        bar.append(title)
        bar.append(save)
        self.bar = bar

        # type and key
        top = Adw.PreferencesGroup()
        types = list(ENTRY_TYPES)
        if self.orig_type not in types:
            types.append(self.orig_type)
        self.types = types
        self.type_row = Adw.ComboRow(title="Type", model=Gtk.StringList.new(types))
        self.type_row.set_selected(types.index(self.orig_type))
        top.add(self.type_row)
        self.key_row = Adw.EntryRow(title="Cite Key" + ("" if e else " (generated when empty)"),
                                    text=self.orig_key)
        gen = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER,
                         tooltip_text="Generate the cite key with the format in Preferences")
        gen.add_css_class("flat")
        gen.connect("clicked", lambda *_: self.generate_key())
        self.key_row.add_suffix(gen)
        top.add(self.key_row)
        self.append(top)

        # keywords
        kwg = Adw.PreferencesGroup(title="Keywords")
        self.chips = Adw.WrapBox(child_spacing=6, line_spacing=6)
        kwg.add(self.chips)
        self.kw_entry = Gtk.Entry(placeholder_text="Add keywords (Enter; commas separate)", margin_top=8)
        self.kw_entry.connect("activate", self._on_kw_add)
        self.kw_entry.connect("changed", self._on_kw_changed)
        kwg.add(self.kw_entry)
        self.kw_suggest = Adw.WrapBox(child_spacing=6, line_spacing=6, margin_top=6)
        kwg.add(self.kw_suggest)
        self.append(kwg)
        self._all_kw = sorted(self.lib.all_keywords().items(), key=lambda kv: -kv[1])
        self._fill_chips()

        # fields
        self.group = Adw.PreferencesGroup(title="Fields")
        self.append(self.group)
        self.long_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        names = list(TYPE_FIELDS.get(self.orig_type, ["author", "title", "year", "url"]))
        for n in self.orig:
            if n not in names:
                names.append(n)
        for n in names:
            self._add_field(n, self.orig.get(n, ""))
        self.add_row = Adw.EntryRow(title="Add a field: type its name, then Enter", show_apply_button=True)
        self.add_row.connect("apply", self._on_add_field)
        self.add_row.connect("entry-activated", self._on_add_field)
        self.group.add(self.add_row)
        self.append(self.long_box)
        self.type_row.connect("notify::selected", lambda *_: self._add_type_fields())

        # static groups
        self.group_checks: Dict[str, Gtk.CheckButton] = {}
        if self.lib.static:
            gg = Adw.PreferencesGroup(title="Static Groups")
            wrap = Adw.WrapBox(child_spacing=10, line_spacing=4)
            member = self.orig_groups if e else new_groups
            for g in self.lib.static:
                cb = Gtk.CheckButton(label=g.name, active=g.name in member)
                self.group_checks[g.name] = cb
                wrap.append(cb)
            gg.add(wrap)
            self.append(gg)
        self.orig_groups_shown = {n for n, cb in self.group_checks.items() if cb.get_active()}
        self._resolved = False   # changes on disk to the fields edited here: answered
        self._skip: set = set()  # the fields whose version on disk is kept

        if e:
            info = Gtk.Label(xalign=0, wrap=True, label=f"Added {e.date_added or '—'}, modified "
                                                          f"{e.date_modified or '—'}")
            info.add_css_class("dim-label")
            info.add_css_class("caption")
            self.append(info)

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

    # fields
    def _add_field(self, name: str, text: str, focus: bool = False):
        name = name.lower()
        if name in self.fields:
            w = self.fields[name]
            if w.removed:
                w.removed = False
                w.widget.set_visible(True)
            if focus:
                w.focus.grab_focus()
            return
        multiline = name in LONG_FIELDS or "\n" in text
        w = _Text(name, text, multiline)
        rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text=f"Remove {name}")
        rm.add_css_class("flat")
        rm.connect("clicked", lambda *_: self._remove_field(name))
        if multiline:
            head = Gtk.Box(spacing=6)
            lab = Gtk.Label(label=name, xalign=0, hexpand=True)
            lab.add_css_class("heading")
            head.append(lab)
            head.append(rm)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            box.append(head)
            box.append(w.widget)
            w.widget = box
            self.long_box.append(box)
        else:
            w.row.add_suffix(rm)
            if self.entry is not None and self.entry.is_macro(name):
                w.row.set_tooltip_text(f"BibTeX macro or concatenation: {self.lib.expand(self.entry.raw(name))}")
            if hasattr(self, "add_row"):
                self.group.remove(self.add_row)
                self.group.add(w.row)
                self.group.add(self.add_row)
            else:
                self.group.add(w.row)
        self.fields[name] = w
        if focus:
            w.focus.grab_focus()

    def _remove_field(self, name: str):
        w = self.fields[name]
        w.removed = True
        w.widget.set_visible(False)

    def _on_add_field(self, row, *a):
        name = row.get_text().strip().lower()
        if not name:
            return
        if not re.fullmatch(r"[^\s=,{}\"#()%'@]+", name) or INTERNAL.fullmatch(name) or name in READ_ONLY \
                or name == "keywords":
            self.win.toast(f"“{name}” can't be added as a field here")
            return
        row.set_text("")
        self._add_field(name, "", focus=True)

    def _add_type_fields(self):
        for n in TYPE_FIELDS.get(self.type(), []):
            if n not in self.fields:
                self._add_field(n, "")

    # keywords
    def _fill_chips(self):
        while (c := self.chips.get_first_child()) is not None:
            self.chips.remove(c)
        for k in self.keywords:
            box = Gtk.Box(spacing=2)
            box.add_css_class("chip")
            box.append(Gtk.Label(label=k))
            # (no focus on click: a focused button removed hands the focus to a widget
            # further down, and the pane scrolls to it)
            x = Gtk.Button(icon_name="window-close-symbolic", tooltip_text=f"Remove {k}", focus_on_click=False)
            x.add_css_class("flat")
            x.add_css_class("circular")
            x.connect("clicked", lambda b, k=k: self._kw_remove(k))
            box.append(x)
            self.chips.append(box)

    def _kw_remove(self, k: str):
        self.keywords = [x for x in self.keywords if x != k]
        self._fill_chips()

    def _kw_add(self, text: str):
        for k in split_keywords(text):
            if k.lower() not in (x.lower() for x in self.keywords):
                self.keywords.append(k)
        self._fill_chips()
        self._on_kw_changed(self.kw_entry)

    def _kw_pick(self, k: str):
        """A suggestion clicked: added, and the focus back in the keywords field (not on a
        widget further down, which the pane would scroll to)."""
        self._kw_add(k)
        self.kw_entry.set_text("")
        self.kw_entry.grab_focus()

    def _on_kw_add(self, entry):
        self._kw_add(entry.get_text())
        entry.set_text("")

    def _on_kw_changed(self, entry):
        while (c := self.kw_suggest.get_first_child()) is not None:
            self.kw_suggest.remove(c)
        t = fold(entry.get_text().strip()).lower()
        if not t:
            return
        have = {k.lower() for k in self.keywords}
        hits = [k for k, _ in self._all_kw if k.lower() not in have and (fold(k).lower().startswith(t)
                                                                         or (len(t) > 2 and t in fold(k).lower()))]
        for k in hits[:12]:
            b = Gtk.Button(label=k, focus_on_click=False, css_classes=["kw-suggestion"])
            b.connect("clicked", lambda b, k=k: self._kw_pick(k))
            self.kw_suggest.append(b)

    # state
    def values(self) -> Dict[str, str]:
        return {n: w.get() for n, w in self.fields.items() if not w.removed}

    def changed_fields(self) -> Dict[str, Optional[str]]:
        out: Dict[str, Optional[str]] = {}
        for n, w in self.fields.items():
            old = self.orig.get(n)
            v = "" if w.removed else w.get()
            if not v.strip():
                if old is not None and old.strip():
                    out[n] = None
                continue
            if old is None or v.strip() != old.strip():
                out[n] = v
        return out

    def type(self) -> str:
        return self.types[self.type_row.get_selected()]

    def groups_wanted(self) -> set:
        return {n for n, cb in self.group_checks.items() if cb.get_active()}

    def dirty(self) -> bool:
        if self.entry is None:
            return bool(any(v.strip() for v in self.values().values()) or self.keywords)
        return bool(self.changed_fields() or self.type() != self.orig_type
                    or self.key_row.get_text().strip() != self.orig_key
                    or [k.lower() for k in self.keywords] != [k.lower() for k in self.orig_keywords]
                    or self.groups_wanted() != self.orig_groups_shown)

    def focus_first(self):
        if self.entry is None:
            first = next((w for w in self.fields.values() if not w.removed), None)
            if first is not None:
                first.focus.grab_focus()

    def _on_key(self, ctrl, keyval, code, state):
        if keyval == Gdk.KEY_Escape:
            self.cancel()
            return True
        if keyval in (Gdk.KEY_s, Gdk.KEY_S) and state & Gdk.ModifierType.CONTROL_MASK:
            self.save()
            return True
        return False

    def _raw_fields(self) -> List[Field]:
        out = []
        for n, v in self.values().items():
            if v.strip():
                old = self.entry.raw(n) if self.entry else None
                out.append(Field(n, encode_value(n, v, old, self.lib.macros)))
        return out

    def generate_key(self):
        try:
            key = self.lib.generate_key(self.type(), self._raw_fields(), self.orig_key)
        except (LibraryError, bibfile.BibFileError) as e:
            self.win.toast(str(e))
            return
        self.key_row.set_text(key)

    # changes on disk while editing
    def clashes(self, e: Entry) -> List[tuple]:
        """(name, on disk now, edited here) for what was changed both here and on disk
        since the editor opened (keywords are merged, never a clash)."""
        out = []
        for n, v in self.changed_fields().items():
            theirs = e.text(n).strip()
            if theirs != (self.orig.get(n) or "").strip() and theirs != (v or "").strip():
                out.append((n, theirs, (v or "").strip()))
        if self.type() != self.orig_type and e.type.lower() not in (self.orig_type.lower(), self.type().lower()):
            out.append(("type", e.type, self.type()))
        key = self.key_row.get_text().strip() or self.orig_key
        if key != self.orig_key and e.key != self.orig_key:
            out.append(("cite key", e.key, key))
        return out

    def _keywords_now(self, e: Entry) -> List[str]:
        """The keywords to write: as edited here, merged with a change made on disk
        meanwhile (as sets: theirs, less those removed here, plus those added here)."""
        orig = {k.lower() for k in self.orig_keywords}
        if [k.lower() for k in e.keywords] == [k.lower() for k in self.orig_keywords]:
            return list(self.keywords)
        mine = {k.lower() for k in self.keywords}
        out = [k for k in e.keywords if not (k.lower() in orig and k.lower() not in mine)]
        for k in self.keywords:
            if k.lower() not in orig and k.lower() not in {x.lower() for x in out}:
                out.append(k)
        return out

    def _ask_clash(self, clash):
        def short(t):
            return (t[:60] + "…") if len(t) > 60 else (t or "(empty)")
        body = "\n".join(f"{n}: on disk now “{short(theirs)}”, yours “{short(mine)}”" for n, theirs, mine in clash)
        d = Adw.AlertDialog(heading="Changed on Disk While You Were Editing",
                            body=f"The library changed on disk (a sync from the Mac?), and so did what you "
                                 f"edited:\n\n{body}")
        d.add_response("cancel", "Keep Editing")
        d.add_response("theirs", "Keep Theirs")
        d.add_response("mine", "Use Mine")
        d.set_response_appearance("mine", Adw.ResponseAppearance.SUGGESTED)

        def resp(dlg, r):
            if r in ("theirs", "mine"):
                self._resolved = True
                self._skip = {n for n, _, _ in clash} if r == "theirs" else set()
                self.save()
        d.connect("response", resp)
        d.present(self.win)

    def _ask_deleted(self):
        d = Adw.AlertDialog(heading="Entry Deleted on Disk",
                            body=f"{self.orig_key} was deleted on disk (on the Mac?) while you were editing it. "
                                 "Add it again with your changes?")
        d.add_response("cancel", "Keep Editing")
        d.add_response("discard", "Discard Edit")
        d.add_response("add", "Add It Again")
        d.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_response_appearance("add", Adw.ResponseAppearance.SUGGESTED)

        def resp(dlg, r):
            if r == "add":
                # saved as a new entry, with its cite key and its links
                self._extra = [Field(f.name, f.raw) for f in self.entry.fields if INTERNAL.fullmatch(f.name)]
                self.entry = None
                if not self.key_row.get_text().strip():
                    self.key_row.set_text(self.orig_key)
                self.save()
            elif r == "discard":
                self.cancel()
        d.connect("response", resp)
        d.present(self.win)

    # saving
    def cancel(self):
        self.win.details.end_edit([self.orig_key] if self.orig_key else None)

    def discard(self):
        self.win.details.editor = None

    def save(self) -> bool:
        if not self.dirty():
            self.cancel()
            return True
        out = {}
        if self.entry is not None:
            lib = self.lib
            try:
                if lib.changed_on_disk():
                    lib.reload()
                    self.win.refresh()
            except LibraryError as err:
                _err(self.win, err)
                return False
            now_e = lib.entry(self.orig_key)
            if now_e is None:
                self._ask_deleted()
                return False
            clash = self.clashes(now_e)
            if clash and not self._resolved:
                self._ask_clash(clash)
                return False

        def build():
            lib = self.lib
            ch = lib.change()
            key = self.key_row.get_text().strip()
            if self.entry is None:
                fields = []
                for n, v in self.values().items():
                    if v.strip():
                        fields.append(Field(n, encode_value(n, v, None, lib.macros)))
                if self.keywords:
                    fields.append(Field("keywords", encode_value("keywords", ", ".join(self.keywords))))
                fields += getattr(self, "_extra", [])
                url = next((bibfile.plain(f.raw) for f in fields if f.name == "url"), "")
                if url and not any(f.name.startswith("bdsk-url-") for f in fields):
                    fields.append(Field("bdsk-url-1", bibfile.braced(url)))
                if not fields:
                    raise LibraryError("The entry is empty")
                key = ch.add(self.type(), fields, key)
                for g in self.groups_wanted():
                    ch.add_to_group(g, [key])
                out["key"] = key
                return ch
            e = lib.entry(self.orig_key)  # (after a reload, the entry as it is now)
            if e is None:
                raise LibraryError(f"The entry {self.orig_key} was deleted on disk meanwhile: save again to "
                                   "decide what to do")
            if not self._resolved and self.clashes(e):
                raise LibraryError("What you edited changed on disk meanwhile: save again to see the changes")
            for n, v in self.changed_fields().items():
                if n not in self._skip:
                    ch.set_text(e, n, v)
            if [k.lower() for k in self.keywords] != [k.lower() for k in self.orig_keywords]:
                ks = self._keywords_now(e)
                if [k.lower() for k in ks] != [k.lower() for k in e.keywords]:
                    ch.set_keywords(e, ks)
            if self.type() != self.orig_type and "type" not in self._skip:
                ch.set_type(e, self.type())
            new_key = key or self.orig_key
            if "cite key" in self._skip:
                new_key = e.key
            if new_key != e.key:
                ch.set_key(e, new_key)
            want = self.groups_wanted()
            for g in want - self.orig_groups_shown:
                ch.add_to_group(g, [new_key])
            for g in self.orig_groups_shown - want:
                ch.remove_from_group(g, [new_key])
            out["key"] = new_key
            return ch

        if not commit(self.win, build):
            return False
        self.win.details.editor = None
        self.win.refresh([out["key"]])
        self.win.toast(f"Saved {out['key']}")
        return True


# ---------------------------------------------------------------- actions on the window

def install_actions(win):
    def act(name, cb, accel=None, param=None):
        a = Gio.SimpleAction.new(name, GLib.VariantType.new(param) if param else None)
        a.connect("activate", lambda a, p: cb(p) if param else cb())
        win.add_action(a)
        if accel:
            win.app.set_accels_for_action(f"win.{name}", accel if isinstance(accel, list) else [accel])
        return a

    def need_lib(f):
        def g(*a):
            if win.lib is None:
                return None
            return f(*a)
        return g

    act("new-entry", need_lib(lambda: _new_entry(win)), "<Ctrl>n")
    act("edit", need_lib(lambda: _edit(win)), "<Ctrl>e")
    act("paste-bibtex", need_lib(lambda: _paste_bibtex(win)), "<Ctrl><Shift>v")
    act("add-from-clipboard", need_lib(lambda: _add_from_clipboard(win)), "<Ctrl><Shift>l")
    act("delete", need_lib(lambda: _delete(win)), "<Ctrl>Delete")
    act("generate-keys", need_lib(lambda: _generate_keys(win)), "<Ctrl>k")
    act("copy-key", need_lib(lambda: _copy(win, "key")), "<Ctrl><Shift>c")
    act("copy-cite", need_lib(lambda: _copy(win, "cite")))
    act("copy-bibtex", need_lib(lambda: _copy(win, "bibtex")), "<Ctrl><Alt>c")
    act("new-group", need_lib(lambda: _new_group(win)))
    act("add-to-group", need_lib(lambda p: _add_to_group(win, p.get_string(), win.selected_keys())), param="s")
    act("remove-from-group", need_lib(lambda: _remove_from_group(win)))
    act("rename-group", need_lib(lambda p: _rename_group(win, p.get_string())), param="s")
    act("delete-group", need_lib(lambda p: _delete_group(win, p.get_string())), param="s")
    act("new-smart-group", need_lib(lambda: _edit_smart_group(win, None)))
    act("edit-smart-group", need_lib(lambda p: _edit_smart_group(win, p.get_string())), param="s")
    act("delete-smart-group", need_lib(lambda p: _delete_group(win, p.get_string(), smart=True)), param="s")
    act("attach-file", need_lib(lambda: _attach_dialog(win)), "<Ctrl><Shift>a")
    act("autofile", need_lib(lambda: _autofile_selected(win)), "<Ctrl><Shift>k")
    _list_menu(win)
    _list_cells(win)
    _group_menu(win)


def _new_entry(win):
    if win.details.dirty():
        win.toast("Save or cancel the entry being edited first")
        return
    win.details.edit(None)


def _edit(win):
    e = win.details.current()
    if e is not None and win.details.editor is None and not win.refuse_pending([e]):
        win.details.edit(e)


def _paste_bibtex(win):
    view = Gtk.TextView(monospace=True, wrap_mode=Gtk.WrapMode.CHAR, top_margin=6, left_margin=6)
    sw = Gtk.ScrolledWindow(child=view, min_content_height=220, min_content_width=520)
    gen = Gtk.CheckButton(label="Generate cite keys with the format in Preferences", active=True)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    box.append(sw)
    box.append(gen)
    d = Adw.AlertDialog(heading="New Entries from BibTeX", body="Paste one or more BibTeX entries.")
    d.set_extra_child(box)
    d.add_response("cancel", "Cancel")
    d.add_response("add", "Add")
    d.set_response_appearance("add", Adw.ResponseAppearance.SUGGESTED)

    def got_text(c, res):
        try:
            t = c.read_text_finish(res)
        except GLib.Error:
            t = None
        if t and "@" in t:
            view.get_buffer().set_text(t)
    win.get_display().get_clipboard().read_text_async(None, got_text)

    def resp(dlg, r):
        if r == "add":
            _add_bibtex(win, view.get_buffer().get_property("text"), gen.get_active())
    d.connect("response", resp)
    d.present(win)


def _add_bibtex(win, text: str, generate: bool = True) -> None:
    """Add the BibTeX entries in text (to the static group shown, if one is)."""
    try:
        got = import_bibtex(text)
    except LibraryError as e:
        _err(win, e, "Nothing added")
        return
    keys: List[str] = []

    def build():
        keys.clear()
        ch = win.lib.change()
        for typ, key, fields in got:
            keep = key if (not generate and key and key.lower() not in win.lib.by_key) else ""
            keys.append(ch.add(typ, fields, keep))
        if win.group[0] == "static":
            ch.add_to_group(win.group[1], keys)
        return ch
    if commit(win, build):
        win.refresh(keys)
        win.toast(f"Added {', '.join(keys)}")


def _add_from_clipboard(win):
    """Ctrl+Shift+L: the BibTeX in the clipboard, added at once as new entries."""
    if win.details.dirty():
        win.toast("Save or cancel the entry being edited first")
        return

    def got_text(c, res):
        try:
            t = c.read_text_finish(res)
        except GLib.Error:
            t = None
        if not t or "@" not in t:
            win.toast("The clipboard holds no BibTeX entry")
            return
        _add_bibtex(win, t)
    win.get_display().get_clipboard().read_text_async(None, got_text)


def _delete(win):
    es = win.selected()
    if not es or win.details.dirty() or win.refuse_pending(es):
        return
    if win.group[0] == "static":
        # in a static group, as in BibDesk: Delete takes the entries out of the group
        # (no question: Undo puts them back), and never deletes them from the library
        _remove_from_group(win)
        return
    files = [p for e in es for p in e.file_paths() if os.path.exists(p)]
    d = Adw.AlertDialog(heading=f"Delete {len(es)} entr{'y' if len(es) == 1 else 'ies'}?",
                        body=", ".join(e.key for e in es[:8]) + ("…" if len(es) > 8 else ""))
    trash_cb = None
    if files:
        trash_cb = Gtk.CheckButton(label=f"Also move {len(files)} linked file{'s' if len(files) > 1 else ''} "
                                         "to the trash")
        d.set_extra_child(trash_cb)
    d.add_response("cancel", "Cancel")
    d.add_response("delete", "Delete")
    d.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

    def resp(dlg, r):
        if r != "delete":
            return
        keys = [e.key for e in es]

        def build():
            ch = win.lib.change()
            for k in keys:
                for e in win.lib.by_key.get(k.lower(), []):
                    ch.delete(e)
            if trash_cb is not None and trash_cb.get_active():
                ch.trash_after = list(files)
            return ch
        if commit(win, build):
            win.refresh()
            win.toast(f"Deleted {len(keys)} entr{'y' if len(keys) == 1 else 'ies'}")
    d.connect("response", resp)
    d.present(win)


def _generate_keys(win):
    es = win.selected()
    if not es or win.refuse_pending(es):
        return
    done: Dict[str, str] = {}

    def build():
        done.clear()
        ch = win.lib.change()
        taken = set(win.lib.by_key)
        for e0 in es:
            e = win.lib.entry(e0.key)
            if e is None:
                continue
            key = win.lib.generate_key(e.type, e.fields, e.key)
            if key == e.key:
                continue
            if key.lower() in taken:  # given to another entry in this run: take the next letter
                while key.lower() in taken:
                    key = key + "a" if not key[-1].isalpha() else key[:-1] + chr(ord(key[-1]) + 1)
            ch.set_key(e, key)
            taken.add(key.lower())
            done[e.key] = key
        return ch
    if commit(win, build):
        if done:
            win.refresh(list(done.values()))
            win.toast("New cite keys: " + ", ".join(f"{a} → {b}" for a, b in list(done.items())[:4]))
        else:
            win.toast("The cite keys already follow the format")


def _copy(win, what: str):
    es = win.selected()
    if not es:
        return
    if what == "key":
        text = ",".join(e.key for e in es)
    elif what == "cite":
        text = "\\cite{" + ",".join(e.key for e in es) + "}"
    else:
        text = "\n\n".join(e.item.text(win.lib.snap.text) for e in es) + "\n"
    win.get_display().get_clipboard().set(text)
    win.toast("Copied" + (f" {text}" if len(text) < 60 else ""))


def _ask_name(win, heading: str, initial: str, action: str, done: Callable[[str], None]):
    row = Adw.EntryRow(title="Name", text=initial)
    lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    lb.add_css_class("boxed-list")
    lb.append(row)
    d = Adw.AlertDialog(heading=heading)
    d.set_extra_child(lb)
    d.add_response("cancel", "Cancel")
    d.add_response("ok", action)
    d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
    fired = []

    def fire():
        if not fired:
            fired.append(1)
            done(row.get_text())

    def activated(*_):
        d.close()
        fire()
    row.connect("entry-activated", activated)
    d.connect("response", lambda dlg, r: fire() if r == "ok" else None)
    d.present(win)


def _new_group(win):
    if win.refuse_pending(win.selected()):
        return
    keys = win.selected_keys()

    def done(name):
        name = name.strip()
        if not name:
            return

        def build():
            ch = win.lib.change()
            ch.new_group(name)
            if keys:
                ch.add_to_group(name, keys)
            return ch
        if commit(win, build):
            win.refresh(keys)
            win.toast(f"New group {name}" + (f" with {len(keys)} entries" if keys else ""))
    _ask_name(win, "New Static Group", "", "Create", done)


def _add_to_group(win, name: str, keys: List[str]):
    if not keys or win.refuse_pending(e for e in win.selected() if e.key in keys):
        return
    g = win.lib.static_group(name)
    if g and all(k in g.keys for k in keys):
        win.toast(f"Already in {name}")
        return

    def build():
        ch = win.lib.change()
        ch.add_to_group(name, keys)
        return ch
    if commit(win, build):
        win.refresh_groups()
        win.toast(f"Added {len(keys)} to {name}")


def _remove_from_group(win):
    kind, name = win.group
    if win.refuse_pending(win.selected()):
        return
    keys = win.selected_keys()
    if kind != "static" or not keys:
        win.toast("Select entries in a static group to remove them from it")
        return

    def build():
        ch = win.lib.change()
        ch.remove_from_group(name, keys)
        return ch
    if commit(win, build):
        win.refresh_groups()
        win.toast(f"Removed {len(keys)} from {name}")


def _rename_group(win, old: str):
    def done(new):
        new = new.strip()
        if not new or new == old:
            return

        def build():
            ch = win.lib.change()
            ch.rename_group(old, new)
            return ch
        if commit(win, build):
            if win.group == ("static", old):
                win.group = ("static", new)
            win.refresh(win.selected_keys())
            win.toast(f"Renamed {old} to {new}")
    _ask_name(win, "Rename Group", old, "Rename", done)


def _edit_smart_group(win, name: Optional[str]):
    """The smart group editor, for a new group (name None) or the group named."""
    from .smartgroup import SmartGroupDialog
    g = None
    if name is not None:
        g = next((g for g in win.lib.smart if g.name == name), None)
        if g is None:
            return

    def done(old, new) -> bool:
        def build():
            ch = win.lib.change()
            ch.set_smart_group(old, new)
            return ch
        if not commit(win, build):
            return False
        if old is None or win.group == ("smart", old):
            win.group = ("smart", new.name)  # the new group shown, or the one edited kept shown
        win.refresh(win.selected_keys())
        win.toast(f"New smart group {new.name}" if old is None else f"Saved {new.name}")
        return True
    SmartGroupDialog(win, g, done).present(win)


def _delete_group(win, name: str, smart: bool = False):
    d = Adw.AlertDialog(heading=f"Delete the {'smart ' if smart else ''}group {name}?",
                        body="Its entries stay in the library.")
    d.add_response("cancel", "Cancel")
    d.add_response("delete", "Delete")
    d.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

    def resp(dlg, r):
        if r != "delete":
            return

        def build():
            ch = win.lib.change()
            if smart:
                ch.delete_smart_group(name)
            else:
                ch.delete_group(name)
            return ch
        if commit(win, build):
            win.refresh()
            win.toast(f"Deleted the group {name}")
    d.connect("response", resp)
    d.present(win)


# ---------------------------------------------------------------- menus and drag and drop

def _entry_menu(win) -> Gio.Menu:
    m = Gio.Menu()
    s = Gio.Menu()
    s.append("Edit", "win.edit")
    s.append("Generate Cite Key", "win.generate-keys")
    m.append_section(None, s)
    s = Gio.Menu()
    s.append("Copy Cite Key", "win.copy-key")
    s.append("Copy \\cite{…}", "win.copy-cite")
    s.append("Copy BibTeX", "win.copy-bibtex")
    m.append_section(None, s)
    s = Gio.Menu()
    s.append("Open Linked File", "win.open-linked")
    s.append("Attach File…", "win.attach-file")
    s.append("AutoFile Linked Files", "win.autofile")
    m.append_section(None, s)
    s = Gio.Menu()
    if win.lib and win.lib.static:
        sub = Gio.Menu()
        for g in win.lib.static:
            item = Gio.MenuItem.new(g.name.replace("_", "__"), None)
            item.set_action_and_target_value("win.add-to-group", GLib.Variant.new_string(g.name))
            sub.append_item(item)
        s.append_submenu("Add to Group", sub)
    if win.group[0] == "static":
        s.append(f"Remove from “{win.group[1].replace('_', '__')}”", "win.remove-from-group")
    s.append("New Group with Selection…", "win.new-group")
    m.append_section(None, s)
    if win.group[0] != "static":  # in a static group, Delete removes from the group (above)
        s = Gio.Menu()
        s.append("Delete…", "win.delete")
        m.append_section(None, s)
    return m


def _popup(parent: Gtk.Widget, model: Gio.Menu, x: float, y: float):
    pop = Gtk.PopoverMenu.new_from_model(model)
    pop.set_parent(parent)
    pop.set_has_arrow(False)
    r = Gdk.Rectangle()
    r.x, r.y, r.width, r.height = int(x), int(y), 1, 1
    pop.set_pointing_to(r)
    pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
    pop.popup()


def _list_menu(win):
    click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)

    def pressed(g, n, x, y):
        w = win.columns.pick(x, y, Gtk.PickFlags.DEFAULT)
        pos = _row_position(w)
        if pos is not None and pos < win.sorted.get_n_items() and not win.selection.is_selected(pos):
            win.selection.select_item(pos, True)
        _popup(win.columns, _entry_menu(win), x, y)
    click.connect("pressed", pressed)
    win.columns.add_controller(click)


def _row_position(w) -> Optional[int]:
    while w is not None:
        li = getattr(w, "_bdl_item", None)
        if li is not None:
            return li.get_position()
        w = w.get_parent()
    return None


def _list_cells(win):
    """Cells know their row (for the context menu) and can be dragged to a group."""
    for col in list(win.columns.get_columns()):
        fac = col.get_factory()

        def setup(f, li):
            child = li.get_child()
            child._bdl_item = li
            src = Gtk.DragSource(actions=Gdk.DragAction.COPY)

            def prepare(s, x, y):
                pos = li.get_position()
                if pos < win.sorted.get_n_items() and not win.selection.is_selected(pos):
                    win.selection.select_item(pos, True)
                keys = win.selected_keys()
                return Gdk.ContentProvider.new_for_value("bibdesk-keys:" + "\n".join(keys))
            src.connect("prepare", prepare)
            child.add_controller(src)
        fac.connect("setup", setup)


def group_drop_target(win, row):
    tgt = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.COPY)

    def drop(t, value, x, y):
        row.remove_css_class("dropping")
        if not isinstance(value, str) or not value.startswith("bibdesk-keys:"):
            return False
        keys = [k for k in value[len("bibdesk-keys:"):].split("\n") if k]
        GLib.idle_add(lambda: _add_to_group(win, row.name, keys) and False)
        return True

    def enter(*a):
        row.add_css_class("dropping")
        return Gdk.DragAction.COPY
    tgt.connect("drop", drop)
    tgt.connect("enter", enter)
    tgt.connect("leave", lambda *a: row.remove_css_class("dropping"))
    row.add_controller(tgt)


def _group_menu(win):
    click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)

    def pressed(g, n, x, y):
        row = win.groups.get_row_at_y(int(y))
        m = Gio.Menu()
        kind = getattr(row, "kind", "") if row is not None else ""
        items = {"static": (("Rename…", "win.rename-group"), ("Delete Group…", "win.delete-group")),
                 "smart": (("Edit Smart Group…", "win.edit-smart-group"),
                           ("Delete Group…", "win.delete-smart-group"))}.get(kind, ())
        if items:
            sec = Gio.Menu()
            for label, action in items:
                item = Gio.MenuItem.new(label, None)
                item.set_action_and_target_value(action, GLib.Variant.new_string(row.name))
                sec.append_item(item)
            m.append_section(None, sec)
        sec = Gio.Menu()
        sec.append("New Static Group…", "win.new-group")
        sec.append("New Smart Group…", "win.new-smart-group")
        m.append_section(None, sec)
        _popup(win.groups, m, x, y)
    click.connect("pressed", pressed)
    win.groups.add_controller(click)

    # a double click on a smart group edits it, as in BibDesk
    dbl = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)

    def double(g, n, x, y):
        row = win.groups.get_row_at_y(int(y))
        if n == 2 and row is not None and getattr(row, "kind", "") == "smart":
            win.activate_action("win.edit-smart-group", GLib.Variant.new_string(row.name))
    dbl.connect("pressed", double)
    win.groups.add_controller(dbl)


# ---------------------------------------------------------------- files (filing.py)

def file_row_menu(win, row, e, f):
    from .filing import file_row_menu as m
    m(win, row, e, f)


def _attach_dialog(win):
    from .filing import attach_dialog
    attach_dialog(win)


def _autofile_selected(win):
    from .filing import autofile_selected
    autofile_selected(win)
