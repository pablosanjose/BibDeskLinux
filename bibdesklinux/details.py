"""The side pane, as BibDesk's: the selected entry's linked files (a PDF as a preview
of its pages) and web links; the entry's record, edited, after a double-click or Edit."""
from __future__ import annotations

import os
from typing import List, Optional

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from .library import Entry


def _label(text: str, css: str = "", markup: bool = False) -> Gtk.Label:
    lab = Gtk.Label(xalign=0, wrap=True, selectable=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                    css_classes=css.split())
    if markup:
        lab.set_markup(text)
    else:
        lab.set_text(text)
    return lab


def reference(e: Entry) -> str:
    """The entry's reference as Pango markup: "Phys. Rev. B, <b>112</b>, 22343 (2021)"."""
    vol, pages = e.value("volume"), e.value("pages").replace("--", "–")
    parts = [GLibEscape(e.container), vol and f"<b>{GLibEscape(vol)}</b>", GLibEscape(pages)]
    s = ", ".join(p for p in parts if p)
    if e.year:
        s = f"{s} ({GLibEscape(e.year)})" if s else GLibEscape(e.year)
    return s


def citation(e: Entry) -> str:
    """The entry's reference as plain text, without the title:
    "P. San-Jose, E. Prada. Phys. Rev. Lett. 201, 2334 (2014)."."""
    import unicodedata
    vol, pages = e.value("volume"), e.value("pages").replace("--", "–")
    ref = " ".join(p for p in (e.container, vol) if p)
    ref = ", ".join(p for p in (ref, pages) if p)
    if e.year:
        ref = f"{ref} ({e.year})" if ref else f"({e.year})"
    parts = [", ".join(p.initials() for p in e.people), ref]
    text = " ".join(p if p.endswith(".") else p + "." for p in parts if p)
    return unicodedata.normalize("NFC", text)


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
        self._copy_on_right_click(self.heading, lambda e: e.key)
        bar.append(self.heading)
        self.attach_button = Gtk.Button(icon_name="mail-attachment-symbolic", action_name="win.attach-file",
                                        tooltip_text="Attach a file (Ctrl+Shift+A), or drop files on this pane")
        self.attach_button.add_css_class("flat")
        bar.append(self.attach_button)
        self.edit_button = Gtk.Button(label="Edit", tooltip_text="Edit the entry (Ctrl+E)",
                                      action_name="win.edit")
        bar.append(self.edit_button)
        self.bar = bar
        # the top row: the entry's key and buttons, or the editor's Cancel and Save
        self.top = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.top.add_named(bar, "view")
        self.edit_bar = Gtk.Box(margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        self.top.add_named(self.edit_bar, "edit")
        self.append(self.top)
        self.append(Gtk.Separator())
        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.add_css_class("details-scroll")
        self.append(self.scroll)
        self._drop_target()

    def _drop_target(self):
        """Files dropped anywhere on the pane are linked to the entry (and AutoFiled,
        as the preference says)."""
        tgt = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)

        def accept(t, drop):
            e = self.current()
            return e is not None and self.editor is None and not e.pending

        def dropped(t, value, x, y):
            e = self.current()
            if e is None or self.editor is not None:
                return False
            paths = [f.get_path() for f in value.get_files() if f.get_path()]
            if not paths:
                return False
            from .filing import attach
            key = e.key
            GLib.idle_add(lambda: attach(self.win, key, paths) and False)
            return True
        tgt.connect("accept", accept)
        tgt.connect("drop", dropped)
        self.scroll.add_controller(tgt)

    def _copy_on_right_click(self, widget: Gtk.Widget, text) -> None:
        """A right click on the widget copies text(entry) of the entry shown (instead of
        a label's own menu)."""
        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY, propagation_phase=Gtk.PropagationPhase.CAPTURE)

        def pressed(g, n, x, y):
            e = self.current()
            if e is None or self.editor is not None:
                return
            g.set_state(Gtk.EventSequenceState.CLAIMED)
            t = text(e)
            self.win.get_display().get_clipboard().set(t)
            self.win.toast("Copied " + (t if len(t) < 70 else t[:67] + "…"))
        click.connect("pressed", pressed)
        widget.add_controller(click)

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
        self._edit_bar(None)
        if len(entries) != 1:
            self.heading.set_text("" if not entries else f"{len(entries)} entries selected")
            self.heading.set_tooltip_text(None)
            self.edit_button.set_sensitive(False)
            self.attach_button.set_visible(False)
            page = Adw.StatusPage(icon_name="accessories-dictionary-symbolic",
                                  title="" if entries else "No Entry Selected",
                                  description=(f"{len(entries)} entries selected. Drag them to a static group, "
                                               "or use the context menu." if entries else ""))
            page.add_css_class("compact")
            self.scroll.set_child(page)
            return
        e = entries[0]
        self.heading.set_text(e.key)
        self.heading.set_tooltip_text(f"{e.key}  ·  @{e.type}")
        self.edit_button.set_sensitive(True)
        self.attach_button.set_visible(True)
        self.scroll.set_child(self._view(e))
        # natural height, not minimum: the preview's pages may shrink to nothing
        self.scroll.get_child().set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)

    def _focus_out(self) -> None:
        """Move the focus to the list before the pane's content is replaced (else GTK
        hands it to the first label of the new content, which then shows selected)."""
        f = self.win.get_focus()
        if f is None or f.is_ancestor(self.scroll) or f.is_ancestor(self.top):
            self.win.columns.grab_focus()

    def edit(self, entry: Optional[Entry], new_type: Optional[str] = None) -> None:
        from .editing import Editor
        self.win.show_details(True)  # the editor is in the pane: bring it back if hidden
        self.editor = Editor(self.win, entry, new_type)
        self.scroll.set_child(self.editor)
        self._edit_bar(self.editor.bar)
        self.editor.focus_first()

    def _edit_bar(self, bar: Optional[Gtk.Widget]) -> None:
        """Show the editor's buttons in the top row (bar), or the entry's (None)."""
        while (w := self.edit_bar.get_first_child()) is not None:
            self.edit_bar.remove(w)
        if bar is not None:
            bar.set_hexpand(True)
            self.edit_bar.append(bar)
        self.top.set_visible_child_name("edit" if bar is not None else "view")

    def end_edit(self, keys: Optional[List[str]] = None) -> None:
        self.editor = None
        if keys:
            self.win.select_keys(keys)
        else:
            self.show(self.win.selected())

    # the view
    def _view(self, e: Entry) -> Gtk.Widget:
        from .pdfpreview import Preview, is_pdf
        lib = e.lib
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_start=12, margin_end=12,
                      margin_top=12, margin_bottom=20)
        # the basic record: title, authors, reference
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        head.append(_label(e.title or "(no title)", "entry-title"))
        if e.people:
            role = "" if e.has("author") else "Edited by "
            head.append(_label(role + ", ".join(p.display() for p in e.people), "entry-authors"))
        ref = reference(e)
        if ref:
            head.append(_label(ref, "dim-label", markup=True))
        head.set_tooltip_text("Right-click to copy the reference")
        self._copy_on_right_click(head, citation)
        box.append(head)
        if e.keywords:
            chips = Adw.WrapBox(child_spacing=6, line_spacing=6)
            for k in e.keywords:
                chips.append(Gtk.Label(label=k, css_classes=["chip", "keyword-chip"]))
            box.append(chips)
        for f in e.files:
            p = f.path(lib.dir)
            ok = bool(p and os.path.exists(p))
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            if ok and is_pdf(p):
                card.append(Preview(p, self.win.open_path))
            lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            lb.add_css_class("boxed-list")
            row = Adw.ActionRow(title=GLibEscape(os.path.basename(f.relative_path or "(unreadable link)")),
                                subtitle=GLibEscape(os.path.dirname(f.relative_path or "")
                                                    + ("" if ok else "  —  missing on this computer")))
            row.add_prefix(Gtk.Image.new_from_icon_name("x-office-document-symbolic" if ok
                                                        else "dialog-warning-symbolic"))
            if ok:
                row.set_activatable(True)
                row.set_tooltip_text("Open")
                row.connect("activated", lambda r, p=p: self.win.open_path(p))
                b = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Show in Files",
                               valign=Gtk.Align.CENTER)
                b.add_css_class("flat")
                b.connect("clicked", lambda b, p=p: self._reveal(p))
                row.add_suffix(b)
            self._file_menu(row, e, f)
            lb.append(row)
            card.append(lb)
            box.append(card)
        if e.urls:
            lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            lb.add_css_class("boxed-list")
            for u in e.urls:
                row = Adw.ActionRow(title=GLibEscape(u), activatable=True, title_lines=1, tooltip_text=u)
                row.add_prefix(Gtk.Image.new_from_icon_name("web-browser-symbolic"))
                row.connect("activated", lambda r, u=u: self.win.open_uri(u))
                lb.append(row)
            box.append(lb)
        if not e.files and not e.urls:
            box.append(Gtk.Label(label="No linked files or web links.\nDrop a file here to attach it.",
                                 justify=Gtk.Justification.CENTER, margin_top=24,
                                 css_classes=["dim-label"]))
        return box

    def _reveal(self, path: str):
        from gi.repository import Gio
        Gtk.FileLauncher(file=Gio.File.new_for_path(path)).open_containing_folder(self.win, None, None)

    def _file_menu(self, row, e, f):
        from .editing import file_row_menu
        file_row_menu(self.win, row, e, f)


def GLibEscape(s: str) -> str:
    import unicodedata
    from gi.repository import GLib
    return GLib.markup_escape_text(unicodedata.normalize("NFC", s))
