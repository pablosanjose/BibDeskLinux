"""The app's settings: a JSON file in the user's config folder.

The defaults are BibDesk's preferences as used with the library this app was
written for; change them in Preferences to match your BibDesk (BibDesk >
Settings > Cite Key and > AutoFile)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

from .formats import Options

DEFAULTS: Dict[str, Any] = {
    "citekey_format": "%a1:%c{Journal}0%y%u0",
    "citekey_lowercase": False,
    "citekey_clean": 0,
    "file_format": "%a1 %c{Journal}0 %Y%u0",
    "file_lowercase": False,
    "file_clean": 4,              # BibDesk: remove TeX and accents (ASCII file names)
    "papers_folder": "",          # "" : where most of the library's PDFs are, else the library's folder
    "autofile": True,             # file a PDF (rename and move) when it is attached
    "check_syncthing": True,
    "default_type": "article",
    "recent": [],
    "launch": "session",          # at launch: "file" (open default_library) or "session" (reopen the last ones)
    # The default library, as BibDesk's: opened at launch when "launch" is "file". Other
    # programs read this key to find the library (part of the scripting interface).
    "default_library": "",
    "session": [],                # libraries open in windows (the last window's kept when it closes)
    "window": {},
    "folded_sections": [],        # sidebar sections folded: "static", "smart", "keyword"
    "columns": {},                # entry list: {column title: shown}
    "column_order": [],           # entry list: column titles, left to right ([]: the default order)
    "column_widths": {},          # entry list: {column title: width}
    "show_details": True,         # the side pane (linked files, record) shown
    "count_badges": True,         # group counts in rounded badges, as BibDesk's
    # Appearance: Pango font descriptions ("Inter 11"), "" for the system's font
    "font_groups": "",
    "font_list": "",
    "font_details": "",
    "font_key": "",               # a family only ("" : monospace)
}


def config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "bibdesklinux"


def data_dir() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "bibdesklinux"


def backups_dir() -> Path:
    return data_dir() / "backups"


class Settings(dict):
    def __init__(self, path: Path | None = None):
        super().__init__(DEFAULTS)
        self.path = path or config_dir() / "settings.json"
        try:
            got = json.loads(self.path.read_text("utf-8"))
            if isinstance(got, dict):
                if got.get("launch_file") and not got.get("default_library"):  # its name before 0.2
                    got["default_library"] = got["launch_file"]
                self.update({k: v for k, v in got.items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(self), indent=1, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.path)

    def options(self) -> Options:
        return Options(bool(self["citekey_lowercase"]), int(self["citekey_clean"]),
                       bool(self["file_lowercase"]), int(self["file_clean"]))

    def add_recent(self, path: str) -> None:
        rec = [p for p in self["recent"] if p != path]
        self["recent"] = [path] + rec[:9]


def launch_paths(s) -> list:
    """Preferences › Application Launch: the default library, or the libraries of the last
    session (else the last one opened). Files no longer there are skipped."""
    if s.get("launch") == "file" and os.path.isfile(s.get("default_library") or ""):
        return [s["default_library"]]
    paths = [p for p in s.get("session") or [] if os.path.isfile(p)]
    return paths or [p for p in s.get("recent") or [] if os.path.isfile(p)][:1]
