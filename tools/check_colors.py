"""Check the app's colors (shell/theme.py, Preferences > Colors), no GPU, offscreen.

Uses a scratch data folder (STUDIO_HOME), so the real settings are not touched.
Usage: python tools/check_colors.py <scratch>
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

from PySide6.QtGui import QColor, QPalette  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QColorDialog, QLabel, QMessageBox, QWidget,
)

from studio.shell import theme  # noqa: E402





app = QApplication([])
app.setStyle("Fusion")

# -- the scheme and its file ------------------------------------------------------------
check("every preset has every role", all(set(c) == set(theme.ROLES) for c in theme.BUILT_IN.values()))
check("no file: the Light preset", theme.load().colors() == theme.BUILT_IN[theme.LIGHT])
scheme = theme.Scheme(theme.DARK, {"accent": "#ff0000"}, {"Mine": {"window": "#101010"}})
theme.save(scheme)
loaded = theme.load()
check("saved and read back", loaded.to_json() == scheme.to_json(), str(loaded.to_json()))
check("a changed color over its preset", loaded.colors()["accent"] == "#ff0000"
      and loaded.colors()["window"] == theme.BUILT_IN[theme.DARK]["window"])
check("a saved preset lacking roles gets the Light ones",
      loaded.preset_colors("Mine")["text"] == theme.BUILT_IN[theme.LIGHT]["text"]
      and loaded.preset_colors("Mine")["window"] == "#101010")
theme.scheme_file().write_text(json.dumps({
    "preset": "Gone", "changed": {"nope": "#000000", "text": "red-ish", "base": "#123456"},
    "presets": {"Light": {"window": "#000000"}}}), encoding="utf-8")
odd = theme.load()
check("an unknown preset falls back to Light", odd.preset == theme.LIGHT)
check("unknown roles and bad colors are dropped", odd.changed == {"base": "#123456"}, str(odd.changed))
check("a saved preset cannot take a built-in name", "Light" not in odd.presets)
theme.scheme_file().write_text("{broken", encoding="utf-8")
check("a broken file: the Light preset", theme.load().colors() == theme.BUILT_IN[theme.LIGHT])
from studio import data_files  # noqa: E402
check("a broken file is set aside and reported", not theme.scheme_file().exists()
      and any(p.startswith("colors.json:") for p in data_files.LOAD_PROBLEMS)
      and list(theme.scheme_file().parent.glob("colors.incompatible-*.json")))

# -- applying -----------------------------------------------------------------------------
label = QLabel()
theme.themed(label, "color: @error;")
legend = QLabel()
theme.themed_text(legend, theme.CHANGED_MARK + "x")
heard = []
theme.notifier.changed.connect(lambda: heard.append(True))
theme.apply(theme.BUILT_IN[theme.DARK])
dark = theme.BUILT_IN[theme.DARK]
palette = app.palette()
check("the palette: window, text, selection",
      palette.color(QPalette.ColorRole.Window).name() == dark["window"]
      and palette.color(QPalette.ColorRole.Text).name() == dark["text"]
      and palette.color(QPalette.ColorRole.Highlight).name() == dark["selection"])
check("the palette: disabled text is the secondary color",
      palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text).name() == dark["muted"])
check("a themed style sheet follows", dark["error"] in label.styleSheet(), label.styleSheet())
check("a themed text follows", dark["changed"] in legend.text(), legend.text())
check("listeners hear of it", heard == [True])
check("is_dark", theme.is_dark())
theme.apply(theme.BUILT_IN[theme.LIGHT])
check("and back", theme.BUILT_IN[theme.LIGHT]["error"] in label.styleSheet() and not theme.is_dark())

# The icons are drawn in the colors of the moment.
from studio import icons  # noqa: E402

holder = QWidget()
icon = icons.icon("add", holder)
if not icon.isNull() and icon.availableSizes() == []:   # drawn by the theme's engine
    def ink(image):
        colors = {}
        for y in range(image.height()):
            for x in range(image.width()):
                c = image.pixelColor(x, y)
                if c.alpha() == 255:
                    colors[c.name()] = colors.get(c.name(), 0) + 1
        return max(colors, key=colors.get) if colors else ""
    light_ink = ink(icon.pixmap(32, 32).toImage())
    theme.apply(theme.BUILT_IN[theme.DARK])
    dark_ink = ink(icon.pixmap(32, 32).toImage())
    theme.apply(theme.BUILT_IN[theme.LIGHT])
    check("an icon is drawn in the icon color", light_ink == theme.BUILT_IN[theme.LIGHT]["icon"]
          and dark_ink == theme.BUILT_IN[theme.DARK]["icon"], f"{light_ink} {dark_ink}")
else:
    print("--  icons: no icon font, skipped")

# -- Preferences > Colors ------------------------------------------------------------------
theme.scheme_file().unlink(missing_ok=True)
from studio.shell import i18n  # noqa: E402
from studio.shell.color_page import ColorPage  # noqa: E402
from studio.shell.preferences import PreferencesDialog  # noqa: E402

answers: list = []
QColorDialog.getColor = staticmethod(lambda *a, **k: QColor(answers.pop(0)))
from studio import widgets  # noqa: E402
widgets.ask_name = lambda *a, **k: answers.pop(0)
QMessageBox.question = staticmethod(lambda *a, **k: answers.pop(0))
QMessageBox.warning = staticmethod(lambda *a, **k: answers.append("warned"))
YES, NO = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No

page = ColorPage()
answers.append("#00ff00")
page._pick("accent")
check("a picked color shows at once", theme.hex_color("accent") == "#00ff00")
check("and is marked", "●" in page.labels["accent"].text())
answers.append(theme.BUILT_IN[theme.LIGHT]["accent"])
page._pick("accent")
check("the preset's color again: not a change", page.scheme.changed == {})
answers.append("#00ff00")
page._pick("accent")
page.preset.setCurrentIndex(page.preset.findData(theme.DARK))
answers.append(NO)
page._preset_chosen()
check("choosing a preset asks first (No keeps the changes)",
      page.scheme.preset == theme.LIGHT and page.scheme.changed == {"accent": "#00ff00"}
      and page.preset.currentData() == theme.LIGHT)
page.preset.setCurrentIndex(page.preset.findData(theme.DARK))
answers.append(YES)
page._preset_chosen()
check("Yes: the preset's colors", page.scheme.preset == theme.DARK and not page.scheme.changed
      and theme.hex_color("window") == theme.BUILT_IN[theme.DARK]["window"])
answers.append("#123456")
page._pick("window")
answers.append("Light")
page._save_preset()
check("a built-in name is refused", answers == ["warned"] and "Light" not in page.scheme.presets)
answers.clear()
answers.append("Night")
page._save_preset()
check("saved as a preset", page.scheme.preset == "Night" and not page.scheme.changed
      and page.scheme.presets["Night"]["window"] == "#123456"
      and page.preset.currentData() == "Night" and page.delete_button.isEnabled())
page.revert()
check("Cancel puts the saved colors back", theme.current() == theme.BUILT_IN[theme.LIGHT])
page._changed()
page.save()
check("OK writes the file", theme.load().preset == "Night")
answers.append(YES)
page._delete_preset()
check("deleting keeps the colors (as changes from Light)",
      page.scheme.preset == theme.LIGHT and "Night" not in page.scheme.presets
      and page.scheme.colors()["window"] == "#123456", str(page.scheme.changed))
page.save()

# The preset list: light / dark / own headings, swatches, and trying a preset while open.
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from studio.shell.color_page import PREVIEW_DELAY_MS  # noqa: E402
from studio.grouped_choice import SWATCH_ICON  # noqa: E402
from studio.widgets import PresetRow  # noqa: E402

combo = page.preset
rows = [(combo.itemText(i), combo.itemData(i), bool(combo.model().item(i).flags() & Qt.ItemFlag.ItemIsEnabled))
        for i in range(combo.count())]
presets = [data for _text, data, enabled in rows if enabled]
check("every built-in preset is listed once", sorted(presets) == sorted(theme.BUILT_IN))
check("headings and separators cannot be chosen",
      all(data is None for _text, data, enabled in rows if not enabled))
heading = combo.findText(i18n.tr("Dark colors"))
light = [d for _t, d, e in rows[:heading] if e]
dark = [d for _t, d, e in rows[heading:] if e]
check("light schemes, then dark ones", rows[0][0] == i18n.tr("Light colors")
      and not any(theme.is_dark(theme.BUILT_IN[n]) for n in light)
      and all(theme.is_dark(theme.BUILT_IN[n]) for n in dark))
check("Light / Dark first, then by name", light[0] == theme.LIGHT and dark[0] == theme.DARK
      and light[1:] == sorted(light[1:], key=str.casefold) and dark[1:] == sorted(dark[1:], key=str.casefold))
check("no own presets: no heading for them", combo.findText(i18n.tr("Your presets")) == -1)
check("a swatch before each preset", combo.iconSize() == SWATCH_ICON
      and all(not combo.itemIcon(combo.findData(n)).isNull() for n in presets))
other = PresetRow(None, "", "", "", "")
other.fill([("A", "A", True), ("B", "B", False)], "A")
check("other preset rows: as before", other.combo.iconSize() != SWATCH_ICON
      and other.combo.count() == 2 and other.combo.maxVisibleItems() == 10)
combo.setCurrentIndex(combo.findData(dark[0]))
combo.setFocus()
answers.append(YES)          # the key chooses it: drops the window color changed above
QTest.keyClick(combo, Qt.Key.Key_Up)
check("the arrow keys skip headings", combo.currentData() == light[-1] and not answers
      and page.scheme.preset == light[-1], str(combo.currentData()))
combo.setCurrentIndex(combo.findData(page.scheme.preset))
page.preset_row.setVisible(True)

before = theme.current()
nord = theme.BUILT_IN["Nord"]
combo.showPopup()
combo.highlighted.emit(combo.findData("Dracula"))
combo.highlighted.emit(combo.findData("Nord"))
QTest.qWait(PREVIEW_DELAY_MS // 3)
check("not at once", theme.current() == before)
QTest.qWait(PREVIEW_DELAY_MS * 2)
check("resting on a preset shows it", theme.current() == nord)
combo.hidePopup()
check("closing without choosing puts the colors back", theme.current() == before
      and page.scheme.colors() == before)
combo.showPopup()
combo.highlighted.emit(combo.findData("Nord"))
QTest.qWait(PREVIEW_DELAY_MS * 2)
index = combo.findData("Nord")
combo.setCurrentIndex(index)
combo.hidePopup()
combo.activated.emit(index)
check("choosing it keeps it", page.scheme.preset == "Nord" and theme.current() == nord
      and not page.scheme.changed and not answers)
answers.append("Mine")
page._save_preset()
check("own presets under their heading", combo.findText(i18n.tr("Your presets"))
      < combo.findData("Mine"))
answers.append(YES)
page._delete_preset()
page.save()

# The dialog: Cancel restores, OK keeps.
i18n.load("en")
saved_base = theme.load().colors()["base"]
owner = QWidget()   # kept: the dialog goes with its parent
dialog = PreferencesDialog(owner)
answers.append("#abcdef")
dialog.colors._pick("base")
dialog.reject()
check("Preferences > Cancel: the colors as saved", theme.hex_color("base") == saved_base,
      f"{theme.hex_color('base')} {saved_base}")
dialog = PreferencesDialog(owner, ("", "colors"))
check("Preferences opens at Colors", dialog.stack.currentWidget().findChild(ColorPage) is dialog.colors)
answers.append("#abcdef")
dialog.colors._pick("base")
dialog.accept()
check("Preferences > OK: kept and saved", theme.hex_color("base") == "#abcdef"
      and theme.load().colors()["base"] == "#abcdef")

# The built-in presets: complete, and readable.
def contrast(a: str, b: str) -> float:
    def luminance(name: str) -> float:
        c = QColor(name)
        def channel(v: float) -> float:
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        return 0.2126 * channel(c.redF()) + 0.7152 * channel(c.greenF()) + 0.0722 * channel(c.blueF())
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


READABLE = (("text", "window", 4.5), ("text", "base", 4.5), ("text", "alternate_base", 4.5),
            ("text", "hover", 4.5), ("button_text", "button", 4.5),
            ("selection_text", "selection", 4.5), ("muted", "window", 3.0), ("muted", "base", 3.0),
            ("link", "base", 3.0), ("info", "base", 3.0), ("success", "base", 3.0),
            ("warning", "base", 3.0), ("error", "base", 3.0), ("changed", "window", 3.0))
incomplete, unreadable = [], []
for name, colors in theme.BUILT_IN.items():
    if set(colors) != set(theme.ROLES) or not all(QColor.isValidColorName(c) for c in colors.values()):
        incomplete.append(name)
        continue
    if name in theme.TRANSLATED_PRESETS:
        continue     # Light and Dark: chosen by eye before these presets (not held to this)
    unreadable += [f"{name}: {fg} on {bg} {contrast(colors[fg], colors[bg]):.2f}"
                   for fg, bg, least in READABLE if contrast(colors[fg], colors[bg]) < least]
check("built-in presets: every role, valid colors", not incomplete, str(incomplete))
check("built-in presets from schemes: text readable (4.5:1, notes and status 3:1)", not unreadable,
      "; ".join(unreadable))
check("built-in presets: only Light and Dark are translated",
      set(theme.TRANSLATED_PRESETS) == {theme.LIGHT, theme.DARK} and len(theme.BUILT_IN) > 2)


# -- the AviSynth editor's schemes (one per color preset; "Same as the app" follows it) ------
from studio.shell.color_presets import PRESETS  # noqa: E402
from studio.tasks.avisynth.gui import code_editor  # noqa: E402
from studio.tasks.avisynth.gui.settings_dialog import theme_items  # noqa: E402

THEMES = code_editor.THEMES
check("editor: a scheme for every color preset", set(PRESETS) <= set(THEMES)
      and {"Light", "Dark"} <= set(THEMES))
check("editor: every scheme has every color",
      all(set(c) == set(THEMES["Light"]) for c in THEMES.values()))
WORDS = ("comment", "directive", "string", "number", "keyword", "function", "argument",
         "variable", "operator")
faint = [f"{name} {key} {contrast(c[key], c['background']):.2f}" for name, c in PRESETS.items()
         for c in [THEMES[name]] for key in ("text",) + WORDS
         if contrast(c[key], c["background"]) < (4.5 if key == "text" else 2.6 if key == "comment" else 3.0)]
faint += [f"{name} selection" for name in PRESETS
          if contrast(THEMES[name]["text"], THEMES[name]["selection"]) < 4.0]
check("editor: the schemes' text and words can be read", not faint, "; ".join(faint[:6]))
theme.apply(theme.Scheme("Nord"))
check("editor: Same as the app follows the preset", code_editor.scheme_name("") == "Nord"
      and code_editor.EditorStyle.from_settings().colors["background"] == THEMES["Nord"]["background"])
theme.apply(theme.BUILT_IN["Dracula"], "Dracula")
check("editor: and a preset being tried", code_editor.scheme_name("") == "Dracula")
check("editor: a chosen scheme stays", code_editor.scheme_name("Monokai") == "Monokai")
own = dict(theme.BUILT_IN["Nord"], base="#102030")
theme.apply(theme.Scheme("Mine", presets={"Mine": own}))
made = code_editor.scheme_colors("")
check("editor: an own preset: made from the app's colors", code_editor.scheme_name("") is None
      and made["background"] == "#102030"
      and all(contrast(made[k], made["background"]) >= 3.0 for k in WORDS))
sample = code_editor.CodeEditor()
theme.apply(theme.Scheme("Gruvbox Light"))
check("editor: an open editor follows the app", sample.colors["background"] == THEMES["Gruvbox Light"]["background"])
items = theme_items()
names = [item[1] for item in items if isinstance(item, tuple)]
check("editor: the scheme list has Same as the app and every scheme once",
      names[0] == code_editor.SAME_AS_APP and sorted(names[1:]) == sorted(THEMES))
theme.apply(theme.Scheme(theme.LIGHT))

shutil.rmtree(SCRATCH, ignore_errors=True)
sys.exit(finish())
