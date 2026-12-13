"""BibDesk's linked files and URLs.

A linked file is a field bdsk-file-N whose value is a base64 binary plist: a
dictionary with `relativePath` (relative to the library's folder) and a macOS
`bookmark` (or, in old libraries, `aliasData`). On Linux only relativePath can
be read or written; a link made here has no bookmark, and BibDesk adds one the
next time it saves the entry. Linked URLs are fields bdsk-url-N."""
from __future__ import annotations

import base64
import binascii
import os
import plistlib
import re
from dataclasses import dataclass
from typing import List, Optional, Sequence

from .bibfile import Field, plain

FILE_FIELD = re.compile(r"bdsk-file-(\d+)", re.I)
URL_FIELD = re.compile(r"bdsk-url-(\d+)", re.I)


@dataclass
class LinkedFile:
    field: str                 # bdsk-file-N
    number: int
    relative_path: Optional[str]
    has_bookmark: bool         # made by BibDesk on a Mac (bookmark or alias data)

    def path(self, library_dir: str) -> Optional[str]:
        if not self.relative_path:
            return None
        p = self.relative_path
        if not os.path.isabs(p):
            p = os.path.join(library_dir, p)
        return os.path.normpath(p)


def decode_file(value: str) -> Optional[dict]:
    try:
        d = plistlib.loads(base64.b64decode("".join(value.split()), validate=True))
    except (binascii.Error, ValueError, plistlib.InvalidFileException, Exception):
        return None
    return d if isinstance(d, dict) else None


def encode_file(relative_path: str) -> str:
    """A bdsk-file value (raw, braced) for a path relative to the library's folder."""
    data = plistlib.dumps({"relativePath": relative_path}, fmt=plistlib.FMT_BINARY)
    return "{" + base64.b64encode(data).decode() + "}"


def files(fields: Sequence[Field]) -> List[LinkedFile]:
    out = []
    for f in fields:
        m = FILE_FIELD.fullmatch(f.name)
        if not m:
            continue
        d = decode_file(plain(f.raw)) or {}
        rel = d.get("relativePath") if isinstance(d.get("relativePath"), str) else None
        out.append(LinkedFile(f.name, int(m.group(1)), rel, bool(d.get("bookmark") or d.get("aliasData"))))
    return sorted(out, key=lambda x: x.number)


def urls(fields: Sequence[Field]) -> List[str]:
    us = [(int(m.group(1)), plain(f.raw)) for f in fields for m in [URL_FIELD.fullmatch(f.name)] if m]
    return [u for _, u in sorted(us)]


def renumber(fields: Sequence[Field], pattern: re.Pattern, prefix: str, values: Sequence[str]) -> List[Field]:
    """The fields with the numbered fields of one kind replaced by `values`
    (raw values), numbered from 1."""
    rest = [Field(f.name, f.raw) for f in fields if not pattern.fullmatch(f.name)]
    return rest + [Field(f"{prefix}{i}", v) for i, v in enumerate(values, 1)]


def relative_to(path: str, library_path: str) -> str:
    """A file's path relative to the library's folder, as BibDesk stores it."""
    return os.path.relpath(os.path.realpath(path), os.path.dirname(os.path.realpath(library_path)))
