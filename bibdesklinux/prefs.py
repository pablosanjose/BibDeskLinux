"""Preferences: BibDesk's cite key and AutoFile formats, and safety."""
from __future__ import annotations

import os

from gi.repository import Adw, Gio, GLib, Gtk

from . import formats

CITE_CLEAN = ["None", "Remove braces", "Remove TeX"]
FILE_CLEAN = ["None", "Remove braces", "Remove TeX", "Remove TeX and characters invalid on Windows",
              "Remove TeX, invalid characters and accents (ASCII)"]
HELP = ("%a1 first author's last name · %A1 with initial · %y %Y year · %m month · %t title · "
        "%T2 two title words · %c{Journal}0 journal acronym · %f{Field} a field · %k keywords · "
        "%u0 unique letter only if needed · %n2 two unique digits · %e extension")


class Preferences(Adw.PreferencesDialog):
    def __init__(self, win):
        super().__init__(title="Preferences", search_enabled=False)
        self.win, self.s = win, win.settings
        page = Adw.PreferencesPage(title="BibDesk", icon_name="accessories-dictionary-symbolic")
        self.add(page)
        page.add(self._launch_group())

        g = Adw.PreferencesGroup(title="Cite Keys",
                                 description="Copy the format from BibDesk › Settings › Cite Key, so keys made "
                                             "here match the Mac's. " + HELP)
        row = Adw.EntryRow(title="Format", text=self.s["citekey_format"], show_apply_button=True)
        row.connect("apply", lambda r: self._set("citekey_format", r.get_text()))
        g.add(row)
        combo = Adw.ComboRow(title="Clean", model=Gtk.StringList.new(CITE_CLEAN),
                             selected=int(self.s["citekey_clean"]))
        combo.connect("notify::selected", lambda r, *_: self._set("citekey_clean", r.get_selected()))
        g.add(combo)
        sw = Adw.SwitchRow(title="Lowercase", active=bool(self.s["citekey_lowercase"]))
        sw.connect("notify::active", lambda r, *_: self._set("citekey_lowercase", r.get_active()))
        g.add(sw)
        self.key_preview = Adw.ActionRow(title="Example", subtitle="", subtitle_selectable=True)
        g.add(self.key_preview)
        page.add(g)

        g = Adw.PreferencesGroup(title="AutoFile",
                                 description="Copy the format from BibDesk › Settings › AutoFile. Attached files "
                                             "are renamed with it and moved into the papers folder.")
        row = Adw.EntryRow(title="Format", text=self.s["file_format"], show_apply_button=True)
        row.connect("apply", lambda r: self._set("file_format", r.get_text()))
        g.add(row)
        combo = Adw.ComboRow(title="Clean", model=Gtk.StringList.new(FILE_CLEAN), selected=int(self.s["file_clean"]))
        combo.connect("notify::selected", lambda r, *_: self._set("file_clean", r.get_selected()))
        g.add(combo)
        sw = Adw.SwitchRow(title="Lowercase", active=bool(self.s["file_lowercase"]))
        sw.connect("notify::active", lambda r, *_: self._set("file_lowercase", r.get_active()))
        g.add(sw)
        row = Adw.EntryRow(title="Papers folder (empty: where most linked files are)",
                           text=self.s["papers_folder"], show_apply_button=True)
        row.connect("apply", lambda r: self._set("papers_folder", r.get_text().strip()))
        g.add(row)
        self.folder_now = Adw.ActionRow(title="Files go to", subtitle="", subtitle_selectable=True)
        g.add(self.folder_now)
        sw = Adw.SwitchRow(title="AutoFile attached files",
                           subtitle="Rename and move a file into the papers folder when it is attached",
                           active=bool(self.s["autofile"]))
        sw.connect("notify::active", lambda r, *_: self._set("autofile", r.get_active()))
        g.add(sw)
        self.file_preview = Adw.ActionRow(title="Example", subtitle="", subtitle_selectable=True)
        g.add(self.file_preview)
        page.add(g)

        g = Adw.PreferencesGroup(title="Safety and Defaults")
        sw = Adw.SwitchRow(title="Wait for Syncthing",
                           subtitle="Don't write while Syncthing is bringing the library's folder up to date",
                           active=bool(self.s["check_syncthing"]))
        sw.connect("notify::active", lambda r, *_: self._set("check_syncthing", r.get_active()))
        g.add(sw)
        types = ["article", "misc", "book", "inproceedings", "unpublished", "techreport", "phdthesis"]
        combo = Adw.ComboRow(title="Type of new entries", model=Gtk.StringList.new(types),
                             selected=types.index(self.s["default_type"]) if self.s["default_type"] in types else 0)
        combo.connect("notify::selected", lambda r, *_: self._set("default_type", types[r.get_selected()]))
        g.add(combo)
        from .settings import backups_dir
        g.add(Adw.ActionRow(title="Backups: the library before each change (the last 30)",
                            subtitle=str(backups_dir()).replace(os.path.expanduser("~"), "~"),
                            subtitle_selectable=True))
        page.add(g)
        self._preview()

    def _launch_group(self) -> Adw.PreferencesGroup:
        """The default library, and Application Launch, as BibDesk's: open the default
        library, or the last session. Other programs (scripts) find the library through
        the default_library setting."""
        g = Adw.PreferencesGroup(title="Default Library and Launch")
        self.launch_file_row = Adw.ActionRow(title="Default library", subtitle_selectable=True)
        choose = Gtk.Button(label="Choose…", valign=Gtk.Align.CENTER)
        choose.connect("clicked", lambda *_: self._choose_launch_file())
        self.launch_file_row.add_suffix(choose)
        g.add(self.launch_file_row)
        opening = Adw.ActionRow(title="At launch, open the default library")
        file_check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
        opening.add_prefix(file_check)
        opening.set_activatable_widget(file_check)
        g.add(opening)
        session = Adw.ActionRow(title="At launch, restore the last session",
                                subtitle="Reopen the libraries that were open when the app was closed")
        session_check = Gtk.CheckButton(group=file_check, valign=Gtk.Align.CENTER)
        session.add_prefix(session_check)
        session.set_activatable_widget(session_check)
        g.add(session)
        (file_check if self.s.get("launch") == "file" else session_check).set_active(True)
        self.file_check = file_check

        def toggled(check, *_):
            if not check.get_active():
                return
            if check is file_check and not self.s.get("default_library") and self.win.lib:
                self.s["default_library"] = self.win.lib.path  # the library open now, to start with
            self._set("launch", "file" if check is file_check else "session")
            self._show_launch_file()
        file_check.connect("toggled", toggled)
        session_check.connect("toggled", toggled)
        self._show_launch_file()
        return g

    def _show_launch_file(self):
        p = self.s.get("default_library") or ""
        if not p:
            self.launch_file_row.set_subtitle("No file chosen")
        else:
            missing = "" if os.path.isfile(p) else "  (not found)"
            self.launch_file_row.set_subtitle(GLib.markup_escape_text(
                p.replace(os.path.expanduser("~"), "~", 1) + missing))

    def _choose_launch_file(self):
        dlg = Gtk.FileDialog(title="Default Library")
        f = Gtk.FileFilter()
        f.set_name("BibTeX libraries")
        f.add_pattern("*.bib")
        filters = Gio.ListStore(item_type=Gtk.FileFilter)
        filters.append(f)
        dlg.set_filters(filters)
        cur = self.s.get("default_library") or (self.win.lib.path if self.win.lib else "")
        if cur:
            dlg.set_initial_folder(Gio.File.new_for_path(os.path.dirname(cur)))

        def done(d, res):
            try:
                gf = d.open_finish(res)
            except GLib.Error:
                return
            if gf and gf.get_path():
                self._set("default_library", os.path.realpath(gf.get_path()))
                self._show_launch_file()
        dlg.open(self.win, None, done)

    def _set(self, key, value):
        if key in ("citekey_format", "file_format"):
            kind = formats.CITE_KEY if key == "citekey_format" else formats.LOCAL_FILE
            try:
                formats.parse(value, formats.Source({}), kind)
                if kind == formats.CITE_KEY:
                    lit = value.replace("%%", "").replace("%", "")
                    if formats.INVALID_IN_KEY.search(lit):
                        raise formats.FormatError("the format has characters BibTeX doesn't allow in cite keys")
            except formats.FormatError as e:
                self.add_toast(Adw.Toast(title=str(e)))
                return
        self.s[key] = value
        self.s.save()
        self._preview()

    def _preview(self):
        lib = self.win.lib
        if lib is None:
            return
        self.folder_now.set_subtitle(str(lib.papers_folder()).replace(os.path.expanduser("~"), "~"))
        e = self.win.details.current() or (lib.entries[0] if lib.entries else None)
        if e is None:
            return
        try:
            key = lib.generate_key(e.type, e.fields, e.key)
            self.key_preview.set_subtitle(f"{e.key}  →  {key}" if key != e.key else f"{key}  (unchanged)")
        except Exception as ex:
            self.key_preview.set_subtitle(str(ex))
        try:
            src = (e.file_paths() or [os.path.join(lib.dir, "paper.pdf")])[0]
            name = lib.file_name(e.fields, e.key, src)
            self.file_preview.set_subtitle(f"{e.key}  →  {name}")
        except Exception as ex:
            self.file_preview.set_subtitle(str(ex))
