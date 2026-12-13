"""The application: one window per library."""
from __future__ import annotations

import os
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, __version__  # noqa: E402
from .settings import Settings  # noqa: E402

CSS = """
.entry-title { font-size: 1.25em; font-weight: bold; }
.key-label { font-family: monospace; }
.chip { padding: 2px 10px; border-radius: 999px; background: alpha(@accent_bg_color, 0.15); }
.chip button { min-height: 0; min-width: 0; padding: 0; margin-left: 4px; }
.missing { color: @error_color; }
.sidebar-heading { font-weight: bold; font-size: 0.85em; opacity: 0.6; margin-top: 12px; }
.count { opacity: 0.55; font-size: 0.9em; font-feature-settings: "tnum"; }
.field-name { font-family: monospace; opacity: 0.75; }
row.dropping { background: alpha(@accent_bg_color, 0.3); }
"""


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.settings = Settings()
        self.screenshot = None
        GLib.set_application_name("BibDesk Linux")
        self.add_main_option("screenshot", 0, GLib.OptionFlags.NONE, GLib.OptionArg.FILENAME,
                             "Render the window to a PNG file and quit (for testing)", "FILE")

    def do_handle_local_options(self, options):
        v = options.lookup_value("screenshot", GLib.VariantType.new("ay"))
        if v is not None:
            self.screenshot = bytes(v.get_bytestring()).decode()
        return -1

    def do_startup(self):
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        for name, cb, accel in (("quit", lambda *a: self.quit(), "<Ctrl>q"),
                                ("about", self.on_about, None),
                                ("new-window", lambda *a: self.new_window(None), "<Ctrl><Shift>n")):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)
            if accel:
                self.set_accels_for_action(f"app.{name}", [accel])

    def do_activate(self):
        recent = [p for p in self.settings["recent"] if os.path.isfile(p)]
        self.new_window(recent[0] if recent else None)

    def do_open(self, files, n, hint):
        for f in files:
            self.new_window(f.get_path())

    def new_window(self, path):
        from .window import Window
        win = Window(self, path)
        win.present()
        return win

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
