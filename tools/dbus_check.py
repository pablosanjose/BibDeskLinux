"""Drive the scripting interface over D-Bus with busctl, as other programs do, on a
scratch copy of a library. Never the real session bus: a private dbus-daemon whose
only service folder is in SCRATCH starts the app by D-Bus activation (with its
settings, data and state in SCRATCH too), and every busctl call is checked to reach
that bus.

    python3 tools/dbus_check.py SCRATCH LIBRARY.bib [--flatpak] [--network] [--idle]

SCRATCH is emptied first; LIBRARY.bib is copied into it (read only), with an empty
Bibdesk/ folder of its own. --flatpak starts the installed Flatpak instead of the
source tree; --network also imports an arXiv page; --idle checks that an app started
by activation quits about 30 s after its last call."""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from bibdesklinux import bibfile  # noqa: E402

APP = "io.github.pablosanjose.BibDeskLinux"
OBJ = "/io/github/pablosanjose/BibDeskLinux"
IFACE = APP + ".Scripting"
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("ok   " if cond else "FAIL ") + name + ("" if cond or not detail else f"   ({detail})"), flush=True)


class Bus:
    def __init__(self, d: Path, flatpak: bool):
        self.d = d
        (d / "services").mkdir()
        env = {"XDG_CONFIG_HOME": d / "cfg", "XDG_DATA_HOME": d / "data", "XDG_STATE_HOME": d / "state",
               "GSETTINGS_BACKEND": "memory", "NO_AT_BRIDGE": "1", "GTK_A11Y": "none"}
        if flatpak:
            # Flatpak sets XDG_CONFIG_HOME and XDG_DATA_HOME itself (to the app's own folders,
            # whatever --env says): env, run inside the sandbox, sets them after it
            inner = ["/usr/bin/env"] + [f"{k}={v}" for k, v in env.items()]
            pre = ["/usr/bin/flatpak", "run", f"--filesystem={d}", "--command=/usr/bin/env", APP] + inner[1:]
            got = subprocess.run(pre + ["/usr/bin/printenv", "XDG_CONFIG_HOME", "XDG_DATA_HOME"],
                                 capture_output=True, text=True).stdout.split()
            if got != [str(d / "cfg"), str(d / "data")]:
                raise SystemExit(f"The Flatpak would not use the scratch folders ({got}): stopped")
            args = pre + ["/app/bin/bibdesklinux", "--gapplication-service"]
        else:
            args = ["/usr/bin/env"] + [f"{k}={v}" for k, v in env.items()] + \
                   [f"PYTHONPATH={REPO}", sys.executable, "-m", "bibdesklinux", "--gapplication-service"]
        (d / "services" / f"{APP}.service").write_text(
            f"[D-BUS Service]\nName={APP}\nExec={' '.join(args)}\n")
        (d / "bus.conf").write_text(f"""<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:path={d}/bus</listen>
  <servicedir>{d}/services</servicedir>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
""")
        self.log = open(d / "app.log", "w")
        self.daemon = subprocess.Popen(["dbus-daemon", f"--config-file={d}/bus.conf", "--nofork", "--print-address"],
                                       stdout=subprocess.PIPE, stderr=self.log, text=True)
        self.address = self.daemon.stdout.readline().strip()
        assert self.address.startswith("unix:path="), self.address
        self.env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS=self.address)
        # the private bus's id, asked with dbus-send at the private address: busctl --user must reach it
        out = subprocess.run(["dbus-send", f"--bus={self.address}", "--print-reply=literal",
                              "--dest=org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.GetId"],
                             capture_output=True, text=True, check=True).stdout.strip()
        got = self.busctl(["call", "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetId"])
        if got != [out]:
            self.close()
            raise SystemExit(f"busctl --user does not reach the private bus ({got} != {out}): stopped")

    def busctl(self, args, timeout=60, raw=False):
        p = subprocess.run(["busctl", "--user", "--json=short", f"--timeout={timeout}", "--", *args],
                           capture_output=True, text=True, env=self.env, timeout=timeout + 10)
        if raw:
            return p
        if p.returncode != 0:
            raise RuntimeError((p.stderr or "").strip())
        return json.loads(p.stdout)["data"] if p.stdout.strip() else None

    def dbus(self, method, sig="", *values):
        return self.busctl(["call", "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", method,
                            *([sig] if sig else []), *map(str, values)])[0]

    def running(self):
        return self.dbus("NameHasOwner", "s", APP)

    def call(self, method, sig="", *values, timeout=60):
        """As the digest calls (arXiv-AI's bibdesk_linux.App.call)."""
        enc = []
        types, i = [], 0
        while i < len(sig):
            n = 2 if sig[i] == "a" else 1
            types.append(sig[i:i + n])
            i += n
        for t, v in zip(types, values):
            if t == "as":
                enc += [str(len(v)), *v]
            elif t == "b":
                enc.append("true" if v else "false")
            else:
                enc.append(str(v))
        data = self.busctl(["call", APP, OBJ, IFACE, method, *([sig] if sig else []), *enc], timeout=timeout)
        return data[0] if data else None

    def error(self, method, sig, *values):
        """The D-Bus error (name and message) of a call that must fail. busctl shows only
        the message: gdbus, which shows the name too."""
        args = []
        for t, v in zip([c for c in sig], values):
            args.append(json.dumps(v) if t == "s" else str(v))
        p = subprocess.run(["gdbus", "call", "--session", "--dest", APP, "--object-path", OBJ, "--method",
                            f"{IFACE}.{method}", *args], capture_output=True, text=True, env=self.env, timeout=60)
        return "" if p.returncode == 0 else p.stderr.strip()

    def app_pid(self):
        try:
            return self.dbus("GetConnectionUnixProcessID", "s", APP)
        except RuntimeError:
            return None

    def quit_app(self):
        pid = self.app_pid()
        try:
            self.busctl(["call", APP, OBJ, "org.freedesktop.Application", "ActivateAction", "sava{sv}", "quit", "0",
                         "0"])
        except RuntimeError:
            pass
        for _ in range(50):
            if not self.running():
                return True
            time.sleep(0.2)
        if pid:
            os.kill(pid, signal.SIGTERM)
        return False

    def close(self):
        try:
            if self.running():
                self.quit_app()
        except Exception:
            pass
        self.daemon.terminate()
        self.daemon.wait(10)
        self.log.close()


def entries(text):
    return {i.key: i.text(text) for i in bibfile.parse(text) if i.kind == "entry"}


def main():
    d = Path(sys.argv[1]).resolve()
    src = Path(sys.argv[2]).resolve()
    flatpak, network, idle = "--flatpak" in sys.argv, "--network" in sys.argv, "--idle" in sys.argv
    if d.exists():
        shutil.rmtree(d)
    (d / "Bibdesk").mkdir(parents=True)
    lib = d / "biblio.bib"
    shutil.copyfile(src, lib)
    before = lib.read_text("utf-8")
    staging = d / "staging"
    staging.mkdir()
    bus = Bus(d, flatpak)
    try:
        run(bus, d, lib, before, staging, network, idle)
    except Exception:
        import traceback
        traceback.print_exc()
        results.append(("exception", False))
    finally:
        bus.close()
    bad = [n for n, ok in results if not ok]
    print(f"{len(results) - len(bad)}/{len(results)} checks passed (log: {d / 'app.log'})")
    return 1 if bad else 0


def run(bus, d, lib, before, staging, network, idle):
    check("activatable, not running", APP in bus.dbus("ListActivatableNames") and not bus.running())
    doc = bus.call("OpenDocument", "s", str(lib), timeout=90)  # starts the app by activation
    check("OpenDocument by activation", doc == str(lib) and bus.running(), doc)
    check("ListDocuments", bus.call("ListDocuments") == [str(lib)])
    check("NoSuchDocument", "Error.NoSuchDocument" in bus.error("IsModified", "s", str(d / "other.bib")))
    check("not modified, writable", bus.call("IsModified", "s", doc) is False
          and bus.call("WhyNotWritable", "s", doc) == "")
    t0 = time.time()
    pubs = bus.call("GetPublications", "sas", doc, ["eprint", "url", "doi", "journal", "note"])
    n = len(entries(before))
    check(f"GetPublications: {len(pubs)} entries in {time.time() - t0:.2f} s", len(pubs) == n
          and all({"id", "cite key", "type", "eprint", "doi"} <= set(p) for p in pubs))

    # import BibTeX with awkward values
    bib = ("@article{tmp-key,\n  author = {M{\\\"u}ller, J{\\\"o}rg and Zed, Alice},\n"
           "  title = {-Leading dash, \"quotes\", {Braces} and\nnewlines in Ölund's paper},\n"
           "  journal = {Phys. Rev. B}, year = {2026}, volume = {113}\n}")
    ids = bus.call("Import", "ss", doc, bib)
    check("Import BibTeX", len(ids) == 1 and bus.call("IsModified", "s", doc) is True)
    pid = ids[0]
    check("imported key kept", bus.call("GetField", "sss", doc, pid, "cite key") == "tmp-key")
    check("title as written, accents in TeX", bus.call("GetField", "sss", doc, pid, "Title")
          == '-Leading dash, "quotes", {Braces} and newlines in {\\"O}lund\'s paper')
    key = bus.call("GeneratedCiteKey", "ss", doc, pid)
    check("GeneratedCiteKey", key.startswith("Muller:PRB26"), key)
    bus.call("SetCiteKey", "sss", doc, pid, key)
    tricky = '-starts with a dash\nsecond line, "quoted", {braced} and Schön'
    bus.call("SetField", "ssss", doc, pid, "Note", tricky)
    check("SetField round trip", bus.call("GetField", "sss", doc, pid, "note")
          == '-starts with a dash\nsecond line, "quoted", {braced} and Sch{\\"o}n')
    bus.call("SetField", "ssss", doc, pid, "abstract", "line one\nline two")
    check("newlines kept in a long field", bus.call("GetField", "sss", doc, pid, "abstract") == "line one\nline two")
    check("unbalanced braces refused", "Error.Failed" in bus.error("SetField", "ssss", doc, pid, "note", "a {"))
    bus.call("SetField", "ssss", doc, pid, "Keywords", "digest, test")
    pdf = staging / "download file.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    bus.call("AddLinkedFile", "sssb", doc, pid, str(pdf), True)
    filed = bus.call("AutoFile", "ssu", doc, pid, 0)
    check("AutoFile returns the new path", filed == str(d / "Bibdesk" / "Muller PRB 2026.pdf"), filed)
    bus.call("AddLinkedURL", "sssb", doc, pid, "https://example.org/a", False)
    check("linked URLs", bus.call("GetLinkedURLs", "ss", doc, pid) == ["https://example.org/a"])
    check("file unchanged before Save", lib.read_text("utf-8") == before)
    bus.call("Save", "s", doc, timeout=120)
    after = lib.read_text("utf-8")
    new = entries(after)
    check("Save: not modified", bus.call("IsModified", "s", doc) is False)
    check("PDF moved by Save", Path(filed).exists() and not pdf.exists())
    check("entry written", key in new and "\tarxiv" not in new[key] and "bdsk-file-1" in new[key])
    old = entries(before)
    try:
        bibfile.verify(before, bibfile.parse(before), after, [bibfile.Edit(None, new[key])])
        ok = True
    except bibfile.BibFileError as e:
        ok, err = False, str(e)
    check("bibfile.verify: one entry added, nothing else", ok, "" if ok else err)
    check("every other entry byte-identical", all(new.get(k) == v for k, v in old.items()))
    pubs = bus.call("GetPublications", "sas", doc, ["keywords"])
    me = [p for p in pubs if p["id"] == pid]
    check("GetPublications after Save", me and me[0]["cite key"] == key and me[0]["keywords"] == "digest, test")

    # errors
    check("NoSuchPublication", "Error.NoSuchPublication" in bus.error("GetField", "sss", doc, "p0", "title"))
    # a conflict: the same field changed here and on disk
    bus.call("SetField", "ssss", doc, pid, "volume", "200")
    text = lib.read_text("utf-8")
    tmp = lib.with_name(".syncthing.x.tmp")
    tmp.write_text(text.replace("\tvolume = {113}", "\tvolume = {114}", 1), "utf-8")
    os.replace(tmp, lib)
    err = bus.error("Save", "s", doc)
    check("Conflict, and the changes discarded", "Error.Conflict" in err and bus.call("IsModified", "s", doc) is False
          and bus.call("GetField", "sss", doc, pid, "volume") == "114", err)
    # not writable: a conflict copy next to the library
    cc = d / "biblio.sync-conflict-20261212-000000-ABCDEFG.bib"
    cc.write_text("x")
    why = bus.call("WhyNotWritable", "s", doc)
    bus.call("SetField", "ssss", doc, pid, "volume", "201")
    err = bus.error("Save", "s", doc)
    check("NotWritable, and the changes discarded", why and "Error.NotWritable" in err
          and bus.call("IsModified", "s", doc) is False, err)
    cc.unlink()

    bus.call("Show", "sas", doc, [pid])
    check("Show", True)

    # delete, save: the library is back to what it was, plus the Mac's change
    before2 = lib.read_text("utf-8")
    bus.call("Delete", "ss", doc, pid)
    bus.call("Save", "s", doc)
    final = lib.read_text("utf-8")
    check("Delete + Save", key not in entries(final) and entries(final) == {k: v for k, v in entries(before2).items()
                                                                           if k != key})
    check("filed PDF stays after Delete", Path(filed).exists())

    # the digest's LINK, call for call, through busctl
    out = link(bus, doc, "@article{x, author = {Sánchez, Ana}, title = {Rings}, journal = {Phys. Rev. Lett.},"
                         " year = {2026}}", "Tester", "digest", str(staging / "l.pdf"))
    check("LINK script", out.startswith("added\tSanchez:PRL26\t") and out.endswith("Sanchez PRL 2026.pdf"), out)

    if network:
        ids = bus.call("Import", "ss", doc, "https://arxiv.org/abs/2612.15749", timeout=170)
        g = lambda n: bus.call("GetField", "sss", doc, ids[0], n)  # noqa: E731
        check("arXiv import", len(ids) == 1 and g("eprint") == "2612.15749" and g("month") == "12"
              and g("url") == "https://arxiv.org/pdf/2612.15749.pdf"
              and bus.call("GetLinkedURLs", "ss", doc, ids[0]) == ["https://arxiv.org/pdf/2612.15749.pdf",
                                                                    "https://arxiv.org/abs/2612.15749"])
        bus.call("Revert", "s", doc)
        check("Revert", bus.call("IsModified", "s", doc) is False)
        check("arXiv: no such paper", bus.call("Import", "ss", doc, "https://arxiv.org/abs/2612.99999") == [])

    check("quit", bus.quit_app())
    if idle:
        bus.call("ListDocuments", timeout=90)  # started again, no window
        check("started without a window", bus.running())
        time.sleep(40)
        check("quit after 30 s without a window", not bus.running())


def link(bus, d, bibtex, who, kw, pdf_path):
    Path(pdf_path).write_bytes(b"%PDF-1.4 link")
    if bus.call("IsModified", "s", d):
        return "modified"
    ids = bus.call("Import", "ss", d, bibtex)
    if not ids:
        return "noparse"
    p = ids[0]
    bus.call("SetCiteKey", "sss", d, p, bus.call("GeneratedCiteKey", "ss", d, p))
    bus.call("SetField", "ssss", d, p, "arXiv-AI", who)
    cur = bus.call("GetField", "sss", d, p, "Keywords")
    bus.call("SetField", "ssss", d, p, "Keywords", kw if cur == "" else cur + ", " + kw)
    filed = ""
    if not bus.call("GetLinkedFiles", "ss", d, p):
        bus.call("AddLinkedFile", "sssb", d, p, pdf_path, True)
        filed = bus.call("AutoFile", "ssu", d, p, 0)
    bus.call("Save", "s", d)
    return f"added\t{bus.call('GetField', 'sss', d, p, 'cite key')}\t{filed}"


if __name__ == "__main__":
    sys.exit(main())
