"""PDF previews for the details pane: the pages of a linked PDF, rendered to textures.

Two renderers, whichever is installed: Poppler (GObject introspection, on most
desktops) or pypdfium2 (a wheel with PDFium built in, bundled in the Flatpak,
whose GNOME runtime has no Poppler). Only the page shown is rendered."""
from __future__ import annotations

import os
from typing import Callable, Optional

from gi.repository import Gdk, Gio, GLib, Gtk

MAX_WIDTH = 1400       # device pixels


class _Poppler:
    def __init__(self, path: str):
        import cairo
        from gi.repository import Poppler
        self._cairo = cairo
        self.doc = Poppler.Document.new_from_file(Gio.File.new_for_path(path).get_uri(), None)
        self.n_pages = self.doc.get_n_pages()

    def render(self, i: int, width: int) -> Gdk.Texture:
        cairo = self._cairo
        page = self.doc.get_page(i)
        w, h = page.get_size()
        s = width / w
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, max(1, round(h * s)))
        ctx = cairo.Context(surf)
        ctx.set_source_rgb(1, 1, 1)
        ctx.paint()
        ctx.scale(s, s)
        page.render(ctx)
        surf.flush()
        return Gdk.MemoryTexture.new(surf.get_width(), surf.get_height(),
                                     Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                     GLib.Bytes.new(bytes(surf.get_data())), surf.get_stride())


class _Pdfium:
    def __init__(self, path: str):
        import pypdfium2
        self.doc = pypdfium2.PdfDocument(path)
        self.n_pages = len(self.doc)

    def render(self, i: int, width: int) -> Gdk.Texture:
        page = self.doc[i]
        w, _ = page.get_size()
        bm = page.render(scale=width / w, rev_byteorder=True)  # RGB(A) byte order
        fmt = Gdk.MemoryFormat.R8G8B8 if bm.n_channels == 3 else Gdk.MemoryFormat.R8G8B8A8
        return Gdk.MemoryTexture.new(bm.width, bm.height, fmt, GLib.Bytes.new(bytes(bm.buffer)), bm.stride)


def _backend() -> Optional[type]:
    try:
        import gi
        gi.require_version("Poppler", "0.18")
        from gi.repository import Poppler  # noqa: F401
        import cairo  # noqa: F401
        return _Poppler
    except (ImportError, ValueError):
        pass
    try:
        import pypdfium2  # noqa: F401
        return _Pdfium
    except ImportError:
        return None


BACKEND = _backend()


def is_pdf(path: str) -> bool:
    return path.lower().endswith(".pdf") and os.path.isfile(path)


class Preview(Gtk.Overlay):
    """One page of a PDF, with ‹ › buttons (shown on hover) to turn the pages.
    Double-click opens the file."""

    def __init__(self, path: str, open_path: Callable[[str], None]):
        super().__init__()
        self.path = path
        self.open_path = open_path
        self.doc = None
        self.page = 0
        self.add_css_class("pdf-preview")
        self.picture = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN)
        self.picture.add_css_class("pdf-page")
        self.set_child(self.picture)
        self.prev = self._nav("go-previous-symbolic", "Previous page", Gtk.Align.START, -1)
        self.next = self._nav("go-next-symbolic", "Next page", Gtk.Align.END, +1)
        self.counter = Gtk.Label(halign=Gtk.Align.CENTER, valign=Gtk.Align.END, margin_bottom=8,
                                 css_classes=["osd", "pdf-nav", "pdf-counter"])
        self.add_overlay(self.counter)
        for w in (self.prev, self.next, self.counter):
            w.set_visible(False)
        click = Gtk.GestureClick()
        click.connect("pressed", lambda g, n, x, y: n == 2 and self.open_path(self.path))
        self.picture.add_controller(click)
        self.picture.set_tooltip_text(f"{os.path.basename(path)}\nDouble-click to open")
        if BACKEND is None:
            self.set_child(self._note("A PDF preview needs Poppler (gir1.2-poppler) or pypdfium2."))
        else:  # rendered once shown
            self._map = self.connect("map", self._first_map)

    def _nav(self, icon: str, tip: str, align: Gtk.Align, step: int) -> Gtk.Button:
        b = Gtk.Button(icon_name=icon, tooltip_text=tip, halign=align, valign=Gtk.Align.CENTER,
                       margin_start=6, margin_end=6, css_classes=["osd", "circular", "pdf-nav"])
        b.connect("clicked", lambda *_: self.show_page(self.page + step))
        self.add_overlay(b)
        return b

    def _note(self, text: str) -> Gtk.Label:
        return Gtk.Label(label=text, xalign=0, wrap=True, css_classes=["dim-label", "caption"])

    def _first_map(self, *_):
        self.disconnect(self._map)
        GLib.idle_add(self._open)

    def _open(self):
        try:
            self.doc = BACKEND(self.path)
        except Exception as e:  # a damaged or encrypted PDF: say so, nothing else
            self.set_child(self._note(f"No preview: {getattr(e, 'message', None) or e}"))
            return False
        if self.doc.n_pages == 0:
            self.set_child(self._note("No preview: the PDF has no pages."))
            return False
        self.show_page(0)
        return False

    def show_page(self, i: int):
        if self.doc is None or not 0 <= i < self.doc.n_pages:
            return
        try:
            tex = self.doc.render(i, self._width())
        except Exception:
            self.set_child(self._note(f"Page {i + 1} could not be rendered."))
            return
        self.page = i
        self.picture.set_paintable(tex)
        n = self.doc.n_pages
        many = n > 1
        self.prev.set_visible(many)
        self.next.set_visible(many)
        self.prev.set_sensitive(i > 0)
        self.next.set_sensitive(i < n - 1)
        self.counter.set_visible(many)
        self.counter.set_text(f"{i + 1} / {n}")

    def _width(self) -> int:
        # 1.5 times the shown width, so the page stays sharp when the pane is widened
        w = self.get_width() or 400
        return max(500, min(MAX_WIDTH, round(1.5 * w * self.get_scale_factor())))
