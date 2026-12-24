"""Check the encoding presets the upscalers and the FFmpeg task share (taskkit/encode_presets.py):
saved on one task's page they are on the others', no GPU, no engine, offscreen.

Uses a scratch data folder (STUDIO_HOME), so the real settings are not touched.
Usage: python tools/check_encode_presets.py <scratch> [<picture folder>]
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

SCRATCH = Path(sys.argv[1]).resolve()
PICTURES = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
shutil.rmtree(SCRATCH, ignore_errors=True)
(SCRATCH / "home" / "data").mkdir(parents=True)
os.environ.update(STUDIO_HOME=str(SCRATCH / "home"), STUDIO_MULTI_INSTANCE="1",
                  QT_QPA_PLATFORM="offscreen", QT_QPA_FONTDIR="C:/Windows/Fonts")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from checklib import check, finish  # noqa: E402

from studio import data_files, widgets  # noqa: E402
from studio.paths import data_dir  # noqa: E402
from studio.shell import theme  # noqa: E402
from studio.taskkit import encoding as encoding_page  # noqa: E402
from studio.taskkit import encode_presets  # noqa: E402
from studio.taskkit.params import ENCODING_GROUPS  # noqa: E402
from studio.taskkit.registry import REGISTRY, task_directories  # noqa: E402



app = QApplication([])
warned: list = []
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QMessageBox.warning = QMessageBox.information = staticmethod(lambda *a, **k: warned.append(a[2]))
REGISTRY.load(task_directories())
flash, relay, reca, ffmpeg = (REGISTRY.get(i) for i in (
    "flashvsr", "relayvsr", "recavsr", "ffmpeg"))
file = data_dir() / "encode_presets.json"


def saved() -> dict:
    return json.loads(file.read_text(encoding="utf-8"))["presets"]


def save_as(name: str, save) -> None:
    widgets.ask_name = lambda *a, **k: name
    save()


def encoding(editor) -> object:
    return next(which for which in editor.lists if which.key == encode_presets.KEY)


def choose(editor, name: str) -> dict:
    """The encoding preset picked on an engine task's page: the task's values after it."""
    which = encoding(editor)
    which.row.combo.setCurrentIndex(which.row.combo.findData(name))
    editor._apply_preset(which)
    return editor.values


def changed(editor, name: str) -> bool:
    return editor.rows[name][0].text().find("●") >= 0


# -- the built-in ones -----------------------------------------------------------------------
store = flash.encodings
names = list(encode_presets.BUILT_IN)
check("FlashVSR+ can use every built-in preset", store.names() == names and store.unusable() == {})
for task in (relay, reca):
    check(f"{task.id}: every built-in one", task.encodings.names() == names
          and task.encodings.unusable() == {},
          str(task.encodings.unusable()))
    values = {**task.default_values(), **task.encodings.values("AV1 SVT")}
    command = task.command(values, "i.mkv", Path("o.mp4"), "py", Path("."))
    check(f"{task.id}: AV1 SVT, its CRF a whole number", task.saved_problems(values) == []
          and command[command.index("--video-codec") + 1] == "libsvtav1"
          and command[command.index("--video-preset") + 1] == "2"
          and command[command.index("--video-quality") + 1] == "16", str(command))
    values = task.default_values()
    check(f"{task.id}: a new task has a shared preset", values["encode_preset"] == "H.264 x264"
          and task.encodings.matches("H.264 x264", values) and values["libx264_quality"] == 16.0
          and task.saved_problems(values) == [])
    check(f"{task.id}: the name is not in the fingerprint or the command",
          task.fingerprint(values) == task.fingerprint({**values, "encode_preset": "x"})
          and "H.264 x264" not in task.command(values, "i.mkv", Path("o.mp4"), "py", Path(".")))
    old = {k: v for k, v in values.items() if k != "encode_preset"}
    check(f"{task.id}: two pages", task.editor_pages == ("Processing", "Encoding"))
    old.update(libx264_preset="fast", libx264_quality=18.0, container=".mkv")
    new = task.upgrade_values(old)
    check(f"{task.id}: values saved before: kept, without a preset", new
          == {"encode_preset": "", **old} and task.saved_problems(new) == []
          and task.summary(new).endswith("· libx264"), task.summary(new))

# -- the options -------------------------------------------------------------------------------
def options(name: str, **changes) -> list[str]:
    preset = encode_presets.BUILT_IN[name]
    return encoding_page.codec_args({**relay.encodings.values(name), **{
        f"{preset.codec}_{key}": value for key, value in changes.items()}})


check("every setting is passed, the tuning too", options("H.264 x264") == [
    "--video-codec", "libx264", "--video-pix-fmt", "yuv420p", "--video-preset", "slow",
    "--video-quality", "16", "--video-tune", "film", "--video-threads", "32",
    "--x264-params=aq-mode=3:bframes=8"], str(options("H.264 x264")))
check("FFV1: format and threads", options("FFV1") == [
    "--video-codec", "ffv1", "--video-pix-fmt", "yuv420p10le", "--video-threads", "0"])
check("the three engines get the same", all(
    encoding_page.codec_args({**task.default_values(), **task.encodings.values(name)})
    == options(name) for task in (flash, relay, reca) for name in names))
check("lossless NVENC: without the built-in AQ, one's own stays",
      options("H.264 NVENC", tune="lossless", params=encode_presets.NVENC + " -aq-strength 4")[-1]
      == "--nvenc-options=-rc vbr -b:v 0 -multipass fullres -rc-lookahead 20 -b_ref_mode middle "
         "-bf 4 -aq-strength 4", options("H.264 NVENC", tune="lossless")[-1])
tune_choices = {item["name"]: [c["value"] if isinstance(c, dict) else c for c in item["choices"]]
                for item in encoding_page.codec_parameters() if item["name"].endswith("_tune")}
check("lossless NVENC: offered for HEVC and H.264, not for AV1 (no such mode on RTX 40)",
      "lossless" in tune_choices["hevc_nvenc_tune"] and "lossless" in tune_choices[
          "h264_nvenc_tune"] and "lossless" not in tune_choices["av1_nvenc_tune"]
      and "uhq" in tune_choices["av1_nvenc_tune"], str(tune_choices["av1_nvenc_tune"]))
check("x265 zerolatency: without the built-in B-frames", options(
    "HEVC x265", tune="zerolatency")[-1] == "--x265-params=" + encode_presets.X265.replace(
        ":bframes=8", ""))
check("no parameters: none passed", not any(
    "params" in arg for arg in options("H.264 x264", params=" ")))

# -- saved from RelayVSR: on the two others -----------------------------------------------------
page = relay.create_editor(None)
page.set_values(relay.default_values())
values = choose(page, "HEVC NVENC")
check("chosen: codec, speed, quality, format, file type; the processing stays",
      values["codec"] == "hevc_nvenc" and values["hevc_nvenc_quality"] == 16.0
      and values["container"] == "auto" and values["preset"] == "4K: Balanced"
      and values["encode_preset"] == "HEVC NVENC")
page.set_values({**values, "hevc_nvenc_quality": 21.0, "container": ".mp4"})
check("● on what differs from the encoding preset", changed(page, "hevc_nvenc_quality")
      and changed(page, "container") and not changed(page, "hevc_nvenc_preset")
      and relay.summary(page.values).endswith("HEVC NVENC*"), relay.summary(page.values))
save_as("Mine", lambda: page._save_preset(encoding(page)))
check("saved in the app's list, everything written out", saved() == {"Mine": {
          "codec": "hevc_nvenc", "preset": "p7", "quality": 21.0, "pixel_format": "yuv420p10le",
          "tune": "uhq", "threads": None, "parameters": encode_presets.HEVC_NVENC,
          "container": ".mp4",
          "audio_fallback": "stop"}}, str(saved()))
check("not among the task's own presets", "Mine" not in relay.presets.names()
      and not changed(page, "hevc_nvenc_quality") and page.values["encode_preset"] == "Mine")
other = reca.create_editor(None)
other.set_values(reca.default_values())
values = choose(other, "Mine")
check("ReCaVSR: the same preset", (values["codec"], values["hevc_nvenc_quality"],
                                   values["container"]) == ("hevc_nvenc", 21.0, ".mp4")
      and reca.output_extension(values, ".avi") == ".mp4")
flash_page = flash.create_editor(None)
flash_page.set_values(flash.default_values())
seen: list[dict] = []
flash_page.edited.connect(seen.append)
flash_encoding = flash_page.encoding
choose(flash_encoding, "Mine")
values = seen[-1]
command = flash.command(values, "in.mkv", Path("engine.mp4"), "py")
check("FlashVSR+: the same preset; the processing stays", (
    values["codec"], values["hevc_nvenc_quality"], values["container"], values["encode_preset"])
      == ("hevc_nvenc", 21.0, ".mp4", "Mine") and values["preset"] == "4K: Balanced"
      and command[command.index("--video-quality") + 1] == "21", str(command))
ffmpeg_page = ffmpeg.create_editor(None)
ffmpeg_page.set_values(ffmpeg.default_values())
values = choose(ffmpeg_page.video, "Mine")
check("FFmpeg: the same preset; the audio stays", (
    values["codec"], values["hevc_nvenc_quality"], values["container"], values["encode_preset"])
      == ("hevc_nvenc", 21.0, ".mp4", "Mine") and "audio_fallback" not in values
      and values["audio_preset"] == ffmpeg.default_values()["audio_preset"]
      and ffmpeg.saved_problems(values) == [] and ffmpeg.output_extension(values, "") == ".mp4"
      and ffmpeg.summary(values).startswith("Mine · "), ffmpeg.summary(values))
check("FFmpeg: every built-in one, and the same settings shown", ffmpeg.encodings.unusable() == {}
      and all(ffmpeg.encodings.values(n).items() <= relay.encodings.values(n).items()
              for n in names))


def rows(form) -> list[str]:
    """The encoding settings shown: their labels without the mark."""
    groups = {p.name: p.group for p in form.parameters}
    return [row[0].text().split("</span>")[-1].replace("● ", "") for name, row in form.rows.items()
            if groups[name] in ENCODING_GROUPS and not row[0].isHidden()]


page.show_page(1)
shared_rows, flash_rows = rows(page), rows(flash_encoding)
check("the same page as FlashVSR+'s", flash_rows == shared_rows and "Parameters" in flash_rows
      and "Audio and chapters" in flash_rows, f"{shared_rows} {flash_rows}")
shown = {}
for name in names:
    choose(flash_encoding, name)
    shown[name] = [n for n, row in flash_encoding.rows.items()
                   if n.endswith("_params") and not row[1].isHidden()]
check("one field of parameters, the chosen codec's (none for ffv1)", [
    len(v) for v in shown.values()] == [1] * 6 + [0], str(shown))

# -- saved from FlashVSR+: all of it on the others -----------------------------------------------
choose(flash_encoding, "HEVC x265")
values = {**flash_encoding.values, "libx265_tune": "grain", "libx265_quality": 15.0,
          "libx265_params": "aq-mode=3", "audio_fallback": "flac"}
flash_page.set_values(values)
save_as("Grain", lambda: flash_encoding._save_preset(encoding(flash_encoding)))
grain = saved()["Grain"]
check("saved with all of FlashVSR+'s settings", grain == {
    "codec": "libx265", "preset": "slow", "quality": 15.0, "pixel_format": "yuv420p10le",
    "tune": "grain", "threads": 32, "parameters": "aq-mode=3", "container": "auto",
    "audio_fallback": "flac"}, str(grain))
check("no ● after saving", not flash_encoding.is_changed())
page = relay.create_editor(None)
page.set_values(relay.default_values())
values = choose(page, "Grain")
check("RelayVSR: all of it", (values["codec"], values["libx265_quality"],
                                      values["audio_fallback"]) == ("libx265", 15.0, "flac")
      and values["libx265_tune"] == "grain" and values["libx265_params"] == "aq-mode=3"
      and relay.saved_problems(values) == [])
page.set_values({**values, "libx265_quality": 17.0})
save_as("Grain", lambda: page._save_preset(encoding(page)))
check("saved over it from RelayVSR", saved()["Grain"]
      == {**grain, "quality": 17.0}, str(saved()["Grain"]))
ffmpeg_page.set_values(ffmpeg.default_values())
values = choose(ffmpeg_page.video, "Grain")
ffmpeg_page.set_values({**values, "libx265_quality": 18.0})
save_as("Grain", lambda: ffmpeg_page.video._save_preset(encoding(ffmpeg_page.video)))
check("saved over it from FFmpeg: the engines' audio setting stays", saved()["Grain"]
      == {**grain, "quality": 18.0}, str(saved()["Grain"]))
page.set_values({**page.values, "codec": "ffv1"})
save_as("Grain", lambda: page._save_preset(encoding(page)))
check("with another codec: that codec's", saved()["Grain"] == {
    "codec": "ffv1", "preset": "", "quality": None, "pixel_format": "yuv420p10le", "tune": "",
    "threads": 0, "parameters": "", "container": "auto", "audio_fallback": "flac"},
      str(saved()["Grain"]))
check("the automatic file type: the same in all of them", [
    [task.output_extension(task.default_values() | task.encodings.values(name), ".avi")
     for name in ("Grain", "H.264 x264")] for task in (flash, relay, reca, ffmpeg)]
    == [[".mp4", ".mp4"]] * 4)

# -- presets a task cannot use -----------------------------------------------------------------
# 10-bit H.264 NVENC: only RTX 50 GPUs encode it; no task offers it (saved by an earlier one).
store.store.put("Ten", "h264_nvenc", {"pixel_format": "yuv420p10le"})
check("a format the encoders do not take: not usable",
      all(set(task.encodings.unusable()) == {"Ten"} for task in (flash, relay, reca, ffmpeg)))
page = relay.create_editor(None)
page.set_values(relay.default_values())
row = encoding(page).row
flags = {n: bool(row.combo.model().item(row.combo.findData(n)).flags()
                 & Qt.ItemFlag.ItemIsEnabled) for n in relay.encodings.names()}
check("greyed out, with why", [n for n, on in flags.items() if not on] == ["Ten"]
      and "h264_nvenc" in row.combo.itemData(row.combo.findData("Ten"),
                                             Qt.ItemDataRole.ToolTipRole), str(flags))
before = dict(page.values)
check("it cannot be applied", choose(page, "Ten") == before)
row.combo.showPopup()
panel = row.combo.panel()
panel.categories.setCurrentRow(0)            # all of them
item = next(panel.items.item(i) for i in range(panel.items.count())
            if panel.items.item(i).text() == "Ten")
panel._clicked(item)
check("the panel: shown, a click does nothing", row.combo.popup_visible()
      and not item.flags() & Qt.ItemFlag.ItemIsEnabled and page.values == before)
row.combo.hidePopup()
check("Organize lists all of them", len(row.combo.organizer.entries()) == len(names) + 3,
      str(len(row.combo.organizer.entries())))

# -- built-ins, delete, categories -------------------------------------------------------------
warned.clear()
before = saved()
save_as("AV1 NVENC", lambda: page._save_preset(encoding(page)))
check("a built-in name is refused", len(warned) == 1 and saved() == before)
choose(page, "AV1 NVENC")
check("a built-in one has no delete", not row.delete_button.isEnabled())
row.combo.organizer.arrangement.save([("Disc", ["Mine"])])
flash_page = flash.create_editor(None)
flash_page.set_values(flash.default_values())
check("categories are shared too", [flash_page.encoding.encode_row.combo.itemText(i)
                                    for i in range(2)] == ["Disc", "Mine"]
      and (data_dir() / "encode_preset_groups.json").is_file())
choose(page, "Mine")
page._delete_preset(encoding(page))
check("deleted for all, the job keeps its values", "Mine" not in store.names()
      and "Mine" not in reca.encodings.names() and page.values["codec"] == "hevc_nvenc"
      and page.values["hevc_nvenc_quality"] == 21.0)

# -- the page ------------------------------------------------------------------------------------
page.set_read_only(True)
check("read-only", not row.combo.isEnabled() and not row.save_button.isEnabled())
if PICTURES is not None:
    theme.apply(theme.BUILT_IN["Light"])
    page = relay.create_editor(None)
    page.set_values({**relay.default_values(), "libx264_quality": 18.0})
    page.show_page(1)
    page.resize(620, 480)
    page.show()
    app.processEvents()
    page.grab().save(str(PICTURES / "encode-page.png"))
    combo = encoding(page).row.combo
    combo.showPopup()
    app.processEvents()
    combo.panel().grab().save(str(PICTURES / "encode-panel.png"))
    combo.hidePopup()

# -- the file --------------------------------------------------------------------------------------
check("read again", encode_presets.EncodePresets(file).user == encode_presets.shared().user)
for text, what in (("{", "not JSON"), ('{"version": 9}', "another version"),
                   ('{"version": 1, "presets": {"a": {"codec": "ffv1"}}}', "missing settings"),
                   ('{"version": 1, "presets": {"a": {"codec": "ffv1", "preset": "", "quality": '
                    '"x", "pixel_format": "yuv420p"}}}', "a quality that is text")):
    file.write_text(text, encoding="utf-8")
    count = len(data_files.LOAD_PROBLEMS)
    read = encode_presets.EncodePresets(file)
    check(f"{what}: set aside and reported", read.user == {} and not file.exists()
          and len(data_files.LOAD_PROBLEMS) == count + 1 and read.names() == names)

sys.exit(finish())
