"""Linked files: attach, AutoFile (rename and move into the papers folder, as
BibDesk does), open, unlink.

A file is linked the way BibDesk links it: a bdsk-file-N field with the path
relative to the library's folder. Moving the file and writing the field are one
change: if the library can't be written, the file is moved back."""
from __future__ import annotations

import os
from typing import List, Optional, Tuple

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import links
from .library import Entry, LibraryError


def _next_number(fields) -> int:
    ns = [f.number for f in links.files(fields)]
    return max(ns) + 1 if ns else 1


def plan_attach(lib, e: Entry, src: str, autofile: bool) -> Tuple[Optional[str], str, str]:
    """(destination or None if the file stays where it is, field name, raw value)."""
    src = os.path.realpath(src)
    n = _next_number(e.fields)
    name = f"bdsk-file-{n}"
    if not autofile:
        return None, name, links.encode_file(links.relative_to(src, lib.path))
    folder = lib.papers_folder()
    try:
        rel_now = os.path.relpath(src, os.path.realpath(folder))
    except ValueError:
        rel_now = ""
    inside = rel_now and not rel_now.startswith("..")
    fname = lib.file_name(e.fields, e.key, src, current_rel=rel_now if inside else "")
    dst = os.path.join(folder, fname)
    if inside and os.path.realpath(dst) == src:
        return None, name, links.encode_file(links.relative_to(src, lib.path))
    return dst, name, links.encode_file(links.relative_to(dst, lib.path))


def attach(win, key: str, paths: List[str]):
    """Link files to an entry (AutoFiled if the preference says so)."""
    from .editing import commit
    lib = win.lib
    autofile = bool(win.settings.get("autofile", True))
    done: List[str] = []
    paths = [p for p in paths if os.path.isfile(p)]
    if not paths:
        win.toast("Only files can be attached")
        return

    def build():
        done.clear()
        e = lib.entry(key)
        if e is None:
            raise LibraryError(f"The entry {key} is no longer in the library")
        ch = lib.change()
        fields = list(e.fields)
        taken: List[str] = []
        for p in paths:
            if os.path.realpath(p) in {os.path.realpath(x) for x in e.file_paths()}:
                continue
            n = _next_number(fields)
            dst, _, raw = plan_attach(lib, _Shim(e, fields), p, autofile)
            if dst is not None:
                rel = os.path.relpath(dst, lib.papers_folder())
                if rel.lower() in taken:  # two files in one go: BibDesk's next unique name
                    dst2 = os.path.join(lib.papers_folder(), lib.file_name(fields, e.key, p, extra_taken=taken))
                    dst, raw = dst2, links.encode_file(links.relative_to(dst2, lib.path))
                    rel = os.path.relpath(dst, lib.papers_folder())
                taken.append(rel.lower())
                ch.copy_file(p, dst, move=True)
            name = f"bdsk-file-{n}"
            ch.set_raw(e, {name: raw})
            fields = ch.fields_of(e)
            done.append(os.path.basename(dst or p))
        return ch if done else None
    if commit(win, build):
        win.refresh([key])
        win.toast(("Filed " if autofile else "Linked ") + ", ".join(done))
    elif not done:
        win.toast("Already linked")


class _Shim:
    """An entry with fields being changed (for plan_attach)."""

    def __init__(self, e: Entry, fields):
        self.key, self.fields, self._e = e.key, fields, e

    def file_paths(self):
        return self._e.file_paths()


def autofile(win, keys: List[str], only: Optional[str] = None):
    """Rename and move linked files into the papers folder with BibDesk's names."""
    from .editing import commit
    lib = win.lib
    moved: List[Tuple[str, str]] = []
    missing: List[str] = []

    def build():
        moved.clear()
        missing.clear()
        ch = lib.change()
        folder = lib.papers_folder()
        taken: List[str] = []
        for key in keys:
            e = lib.entry(key)
            if e is None:
                continue
            for f in e.files:
                if only and f.field != only:
                    continue
                p = f.path(lib.dir)
                if not p or not os.path.exists(p):
                    missing.append(os.path.basename(f.relative_path or f.field))
                    continue
                try:
                    rel_now = os.path.relpath(os.path.realpath(p), os.path.realpath(folder))
                except ValueError:
                    rel_now = ""
                inside = rel_now and not rel_now.startswith("..")
                fname = lib.file_name(e.fields, e.key, p, current_rel=rel_now if inside else "", extra_taken=taken)
                dst = os.path.join(folder, fname)
                if os.path.realpath(dst) == os.path.realpath(p):
                    continue
                taken.append(fname.lower())
                ch.copy_file(p, dst, move=True)
                ch.set_raw(e, {f.field: links.encode_file(links.relative_to(dst, lib.path))})
                moved.append((os.path.basename(p), fname))
        return ch if moved else None
    if commit(win, build):
        win.refresh(keys)
        win.toast("Filed: " + ", ".join(f"{a} → {b}" for a, b in moved[:3]) + ("…" if len(moved) > 3 else ""))
    elif not moved:
        win.toast("Missing on this computer: " + ", ".join(missing[:3]) if missing
                  else "The linked files already have their AutoFile names")


def unlink(win, key: str, field: str, trash: bool):
    """Remove a linked file (renumbering the others, as BibDesk does); optionally
    move the file to the trash."""
    from .editing import commit
    lib = win.lib
    gone: List[str] = []

    def build():
        gone.clear()
        e = lib.entry(key)
        if e is None:
            raise LibraryError(f"The entry {key} is no longer in the library")
        fs = e.files
        keep = [f for f in fs if f.field != field]
        if len(keep) == len(fs):
            return None
        ch = lib.change()
        raws = {f.field: e.raw(f.field) for f in fs}
        changes = {f.field: None for f in fs}
        for i, f in enumerate(keep, 1):
            changes[f"bdsk-file-{i}"] = raws[f.field]
        ch.set_raw(e, changes)
        p = next((f.path(lib.dir) for f in fs if f.field == field), None)
        if trash and p and os.path.exists(p):
            ch.trash_after = [p]
            gone.append(p)
        return ch
    if commit(win, build):
        win.refresh([key])
        win.toast("Unlinked" + (" and moved to the trash" if gone else ""))


# ---------------------------------------------------------------- UI pieces

def attach_dialog(win, key: Optional[str] = None):
    e = win.lib.entry(key) if key else win.details.current()
    if e is None:
        win.toast("Select one entry to attach a file to")
        return
    dlg = Gtk.FileDialog(title=f"Attach a File to {e.key}")
    f = Gtk.FileFilter()
    f.set_name("PDF documents")
    f.add_mime_type("application/pdf")
    f.add_pattern("*.pdf")
    allf = Gtk.FileFilter()
    allf.set_name("All files")
    allf.add_pattern("*")
    filters = Gio.ListStore(item_type=Gtk.FileFilter)
    filters.append(f)
    filters.append(allf)
    dlg.set_filters(filters)
    dl = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
    if dl:
        dlg.set_initial_folder(Gio.File.new_for_path(dl))

    def done(d, res):
        try:
            files = d.open_multiple_finish(res)
        except GLib.Error:
            return
        paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
        attach(win, e.key, [p for p in paths if p])
    dlg.open_multiple(win, None, done)


def autofile_selected(win):
    keys = win.selected_keys()
    if keys:
        autofile(win, keys)


def file_buttons(win, box: Gtk.Box, e: Entry):
    row = Gtk.Box(spacing=8)
    b = Gtk.Button(label="Attach File…", tooltip_text="Link a file to the entry (or drop files on this pane)")
    b.connect("clicked", lambda *_: attach_dialog(win, e.key))
    row.append(b)
    if e.files:
        a = Gtk.Button(label="AutoFile", tooltip_text="Rename and move the linked files into the papers folder, "
                                                      "with the names set in Preferences")
        a.connect("clicked", lambda *_: autofile(win, [e.key]))
        row.append(a)
    box.append(row)
    _drop_files(win, box, e.key)


def _drop_files(win, widget: Gtk.Widget, key: str):
    tgt = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY | Gdk.DragAction.MOVE)

    def drop(t, value, x, y):
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        if paths:
            GLib.idle_add(lambda: attach(win, key, paths) and False)
        return True
    tgt.connect("drop", drop)
    widget.add_controller(tgt)


def file_row_menu(win, row: Adw.ActionRow, e: Entry, f: links.LinkedFile):
    p = f.path(win.lib.dir)
    ok = bool(p and os.path.exists(p))
    group = Gio.SimpleActionGroup()

    def add(name, cb):
        a = Gio.SimpleAction.new(name, None)
        a.connect("activate", lambda *_: cb())
        group.add_action(a)
    add("open", lambda: win.open_path(p))
    add("reveal", lambda: Gtk.FileLauncher(file=Gio.File.new_for_path(p)).open_containing_folder(win, None, None))
    add("autofile", lambda: autofile(win, [e.key], only=f.field))
    add("unlink", lambda: unlink(win, e.key, f.field, False))
    add("trash", lambda: unlink(win, e.key, f.field, True))
    row.insert_action_group("file", group)
    m = Gio.Menu()
    s = Gio.Menu()
    if ok:
        s.append("Open", "file.open")
        s.append("Show in Files", "file.reveal")
        s.append("AutoFile", "file.autofile")
    m.append_section(None, s)
    s = Gio.Menu()
    s.append("Remove Link", "file.unlink")
    if ok:
        s.append("Remove Link and Move File to Trash", "file.trash")
    m.append_section(None, s)
    btn = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=m, valign=Gtk.Align.CENTER,
                         tooltip_text="More")
    btn.add_css_class("flat")
    row.add_suffix(btn)
