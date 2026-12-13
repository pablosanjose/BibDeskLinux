"""BibTeX person names: "First von Last, Jr" in any of BibTeX's three forms."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List

from .tex import display, plain_ascii


def words(s: str) -> List[str]:
    """Whitespace-separated words outside braces."""
    out, cur, depth = [], [], 0
    for c in s:
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        if c.isspace() and depth == 0:
            if cur:
                out.append("".join(cur))
                cur = []
        else:
            cur.append(c)
    if cur:
        out.append("".join(cur))
    return out


def split_commas(s: str) -> List[str]:
    out, cur, depth = [], [], 0
    for c in s:
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        if c == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    out.append("".join(cur))
    return out


def split_people(value: str) -> List[str]:
    """The names of an author or editor field (split at "and" outside braces)."""
    names, cur = [], []
    for w in words(value):
        if w.lower() == "and":
            if cur:
                names.append(" ".join(cur))
            cur = []
        else:
            cur.append(w)
    if cur:
        names.append(" ".join(cur))
    return names


def _is_von(w: str) -> bool:
    """A von word: its first letter (outside a brace group) is lowercase."""
    if w.startswith("{"):
        return False
    t = plain_ascii(w)
    first = next((c for c in t if c.isalpha()), "")
    return bool(first) and first.islower()


@dataclass
class Name:
    first: str
    von: str
    last: str
    jr: str

    @property
    def full_last(self) -> str:
        return " ".join(p for p in (self.von, self.last) if p)

    def display(self) -> str:
        """"First von Last, Jr" in Unicode, for showing."""
        s = " ".join(p for p in (self.first, self.von, self.last) if p)
        return display(s + (", " + self.jr if self.jr else ""))

    def short(self) -> str:
        """"von Last" in Unicode, for lists."""
        return display(self.full_last)

    def initials(self) -> str:
        """"F. M. von Last" in Unicode, as BibDesk's author columns ("Y.-A. Chen")."""
        ini = []
        for w in display(self.first).split():
            parts = [p for p in w.split("-") if p]
            ini.append("-".join(p if p.endswith(".") and len(p) <= 3 else p[0] + "." for p in parts))
        return " ".join(ini + [display(self.full_last)]).strip()


def parse_name(name: str) -> Name:
    parts = [p.strip() for p in split_commas(name)]
    if len(parts) >= 2:  # von Last, [Jr,] First
        head = words(parts[0])
        jr = parts[1] if len(parts) >= 3 else ""
        first = parts[-1] if len(parts) >= 2 else ""
        # von: only if the first word is lowercase, up to the last lowercase word
        # before the final one ("Trambly de Laissardiere" is all Last)
        j = 0
        if head and len(head) > 1 and _is_von(head[0]):
            j = max(n for n, w in enumerate(head[:-1]) if _is_von(w)) + 1
        return Name(first, " ".join(head[:j]), " ".join(head[j:]), jr)
    ws = words(name)
    if len(ws) <= 1:
        return Name("", "", " ".join(ws), "")
    vons = [n for n, w in enumerate(ws[:-1]) if _is_von(w)]
    if not vons:
        return Name(" ".join(ws[:-1]), "", ws[-1], "")
    a, b = vons[0], vons[-1]
    return Name(" ".join(ws[:a]), " ".join(ws[a:b + 1]), " ".join(ws[b + 1:]), "")


def last_name(name: str) -> str:
    """BibTeX's Last part of a name, without von ("Sankar Das Sarma" -> Sarma,
    "van Heck, B." -> Heck)."""
    return parse_name(name).last


def people(value: str) -> List[Name]:
    return [parse_name(n) for n in split_people(value)]
