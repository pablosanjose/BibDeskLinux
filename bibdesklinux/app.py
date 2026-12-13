"""The application: one window per library, and the scripting interface (dbus.py)
on its D-Bus connection. Started by D-Bus activation (--gapplication-service), it
opens no window, and quits about 30 s after the last call if none was opened."""
from __future__ import annotations

import os
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, __version__  # noqa: E402
from .settings import Settings, launch_paths  # noqa: E402

CSS = """
.entry-title { font-size: 1.25em; font-weight: bold; }
.key-label { font-family: monospace; }
.chip { padding: 2px 10px; border-radius: 999px; background: alpha(@accent_bg_color, 0.15); }
.keyword-chip { font-size: 0.9em; padding: 1px 9px; }
button.kw-suggestion { min-height: 0; padding: 2px 10px; border-radius: 999px; font-weight: normal; }
.chip button { min-height: 0; min-width: 0; padding: 0; margin-left: 4px; }
.missing { color: @error_color; }
.sidebar-heading { font-weight: bold; font-size: 0.85em; opacity: 0.6; }
.navigation-sidebar > row.sidebar-section { min-height: 24px; margin-top: 8px; padding-top: 0; padding-bottom: 0; }
.navigation-sidebar > row.group-item { min-height: 24px; padding-top: 0; padding-bottom: 0; margin-bottom: 0; }
.navigation-sidebar > row.group-item label { font-size: 0.92em; }
.navigation-sidebar > row.group-item image { -gtk-icon-size: 14px; }
.pdf-page { box-shadow: 0 1px 4px alpha(black, 0.35); background: white; }
.pdf-preview .pdf-nav { opacity: 0; transition: opacity 150ms ease-out; }
.pdf-preview:hover .pdf-nav { opacity: 1; }
.pdf-preview .pdf-nav:disabled { opacity: 0; }
.pdf-counter { padding: 2px 10px; border-radius: 999px; font-size: 0.85em; font-feature-settings: "tnum"; }
.count { opacity: 0.55; font-size: 0.9em; font-feature-settings: "tnum"; }
.field-name { font-family: monospace; opacity: 0.75; }
row.dropping { background: alpha(@accent_bg_color, 0.3); }
columnview.data-table > listview > row.odd:not(:selected) { background-image: image(alpha(@window_fg_color, 0.035)); }
.details-scroll:drop(active) { box-shadow: inset 0 0 0 2px @accent_color; }
.entry-authors { font-size: 0.95em; }
.pending-bar { background: alpha(@accent_bg_color, 0.18); padding: 6px 12px; }
.badges .count { opacity: 1; font-size: 0.78em; font-weight: bold; padding: 0 7px; min-width: 8px;
                 border-radius: 999px; color: white; background: mix(@window_bg_color, @window_fg_color, 0.5); }
.badges > row:selected .count { background: @accent_bg_color; color: @accent_fg_color; }
.navigation-sidebar > row.holds-selection:not(:selected) { background: alpha(@accent_bg_color, 0.16); }
.navigation-sidebar > row.holds-selection:not(:selected) label { font-weight: bold; }
.file-icon { -gtk-icon-size: 16px; }
"""


def _font_css(desc: str, family_only: bool = False) -> str:
    """A Pango font description as CSS declarations ("" when it is empty)."""
    if not desc:
        return ""
    from gi.repository import Pango
    d = Pango.FontDescription.from_string(desc)
    fields = d.get_set_fields()
    out = []
    if d.get_family():
        out.append('font-family: "%s";' % d.get_family().replace('"', ''))
    if not family_only:
        if fields & Pango.FontMask.SIZE and d.get_size():
            out.append(f"font-size: {d.get_size() / Pango.SCALE:g}{'px' if d.get_size_is_absolute() else 'pt'};")
        if fields & Pango.FontMask.WEIGHT:
            out.append(f"font-weight: {int(d.get_weight())};")
        if fields & Pango.FontMask.STYLE:
            out.append("font-style: %s;" % {Pango.Style.ITALIC: "italic", Pango.Style.OBLIQUE: "oblique"}
                       .get(d.get_style(), "normal"))
    return " ".join(out)


def appearance_css(s) -> str:
    """Preferences › Appearance: the fonts chosen for the panes and for cite keys."""
    rules = []
    for key, selector in (("font_groups", ".groups-pane"), ("font_list", "columnview.data-table"),
                          ("font_details", ".details-pane")):
        decl = _font_css(s.get(key) or "")
        if decl:
            rules.append(f"{selector} {{ {decl} }}")
    decl = _font_css(s.get("font_key") or "", family_only=True)
    if decl:
        rules.append(f".key-label {{ {decl} }}")
    return "\n".join(rules)
INACTIVITY = 30_000  # ms: a service started by D-Bus activation quits this long after its last call


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.settings = Settings()
        self.screenshot = None
        from .dbus import Scripting
        self.scripting = Scripting(self)
        GLib.set_application_name("BibDesk Linux")
        self.add_main_option("screenshot", 0, GLib.OptionFlags.NONE, GLib.OptionArg.FILENAME,
                             "Render the window to a PNG file and quit (for testing)", "FILE")

    def do_handle_local_options(self, options):
        v = options.lookup_value("screenshot", GLib.VariantType.new("ay"))
        if v is not None:
            self.screenshot = bytes(v.get_bytestring()).decode()
            # a test run: its own instance, not a window of the app already running
            self.set_flags(self.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)
        return -1

    def do_dbus_register(self, connection, object_path):
        if not Adw.Application.do_dbus_register(self, connection, object_path):
            return False
        self.scripting.register(connection, object_path)
        return True

    def do_dbus_unregister(self, connection, object_path):
        self.scripting.unregister(connection)
        Adw.Application.do_dbus_unregister(self, connection, object_path)

    def do_startup(self):
        Adw.Application.do_startup(self)
        if self.get_flags() & Gio.ApplicationFlags.IS_SERVICE:
            self.set_inactivity_timeout(INACTIVITY)
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.appearance = Gtk.CssProvider()  # after the one above: its fonts win
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self.appearance,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self.apply_appearance()
        for name, cb, accel in (("quit", lambda *a: self.close_all(), "<Ctrl>q"),
                                ("about", self.on_about, None),
                                ("new-window", lambda *a: self.new_window(None), "<Ctrl><Shift>n")):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)
            if accel:
                self.set_accels_for_action(f"app.{name}", [accel])

    def apply_appearance(self):
        """Fonts and group-count badges, as Preferences › Appearance says, in every window."""
        self.appearance.load_from_string(appearance_css(self.settings))
        for w in self.get_windows():
            if hasattr(w, "apply_appearance"):
                w.apply_appearance()

    def do_activate(self):
        for p in launch_paths(self.settings) or [None]:
            self.new_window(p)

    def do_open(self, files, n, hint):
        for f in files:
            self.new_window(f.get_path())

    def new_window(self, path):
        from .window import Window
        if path:
            win = self.window_for(path)
            if win is not None:  # already open: its window, as BibDesk does
                win.present()
                return win
        win = Window(self, path)
        win.present()
        return win

    def close_all(self):
        """Quit: each window closes as its close button does (it may ask first)."""
        for w in list(self.get_windows()):
            w.close()
            if w.get_visible():
                return  # it asked: the rest wait
        self.quit()  # (a service started by D-Bus would otherwise wait for its timeout)

    # ------------------------------------------------------------ documents (scripting)
    def window_for(self, path: str):
        real = os.path.realpath(os.path.expanduser(path))
        return next((w for w in self.get_windows() if getattr(w, "lib", None) is not None and w.lib.path == real),
                    None)

    def documents(self):
        out, seen = [], set()
        for w in self.get_windows():
            doc = getattr(w, "doc", None)
            if doc is not None and doc.path not in seen:
                seen.add(doc.path)
                out.append(doc)
        return out

    def document(self, path: str):
        w = self.window_for(path)
        return w.doc if w is not None else None

    def open_document(self, path: str):
        """The library's document, opened in a window if it isn't open."""
        from .library import Library, LibraryError
        from .scripting import ScriptError
        from .window import Window
        doc = self.document(path)
        if doc is not None:
            return doc
        real = os.path.realpath(os.path.expanduser(path))
        if not os.path.isfile(real):
            raise ScriptError("Failed", f"No library {path} (BibDesk Linux sees only files in your home folder)")
        try:
            lib = Library(real, self.settings)
        except LibraryError as e:
            raise ScriptError("Failed", str(e))
        win = Window(self, None, lib=lib)
        win.present()
        return win.doc

    def show(self, doc, ids):
        from .scripting import ScriptError
        win = self.window_for(doc.path)
        bad = [i for i in ids if doc.view(i) is None]
        if bad:
            raise ScriptError("NoSuchPublication", f"No publication {bad[0]} in {doc.lib.name}")
        win.show_ids(ids)

    def on_about(self, *a):
        about = Adw.AboutDialog(application_name="BibDesk Linux", application_icon=APP_ID,
                                version=__version__, developer_name="Pablo San-Jose",
                                license_type=Gtk.License.MIT_X11,
                                comments="View and edit BibDesk libraries on Linux, keeping them BibDesk's.",
                                website="https://github.com/pablosanjose/BibDeskLinux")
        about.present(self.get_active_window())


def main(argv=None) -> int:
    app = Application()
    return app.run(argv if argv is not None else sys.argv)
