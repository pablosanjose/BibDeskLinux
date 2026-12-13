"""BibDesk's format strings for cite keys and AutoFile names (BDSKFormatParser).

Specifiers (as in BibDesk's preferences):
  %a, %p    last names of authors (%p: or editors); [sep][etal] N M: N names
            (negative: the last ones), M characters each
  %A, %P    last names with initials; [sep][name sep][etal] N
  %t N      title (N characters);  %T [small] N  title words (N words longer than small)
  %y %Y %m  year (2 digits), year, month (2 digits)
  %k [slash][sep] N   keywords
  %f{Field} [slash] N   a field;  %w{Field} [sepchars][slash][sep] N  words of a field
  %c{Field} N   acronym of a field (first letters of words longer than N, default 3;
            words ending with "." always count)
  %s{Field} [yes][no][mixed] N   a boolean field
  %l %L %e %E[default]   the linked file's name, name with extension, .ext, ext
  %b        the library's file name;  %i{key}  document info (not supported: empty)
  %r N %R N %d N   random lowercase letters, uppercase letters, digits
  %u N %U N %n N   unique letters (a-z, A-Z) or digits: N of them; 0: only if needed
  %0..%9 %% %[ %] %-   the character itself

Sanitizing follows BibDesk: cite keys keep only ASCII letters, digits and
-./:; (accents dropped, spaces to -); file names drop ":" (and more with the
clean option) and keep Unicode letters."""
from __future__ import annotations

import os
import random
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from .names import people
from .tex import fold, strip_braces, strip_commands, untex

CITE_KEY = "citekey"
LOCAL_FILE = "file"

INVALID_IN_KEY = re.compile(r"[\s'\"@,\\#{}~%()=]")
_CITEKEY_OK = re.compile(r"[^A-Za-z0-9\-./:;]")
_WINDOWS_BAD = re.compile(r"[\x01-\x1f?<>\\:*|\"]")
KEYWORD_SEPARATORS = ",;"
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


class FormatError(Exception):
    pass


@dataclass
class Source:
    """What a format reads from an entry.
    fields: lowercase field name -> value as in the file, without outer braces
    (TeX accents as written; the parser converts them as BibDesk does)."""
    fields: Dict[str, str]
    cite_key: str = ""
    file_path: str = ""          # the linked file being named (for %l %L %e %E)
    library_path: str = ""       # for %b

    def value(self, name: str) -> str:
        low = name.lower()
        if low in ("cite key", "citekey"):
            return self.cite_key
        return untex(self.fields.get(low, ""))


@dataclass
class Options:
    citekey_lowercase: bool = False
    citekey_clean: int = 0       # 0: none, 1: remove braces, 2: remove TeX
    file_lowercase: bool = False
    file_clean: int = 0          # 0: none, 1: braces, 2: TeX, 3: also Windows-invalid characters, 4: also ASCII


def _remove_tex(s: str) -> str:
    return strip_braces(strip_commands(s))


def sanitize(s: str, kind: str, opts: Options) -> str:
    """BibDesk's stringByStrictlySanitizingString (s already in Unicode)."""
    if not s:
        return ""
    if kind == CITE_KEY:
        if opts.citekey_clean == 1:
            s = strip_braces(s)
        elif opts.citekey_clean == 2:
            s = _remove_tex(s)
        s = fold(s)
        s = re.sub(r"\s", "-", s)
        s = s.encode("ascii", "ignore").decode()
        return _CITEKEY_OK.sub("", s)
    if kind == LOCAL_FILE:
        if opts.file_clean == 1:
            s = strip_braces(s)
        elif opts.file_clean >= 2:
            s = _remove_tex(s)
            if opts.file_clean == 4:
                s = fold(s).encode("ascii", "ignore").decode()
        bad = _WINDOWS_BAD if opts.file_clean >= 3 else re.compile(":")
        return bad.sub("", s)
    return s


def acronym(value: str, ignore: int = 3) -> str:
    """NSString acronymValueIgnoringWordLength: first letters of words longer than
    `ignore` (words ending with "." count whatever their length), uppercase."""
    out = []
    for comp in value.split(" "):
        comp = comp.strip()
        n = 0 if len(comp) > 1 and comp.endswith(".") else ignore
        comp = re.sub(r"^[^\w]+|[^\w]+$", "", comp).replace("_", "") if comp else comp
        if len(comp) > n:
            out.append(comp[0].upper())
    return "".join(out)


def year_of(s: str) -> int:
    m = re.match(r"\s*(\d+)", s)
    if not m:
        return 0
    y = int(m.group(1))
    if len(m.group(1)) == 2:
        y += 2000 if y < 50 else 1900
    return y


def month_of(s: str) -> int:
    s = s.strip()
    if not s:
        return 0
    m = re.search(r"[A-Za-z]+", s)
    if m:
        w = m.group(0).lower()[:3]
        return _MONTHS.index(w) + 1 if w in _MONTHS else 1
    m = re.search(r"\d+", s)
    if m and 1 <= int(m.group(0)) <= 12:
        return int(m.group(0))
    return 1


class _Scanner:
    def __init__(self, s: str):
        self.s, self.i = s, 0

    def end(self) -> bool:
        return self.i >= len(self.s)

    def peek(self) -> str:
        return self.s[self.i] if self.i < len(self.s) else ""

    def char(self) -> str:
        c = self.peek()
        self.i += 1
        return c

    def uint(self) -> Optional[int]:
        m = re.compile(r"\d+").match(self.s, self.i)
        if not m:
            return None
        self.i = m.end()
        return int(m.group(0))

    def braced_name(self) -> Optional[str]:
        m = re.compile(r"\{([^}]*)\}").match(self.s, self.i)
        if not m:
            return None
        self.i = m.end()
        return m.group(1)

    def opt_arg(self) -> Tuple[Optional[str], bool]:
        """[arg] with %-escapes; (None, False) if there is none. The flag: the
        last character was escaped."""
        if self.peek() != "[":
            return None, False
        self.i += 1
        out, escaped = [], False
        while not self.end():
            c = self.char()
            if c == "]":
                break
            if c == "%":
                if self.end():
                    break
                out.append(self.char())
                escaped = True
            else:
                out.append(c)
                escaped = False
        return "".join(out), escaped

    def opt_args(self, n: int) -> List[Tuple[Optional[str], bool]]:
        out = []
        for _ in range(n):
            a = self.opt_arg()
            if a[0] is None:
                break
            out.append(a)
        return out + [(None, False)] * (n - len(out))

    def signed_digit(self) -> Tuple[Optional[int], bool]:
        neg = False
        j = self.i
        if self.peek() == "-" and j + 1 < len(self.s) and self.s[j + 1].isdigit():
            neg = True
            j += 1
        if j < len(self.s) and self.s[j].isdigit():
            self.i = j + 1
            return int(self.s[j]), neg
        return None, False


@dataclass
class Unique:
    spec: str
    number: int
    prefix: Optional[str]
    suffix: Optional[str]


def _chars(spec: str) -> str:
    return {"u": "abcdefghijklmnopqrstuvwxyz", "U": "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "n": "0123456789"}[spec]


def _people_part(src: Source, spec: str, sc: _Scanner, kind: str, opts: Options) -> str:
    initials = spec in "AP"
    if initials:
        args = sc.opt_args(3)
        sep = args[0][0] if args[0][0] is not None else ";"
        name_sep = args[1][0] if args[1][0] is not None else "."
        etal, escaped = args[2][0] or "", args[2][1]
        num, last = sc.signed_digit()
        chars = 0
    else:
        args = sc.opt_args(2)
        sep = args[0][0] or ""
        etal, escaped = args[1][0] or "", args[1][1]
        num, last = sc.signed_digit()
        chars = (sc.uint() or 0) if num is not None else 0
    names = people(src.fields.get("author", ""))
    if not names and spec in "pP":
        names = people(src.fields.get("editor", ""))
    if not names:
        return ""
    n = num or 0
    if n == 0 or n > len(names):
        n = len(names)
    elif n < len(names) and not escaped and etal[-1:].isdigit():
        k = int(etal[-1])
        etal = etal[:-1]
        if 0 < k < n:
            n = k
    chosen = names[len(names) - n:] if last else names[:n]
    out = []
    for p in chosen:
        lastname = sanitize(untex(p.last), kind, opts)
        if initials:
            first = sanitize(untex(p.first), kind, opts)
            s = f"{lastname}{name_sep}{first[0]}" if first else lastname
        else:
            s = lastname[:chars] if chars and len(lastname) > chars else lastname
        if kind == LOCAL_FILE:
            s = s.replace("/", "-")
        out.append(s)
    res = sep.join(out)
    if n < len(names):
        res += etal
    return res


def _split_words(s: str, seps: str) -> List[str]:
    return [w for w in re.split("[" + re.escape(seps) + "]+", s) if w]


def parse(fmt: str, src: Source, kind: str, opts: Optional[Options] = None) -> Tuple[str, str, Optional[Unique]]:
    """The format applied: (text before the unique specifier, text after it, the
    unique specifier or None)."""
    opts = opts or Options()
    sc = _Scanner(fmt)
    out: List[str] = []
    base: Optional[str] = None
    uniq: Optional[Unique] = None
    slash_default = "-" if kind == LOCAL_FILE else "/"
    while not sc.end():
        c = sc.char()
        if c != "%":
            out.append(c)
            continue
        if sc.end():
            break
        spec = sc.char()
        if spec in "apAP":
            out.append(_people_part(src, spec, sc, kind, opts))
        elif spec == "t":
            title = sanitize(src.value("title"), kind, opts)
            n = sc.uint() or 0
            if title:
                if kind == LOCAL_FILE:
                    title = title.replace("/", "-")
                out.append(title[:n] if n and len(title) > n else title)
        elif spec == "T":
            small_s, _ = sc.opt_arg()
            small = int(small_s) if small_s and small_s.isdigit() else 3
            n = sc.uint() or 0
            ws = src.value("title").split()
            n = n or len(ws)
            picked = []
            for w in ws:
                if n <= 0:
                    break
                w = sanitize(w, kind, opts)
                if kind == LOCAL_FILE:
                    w = w.replace("/", "-")
                if small_s is None or len(w) > small:
                    picked.append(w)
                    if len(w) > small:
                        n -= 1
            out.append(sanitize(" ", kind, opts).join(picked))
        elif spec in "yY":
            y = src.value("year")
            if y.strip():
                v = year_of(y)
                out.append(f"{v % 100:02d}" if spec == "y" else str(v))
        elif spec == "m":
            m = src.value("month")
            if m.strip():
                out.append(f"{month_of(m) or 1:02d}")
        elif spec == "k":
            args = sc.opt_args(2)
            slash = args[0][0] if args[0][0] is not None else slash_default
            sep = args[1][0]
            n = sc.uint() or 0
            kws = [k.strip() for k in _split_words(src.value("keywords"), KEYWORD_SEPARATORS)]
            parts = []
            for i, k in enumerate(kws):
                if n and i >= n:
                    break
                k = sanitize(k, kind, opts)
                if slash != "/":
                    k = k.replace("/", slash)
                if i > 0 and k and sep:
                    parts.append(sep)
                parts.append(k)
            out.append("".join(parts))
        elif spec == "f":
            name = sc.braced_name()
            if name is None:
                raise FormatError("%f needs a {Field}")
            slash, _ = sc.opt_arg()
            slash = slash if slash is not None else slash_default
            n = sc.uint() or 0
            v = sanitize(src.value(name), kind, opts)
            if v:
                if slash != "/":
                    v = v.replace("/", slash)
                out.append(v[:n] if n and len(v) > n else v)
        elif spec == "w":
            name = sc.braced_name()
            if name is None:
                raise FormatError("%w needs a {Field}")
            args = sc.opt_args(3)
            seps = args[0][0] or " "
            slash = args[1][0] if args[1][0] is not None else slash_default
            sep = args[2][0]
            n = sc.uint() or 0
            parts = []
            for i, w in enumerate(_split_words(src.value(name), seps)):
                if n and i >= n:
                    break
                w = sanitize(w.strip(), kind, opts)
                if slash != "/":
                    w = w.replace("/", slash)
                if i > 0 and w and sep:
                    parts.append(sep)
                parts.append(w)
            out.append("".join(parts))
        elif spec == "c":
            name = sc.braced_name()
            if name is None:
                raise FormatError("%c needs a {Field}")
            n = sc.uint()
            out.append(sanitize(acronym(src.value(name), 3 if n is None else n), kind, opts))
        elif spec == "s":
            name = sc.braced_name()
            if name is None:
                raise FormatError("%s needs a {Field}")
            args = sc.opt_args(3)
            n = sc.uint() or 0
            v = src.value(name).strip().lower()
            iv = 1 if v in ("1", "yes", "true", "y") else -1 if v in ("-1", "2", "mixed") else 0
            text = (args[0][0] if iv == 1 else args[1][0] if iv == 0 else args[2][0]) or ""
            out.append(text[:n] if n and len(text) > n else text)
        elif spec == "i":
            if sc.braced_name() is None:
                raise FormatError("%i needs a {key}")
            sc.uint()
        elif spec in "lLeE":
            default = ""
            if spec == "E":
                d, _ = sc.opt_arg()
                default = d or ""
            name = os.path.basename(src.file_path) if src.file_path else ""
            stem, ext = os.path.splitext(name)
            if spec == "l" and name:
                out.append(sanitize(stem, kind, opts))
            elif spec == "L" and name:
                out.append(sanitize(name, kind, opts))
            elif spec == "e" and ext:
                out.append("." + sanitize(ext[1:], kind, opts))
            elif spec == "E":
                e = ext[1:] if ext else default
                if e:
                    out.append(sanitize(e, kind, opts))
        elif spec == "b":
            if src.library_path:
                out.append(sanitize(os.path.splitext(os.path.basename(src.library_path))[0], kind, opts))
        elif spec in "rRd":
            n = sc.uint()
            n = 1 if n is None else n
            pool = "abcdefghijklmnopqrstuvwxyz" if spec == "r" else "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if spec == "R" \
                else "0123456789"
            out.append("".join(random.choice(pool) for _ in range(n)))
        elif spec in "0123456789%[]-":
            out.append(spec)
        elif spec in "uUn":
            if uniq is not None:
                raise FormatError(f"%{spec}: only one unique specifier per format")
            args = sc.opt_args(2)
            n = sc.uint()
            uniq = Unique(spec, 1 if n is None else n, args[0][0] or None, args[1][0] or None)
            base = "".join(out)
            out = []
        else:
            raise FormatError(f"unknown format specifier %{spec}")
    text = "".join(out)
    lower = opts.citekey_lowercase if kind == CITE_KEY else opts.file_lowercase if kind == LOCAL_FILE else False
    if lower:
        text = text.lower()
        base = base.lower() if base is not None else None
        if uniq and uniq.spec == "U":
            uniq.spec = "u"
    if base is None:
        base, text = text, ""
        if kind == LOCAL_FILE:
            base = base.lstrip("/")
        if not base and uniq is None:
            uniq = Unique("n", 1, None, None)
        return base, text, uniq
    if kind == LOCAL_FILE:
        base = base.lstrip("/")
    return base, text, uniq


def matches(current: str, base: str, end: str, u: Unique) -> bool:
    """BibDesk's currentString:matchesString:...: the current value already has the
    format's shape (then it is kept, not renamed)."""
    if not current or len(current) < len(base) + len(end):
        return False
    if u.number > 0 and len(current) - len(base) - len(end) != u.number:
        return False
    if base and not current.startswith(base):
        return False
    if end and not current.endswith(end):
        return False
    middle = current[len(base):len(current) - len(end)]
    if u.number == 0 and not middle:
        return True
    pre = u.prefix if u.number == 0 else None
    suf = u.suffix if u.number == 0 else None
    if pre:
        if not middle.startswith(pre):
            return False
        middle = middle[len(pre):]
    if suf:
        if not middle.endswith(suf):
            return False
        middle = middle[:len(middle) - len(suf)]
    chars = _chars(u.spec)
    return all(ch in chars for ch in middle)


def unique(base: str, end: str, u: Unique, ok: Callable[[str], bool]) -> str:
    """BibDesk's uniqueString: the first candidate `ok` accepts."""
    chars = _chars(u.spec)
    if u.number == 0:
        if ok(base + end):
            return base + end
        if u.prefix:
            base = base + u.prefix
        if u.suffix:
            end = u.suffix + end
    n = max(u.number, 1)
    while True:
        def rec(prefix: str, i: int) -> Optional[str]:
            if i == n:
                s = base + prefix + end
                return s if ok(s) else None
            for c in chars:
                if u.number == 0 and i == 0 and c == "0":
                    continue
                got = rec(prefix + c, i + 1)
                if got:
                    return got
            return None
        got = rec("", 0)
        if got:
            return got
        if u.number != 0 or n > 4:
            return base + chars[-1] * max(u.number, 1) + end
        n += 1


def generate(fmt: str, src: Source, kind: str, taken: Set[str], current: str = "",
             opts: Optional[Options] = None) -> str:
    """The value BibDesk would generate. `taken`: values in use (compared ignoring
    case, as on a Mac), the entry's own `current` value excluded. The current
    value is kept if it already has the format's shape."""
    base, end, u = parse(fmt, src, kind, opts)
    if kind == CITE_KEY and INVALID_IN_KEY.search(base + end):
        raise FormatError("the format puts characters in the cite key that BibTeX doesn't allow "
                          "(space ' \" @ , \\ # { } ~ % ( ) =)")
    if u is None:
        return base
    if current and matches(current, base, end, u):
        return current
    low_taken = {t.lower() for t in taken} - ({current.lower()} if current else set())
    return unique(base, end, u, lambda s: bool(s) and s.lower() not in low_taken)


def required_fields(fmt: str) -> List[str]:
    """The fields a format reads (for warning about missing ones)."""
    out = []
    for m in re.finditer(r"%(?:\[[^\]]*\])*([aApPtTyYmk])|%[fwcs]\{([^}]*)\}", fmt):
        spec, name = m.group(1), m.group(2)
        f = name.lower() if name else {"a": "author", "A": "author", "p": "author", "P": "author", "t": "title",
                                       "T": "title", "y": "year", "Y": "year", "m": "month",
                                       "k": "keywords"}[spec]
        if f not in out:
            out.append(f)
    return out
