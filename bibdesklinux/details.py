"""The details pane: the selected entry, shown (and, with Edit, edited)."""
from __future__ import annotations

import os
from typing import List, Optional

from gi.repository import Adw, Gtk, Pango

from .library import INTERNAL, Entry
from .tex import display

SHOWN_APART = {"title", "author", "editor", "abstract", "keywords", "date-added", "date-modified"}


def _label(text: str, css: Optional[str] = None, wrap: bool = True, select: bool = True) -> Gtk.Label:
    lab = Gtk.Label(label=text, xalign=0, wrap=wrap, selectable=select)
    lab.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if css:
        for c in css.split():
            lab.add_css_class(c)
    return lab


class Details(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        self.entries: List[Entry] = []
        self.editor = None  # editing.Editor while editing
        self.set_size_request(320, -1)
        bar = Gtk.Box(spacing=6, margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        self.heading = Gtk.Label(xalign=0, hexpand=True, ellipsize=3)
        self.heading.add_css_class("key-label")
        bar.append(self.heading)
        self.edit_button = Gtk.Button(label="Edit", tooltip_text="Edit the entry (Ctrl+E)",
                                      action_name="win.edit")
        bar.append(self.edit_button)
        self.bar = bar
        self.append(bar)
        self.append(Gtk.Separator())
        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.append(self.scroll)

    # state used by the window
    def dirty(self) -> bool:
        return bool(self.editor and self.editor.dirty())

    def save(self) -> bool:
        return self.editor.save() if self.editor else True

    def discard(self) -> None:
        if self.editor:
            self.editor.discard()

    def current(self) -> Optional[Entry]:
        return self.entries[0] if len(self.entries) == 1 else None

    def show(self, entries: List[Entry]) -> None:
        if self.editor is not None:
            if self.editor.entry is not None and entries and len(entries) == 1 \
                    and entries[0].key == self.editor.entry.key and not self.editor.dirty():
                self.editor = None
            elif self.editor.dirty():
                return  # keep the editor until saved or discarded
            else:
                self.editor = None
        self.entries = entries
        self._focus_out()
        if len(entries) != 1:
            self.heading.set_text("" if not entries else f"{len(entries)} entries selected")
            self.edit_button.set_sensitive(False)
            page = Adw.StatusPage(icon_name="accessories-dictionary-symbolic",
                                  title="" if entries else "No Entry Selected",
                                  description=(f"{len(entries)} entries selected. Drag them to a static group, "
                                               "or use the context menu." if entries else ""))
            page.add_css_class("compact")
            self.scroll.set_child(page)
            return
        e = entries[0]
        self.heading.set_text(f"{e.key}  ·  @{e.type}")
        self.edit_button.set_sensitive(True)
        self.scroll.set_child(self._view(e))

    def _focus_out(self) -> None:
        """Move the focus to the list before the pane's content is replaced (else GTK
        hands it to the first label of the new content, which then shows selected)."""
        f = self.win.get_focus()
        if f is None or f.is_ancestor(self.scroll) or f.is_ancestor(self.bar):
            self.win.columns.grab_focus()

    def edit(self, entry: Optional[Entry], new_type: Optional[str] = None) -> None:
        from .editing import Editor
        self.editor = Editor(self.win, entry, new_type)
        self.heading.set_text("New entry" if entry is None else f"Editing {entry.key}")
        self.edit_button.set_sensitive(False)
        self.scroll.set_child(self.editor)
        self.editor.focus_first()

    def end_edit(self, keys: Optional[List[str]] = None) -> None:
        self.editor = None
        if keys:
            self.win.select_keys(keys)
        else:
            self.show(self.win.selected())

    # the view
    def _view(self, e: Entry) -> Gtk.Widget:
        lib = e.lib
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_start=16, margin_end=16,
                      margin_top=14, margin_bottom=20)
        box.append(_label(e.title or "(no title)", "entry-title"))
        if e.people:
            ps = [p.display() for p in e.people]
            role = "" if e.has("author") else "Edited by "
            box.append(_label(role + ", ".join(ps)))
        where = ", ".join(x for x in (e.container, e.value("volume") and f"vol. {e.value('volume')}",
                                      e.value("pages") and f"p. {e.value('pages')}", e.year) if x)
        if where:
            box.append(_label(where, "dim-label"))

        # keywords
        if e.keywords:
            wrap = Adw.WrapBox(child_spacing=6, line_spacing=6)
            for k in e.keywords:
                chip = Gtk.Label(label=k)
                chip.add_css_class("chip")
                wrap.append(chip)
            box.append(wrap)
        groups = lib.groups_of(e)
        if groups:
            box.append(_label("Groups: " + ", ".join(groups), "dim-label caption"))

        # files and links
        files, urls = e.files, e.urls
        if files or urls:
            lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            lb.add_css_class("boxed-list")
            for f in files:
                p = f.path(lib.dir)
                ok = bool(p and os.path.exists(p))
                row = Adw.ActionRow(title=GLibEscape(os.path.basename(f.relative_path or "(unreadable link)")),
                                    subtitle=GLibEscape(os.path.dirname(f.relative_path or "")
                                                        + ("" if ok else "  —  missing on this computer")))
                row.add_prefix(Gtk.Image.new_from_icon_name("x-office-document-symbolic" if ok
                                                            else "dialog-warning-symbolic"))
                if ok:
                    row.set_activatable(True)
                    row.connect("activated", lambda r, p=p: self.win.open_path(p))
                    b = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Show in Files",
                                   valign=Gtk.Align.CENTER)
                    b.add_css_class("flat")
                    b.connect("clicked", lambda b, p=p: self._reveal(p))
                    row.add_suffix(b)
                self._file_menu(row, e, f)
                lb.append(row)
            for u in urls:
                row = Adw.ActionRow(title=GLibEscape(u), activatable=True, title_lines=1)
                row.add_prefix(Gtk.Image.new_from_icon_name("web-browser-symbolic"))
                row.connect("activated", lambda r, u=u: self.win.open_uri(u))
                lb.append(row)
            box.append(lb)
        self._file_actions(box, e)

        # fields
        grid = Gtk.Grid(column_spacing=12, row_spacing=6)
        r = 0
        for f in e.fields:
            low = f.name.lower()
            if low in SHOWN_APART or INTERNAL.fullmatch(low):
                continue
            name = _label(low, "field-name", wrap=False, select=False)
            name.set_valign(Gtk.Align.START)
            grid.attach(name, 0, r, 1, 1)
            val = display(lib.expand(f.raw))
            v = _label(val)
            v.set_hexpand(True)
            if low in ("doi",) and val:
                v.set_markup(f'<a href="https://doi.org/{GLibEscape(val)}">{GLibEscape(val)}</a>')
            elif low == "url" and val.startswith("http"):
                v.set_markup(f'<a href="{GLibEscape(val)}">{GLibEscape(val)}</a>')
            elif low == "eprint" and val:
                v.set_markup(f'<a href="https://arxiv.org/abs/{GLibEscape(val)}">{GLibEscape(val)}</a>')
            grid.attach(v, 1, r, 1, 1)
            r += 1
        if r:
            box.append(grid)

        abstract = e.value("abstract")
        if abstract:
            h = _label("Abstract", "heading", select=False)
            box.append(h)
            box.append(_label(abstract))
        dates = [x for x in (e.date_added and f"Added {e.date_added}",
                             e.date_modified and f"modified {e.date_modified}") if x]
        if dates:
            box.append(_label(", ".join(dates), "dim-label caption"))
        return box

    def _reveal(self, path: str):
        from gi.repository import Gio
        Gtk.FileLauncher(file=Gio.File.new_for_path(path)).open_containing_folder(self.win, None, None)

    def _file_menu(self, row, e, f):
        from .editing import file_row_menu
        file_row_menu(self.win, row, e, f)

    def _file_actions(self, box, e):
        from .editing import file_buttons
        file_buttons(self.win, box, e)


def GLibEscape(s: str) -> str:
    import unicodedata
    from gi.repository import GLib
    return GLib.markup_escape_text(unicodedata.normalize("NFC", s))
