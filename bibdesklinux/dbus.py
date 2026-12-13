"""The scripting interface on the session bus: a thin layer over scripting.Document.

    bus name   io.github.pablosanjose.BibDeskLinux (the app's id, owned by GApplication)
    object     /io/github/pablosanjose/BibDeskLinux
    interface  io.github.pablosanjose.BibDeskLinux.Scripting
    errors     io.github.pablosanjose.BibDeskLinux.Error.<Name>

Calls are handled one at a time, in the order they arrive, on the main loop. An
Import of an arXiv page fetches the page in a thread: the window stays responsive,
and the calls that arrive meanwhile wait their turn. Before a call on a document,
the document is read again if its file changed on disk (never an answer from a
stale copy). Each call holds the application, so a service started by D-Bus
activation doesn't quit in the middle of one."""
from __future__ import annotations

import os
import threading
import traceback
from collections import deque
from typing import Optional

from gi.repository import Gio, GLib

from . import arxiv
from .scripting import ERROR_PREFIX, ScriptError

IFACE = "io.github.pablosanjose.BibDeskLinux.Scripting"

XML = f"""<node>
  <interface name="{IFACE}">
    <method name="ListDocuments"><arg direction="out" type="as"/></method>
    <method name="OpenDocument"><arg name="path" type="s"/><arg direction="out" type="s"/></method>
    <method name="IsModified"><arg name="doc" type="s"/><arg direction="out" type="b"/></method>
    <method name="WhyNotWritable"><arg name="doc" type="s"/><arg direction="out" type="s"/></method>
    <method name="Save"><arg name="doc" type="s"/></method>
    <method name="Revert"><arg name="doc" type="s"/></method>
    <method name="GetPublications"><arg name="doc" type="s"/><arg name="fields" type="as"/>
      <arg direction="out" type="aa{{ss}}"/></method>
    <method name="GetField"><arg name="doc" type="s"/><arg name="id" type="s"/><arg name="name" type="s"/>
      <arg direction="out" type="s"/></method>
    <method name="SetField"><arg name="doc" type="s"/><arg name="id" type="s"/><arg name="name" type="s"/>
      <arg name="value" type="s"/></method>
    <method name="SetCiteKey"><arg name="doc" type="s"/><arg name="id" type="s"/><arg name="key" type="s"/></method>
    <method name="GeneratedCiteKey"><arg name="doc" type="s"/><arg name="id" type="s"/>
      <arg direction="out" type="s"/></method>
    <method name="Import"><arg name="doc" type="s"/><arg name="source" type="s"/>
      <arg direction="out" type="as"/></method>
    <method name="Delete"><arg name="doc" type="s"/><arg name="id" type="s"/></method>
    <method name="GetLinkedFiles"><arg name="doc" type="s"/><arg name="id" type="s"/>
      <arg direction="out" type="as"/></method>
    <method name="AddLinkedFile"><arg name="doc" type="s"/><arg name="id" type="s"/><arg name="path" type="s"/>
      <arg name="at_start" type="b"/></method>
    <method name="AutoFile"><arg name="doc" type="s"/><arg name="id" type="s"/><arg name="index" type="u"/>
      <arg direction="out" type="s"/></method>
    <method name="GetLinkedURLs"><arg name="doc" type="s"/><arg name="id" type="s"/>
      <arg direction="out" type="as"/></method>
    <method name="AddLinkedURL"><arg name="doc" type="s"/><arg name="id" type="s"/><arg name="url" type="s"/>
      <arg name="at_start" type="b"/></method>
    <method name="RemoveLinkedURL"><arg name="doc" type="s"/><arg name="id" type="s"/><arg name="index" type="u"/>
    </method>
    <method name="Show"><arg name="doc" type="s"/><arg name="ids" type="as"/></method>
  </interface>
</node>"""

# out signature of each method (None: no value)
OUT = {"ListDocuments": "(as)", "OpenDocument": "(s)", "IsModified": "(b)", "WhyNotWritable": "(s)", "Save": None,
       "Revert": None, "GetPublications": "(aa{ss})", "GetField": "(s)", "SetField": None, "SetCiteKey": None,
       "GeneratedCiteKey": "(s)", "Import": "(as)", "Delete": None, "GetLinkedFiles": "(as)",
       "AddLinkedFile": None, "AutoFile": "(s)", "GetLinkedURLs": "(as)", "AddLinkedURL": None,
       "RemoveLinkedURL": None, "Show": None}

_ASYNC = object()


class Scripting:
    """The object exported on the application's D-Bus connection."""

    def __init__(self, app):
        self.app = app  # app.document(path), app.documents(), app.open_document(path), app.show(doc, ids)
        self.conn: Optional[Gio.DBusConnection] = None
        self.reg = 0
        self.queue: deque = deque()
        self.busy = False

    def register(self, conn: Gio.DBusConnection, path: str) -> None:
        info = Gio.DBusNodeInfo.new_for_xml(XML).lookup_interface(IFACE)
        self.conn = conn
        self.reg = conn.register_object(path, info, self._on_call, None, None)

    def unregister(self, conn: Gio.DBusConnection) -> None:
        if self.reg:
            conn.unregister_object(self.reg)
            self.reg = 0

    # ------------------------------------------------------------ dispatch
    def _on_call(self, conn, sender, path, iface, method, params, inv):
        self.app.hold()
        self.queue.append((sender, method, params.unpack(), inv))
        self._next()

    def _next(self):
        while self.queue and not self.busy:
            sender, method, args, inv = self.queue.popleft()
            try:
                out = self._handle(sender, method, args, inv)
            except Exception as e:
                self._error(inv, e)
                continue
            if out is _ASYNC:
                self.busy = True
                return
            self._reply(inv, method, out)

    def _reply(self, inv, method, value):
        try:
            sig = OUT[method]
            inv.return_value(None if sig is None else GLib.Variant(sig, (value,)))
        finally:
            self.app.release()

    def _error(self, inv, e: Exception):
        try:
            if isinstance(e, ScriptError):
                inv.return_dbus_error(ERROR_PREFIX + e.name, str(e))
            else:
                traceback.print_exc()
                inv.return_dbus_error(ERROR_PREFIX + "Failed", f"BibDesk Linux: {type(e).__name__}: {e}")
        finally:
            self.app.release()

    def _done_async(self):
        self.busy = False
        self._next()

    # ------------------------------------------------------------ the methods
    def _doc(self, path: str):
        doc = self.app.document(path)
        if doc is None:
            raise ScriptError("NoSuchDocument", f"{path} is not open in BibDesk Linux")
        doc.refresh()
        return doc

    def _handle(self, sender, method, args, inv):
        if method == "ListDocuments":
            return [d.path for d in self.app.documents()]
        if method == "OpenDocument":
            return self.app.open_document(args[0]).path
        doc = self._doc(args[0])
        a = args[1:]
        if method == "IsModified":
            return doc.modified()
        if method == "WhyNotWritable":
            return doc.why_not_writable()
        if method == "Save":
            return doc.save()
        if method == "Revert":
            return doc.revert()
        if method == "GetPublications":
            return doc.publications(a[0])
        if method == "GetField":
            return doc.get_field(*a)
        if method == "SetField":
            return doc.set_field(*a)
        if method == "SetCiteKey":
            return doc.set_cite_key(*a)
        if method == "GeneratedCiteKey":
            return doc.generated_cite_key(*a)
        if method == "Import":
            url = arxiv.abs_url(a[0])
            if url is None:
                return doc.import_bibtex(a[0])
            self._import_arxiv(sender, doc.path, url, inv)
            return _ASYNC
        if method == "Delete":
            return doc.delete(*a)
        if method == "GetLinkedFiles":
            return doc.linked_files(*a)
        if method == "AddLinkedFile":
            return doc.add_linked_file(*a)
        if method == "AutoFile":
            return doc.auto_file(*a)
        if method == "GetLinkedURLs":
            return doc.linked_urls(*a)
        if method == "AddLinkedURL":
            return doc.add_linked_url(*a)
        if method == "RemoveLinkedURL":
            return doc.remove_linked_url(*a)
        if method == "Show":
            return self.app.show(doc, list(a[0]))
        raise ScriptError("Failed", f"No method {method}")

    def _import_arxiv(self, sender: str, path: str, url: str, inv) -> None:
        """Fetch and parse the page in a thread; add the entries on the main loop."""
        result = {}

        def work():
            try:
                html = arxiv.fetch(url)
                result["parsed"] = arxiv.parse(html, url) if html else []
            except arxiv.ArxivError as e:
                result["error"] = ScriptError("ImportFailed", str(e))
            except Exception as e:  # a page the parser can't read: nothing parsed
                traceback.print_exc()
                result["parsed"] = []
                result["note"] = str(e)
            GLib.idle_add(finish)

        def finish():
            try:
                if "error" in result:
                    raise result["error"]
                doc = self._doc(path)  # (closed meanwhile: NoSuchDocument)
                if not self._still_there(sender):
                    # the caller gave up (its timeout): pending entries nobody will save
                    # or revert would block every later script
                    raise ScriptError("ImportFailed", "The caller left before the import finished")
                ids = doc.import_arxiv(result["parsed"])
            except Exception as e:
                self._error(inv, e)
            else:
                self._reply(inv, "Import", ids)
            self._done_async()
            return False
        threading.Thread(target=work, daemon=True).start()

    def _still_there(self, sender: str) -> bool:
        if not sender or self.conn is None:
            return True
        try:
            got = self.conn.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                      "NameHasOwner", GLib.Variant("(s)", (sender,)), GLib.VariantType("(b)"),
                                      Gio.DBusCallFlags.NONE, 2000, None)
            return bool(got.unpack()[0])
        except GLib.Error:
            return True  # can't tell: keep the result


def realpath(path: str) -> str:
    return os.path.realpath(os.path.expanduser(path))
