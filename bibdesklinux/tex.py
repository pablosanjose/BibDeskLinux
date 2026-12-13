"""TeX accents and Unicode, the way BibDesk handles them.

BibDesk shows accented letters as Unicode and writes them to the file in TeX
({\\"o}, {\\'e}, {\\v r}); anything else (Greek, math, protective braces) is
left as it is. untex() is for showing and editing a value, tex() for writing it
back, plain_ascii() for cite keys, and strip_braces() for list display."""
from __future__ import annotations

import re
import unicodedata

_TEX_LETTERS = {"ø": r"{\o}", "Ø": r"{\O}", "ß": r"{\ss}", "æ": r"{\ae}", "Æ": r"{\AE}", "œ": r"{\oe}",
                "Œ": r"{\OE}", "ł": r"{\l}", "Ł": r"{\L}", "å": r"{\aa}", "Å": r"{\AA}", "ı": r"{\i}"}
_LETTERS = {"o": "ø", "O": "Ø", "ss": "ß", "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ", "l": "ł", "L": "Ł",
            "aa": "å", "AA": "Å", "i": "ı", "j": "ȷ"}
_TEX_ACCENTS = {"\u0301": "'", "\u0300": "`", "\u0302": "^", "\u0308": '"', "\u0303": "~", "\u0304": "=",
                "\u0307": ".", "\u030c": "v", "\u0306": "u", "\u030a": "r", "\u0327": "c", "\u0328": "k",
                "\u030b": "H", "\u0323": "d", "\u0331": "b"}
_ACCENTS = {v: k for k, v in _TEX_ACCENTS.items()}

_BASE = r"(?:[A-Za-z]|\\[ij](?![A-Za-z]))"
_SYM = r"[`'^\"~=.]"
_WORD = r"[uvHcdbrk]"
# {\"o}  {\"{o}}  {\v r}  {\v{r}}
_BRACED = re.compile(r"\{\\(?:(" + _SYM + r")\s*|(" + _WORD + r")(?:\s+|(?=\{)))(?:\{(" + _BASE + r")\}|(" + _BASE + r"))\}")
# \"o  \"{o}  \v{r}  \v r
_BARE = re.compile(r"\\(?:(" + _SYM + r")\s*|(" + _WORD + r")(?:\s+|(?=\{)))(?:\{(" + _BASE + r")\}|(" + _BASE + r"))")
_LETTER_BRACED = re.compile(r"\{\\(ss|ae|AE|oe|OE|aa|AA|[oOlLij])\s*\}")
_LETTER_BARE = re.compile(r"\\(ss|ae|AE|oe|OE|aa|AA|[oOlL])(?![A-Za-z])\s?(?:\{\})?")


def _accent(m: re.Match) -> str:
    cmd = m.group(1) or m.group(2)
    base = m.group(3) or m.group(4)
    if base.startswith("\\"):
        base = base[1]  # \i, \j: dotless; with an accent, the plain letter
    return unicodedata.normalize("NFC", base + _ACCENTS[cmd])


def untex(s: str) -> str:
    """TeX accents and special letters as Unicode; everything else unchanged."""
    if "\\" not in s:
        return s
    s = _BRACED.sub(_accent, s)
    s = _BARE.sub(_accent, s)
    s = _LETTER_BRACED.sub(lambda m: _LETTERS[m.group(1)], s)
    s = _LETTER_BARE.sub(lambda m: _LETTERS[m.group(1)], s)
    return s


def tex(s: str) -> str:
    """Accented Latin letters the way BibDesk writes them (Sch{\\"o}n,
    Kol{\\'a}{\\v r}); anything else (Greek, math symbols) as it is."""
    out = []
    for ch in unicodedata.normalize("NFC", s):
        if ord(ch) < 128:
            out.append(ch)
        elif ch in _TEX_LETTERS:
            out.append(_TEX_LETTERS[ch])
        else:
            d = unicodedata.normalize("NFD", ch)
            if len(d) == 2 and d[0].isascii() and d[0].isalpha() and d[1] in _TEX_ACCENTS:
                cmd = _TEX_ACCENTS[d[1]]
                base = "\\i" if d[0] == "i" else d[0]
                sep = " " if cmd.isalpha() and not base.startswith("\\") else ""
                out.append("{\\" + cmd + sep + base + "}")
            else:
                out.append(ch)
    return "".join(out)


_FOLD = {"ø": "o", "Ø": "O", "ß": "ss", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ł": "l", "Ł": "L",
         "ı": "i", "ȷ": "j", "đ": "d", "Đ": "D", "þ": "th", "Þ": "Th"}


def fold(s: str) -> str:
    """Unicode letters without their accents (ö -> o, ø -> o, ß -> ss); other
    non-ASCII characters kept."""
    out = []
    for ch in unicodedata.normalize("NFKD", s):
        if unicodedata.combining(ch):
            continue
        out.append(_FOLD.get(ch, ch))
    return unicodedata.normalize("NFC", "".join(out))


def strip_braces(s: str) -> str:
    """Braces that aren't escaped removed (for display)."""
    return re.sub(r"(?<!\\)[{}]", "", s)


def strip_commands(s: str) -> str:
    """TeX commands removed (\\emph{x} -> x, \\& -> &), for display and keys."""
    s = re.sub(r"\\([&%$#_{}])", r"\1", s)
    s = re.sub(r"\\[A-Za-z]+\s*", "", s)
    return s.replace("\\", "")


def display(s: str) -> str:
    """A value for showing in a list: Unicode, no braces, no commands, one line."""
    return " ".join(strip_braces(strip_commands(untex(s))).split())


def plain_ascii(s: str) -> str:
    """Plain ASCII text from TeX and Unicode (for cite keys): accents dropped,
    braces and commands removed, other non-ASCII characters dropped."""
    s = fold(strip_braces(strip_commands(untex(s))))
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
