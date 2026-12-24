"""Check the lists in categories (studio/arrangement.py, studio/grouped_choice.py): the
arrangement file, the combo's panel (categories | items, filter, choosing, hovering), the
Organize dialog, and a preset row that uses them. No GPU, offscreen.

Uses a scratch data folder (STUDIO_HOME), so the real settings are not touched.
Usage: python tools/check_grouped_choice.py <scratch>
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

SCRATCH = Path(sys.argv[1]).resolve()
shutil.rmtree(SCRATCH, ignore_errors=True)
(SCRATCH / "home" / "data").mkdir(parents=True)
os.environ.update(STUDIO_HOME=str(SCRATCH / "home"), STUDIO_MULTI_INSTANCE="1",
                  QT_QPA_PLATFORM="offscreen", QT_QPA_FONTDIR="C:/Windows/Fonts")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from checklib import check, finish  # noqa: E402

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QInputDialog, QMessageBox, QToolButton, QWidget,
)

from studio import data_files  # noqa: E402
from studio.arrangement import UNSORTED, Arrangement  # noqa: E402
from studio.grouped_choice import (  # noqa: E402
    HEADING_ROLE, ArrangeDialog, GroupedCombo, Organizer, arranged_items, fill_choices,
    preset_arrangement,
)
from studio.shell import theme  # noqa: E402
from studio.shell.i18n import tr  # noqa: E402


def organize_icon(panel) -> bool:
    """The panel's Organize: an icon-only button on the filter's row, named in its tip."""
    button = panel.organize_button
    return (button is not None and not button.text() and not button.icon().isNull()
            and button.toolTip() == tr("Organize...")
            and button.parentWidget() is panel
            and panel.layout().itemAt(0).layout().indexOf(button) == 1
            and panel.layout().itemAt(0).layout().indexOf(panel.filter) == 0)


def button_order(dialog) -> list[str]:
    """The tips of the items' buttons, left to right (the row under the items list)."""
    row = dialog.item_buttons
    widgets = (row.itemAt(i).widget() for i in range(row.count()))
    return [w.toolTip() for w in widgets if w is not None]


app = QApplication([])
theme.apply(theme.Scheme(theme.LIGHT))
data = SCRATCH / "home" / "data"

# -- the arrangement file ----------------------------------------------------------------
names = ["A1", "A2", "B1", "own1", "own2"]
built_in = {"A1", "A2", "B1"}
arrangement = Arrangement(data / "a_groups.json",
                          lambda n: ("A" if n.startswith("A") else "B") if n in built_in else UNSORTED)
check("no file: the default categories in the names' order, unsorted last",
      arrangement.groups(names) == [("A", ["A1", "A2"]), ("B", ["B1"]), ("", ["own1", "own2"])])
check("no unsorted items: an empty unsorted category still last",
      arrangement.groups(["A1"]) == [("A", ["A1"]), ("", [])])
arrangement.save([("Mine", ["own2", "A2"]), ("", ["own1"]), ("A", ["A1"]), ("Empty", [])])
saved = json.loads(arrangement.path.read_text(encoding="utf-8"))
check("saved: unsorted written last", [g["name"] for g in saved["groups"]] == ["Mine", "A", "Empty", ""],
      str(saved))
check("read back: the user's order; empty categories kept; a name not stored goes to its default",
      arrangement.groups(names) == [("Mine", ["own2", "A2"]), ("A", ["A1"]), ("Empty", []),
                                    ("B", ["B1"]), ("", ["own1"])], str(arrangement.groups(names)))
check("a name no longer listed is left out",
      arrangement.groups(["A1", "own1"]) == [("Mine", []), ("A", ["A1"]), ("Empty", []), ("", ["own1"])])
arrangement.place("own3", "own2", names)
check("saved from an item the user put in a category: next to it",
      arrangement.groups(names + ["own3"])[0] == ("Mine", ["own2", "A2", "own3"]))
arrangement.place("own4", "A1", names + ["own3"])
check("saved from an item in its default category: where the default puts it",
      "own4" in arrangement.groups(names + ["own3", "own4"])[-1][1])
before = arrangement.path.read_text(encoding="utf-8")
arrangement.place("own2", "A1", names)
check("replacing an item keeps its place", arrangement.path.read_text(encoding="utf-8") == before)
bad = Arrangement(data / "bad_groups.json")
bad.path.write_text(json.dumps({"version": 1, "groups": [{"name": 3, "items": []}]}), encoding="utf-8")
data_files.LOAD_PROBLEMS.clear()
check("a file this version cannot read: set aside, the defaults used",
      bad.groups(["x"]) == [("", ["x"])] and not bad.path.exists()
      and len(data_files.LOAD_PROBLEMS) == 1, str(data_files.LOAD_PROBLEMS))

# -- the panel ---------------------------------------------------------------------------
owner = QWidget()
owner.resize(600, 400)
owner.show()
combo = GroupedCombo(owner)
combo.resize(240, 26)
presets = preset_arrangement(data / "p_groups.json", {"Fast", "Slow"})
items = {"Fast": ("Fast", "Fast", True), "Slow": ("Slow", "Slow", True),
         "Mine": ("Mine", "Mine", False), "Other": ("Other", "Other", False)}


def fill(current: str = "Mine") -> None:
    fill_choices(combo, arranged_items(presets, items, [("(none)", "", False)]), current)


fill()
combo.set_arrangement(presets, "Presets")
refills: list = []
combo.arranged.connect(lambda: refills.append(1) or fill(combo.currentData()))
events: list = []
combo.highlighted.connect(lambda i: events.append(("highlighted", combo.itemData(i))))
combo.popup_hidden.connect(lambda: events.append(("hidden",)))
combo.activated.connect(lambda i: events.append(("activated", combo.itemData(i))))
combo.showPopup()
panel = combo.panel()
check("the panel opens", combo.popup_visible() and panel is not None and not events, str(events))
categories = [panel.categories.item(r).text() for r in range(panel.categories.count())]
check("categories: All, then each (built-in, uncategorized)",
      categories == [tr("All"), tr("Built-in"), tr("Uncategorized")], str(categories))
check("the current item's category is shown, the item current",
      panel.categories.currentRow() == 2 and panel.items.currentItem().text() == "Mine")
check("the rows before any heading: above the panes",
      panel.top_list is not None and panel.top_list.count() == 1
      and panel.top_list.item(0).text() == "(none)")
check("Organize: an icon at the end of the filter's row, with an organizer",
      organize_icon(panel))
panel.categories.setCurrentRow(1)
shown = [panel.items.item(r).text() for r in range(panel.items.count())]
check("a category: its items", shown == ["Fast", "Slow"], str(shown))
panel.categories.setCurrentRow(0)
shown = [panel.items.item(r).text() for r in range(panel.items.count())]
check("All: every item under its heading",
      shown == [tr("Built-in"), "Fast", "Slow", tr("Uncategorized"), "Mine", "Other"], str(shown))
panel.categories.setCurrentRow(1)
panel.filter.setText("o")
shown = [panel.items.item(r).text() for r in range(panel.items.count())]
check("the filter looks in every category", panel.categories.currentRow() == 0
      and shown == [tr("Built-in"), "Slow", tr("Uncategorized"), "Other"]
      and panel.top_list.count() == 1, str(shown))
panel.filter.setText("")
events.clear()
panel.items.setCurrentItem(panel.items.findItems("Fast", Qt.MatchFlag.MatchExactly)[0])
check("an item under the mouse / keys: highlighted", events == [("highlighted", "Fast")], str(events))
QTest.keyClick(panel.filter, Qt.Key.Key_Down)
QTest.keyClick(panel.filter, Qt.Key.Key_Down)
check("Down in the filter moves in the list (headings skipped)",
      panel.items.currentItem().text() == "Mine", panel.items.currentItem().text())
events.clear()
QTest.keyClick(panel.filter, Qt.Key.Key_Return)
check("Enter chooses: closed first, then activated",
      events == [("hidden",), ("activated", "Mine")] and not combo.popup_visible(), str(events))
combo.showPopup()
events.clear()
QTest.keyClick(combo.panel(), Qt.Key.Key_Escape)
check("Esc closes without choosing", events == [("hidden",)] and combo.currentData() == "Mine",
      str(events))
combo.showPopup()
events.clear()
panel = combo.panel()
item = panel.items.findItems("Mine", Qt.MatchFlag.MatchExactly)[0]
panel.categories.setCurrentRow(1)
panel._clicked(panel.items.findItems("Fast", Qt.MatchFlag.MatchExactly)[0])
check("a click chooses", events[-2:] == [("hidden",), ("activated", "Fast")]
      and combo.currentData() == "Fast", str(events))
combo.showPopup()
combo.panel()._clicked(combo.panel().top_list.item(0))
check("a row above the panes can be chosen", combo.currentData() == "")
combo.showPopup()
panel = combo.panel()
QTest.mouseClick(panel, Qt.MouseButton.LeftButton,
                 pos=panel.mapFromGlobal(combo.mapToGlobal(combo.rect().center())))
combo.showPopup()          # (the press, if Qt passes it on to the combo)
check("a press on the combo while open: closed, not opened again", not combo.popup_visible())
combo.showPopup()
check("the next press opens it", combo.popup_visible())
combo.hidePopup()
combo.showPopup()
panel = combo.panel()
combo.showPopup()
panel = combo.panel()
QTest.mouseClick(panel, Qt.MouseButton.LeftButton,
                 pos=panel.mapFromGlobal(owner.mapToGlobal(owner.rect().bottomRight()) - QPoint(5, 5)))
check("a press elsewhere: closed", not combo.popup_visible())
combo.showPopup()
check("then a press on the combo opens it", combo.popup_visible())
combo.hidePopup()
plain = GroupedCombo(owner)
fill_choices(plain, [("A", "a", False), ("B", "b", False)], "b")
plain.showPopup()
check("no headings: one list, no categories, no Organize",
      plain.panel().categories is None and plain.panel().items.count() == 2
      and plain.organizer is None and plain.panel().organize_button is None)
plain.hidePopup()

# -- the Organize dialog -------------------------------------------------------------------
texts: list = []
QInputDialog.getText = staticmethod(lambda *a, **k: (texts.pop(0), True))
answers: list = []
QMessageBox.question = staticmethod(lambda *a, **k: answers.pop(0))
QMessageBox.warning = staticmethod(lambda *a, **k: texts.append("warned"))
fill("Mine")
dialog = ArrangeDialog(owner, combo.organizer, UNSORTED)
check("opens at the category asked", dialog.categories.currentRow() == 1
      and dialog.items.count() == 2)
check("every button an icon (no text), the items' in the categories' order, then the moves",
      all(not b.text() and not b.icon().isNull() for b in dialog.findChildren(QToolButton))
      and button_order(dialog) == [tr("Move up"), tr("Move down"), tr("Move to a category"),
                                   tr("Sort this category by name")]
      and dialog.details is None, str(button_order(dialog)))
texts.append("Anime")
dialog._new_category()
check("a new category: after the current one, before Uncategorized, saved",
      [c for c, _i in presets.groups(items)] == [tr("Built-in"), "Anime", ""]
      and dialog.categories.currentRow() == 1, str(presets.groups(items)))
check("the combo filled again (arranged)", len(refills) == 1, str(refills))
texts.append("Anime")
dialog._new_category()
check("a name in use is refused", texts == ["warned"] and len(dialog.groups) == 3)
texts.clear()
dialog.categories.setCurrentRow(2)
dialog.items.clearSelection()
dialog.items.item(1).setSelected(True)       # Other
dialog._move_to(1, dialog._selected())
check("items moved to a category", presets.groups(items)[1] == ("Anime", ["Other"])
      and dialog.categories.currentRow() == 1)
dialog.categories.setCurrentRow(0)
dialog.items.clearSelection()
dialog.items.item(1).setSelected(True)       # Slow
dialog._move_to(1, dialog._selected())
check("a built-in one too (anything can be anywhere)",
      presets.groups(items)[1] == ("Anime", ["Other", "Slow"]))
dialog.items.clearSelection()
dialog.items.item(1).setSelected(True)
dialog._move_items(-1)
check("move up", presets.groups(items)[1] == ("Anime", ["Slow", "Other"]))
dialog._sort()
check("sort by name", presets.groups(items)[1] == ("Anime", ["Other", "Slow"]))
dialog._move_category(-1)
check("a category up", [c for c, _i in presets.groups(items)] == ["Anime", tr("Built-in"), ""])
dialog.categories.setCurrentRow(2)
dialog._move_category(-1)
check("Uncategorized does not move", [c for c, _i in presets.groups(items)] == ["Anime", tr("Built-in"), ""])
dialog.categories.setCurrentRow(0)
texts.append("Cartoon")
dialog._rename_category()
check("rename a category", presets.groups(items)[0] == ("Cartoon", ["Other", "Slow"]))
answers.append(QMessageBox.StandardButton.Yes)
dialog._delete_category()
check("delete a category: its items to Uncategorized",
      presets.groups(items) == [(tr("Built-in"), ["Fast"]), ("", ["Mine", "Other", "Slow"])],
      str(presets.groups(items)))
# Dragged and dropped (the drop as the lists take it; between rows, never on one).
dialog.show()


def drop(view, kind: str, row: int, where: str) -> None:
    """A drop on row ``row`` of ``view``: its upper or lower half, or its middle."""
    rect = view.visualRect(view.model().index(row, 0))
    y = {"upper": rect.top() + 2, "lower": rect.bottom() - 2, "middle": rect.center().y()}[where]
    view.drop(kind, QPoint(rect.center().x(), y))
    for _ in range(3):
        app.processEvents()


def order() -> list[str]:
    return [c for c, _i in presets.groups(items)]


texts.append("Z")
dialog._new_category()                     # Built-in, Z, Uncategorized
check("a new category to drag", order() == [tr("Built-in"), "Z", ""])
dialog.categories.setCurrentRow(0)
drop(dialog.categories, "self", 1, "middle")
check("a category dropped on another: nothing disappears", sorted(order()) == sorted([tr("Built-in"), "Z", ""])
      and dialog.categories.count() == 3, str(order()))
dialog.categories.setCurrentRow(0)
drop(dialog.categories, "self", 1, "lower")
check("a category dragged below another: moved there", order() == ["Z", tr("Built-in"), ""]
      and dialog.categories.currentRow() == 1, str(order()))
drop(dialog.categories, "self", 0, "upper")
check("and back to the top", order() == [tr("Built-in"), "Z", ""], str(order()))
dialog.categories.setCurrentRow(0)
drop(dialog.categories, "self", 2, "lower")
check("below Uncategorized: Uncategorized stays last", order() == ["Z", tr("Built-in"), ""], str(order()))
dialog.categories.setCurrentRow(2)
drop(dialog.categories, "self", 0, "upper")
check("Uncategorized is not moved", order() == ["Z", tr("Built-in"), ""], str(order()))
dialog.categories.setCurrentRow(2)
dialog.items.clearSelection()
dialog.items.item(2).setSelected(True)     # Slow
drop(dialog.items, "self", 0, "upper")
check("an item dragged to the top", presets.groups(items)[2] == ("", ["Slow", "Mine", "Other"]))
dialog.items.clearSelection()
dialog.items.item(0).setSelected(True)
drop(dialog.items, "self", 1, "middle")
check("an item dropped on another: before it, nothing disappears",
      presets.groups(items)[2] == ("", ["Slow", "Mine", "Other"]) and dialog.items.count() == 3)
dialog.items.clearSelection()
dialog.items.item(0).setSelected(True)
drop(dialog.items, "self", 2, "lower")
check("an item dragged to the end", presets.groups(items)[2] == ("", ["Mine", "Other", "Slow"]))
dialog.items.clearSelection()
dialog.items.item(2).setSelected(True)
drop(dialog.categories, "items", 0, "middle")
check("items dropped on a category: moved there", presets.groups(items)[0] == ("Z", ["Slow"]),
      str(presets.groups(items)))
dialog.reject()

# Rename / delete hooks (the workflows' dialog).
renamed, deleted = [], []
things = {"one": 1, "two": 2}


def rename_thing(old: str, new: str) -> str:
    if new in things:
        return "taken"
    things[new] = things.pop(old)
    renamed.append(new)
    return ""


def delete_thing(_parent, name: str) -> bool:
    things.pop(name)
    return True


organizer = Organizer(Arrangement(data / "w_groups.json"), "Things",
                      lambda: [(n, n, QIcon()) for n in things], rename=rename_thing,
                      delete=delete_thing, describe=lambda name: f"about {name}")
dialog = ArrangeDialog(owner, organizer)
dialog.items.item(0).setSelected(True)
dialog.items.setCurrentRow(0)
check("details of the current item", dialog.details is not None and dialog.details.text() == "about one")
dialog.show()
app.processEvents()
check("the details under both lists, as wide as they are",
      dialog.details.y() > dialog.items.geometry().bottom()
      and dialog.details.y() > dialog.categories.geometry().bottom()
      and dialog.details.x() <= dialog.categories.x()
      and dialog.details.geometry().right() >= dialog.items.geometry().right())
check("rename and delete first, as with the categories",
      button_order(dialog) == [tr("Rename..."), tr("Delete"), tr("Move up"), tr("Move down"),
                               tr("Move to a category"), tr("Sort this category by name")],
      str(button_order(dialog)))
texts.append("two")
dialog._rename_item()
check("rename refused by the hook: its message", texts == ["warned"] and "one" in things)
texts.clear()
texts.append("uno")
dialog._rename_item()
check("rename: same place", renamed == ["uno"]
      and [dialog.items.item(r).text() for r in range(dialog.items.count())] == ["uno", "two"])
dialog.items.clearSelection()
dialog.items.item(0).setSelected(True)
dialog._delete_item()
check("delete", len(things) == 1 and dialog.items.count() == 1)
dialog.reject()

# -- the name to save under ----------------------------------------------------------------
from studio.grouped_choice import NameDialog  # noqa: E402

named = {"Mine": ("Mine", "Mine", False), "Other": ("Other", "Other", False),
         "Fast": ("Fast (shown)", "Fast", True)}
dialog = NameDialog(owner, "Save", "Name:", arranged_items(presets, named), "Mine")
check("the name first shown: the one asked", dialog.name() == "Mine"
      and dialog.combo.lineEdit().selectedText() == "Mine")
dialog.combo.setEditText("Brand new ")
check("a name typed", dialog.name() == "Brand new")
dialog.combo.showPopup()
check("picking opens the same panel, in categories", dialog.combo.popup_visible()
      and dialog.combo.panel().categories is not None)
dialog.combo.panel().choose(dialog.combo.findData("Fast"))
check("a name picked: its name (not its shown text)", dialog.name() == "Fast"
      and dialog.combo.currentText() == "Fast (shown)")
dialog.close()
dialog = NameDialog(owner, "Save", "Name:", arranged_items(presets, named), None)
check("nothing asked: empty", dialog.name() == "" and dialog.combo.currentText() == "")
dialog.close()
whole = Organizer(presets, "Presets", lambda: [(n, n, QIcon()) for n in named])
dialog = NameDialog(owner, "Save", "Name:", arranged_items(presets, named), None, whole,
                    lambda: arranged_items(presets, named))
dialog.combo.showPopup()
check("the save box: an Organize button too (of the whole list)",
      organize_icon(dialog.combo.panel()) and dialog.combo.organizer is whole)
dialog.combo.hidePopup()
dialog.combo.setEditText("Typed")
before = presets.path.read_bytes() if presets.path.exists() else None
presets.save([("Picked", ["Other"]), (UNSORTED, ["Mine", "Fast"])])
dialog.combo.organized.emit()
headings = [dialog.combo.itemText(r) for r in range(dialog.combo.count())
            if dialog.combo.itemData(r, HEADING_ROLE) is not None]
check("organized from the save box: its list in the new categories, the name typed kept",
      headings[0] == "Picked" and dialog.name() == "Typed", f"{headings} {dialog.name()!r}")
dialog.combo.setCurrentIndex(dialog.combo.findData("Other"))
dialog.combo.organized.emit()
check("organized again: a name picked stays picked", dialog.name() == "Other")
dialog.close()
if before is None:
    presets.path.unlink()
else:
    presets.path.write_bytes(before)

# -- a preset row (a task's parameter presets) -----------------------------------------------
from studio.taskkit import params  # noqa: E402

PARAMETERS = params.parse_parameters([
    {"name": "mode", "type": "choice", "label": "Mode", "default": "fast", "choices": ["fast", "slow"]}])
store = params.ParameterPresets("zz-grouped", PARAMETERS, {"Default": {}, "Slow": {"mode": "slow"}})
editor = params.ParameterEditor(PARAMETERS, lambda text: text, None, store)
row = editor.preset_row
editor.set_values({"mode": "fast", params.PRESET_KEY: "Default"})
check("a preset row: built-ins under Built-in", row.combo.itemText(0) == tr("Built-in")
      and row.combo.organizer is not None)
arrangement = row.combo.organizer.arrangement
arrangement.save([("Mine", ["Slow"]), ("", ["Default"])])
check("arranged elsewhere: the row fills again", row.combo.itemText(0) == "Mine"
      and row.combo.itemText(1) == "Slow", row.combo.itemText(0))
editor.set_values({"mode": "slow", params.PRESET_KEY: "Slow"})
from studio import widgets  # noqa: E402
asked: list = []
organizers: list = []
widgets.ask_name = lambda parent, title, label, items, current, organizer=None, refresh=None: \
    asked.append((items, current)) or organizers.append((organizer, refresh)) or "Slower"
editor._save_preset()
check("the save box: the user's own presets in their categories (built-ins left out)",
      len(asked) == 1 and [str(i) if isinstance(i, str) else i[1] for i in asked[0][0]] == []
      and asked[0][1] is None, str(asked))
check("the save box: the preset row's Organize (all the presets), and the list again after it",
      organizers[0][0] is row.combo.organizer and organizers[0][1]() == asked[0][0])
check("saved from a preset in a category: next to it",
      arrangement.groups(store.names())[0] == ("Mine", ["Slow", "Slower"]))

asked.clear()
editor.set_values({"mode": "slow", params.PRESET_KEY: "Slower"})
answers.append(QMessageBox.StandardButton.Yes)          # (replace it)
editor._save_preset()
shown = [i.key if hasattr(i, "key") else i[1] for i in asked[0][0]]
check("the save box with own presets: their categories, the loaded one first shown",
      shown == ["Mine", "Slower"] and asked[0][1] == "Slower", str(asked))

# -- the AviSynth editor's color schemes: Organize like every other list ---------------------
from studio.tasks.avisynth.gui.settings_dialog import SettingsPages  # noqa: E402

pages = SettingsPages()
schemes = pages.theme
schemes.setCurrentIndex(schemes.findData("Monokai"))
headings = [schemes.itemText(r) for r in range(schemes.count())
            if schemes.itemData(r, HEADING_ROLE) is not None]
check("editor schemes: an Organizer; at first light and dark", schemes.organizer is not None
      and len(headings) == 2 and schemes.itemData(0) == "", str(headings))
pages.theme_arrangement.save([("Favorites", ["Monokai"]), (UNSORTED, [])])
headings = [schemes.itemText(r) for r in range(schemes.count())
            if schemes.itemData(r, HEADING_ROLE) is not None]
check("editor schemes arranged: in the new categories, the chosen one kept",
      headings[0] == "Favorites" and schemes.currentData() == "Monokai", f"{headings} {schemes.currentData()}")

# -- the default categories: keys saved in English, shown in the language ----------------------
from studio import grouped_choice  # noqa: E402
from studio.shell import i18n  # noqa: E402

keyed = preset_arrangement(SCRATCH / "keyed_groups.json", {"Fast"})
i18n.load("ja")
keyed.save(keyed.groups(["Fast", "Mine"]))
stored = json.loads((SCRATCH / "keyed_groups.json").read_text(encoding="utf-8"))
items = arranged_items(keyed, {"Fast": ("Fast", "Fast"), "Mine": ("Mine", "Mine")})
check("a default category is saved in English, shown translated",
      [g["name"] for g in stored["groups"]] == ["Built-in", ""]
      and str(items[0]) == "組み込み" and items[0].key == "Built-in", f"{stored} {items}")
i18n.load("en")
check("in another language: the same category (not a second one)",
      [c for c, _i in preset_arrangement(SCRATCH / "keyed_groups.json", {"Fast", "New"})
       .groups(["Fast", "New", "Mine"])] == ["Built-in", UNSORTED]
      and grouped_choice.category_label("Built-in") == "Built-in")
check("a category of the user's own is shown as named",
      grouped_choice.category_label("Favorites") == "Favorites")

sys.exit(finish())
