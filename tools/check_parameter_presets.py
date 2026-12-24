"""Check the parameter presets (taskkit/params.py: ParameterPresets and the editor's preset
row) and the editor's hiding of rows that do not apply, no GPU, offscreen.

Uses a scratch data folder (STUDIO_HOME), so the real settings are not touched.
Usage: python tools/check_parameter_presets.py <scratch>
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

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from checklib import check, finish  # noqa: E402

from studio import data_files  # noqa: E402
from studio.shell import theme  # noqa: E402
from studio.taskkit import params  # noqa: E402



app = QApplication([])
PARAMETERS = params.parse_parameters([
    {"name": "mode", "type": "choice", "group": "Main", "label": "Mode", "default": "fast",
     "choices": ["fast", "slow"]},
    {"name": "strength", "type": "float", "group": "Main", "label": "Strength", "default": 1.0,
     "min": 0.0, "max": 2.0},
    {"name": "ranges", "type": "text", "group": "Other", "label": "Ranges", "default": ""},
])
TYPE_ID = "zz-check-presets"
store = params.ParameterPresets(TYPE_ID, PARAMETERS, {"Default": {}, "Slow": {"mode": "slow"}},
                                excluded=("ranges",))
check("built-ins first", store.names() == ["Default", "Slow"], str(store.names()))
check("a built-in: the defaults with its changes",
      store.values("Slow") == {"mode": "slow", "strength": 1.0}, str(store.values("Slow")))
store.put("mine", {"mode": "slow", "strength": 0.5, "ranges": "1-2", params.PRESET_KEY: "x"})
saved = json.loads(store.path.read_text(encoding="utf-8"))
check("saved: the differences from the defaults, no excluded value or name",
      saved == {"version": 1, "presets": {"mine": {"mode": "slow", "strength": 0.5}}}, str(saved))
again = params.ParameterPresets(TYPE_ID, PARAMETERS, {"Default": {}}, excluded=("ranges",))
check("read back", again.values("mine") == {"mode": "slow", "strength": 0.5})
check("matches ignores the excluded value",
      again.matches("mine", {"mode": "slow", "strength": 0.5, "ranges": "9-10"}))
try:
    store.put("Default", {})
    check("a built-in name is refused", False)
except ValueError:
    check("a built-in name is refused", True)

store.path.write_text(json.dumps({"version": 1, "presets": {"bad": {"strength": "x"}}}),
                      encoding="utf-8")
data_files.LOAD_PROBLEMS.clear()
broken = params.ParameterPresets(TYPE_ID, PARAMETERS, {"Default": {}}, excluded=("ranges",))
check("a file this version cannot use is set aside",
      broken.user == {} and not store.path.exists() and len(data_files.LOAD_PROBLEMS) == 1,
      str(data_files.LOAD_PROBLEMS))

# -- the editor ---------------------------------------------------------------------
store = params.ParameterPresets(TYPE_ID, PARAMETERS, {"Default": {}, "Slow": {"mode": "slow"}},
                                excluded=("ranges",))
editor = params.ParameterEditor(PARAMETERS, lambda text: text, None, store)
edits: list[dict] = []
editor.edited.connect(edits.append)
editor.set_values({**params.defaults(PARAMETERS), params.PRESET_KEY: "Default"})
combo = editor.preset_row.combo
check("the preset row shows the task's preset", combo.currentData() == "Default")
check("a built-in cannot be deleted", not editor.preset_row.delete_button.isEnabled())


def marked(name: str) -> bool:
    return theme.CHANGED_MARK.strip() in editor.rows[name][0].property("themeText") \
        if editor.rows[name][0].property("themeText") else False


combo.setCurrentIndex(combo.findData("Slow"))
editor._apply_preset()
check("choosing a preset sets its values and name",
      edits and edits[-1]["mode"] == "slow" and edits[-1][params.PRESET_KEY] == "Slow",
      str(edits[-1:]))
check("no ● right after choosing", not marked("mode"))
editor.rows["strength"][3](1.5)
editor._changed()
check("an edit keeps the preset's name", edits[-1][params.PRESET_KEY] == "Slow")
check("● against the preset's value", marked("strength") and not marked("mode"))
asked = []
QMessageBox.question = staticmethod(lambda *a, **k: asked.append(a) or QMessageBox.StandardButton.No)
combo.setCurrentIndex(combo.findData("Default"))
editor._apply_preset()
check("switching away from changed values asks; No keeps them",
      len(asked) == 1 and editor.values["strength"] == 1.5 and combo.currentData() == "Slow")
from studio import widgets  # noqa: E402
widgets.ask_name = lambda *a, **k: "Strong"
editor._save_preset()
check("saving: a user preset with the values and its name",
      store.values("Strong") == {"mode": "slow", "strength": 1.5}
      and edits[-1][params.PRESET_KEY] == "Strong" and combo.currentData() == "Strong")
check("a user preset can be deleted", editor.preset_row.delete_button.isEnabled())
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
editor._delete_preset()
check("deleting it", "Strong" not in store.names() and combo.currentIndex() == -1)
check("the values stay", editor.values["strength"] == 1.5)
editor.set_values({**params.defaults(PARAMETERS)})
check("without a preset: ● against the defaults", not marked("strength"))

# -- hiding the rows that do not apply -----------------------------------------------
HIDDEN = params.parse_parameters([
    {"name": "mode", "type": "choice", "group": "Main", "label": "Mode", "default": "fast",
     "choices": ["fast", "slow"]},
    {"name": "depth", "type": "int", "group": "Main", "label": "Depth", "default": 1,
     "enabled_if": {"mode": "slow"}},
    {"name": "extra", "type": "bool", "group": "Slow only", "label": "Extra", "default": False,
     "enabled_if": {"mode": ["slow"]}},
])
shown = params.ParameterEditor(HIDDEN, lambda text: text, None, hide=True)
shown.set_values({"mode": "fast"})
check("hide: a row that does not apply is hidden",
      shown.rows["depth"][0].isHidden() and shown.rows["depth"][1].isHidden())
check("hide: a section with no row that applies is hidden", shown.sections["Slow only"].isHidden())
shown.set_values({"mode": "slow"})
check("hide: shown again when it applies", not shown.rows["depth"][1].isHidden()
      and not shown.sections["Slow only"].isHidden())
shown.set_read_only(True)
check("hide: read-only rows stay shown (disabled)", not shown.rows["depth"][1].isHidden()
      and not shown.rows["depth"][1].isEnabled())
plain = params.ParameterEditor(HIDDEN, lambda text: text, None)
plain.set_values({"mode": "fast"})
check("without hide: disabled, not hidden", not plain.rows["depth"][1].isHidden()
      and not plain.rows["depth"][1].isEnabled())

shutil.rmtree(SCRATCH, ignore_errors=True)
sys.exit(finish())
