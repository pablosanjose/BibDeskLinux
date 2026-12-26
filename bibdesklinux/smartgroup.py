"""The smart group editor, as BibDesk's: a name, "all" or "any", and a list of
conditions (field, comparison, value). The comparisons and the values a condition
stores are BDSKCondition's (BDSKConditionController for what each one asks)."""
from __future__ import annotations

import datetime as dt
from typing import Callable, List, Optional

from gi.repository import Adw, Gtk

from . import groups
from .groups import Condition, SmartGroup
from .library import INTERNAL, LibraryError

# the keys offered first, as BibDesk names them (then the library's other fields)
FIRST_KEYS = ["Any Field", "Author", "Editor", "Title", "Keywords", "Journal", "Year", "Cite Key", "BibTeX Type",
              "Abstract", "Annote", "Date-Added", "Date-Modified", "Local File", "Remote URL", "Crossref", "Read",
              "Rating"]


def field_keys(lib, also: List[str] = ()) -> List[str]:
    """The keys a condition can read: BibDesk's special ones, then the library's
    fields, capitalized as BibDesk shows them ("Date-Added", "Doi")."""
    out = list(FIRST_KEYS)
    seen = {k.lower() for k in out}
    more = set()
    for e in lib.entries:
        for f in e.fields:
            low = f.name.lower()
            if low not in seen and not INTERNAL.fullmatch(low):
                more.add(low)
    for low in sorted(more):
        out.append("-".join(p[:1].upper() + p[1:] for p in low.split("-")))
        seen.add(low)
    for k in also:
        if k and k.lower() not in seen:
            out.append(k)
            seen.add(k.lower())
    return out


def _dropdown(labels: List[str], search: bool = False) -> Gtk.DropDown:
    d = Gtk.DropDown.new_from_strings(labels)
    if search:
        d.set_enable_search(True)
        d.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
    d.set_valign(Gtk.Align.CENTER)
    return d


def _spin(value: int, lo: int = 0) -> Gtk.SpinButton:
    s = Gtk.SpinButton.new_with_range(lo, 9999, 1)
    s.set_value(value)
    s.set_valign(Gtk.Align.CENTER)
    return s


def _date_text(text: str) -> str:
    """A date typed as YYYY-MM-DD, written as BibDesk writes dates (NSDate's standard
    description, at midnight here): "2026-12-12 00:00:00 +0100"."""
    t = text.strip()
    try:
        d = dt.datetime.strptime(t[:10], "%Y-%m-%d")
    except ValueError:
        raise LibraryError(f"Not a date (YYYY-MM-DD): {t!r}")
    return d.astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


class ConditionRow(Gtk.Box):
    def __init__(self, dialog: "SmartGroupDialog", c: Condition):
        super().__init__(spacing=6)
        self.dialog = dialog
        self.keys = dialog.keys
        key = next((k for k in self.keys if k.lower() == c.key.lower()), c.key or "Any Field")
        self.key = _dropdown(self.keys, search=True)
        self.key.set_selected(self.keys.index(key) if key in self.keys else 0)
        self.key.set_size_request(150, -1)
        self.append(self.key)
        self.comparison = None
        self.comps: List[int] = []
        self.cmp_box = Gtk.Box()
        self.append(self.cmp_box)
        self.value_box = Gtk.Box(spacing=6, hexpand=True)
        self.append(self.value_box)
        self.remove_button = Gtk.Button(icon_name="list-remove-symbolic", tooltip_text="Remove this condition",
                                        valign=Gtk.Align.CENTER)
        self.remove_button.add_css_class("flat")
        self.remove_button.connect("clicked", lambda *_: dialog.remove_condition(self))
        self.append(self.remove_button)
        add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add a condition", valign=Gtk.Align.CENTER)
        add.add_css_class("flat")
        add.connect("clicked", lambda *_: dialog.add_condition(after=self))
        self.append(add)
        self.typ = groups.key_type(self.key_name())
        self._comparisons(c.comparison)
        self._values(c.value)
        self.key.connect("notify::selected", self._key_changed)

    def key_name(self) -> str:
        return self.keys[self.key.get_selected()]

    def _key_changed(self, *_):
        typ = groups.key_type(self.key_name())
        if typ == self.typ:
            return
        self.typ = typ
        self._comparisons(groups.DEFAULT_COMPARISON[typ])
        self._values("")

    def _comparisons(self, comparison: int):
        table = groups.comparisons(self.key_name())
        self.comps = list(table)
        if comparison not in table:
            comparison = groups.DEFAULT_COMPARISON[self.typ]
        if self.comparison is not None:
            self.cmp_box.remove(self.comparison)
        self.comparison = _dropdown([table[c] for c in self.comps])
        self.comparison.set_selected(self.comps.index(comparison))
        self.comparison.connect("notify::selected", lambda *_: self._values(self._text_kept()))
        self.cmp_box.append(self.comparison)

    def comparison_value(self) -> int:
        return self.comps[self.comparison.get_selected()]

    def _text_kept(self) -> str:
        """The text typed, kept when the comparison changes between two that take text."""
        w = getattr(self, "entries", None)
        return w[0].get_text() if w and self.typ != "date" else ""

    def _values(self, value: str):
        while (w := self.value_box.get_first_child()) is not None:
            self.value_box.remove(w)
        self.entries: List[Gtk.Entry] = []
        self.spins: List[Gtk.SpinButton] = []
        self.period: Optional[Gtk.DropDown] = None
        c = self.comparison_value()
        box = self.value_box

        def entry(text: str, placeholder: str = "") -> Gtk.Entry:
            e = Gtk.Entry(text=text, hexpand=True, valign=Gtk.Align.CENTER, placeholder_text=placeholder)
            e.connect("activate", lambda *_: self.dialog.on_save())
            self.entries.append(e)
            box.append(e)
            return e
        if self.typ == "date":
            nums = [groups._int(x) for x in value.split()] if value else []
            if c in groups.DATE_NUMBERS:
                n = groups.DATE_NUMBERS[c]
                for i in range(n):
                    if i:
                        box.append(Gtk.Label(label="and"))
                    s = _spin(nums[i] if i < len(nums) - 1 else (1 if i == 0 and c != groups.BETWEEN else i))
                    self.spins.append(s)
                    box.append(s)
                periods = list(groups.PERIODS)
                self.period = _dropdown([groups.PERIODS[p] for p in periods])
                p = nums[n] if len(nums) > n else 1
                self.period.set_selected(periods.index(p) if p in periods else 0)
                box.append(self.period)
                if c in (groups.EXACTLY, groups.BETWEEN):
                    box.append(Gtk.Label(label="ago"))
            elif c in groups.DATE_DATES:
                parts = value.split(" to ") if value else []
                for i in range(groups.DATE_DATES[c]):
                    if i:
                        box.append(Gtk.Label(label="to"))
                    entry(parts[i].strip()[:10] if i < len(parts) else dt.date.today().isoformat(), "YYYY-MM-DD")
        elif self.typ == "attachment" and c < groups.ATT_CONTAIN:
            s = _spin(groups._int(value))
            self.spins.append(s)
            box.append(s)
        else:
            entry(value)

    def condition(self) -> Condition:
        key, c = self.key_name(), self.comparison_value()
        if self.typ == "date":
            if c in groups.DATE_NUMBERS:
                value = " ".join([str(int(s.get_value())) for s in self.spins]
                                 + [str(list(groups.PERIODS)[self.period.get_selected()])])
            elif c in groups.DATE_DATES:
                value = " to ".join(_date_text(e.get_text()) for e in self.entries)
            else:
                value = ""
        elif self.spins:
            value = str(int(self.spins[0].get_value()))
        else:
            value = self.entries[0].get_text()
        return Condition(key, c, value)


class SmartGroupDialog(Adw.Dialog):
    """A new smart group (group None), or the group to change. done(old name, group)
    writes it and returns whether it was written."""

    def __init__(self, win, group: Optional[SmartGroup], done: Callable[[Optional[str], SmartGroup], bool]):
        super().__init__(title="Edit Smart Group" if group else "New Smart Group", content_width=680,
                         content_height=360)
        self.win, self.group, self.done = win, group, done
        conds = list(group.conditions) if group else [Condition("Any Field", groups.CONTAIN, "")]
        self.keys = field_keys(win.lib, [c.key for c in conds])
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        hb.pack_start(cancel)
        self.save_button = Gtk.Button(label="Save" if group else "Create")
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", lambda *_: self.on_save())
        hb.pack_end(self.save_button)
        tv.add_top_bar(hb)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=18, margin_end=18,
                      margin_top=12, margin_bottom=18)
        lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        lb.add_css_class("boxed-list")
        self.name_row = Adw.EntryRow(title="Name", text=group.name if group else "")
        self.name_row.connect("changed", lambda *_: self._sensitive())
        self.name_row.connect("entry-activated", lambda *_: self.on_save())
        lb.append(self.name_row)
        box.append(lb)
        line = Gtk.Box(spacing=6)
        line.append(Gtk.Label(label="Match"))
        self.conjunction = _dropdown(["all", "any"])
        self.conjunction.set_selected(group.conjunction if group else 0)
        line.append(self.conjunction)
        line.append(Gtk.Label(label="of the following conditions:"))
        box.append(line)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self.rows)
        for c in conds:
            self.rows.append(ConditionRow(self, c))
        self._removable()
        tv.set_content(Gtk.ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                          propagate_natural_height=True))
        self.set_child(tv)
        self.set_default_widget(self.save_button)
        self.set_focus(self.name_row)
        self._sensitive()

    def conditions(self) -> List[ConditionRow]:
        out, w = [], self.rows.get_first_child()
        while w is not None:
            out.append(w)
            w = w.get_next_sibling()
        return out

    def add_condition(self, after: Optional[ConditionRow] = None):
        key = after.key_name() if after else "Any Field"
        row = ConditionRow(self, Condition(key, groups.DEFAULT_COMPARISON[groups.key_type(key)], ""))
        self.rows.insert_child_after(row, after)
        self._removable()
        row.key.grab_focus()

    def remove_condition(self, row: ConditionRow):
        if len(self.conditions()) > 1:
            self.rows.remove(row)
        self._removable()

    def _removable(self):
        rows = self.conditions()
        for r in rows:
            r.remove_button.set_sensitive(len(rows) > 1)

    def _sensitive(self):
        self.save_button.set_sensitive(bool(self.name_row.get_text().strip()))

    def result(self) -> SmartGroup:
        return SmartGroup(self.name_row.get_text().strip(), self.conjunction.get_selected(),
                          [r.condition() for r in self.conditions()])

    def on_save(self):
        if not self.name_row.get_text().strip():
            return
        try:
            g = self.result()
        except LibraryError as e:
            self.win.error("Not saved", str(e))
            return
        if self.done(self.group.name if self.group else None, g):
            self.close()
