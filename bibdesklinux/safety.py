"""Is it safe to write the library now?

The library is shared with a Mac through a file sync. A change made here must
not land on an out-of-date copy, so the library is written only when:
  * no conflicting copy left by Syncthing sits next to it (biblio.sync-conflict-…);
  * its Syncthing folder (if it is in one) is up to date and not paused, asked
    through Syncthing's local API (so a change made on the Mac has arrived).
The compare-and-swap in bibfile.write covers a change arriving meanwhile."""
from __future__ import annotations

import json
import os
import re
import ssl
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Optional


def glob_escape(s: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", s)


def conflict_copies(lib: str) -> List[Path]:
    p = Path(lib)
    return sorted(p.parent.glob(f"{glob_escape(p.stem)}.sync-conflict-*{glob_escape(p.suffix)}"))


def syncthing_config() -> Optional[Path]:
    home = Path.home()
    seen = []
    for base in (os.environ.get("XDG_STATE_HOME"), str(home / ".local/state"),
                 os.environ.get("XDG_CONFIG_HOME"), str(home / ".config")):
        if base and base not in seen:
            seen.append(base)
    cands = [Path(b) / "syncthing/config.xml" for b in seen]
    cands += [home / ".var/app/com.github.zocker_160.SyncThingy/config/syncthing/config.xml",
              home / "Library/Application Support/Syncthing/config.xml"]
    return next((p for p in cands if p.is_file()), None)


def syncthing_state(lib: str, timeout: float = 4.0) -> Optional[str]:
    """None if the library is in no Syncthing folder of this computer (or there is
    no Syncthing); "ok" if its folder is up to date; else why not."""
    cfg = syncthing_config()
    if not cfg:
        return None
    try:
        root = ET.parse(cfg).getroot()
    except (OSError, ET.ParseError):
        return None
    real = os.path.realpath(lib)
    folder = None
    for f in root.findall("folder"):
        path = os.path.realpath(os.path.expanduser(f.get("path") or ""))
        if path and real.startswith(path.rstrip(os.sep) + os.sep):
            if folder is None or len(path) > len(folder[1]):
                folder = (f, path)
    if folder is None:
        return None
    f = folder[0]
    if (f.get("paused") or "").lower() == "true" or (f.findtext("paused") or "").lower() == "true":
        return "the library's Syncthing folder is paused, so it may not be up to date"
    gui = root.find("gui")
    addr = (gui.findtext("address") if gui is not None else "") or "127.0.0.1:8384"
    key = (gui.findtext("apikey") if gui is not None else "") or ""
    tls = gui is not None and (gui.get("tls") or "").lower() == "true"
    if addr.startswith("0.0.0.0"):
        addr = "127.0.0.1" + addr[7:]
    url = f"{'https' if tls else 'http'}://{addr}/rest/db/status?folder={urllib.parse.quote(f.get('id') or '')}"
    try:
        ctx = ssl._create_unverified_context() if tls else None  # Syncthing's own certificate, on this computer
        with urllib.request.urlopen(urllib.request.Request(url, headers={"X-API-Key": key}), timeout=timeout,
                                    context=ctx) as r:
            st = json.loads(r.read(1 << 20))
    except Exception:
        return "Syncthing isn't answering, so the library may not be up to date"
    if st.get("state") not in ("idle",) or int(st.get("needTotalItems") or st.get("needFiles") or 0):
        return "Syncthing is still bringing the library's folder up to date"
    return "ok"


def blocked(lib: str, check_syncthing: bool = True) -> Optional[str]:
    """Why the library can't be written now (None: it can)."""
    conflicts = conflict_copies(lib)
    if conflicts:
        return (f"Syncthing left a conflicting copy of the library ({conflicts[0].name}): "
                "merge or remove it first")
    if check_syncthing:
        st = syncthing_state(lib)
        if st not in (None, "ok"):
            return st
    return None
