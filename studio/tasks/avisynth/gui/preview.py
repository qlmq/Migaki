"""Preview: the source frame with the crop box, and the output frame.

Frames are rendered with ffmpeg in a worker thread; only the latest request is
kept while one is rendering. For an AviSynth template the output tab seeks inside
AviSynth (-ss before -i), so heavy filters only run around the shown frame; for an
ffmpeg template it reads the input with the template's filters.
"""

from __future__ import annotations

import copy
import html
import threading
import time
from dataclasses import replace
from fractions import Fraction

from PySide6.QtCore import QObject, QPoint, QRect, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QImage, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDialog, QHBoxLayout, QLabel,
    QMessageBox, QProgressBar, QPushButton, QScrollArea, QSlider, QSpinBox, QStackedWidget,
    QTabWidget, QVBoxLayout, QWidget,
)

from studio.paths import window_settings
from studio.shell import theme as app_theme
from studio.shell.theme import jump_on_click
from studio.widgets import GripSplitter

from ..core.errors import Canceled, JobError
from ..core.job import DONE, RUNNING, Job
from ..core.prep import source_files
from ..core.proc import CancelToken
from ..core.settings import Settings
from ..core.templates import TemplateStore
from ..core import avs, encoder
from ..i18n import tr
from .code_editor import CodeEditor
from .widgets import BackgroundPicker, background_brush, background_text_color
from .job_panel import CropFields, completion_context


def _fps(text: str) -> Fraction:
    try:
        value = Fraction(text)
        return value if value > 0 else Fraction(30000, 1001)
    except (ValueError, ZeroDivisionError):
        return Fraction(30000, 1001)


ZOOMS = (0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0)   # besides Fit (None)


class FrameView(QWidget):
    """A frame scaled to fit (zoom None) or at a fixed zoom, with an optional crop box
    (in source pixels). Inside a scroll area: a zoomed frame larger than it scrolls."""

    scale_changed = Signal()        # the shown scale or the image size changed
    zoom_step = Signal(int)         # Ctrl+wheel: +1 / -1

    def __init__(self, background: str = "#808080"):
        super().__init__()
        self.image: QImage | None = None
        self.message = ""
        self.crop: tuple[int, int, int, int] | None = None
        self.background = background
        self.zoom: float | None = None
        # Rendering a frame: a spinner and a note over the (old) frame.
        self.busy_text = ""
        self.busy_since = 0.0
        self.spin_angle = 0
        self.spin_timer = QTimer(self, interval=80)
        self.spin_timer.timeout.connect(self._spin)

    def set_busy(self, text: str):
        """Show text with a spinner over the frame ("" = done)."""
        if text and not self.busy_text:
            self.busy_since = time.monotonic()
        self.busy_text = text
        if text:
            self.spin_timer.start()
        else:
            self.spin_timer.stop()
        self.update()

    def _spin(self):
        self.spin_angle = (self.spin_angle + 30) % 360
        self.update(self.visibleRegion().boundingRect())

    def _paint_busy(self, painter: QPainter):
        if not self.busy_text:
            return
        elapsed = time.monotonic() - self.busy_since
        text = self.busy_text + (f"  {elapsed:.0f} s" if elapsed >= 1 else "")
        area = self.visibleRegion().boundingRect() or self.rect()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.image is not None and not self.image.isNull():
            painter.fillRect(area, QColor(0, 0, 0, 70))       # the shown frame is stale
        font = painter.font()
        font.setPointSizeF(font.pointSizeF() * 1.1)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        spinner = 18
        width = spinner + 10 + metrics.horizontalAdvance(text) + 32
        height = max(spinner, metrics.height()) + 20
        badge = QRect(0, 0, width, height)
        badge.moveCenter(area.center())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(32, 32, 32, 215))
        painter.drawRoundedRect(badge, 8, 8)
        ring = QRect(badge.left() + 16, badge.center().y() - spinner // 2, spinner, spinner)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 60), 3))
        painter.drawEllipse(ring)
        arc = QPen(app_theme.color("accent").lighter(150), 3)
        arc.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arc)
        painter.drawArc(ring, -self.spin_angle * 16, 100 * 16)
        painter.setPen(QColor("#f0f0f0"))
        painter.drawText(badge.adjusted(spinner + 26, 0, -12, 0),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)

    def set_zoom(self, zoom: float | None):
        self.zoom = zoom
        self._update_size()

    def _update_size(self):
        if self.zoom is None or self.image is None or self.image.isNull():
            self.setMinimumSize(0, 0)
        else:
            self.setMinimumSize(self.shown_size())
        self.update()
        self.scale_changed.emit()

    def shown_size(self) -> QSize:
        """The frame's size on screen."""
        if self.image is None or self.image.isNull():
            return QSize()
        if self.zoom is None:
            return self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QSize(round(self.image.width() * self.zoom), round(self.image.height() * self.zoom))

    def shown_scale(self) -> float:
        if self.image is None or self.image.isNull() or not self.image.width():
            return 0.0
        return self.shown_size().width() / self.image.width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.zoom is None:
            self.scale_changed.emit()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_step.emit(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
        else:
            event.ignore()          # the scroll area scrolls

    def set_background(self, value: str):
        self.background = value
        self.update()

    def set_image(self, image: QImage | None, message: str = ""):
        resized = (image is None) != (self.image is None) or (
            image is not None and self.image is not None and image.size() != self.image.size())
        self.image = image
        if image is None:
            self.message = message
        if resized:
            self._update_size()
        else:
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), background_brush(self.background))
        if self.image is None or self.image.isNull():
            painter.setPen(background_text_color(self.background))
            if not self.busy_text:
                painter.drawText(self.rect().adjusted(12, 12, -12, -12),
                                 Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                                 self.message)
            self._paint_busy(painter)
            painter.end()
            return
        scaled = self.shown_size()
        x = (self.width() - scaled.width()) // 2
        y = (self.height() - scaled.height()) // 2
        target = QRect(QPoint(x, y), scaled)
        # Smooth when shrinking; sharp pixels at 100% and up (to judge crop edges).
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,
                              self.shown_scale() < 1.0)
        painter.drawImage(target, self.image)
        if self.crop:
            sx = scaled.width() / self.image.width()
            sy = scaled.height() / self.image.height()
            left, right, top, bottom = self.crop
            inner = QRect(x + round(left * sx), y + round(top * sy),
                          round((self.image.width() - left - right) * sx),
                          round((self.image.height() - top - bottom) * sy))
            shade = QColor(0, 0, 0, 140)
            painter.fillRect(QRect(target.left(), target.top(), target.width(),
                                   inner.top() - target.top()), shade)
            painter.fillRect(QRect(target.left(), inner.bottom() + 1, target.width(),
                                   target.bottom() - inner.bottom()), shade)
            painter.fillRect(QRect(target.left(), inner.top(), inner.left() - target.left(),
                                   inner.height()), shade)
            painter.fillRect(QRect(inner.right() + 1, inner.top(), target.right() - inner.right(),
                                   inner.height()), shade)
            painter.setPen(QPen(QColor("#ff5252"), 1))
            painter.drawRect(inner.adjusted(0, 0, -1, -1))
        self._paint_busy(painter)
        painter.end()


class _Renderer(QObject):
    """Renders one frame at a time with ffmpeg; keeps only the newest request."""

    done = Signal(object, str)  # QImage or None, error text

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._pending: list[str] | None = None
        self._busy = False

    def request(self, args: list[str]):
        with self._lock:
            self._pending = args
            if self._busy:
                return
            self._busy = True
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            with self._lock:
                args, self._pending = self._pending, None
                if args is None:
                    self._busy = False
                    return
            image, error = self._render(args)
            with self._lock:
                stale = self._pending is not None
            if not stale:
                try:
                    self.done.emit(image, error)
                except RuntimeError:   # the preview was closed meanwhile
                    return

    @staticmethod
    def _render(args: list[str]) -> tuple[QImage | None, str]:
        import subprocess
        from studio.taskkit.process import hidden_console
        try:
            result = subprocess.run(args, capture_output=True, timeout=300, **hidden_console())
        except (OSError, subprocess.TimeoutExpired) as e:
            return None, str(e)
        image = QImage.fromData(result.stdout, "PNG") if result.stdout else QImage()
        if image.isNull():
            text = result.stderr.decode("utf-8", "replace").strip().splitlines()
            return None, "\n".join(text[-8:]) or tr("No frame.")
        return image, ""


INDEXING = "Listing the input's frames (its timestamps jump)"   # translated where shown


def _clock(seconds: float) -> str:
    """H:MM:SS.mmm"""
    millis = max(0, round(seconds * 1000))
    return (f"{millis // 3_600_000}:{millis // 60_000 % 60:02}:{millis // 1000 % 60:02}"
            f".{millis % 1000:03}")


class _Tab(QWidget):
    """A frame view with a frame slider."""

    def __init__(self):
        super().__init__()
        self.view = FrameView()
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.view)
        self.scroll.setWidgetResizable(True)     # Fit: the view is the viewport's size
        app_theme.frameless(self.scroll)
        self.scroll.setMinimumSize(320, 240)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        jump_on_click(self.slider)   # a click moves to that frame (the app's style is Fusion)
        self.frame = QSpinBox()
        self.frame.setKeyboardTracking(False)
        # The frame's time (its start, frame / fps) and the whole length.
        self.fps: Fraction | None = None
        self.frames = 0
        self.time = QLabel()
        self.time.setToolTip(tr("Time of this frame (its start: frame / frame rate) / length"))
        self.time.setMinimumWidth(self.time.fontMetrics().horizontalAdvance(
            "00:00:00.000 / 00:00:00.000"))
        self.time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.frame.valueChanged.connect(lambda _: self._show_time())
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.slider.valueChanged.connect(self.frame.setValue)
        self.frame.valueChanged.connect(self.slider.setValue)
        self.renderer = _Renderer()
        self.renderer.done.connect(self._rendered)
        self.timer = QTimer(singleShot=True, interval=120)
        self.timer.timeout.connect(self.render)
        self.frame.valueChanged.connect(lambda _: self.timer.start())
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Frame")))
        row.addWidget(self.slider, 1)
        row.addWidget(self.frame)
        row.addWidget(self.time)
        self.layout_ = QVBoxLayout(self)
        self.layout_.addWidget(self.scroll, 1)
        self.layout_.addLayout(row)
        self.layout_.addWidget(self.info)

    def set_frames(self, count: int):
        for w in (self.slider, self.frame):
            w.blockSignals(True)
            w.setRange(0, max(0, count - 1))
            w.blockSignals(False)
        self.frames = count
        self._show_time()

    def _show_time(self):
        if not self.fps or not self.frames:
            self.time.setText("")
            return
        self.time.setText(f"{_clock(float(self.frame.value() / self.fps))} / "
                          f"{_clock(float(self.frames / self.fps))}")

    def render(self):
        pass

    def _request(self, args: list[str]):
        """Render a frame (the newest request wins); a spinner shows until it is done."""
        self.view.set_busy(tr("Rendering frame {number}").format(number=self.frame.value()))
        self.renderer.request(args)

    def _rendered(self, image, error: str):
        self.view.set_busy("")
        self.view.set_image(image, error)


class _OpenSignals(QObject):
    stage = Signal(str)
    done = Signal(object, str)      # encoder.JobInput or None, error
    counted = Signal(object, int)   # the JobInput counted, its frames


class SourceTab(_Tab):
    crop_changed = Signal()

    def __init__(self, job: Job, settings: Settings):
        super().__init__()
        self.job = job
        self.settings = settings
        self.fps = Fraction(30000, 1001)
        self.template_crop = (0, 0, 0, 0)
        try:
            self.template_crop = encoder.job_template(job).crop
        except JobError:
            pass
        self.crop = CropFields(4)
        self.crop.set_values(list(self.template_crop), list(job.crop_offset))
        self.crop.edited.connect(self._crop_edited)
        self.layout_.insertWidget(1, self.crop)
        self._probe()
        self._show_crop()

    def _probe(self):
        """Open the job's inputs as the encode reads them (several are joined), off
        the UI thread: the window shows at once, with a spinner meanwhile."""
        self.inputs = None
        job, settings = copy.deepcopy(self.job), self.settings
        # After the DGIndex task the input is its project: show the files it indexes.
        job.inputs = source_files(job.inputs)
        count = len(job.inputs)
        self.view.set_busy(tr("Opening {count} input files").format(count=count) if count > 1
                           else tr("Opening the input"))
        self._open_signals = _OpenSignals(self)
        self._open_signals.stage.connect(self.view.set_busy)
        self._open_signals.done.connect(self._opened)
        self._open_signals.counted.connect(self._counted)
        signals = self._open_signals

        def work():
            try:
                result = encoder.open_inputs(settings, job, encoder.work_dir(settings, job))
                if encoder.needs_index(job, result):
                    signals.stage.emit(tr(INDEXING))
                    encoder.index_input(settings, job, result)
                error = ""
            except (JobError, OSError) as e:
                result, error = None, str(e)
            except Exception as e:  # noqa: BLE001 - show, do not crash the dialog
                result, error = None, tr("Internal error: {error}").format(error=e)
            try:
                signals.done.emit(result, error)
            except RuntimeError:     # the dialog was closed meanwhile
                pass
        threading.Thread(target=work, daemon=True).start()

    def _opened(self, inputs, error: str):
        self.view.set_busy("")
        if inputs is None:
            self.view.set_image(None, error)
            return
        self.inputs = inputs
        info = self.inputs.info
        self.fps = _fps(info.fps)
        frames = info.frames or int(info.duration * self.fps)
        self.width_, self.height_ = info.width, info.height
        self.set_frames(frames)
        self.duration = info.duration
        self._show_crop()
        self.timer.start()
        if info.frames_estimated and not inputs.index:
            self._count(inputs)

    def _count(self, inputs):
        """The frame count is the duration times the frame rate, which can be too many
        (a VOB's duration counts its audio: the last frames would show nothing): count
        the frames meanwhile and set the slider's range again."""
        self.count_token = CancelToken()
        settings, signals, token = self.settings, self._open_signals, self.count_token

        def work():
            try:
                frames = encoder.count_frames(settings, inputs, token)
            except (Canceled, JobError, OSError):
                return
            try:
                signals.counted.emit(inputs, frames)
            except RuntimeError:     # the dialog was closed meanwhile
                pass
        threading.Thread(target=work, daemon=True).start()

    def _counted(self, inputs, frames: int):
        if inputs is not self.inputs or frames <= 0:
            return
        self.inputs.info = replace(self.inputs.info, frames=frames, frames_estimated=False)
        last = self.frame.value()
        self.set_frames(frames)      # (signals blocked: a value past the end is clamped)
        if last > frames - 1:        # it was past the end: show the last frame
            self.timer.start()

    def stop(self):
        token = getattr(self, "count_token", None)
        if token:
            token.cancel()

    def crop_values(self) -> tuple[int, int, int, int]:
        return self.job.effective_crop(self.template_crop)

    def reload_crop(self):
        """The script's default crop may have changed (the offsets are kept)."""
        try:
            self.template_crop = encoder.job_template(self.job).crop
        except JobError:
            return
        self.crop.set_values(list(self.template_crop), list(self.job.crop_offset))
        self._show_crop()

    def _crop_edited(self, index: int, offset: int):
        offsets = list(self.job.crop_offset)
        offsets[index] = offset
        self.job.crop_offset = offsets
        self._show_crop()
        self.crop_changed.emit()

    def _show_crop(self):
        crop = self.crop_values()
        self.view.crop = crop
        self.view.update()
        if getattr(self, "width_", 0):
            w = self.width_ - crop[0] - crop[1]
            h = self.height_ - crop[2] - crop[3]
            odd = " — " + tr("odd values (4:2:0 needs even)") if any(v % 2 for v in crop) else ""
            seeking = (tr("The input's timestamps jump, so its frames are counted instead of "
                          "found by time") if self.inputs and self.inputs.index else
                       tr("Seeking is by time"))
            self.info.setText(
                tr("Source {source} (pixels as stored, no aspect correction) → after crop "
                   "{cropped}").format(source=f"{self.width_}x{self.height_}", cropped=f"{w}x{h}")
                + odd + ". " + seeking + "; "
                + tr("the frame may differ slightly from the script's numbering."))

    def render(self):
        try:
            ffmpeg = self.settings.tool_path("ffmpeg")
        except JobError as e:
            self.view.set_image(None, str(e))
            return
        if self.inputs is None:
            return
        if self.inputs.index:
            args, select = self.inputs.index.frame(self.frame.value())
            args += ["-vf", select, "-fps_mode", "passthrough"]
        else:
            args = ["-ss", f"{float(self.frame.value() / self.fps):.3f}", *self.inputs.args()]
        self._request([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", *args,
                               "-frames:v", "1", "-an", "-f", "image2pipe", "-c:v", "png", "-"])


class _BuildSignals(QObject):
    progress = Signal(int, int)
    finished = Signal(object, str)   # encoder.Source or None, error


class ScriptPanel(QWidget):
    """Beside the output frame: the job's script, to edit and rebuild, and the script
    that was really run (with the variables and plugin folders on top; AviSynth counts
    its errors' lines there)."""

    edited = Signal()           # the job's script changed

    def __init__(self, job: Job, settings: Settings):
        super().__init__()
        self.job = job
        self.settings = settings
        self._loading = False
        self.built_text = ""            # the job's script as of the last build
        self.tabs = QTabWidget()

        self.state = QLabel()
        self.state.setWordWrap(True)
        self.editor = CodeEditor()
        self.editor.completer.context = lambda: completion_context(job)
        self.editor.textChanged.connect(self._edited)
        self.reset_button = QPushButton(tr("Reset to template"))
        self.reset_button.setAutoDefault(False)
        self.reset_button.setToolTip(tr("Drop this job's changes and use the template again."))
        self.reset_button.clicked.connect(self._reset)
        own = QWidget()
        layout = QVBoxLayout(own)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.addWidget(self.state)
        layout.addWidget(self.editor, 1)
        layout.addWidget(self.reset_button, alignment=Qt.AlignmentFlag.AlignLeft)

        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.generated = CodeEditor()
        self.generated.setReadOnly(True)
        made = QWidget()
        layout = QVBoxLayout(made)
        layout.setContentsMargins(4, 6, 4, 4)
        layout.addWidget(self.note)
        layout.addWidget(self.generated, 1)

        self.tabs.addTab(own, tr("Job script"))
        self.tabs.addTab(made, tr("Generated"))
        self.tabs.setTabToolTip(1, tr("What was really run, with the line numbers of the errors"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 0, 0, 0)
        layout.addWidget(self.tabs)
        self.set_generated("", tr("Build the script to see what is run."))
        self.load()

    def _template_text(self) -> str:
        return encoder.template_text(self.job.template)

    def _locked(self) -> bool:
        return self.job.status in (RUNNING, DONE)

    def load(self):
        self._loading = True
        self.editor.setPlainText(self.job.script or self._template_text())
        self._loading = False
        self._update_state()

    def _update_state(self):
        locked = self._locked()
        self.editor.setReadOnly(locked)
        template = TemplateStore.current().find(self.job.template)
        self.reset_button.setEnabled(bool(self.job.script) and template is not None and not locked)
        if self.job.script:
            text = (f"<b style='color:{app_theme.hex_color('changed')}'>"
                    + (tr("Edited for this job") + "</b> " + tr("(the template is unchanged).")
                       if template else tr("This job's own script") + "</b>"))
        else:
            text = tr("From the template {name}.").format(
                name=f"<b>{html.escape(template)}</b>") if template else tr("There is no script yet.")
            if not locked:
                text += " " + tr("Changes are for this job only.")
        if locked:
            text += " <i>" + tr("(read-only: running or finished; Reset the job to edit)") + "</i>"
        self.state.setText(text)

    def _edited(self):
        if self._loading:
            return
        if self._locked():              # it started running meanwhile
            self.load()
            return
        text = self.editor.toPlainText()
        # Identical to the template: not edited (follows later template changes).
        self.job.script = "" if text == self._template_text() else text
        self.editor.mark_error(None, move=False)
        self._update_state()
        self.edited.emit()

    def _reset(self):
        if QMessageBox.question(self, tr("Reset to template"), tr("Drop this job's script changes?")) \
                != QMessageBox.StandardButton.Yes or self._locked():
            return
        self.job.script = ""
        self.load()
        self.edited.emit()

    def set_generated(self, text: str, note: str):
        self.generated.setPlainText(text)
        self.note.setText(note)

    def show_error(self, message: str):
        """Mark the line the error names, in the generated script and in the job's."""
        line = avs.script_error_line(message, encoder.SCRIPT_NAME)
        generated = self.generated.toPlainText()
        self.generated.mark_error(line if generated else None)
        own = avs.template_line(generated, self.built_text, line) if line and generated else None
        # (Edited since it was built: the line may be another one now.)
        if (self.job.script or self._template_text()) != self.built_text:
            own = None
        self.editor.mark_error(own)
        if line and generated and not own:
            self.tabs.setCurrentIndex(1)


class OutputTab(_Tab):
    script_edited = Signal()

    def __init__(self, job: Job, settings: Settings):
        super().__init__()
        self.job = job
        self.settings = settings
        self.script = None               # encoder.Source once built
        self.token: CancelToken | None = None
        self.dirty = True
        self.signals = _BuildSignals()
        self.signals.progress.connect(self._progress)
        self.signals.finished.connect(self._built)

        # The frame and the scripts side by side.
        self.scripts = ScriptPanel(job, settings)
        self.scripts.edited.connect(self._script_edited)
        self.layout_.removeWidget(self.scroll)
        self.splitter = GripSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.scroll)
        self.splitter.addWidget(self.scripts)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setCollapsible(0, False)
        self.splitter.setCollapsible(1, False)
        self.layout_.insertWidget(0, self.splitter, 1)

        self.build_button = QPushButton(tr("Build script"))
        self.build_button.setToolTip(tr("Write the script and show its output (Ctrl+Enter or F5)"))
        self.build_button.clicked.connect(lambda: self.build(ask=True))
        for key in ("Ctrl+Return", "Ctrl+Enter", "F5"):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda: self.build(ask=True))
        self.changed_note = QLabel()
        app_theme.themed(self.changed_note, "color: @changed;")
        self.scripts_button = QPushButton(tr("Scripts"))
        self.scripts_button.setCheckable(True)
        self.scripts_button.setChecked(True)
        self.scripts_button.setAutoDefault(False)
        self.scripts_button.setToolTip(tr("Show the job's script and the generated one"))
        self.scripts_button.toggled.connect(self.scripts.setVisible)
        self.cancel_button = QPushButton(tr("Cancel"))
        self.cancel_button.clicked.connect(self._cancel)
        self.cancel_button.hide()
        self.bar = QProgressBar()
        self.bar.hide()
        row = QHBoxLayout()
        row.addWidget(self.build_button)
        row.addWidget(self.changed_note)
        row.addWidget(self.bar, 1)
        row.addWidget(self.cancel_button)
        row.addStretch(0)
        row.addWidget(self.scripts_button)
        self.layout_.insertLayout(1, row)
        self.view.set_image(None, tr("Build the script to see the output."))

    def build(self, ask: bool = True):
        if self.token:
            return
        if self.job.status == RUNNING:      # it reads the same files in the work folder
            self._failed(tr("The job is being encoded: its script cannot be rebuilt now."))
            return
        try:
            # (Preprocessing is the app's DGIndex task: its project is the input here.)
            prepared = encoder.prepare(self.job, self.settings)
        except JobError as e:
            self._failed(str(e))
            return
        self.token = CancelToken()
        self.changed_note.setText("")
        self.scripts.built_text = prepared.template.text
        self.script_path = prepared.work / encoder.SCRIPT_NAME
        self.script_time = self._script_time()
        self.build_button.setEnabled(False)
        self.cancel_button.show()
        self.bar.show()
        self.bar.setRange(0, 0)
        job = copy.deepcopy(self.job)
        threading.Thread(target=self._work, args=(job, prepared, self.token), daemon=True).start()

    def _work(self, job: Job, prepared, token: CancelToken):
        callbacks = encoder.Callbacks(
            log=lambda level, message: None,
            progress=lambda done, total, fps: self.signals.progress.emit(done, total))
        try:
            source = encoder.build_source(job, prepared, self.settings, token, callbacks)
            self.signals.finished.emit(source, "")
        except Canceled:
            self.signals.finished.emit(None, tr("Canceled."))
        except JobError as e:
            self.signals.finished.emit(None, str(e))
        except Exception as e:  # noqa: BLE001 - show, do not crash the dialog
            self.signals.finished.emit(None, tr("Internal error: {error}").format(error=e))

    def _progress(self, done: int, total: int):
        self.bar.setRange(0, total)
        self.bar.setValue(done)

    def _cancel(self):
        if self.token:
            self.token.cancel()

    def _script_time(self) -> int:
        try:
            return self.script_path.stat().st_mtime_ns
        except OSError:
            return 0

    def _show_generated(self, source):
        """The script this build wrote (none if it failed before that)."""
        if source is not None or self._script_time() not in (0, self.script_time):
            try:
                text = encoder.read_script(self.script_path)
            except OSError as e:
                self.scripts.set_generated("", str(e))
                return
            self.scripts.set_generated(text, str(self.script_path))
        else:
            self.scripts.set_generated("", tr("The last build failed before the script was written."))

    def _script_edited(self):
        self.dirty = True
        self.changed_note.setText(tr("Script changed: rebuild to see it (Ctrl+Enter)"))
        self.script_edited.emit()

    def _failed(self, error: str):
        self.script = None          # job.avs may be the broken one now
        self.dirty = True
        self.view.set_image(None, error)
        self.info.setText("")
        self.scripts.show_error(error)

    def _rendered(self, image, error: str):
        if error and self.script:
            error = encoder.explain_line(error, self.script.path, self.scripts.built_text)
        super()._rendered(image, error)
        if not self.changed_note.text():
            self.scripts.show_error(error)

    def _built(self, result, error: str):
        edited = bool(self.changed_note.text())     # while it was being built
        self.token = None
        self._show_generated(result)
        self.build_button.setEnabled(True)
        self.build_button.setText(tr("Rebuild script"))
        self.cancel_button.hide()
        self.bar.hide()
        if result is None:
            self._failed(error)
            return
        self.scripts.show_error("")
        self.script = result
        self.dirty = edited
        info = result.info
        self.fps = _fps(info.fps)
        self.set_frames(info.frames)
        self.info.setText(tr("Script output {description}.").format(description=info.describe())
                          + f"  {result.path}")
        self.render()

    def render(self):
        """The last built script's frame (also while the edited one is not built yet)."""
        if not self.script or self.token:
            return
        try:
            ffmpeg = self.settings.tool_path("ffmpeg")
        except JobError as e:
            self.view.set_image(None, str(e))
            return
        # A quarter frame early: AviSynth starts one frame before at most, and
        # ffmpeg's accurate seek drops it.
        seconds = max(0.0, float((self.frame.value() - Fraction(1, 4)) / self.fps))
        self._request([ffmpeg, "-hide_banner", "-nostdin", "-v", "error",
                               *self.script.input_args(seconds),
                               "-frames:v", "1", "-an", "-f", "image2pipe", "-c:v", "png", "-"])

    def stop(self):
        self._cancel()


SEGMENT_STYLE = (
    "QPushButton {{ padding: 6px 16px; border: 1px solid @accent; background: @base; "
    "color: @accent; {radius} }}"
    "QPushButton:hover:!checked {{ background: @hover; }}"
    "QPushButton:checked {{ background: @accent; color: @selection_text; font-weight: bold; }}")


class PreviewDialog(QDialog):
    """Preview of one job. Crop edits apply to the job."""

    job_changed = Signal()

    def __init__(self, job: Job, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Preview — {name}").format(name=job.input.name))
        self.resize(900, 640)
        settings = Settings.load()
        self.source = SourceTab(job, settings)
        self.output = OutputTab(job, settings)
        self.source.crop_changed.connect(self._crop_changed)
        self.output.script_edited.connect(self._script_edited)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.source)
        self.pages.addWidget(self.output)

        # A segmented toggle (clearer than tabs): which view is shown.
        self.toggle = QButtonGroup(self)
        self.toggle.setExclusive(True)
        switch = QHBoxLayout()
        switch.setSpacing(0)
        for page, (text, tip) in enumerate((
                (tr("Source + crop"), tr("The input as decoded, with the crop box")),
                (tr("Output (template applied)"), tr("The script's output: the template applied "
                                                     "to the end")))):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setToolTip(tip)
            bold = button.font()
            bold.setBold(True)   # the checked one is bold: room for that
            button.setMinimumWidth(QFontMetrics(bold).horizontalAdvance(text) + 40)
            app_theme.themed(button, SEGMENT_STYLE.format(
                radius="border-top-left-radius: 4px; border-bottom-left-radius: 4px;"
                if page == 0 else
                "border-top-right-radius: 4px; border-bottom-right-radius: 4px; "
                "border-left: none;"))
            self.toggle.addButton(button, page)
            switch.addWidget(button)
        switch.addStretch(1)
        self.zoom = QComboBox()
        self.zoom.addItem(tr("Fit"), None)
        for zoom in ZOOMS:
            self.zoom.addItem(f"{zoom:.0%}", zoom)
        self.zoom.setToolTip(tr("Display size (Ctrl+wheel on the frame to change it)"))
        self.zoom.currentIndexChanged.connect(lambda _: self._set_zoom(self.zoom.currentData()))
        self.scale_label = QLabel()
        self.scale_label.setMinimumWidth(110)
        app_theme.muted(self.scale_label)
        for tab in (self.source, self.output):
            tab.view.scale_changed.connect(self._show_scale)
            tab.view.zoom_step.connect(self._zoom_step)
        # (The row has no spacing: the toggle's two buttons touch.)
        switch.addWidget(QLabel(tr("Zoom")))
        switch.addSpacing(6)
        switch.addWidget(self.zoom)
        switch.addSpacing(8)
        switch.addWidget(self.scale_label)
        switch.addSpacing(16)
        self.background = BackgroundPicker(settings.preview_background)
        self.background.setToolTip(tr("Background behind the frame (this window only; the "
                                      "default is in Preferences > AviSynth > Preview)"))
        self.background.changed.connect(self._set_background)
        self._set_background(self.background.value)
        switch.addWidget(QLabel(tr("Background")))
        switch.addSpacing(6)
        switch.addWidget(self.background)
        self.toggle.button(0).setChecked(True)
        # Open at the video's 100%; the window grows to show the frame once it arrives
        # (once for each view: the output has the scripts beside it).
        self.fitted: set[_Tab] = set()
        self.zoom.setCurrentIndex(self.zoom.findData(1.0))
        self.toggle.idToggled.connect(self._view_toggled)
        state = self._window_settings()
        if state.value("preview_geometry"):     # where it was closed last time
            self.restoreGeometry(state.value("preview_geometry"))
        self.output.scripts_button.setChecked(state.value("preview_scripts", True, type=bool))
        width = state.value("preview_scripts_width", 460, type=int)
        self.output.splitter.setSizes([max(200, self.width() - width), width])

        close = QPushButton(tr("Close"))
        close.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.addLayout(switch)
        layout.addWidget(self.pages, 1)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

    def _current_tab(self) -> _Tab:
        return self.pages.currentWidget()  # type: ignore[return-value]

    def _set_zoom(self, zoom: float | None):
        for tab in (self.source, self.output):
            bars = (tab.scroll.horizontalScrollBar(), tab.scroll.verticalScrollBar())
            # Keep the same spot in the middle of the view.
            centers = [(b.value() + b.pageStep() / 2) / max(1, b.maximum() + b.pageStep())
                       for b in bars]
            tab.view.set_zoom(zoom)

            def restore(bars=bars, centers=centers):
                for bar, center in zip(bars, centers):
                    bar.setValue(round(center * (bar.maximum() + bar.pageStep())
                                       - bar.pageStep() / 2))
            QTimer.singleShot(0, restore)
        self._show_scale()

    def _zoom_step(self, step: int):
        """Ctrl+wheel: the next zoom up or down from the scale shown now."""
        scale = self._current_tab().view.shown_scale() or 1.0
        if step > 0:
            zoom = next((z for z in ZOOMS if z > scale + 1e-6), ZOOMS[-1])
        else:
            zoom = next((z for z in reversed(ZOOMS) if z < scale - 1e-6), ZOOMS[0])
        self.zoom.setCurrentIndex(self.zoom.findData(zoom))

    def _fit_window(self, view: FrameView):
        """Once: make the window big enough for the frame at the current zoom (within
        the screen). It grows to the right and down: the corner stays, unless the
        window would leave the screen."""
        tab = self._current_tab()
        self.fitted.add(tab)
        need = view.minimumSize() - tab.scroll.viewport().size()
        if need.width() <= 0 and need.height() <= 0 or self.isMaximized():
            return
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        frame = self.frameGeometry().size() - self.geometry().size()  # title bar, borders
        width = min(self.width() + max(0, need.width()), screen.width() - frame.width())
        height = min(self.height() + max(0, need.height()), screen.height() - frame.height())
        corner = self.frameGeometry().topLeft()
        x = max(screen.left(), min(corner.x(), screen.right() + 1 - width - frame.width()))
        y = max(screen.top(), min(corner.y(), screen.bottom() + 1 - height - frame.height()))
        self.resize(width, height)
        if (x, y) != (corner.x(), corner.y()):
            self.move(x, y)

    def _show_scale(self):
        view = self._current_tab().view
        if view.image is None or view.image.isNull():
            self.scale_label.setText("")
            return
        if self._current_tab() not in self.fitted and self.isVisible() and view.zoom is not None:
            QTimer.singleShot(0, lambda: self._fit_window(view))
        shown = view.shown_size()
        self.scale_label.setText(f"{view.shown_scale():.0%} · {shown.width()}x{shown.height()}")
        self.scale_label.setToolTip(tr("Frame {size}, shown at {shown} ({scale})").format(
            size=f"{view.image.width()}x{view.image.height()}",
            shown=f"{shown.width()}x{shown.height()}", scale=f"{view.shown_scale():.1%}"))

    def _set_background(self, value: str):
        for tab in (self.source, self.output):
            tab.view.set_background(value)

    def _script_edited(self):
        self.source.reload_crop()       # its '# @crop:'
        self.job_changed.emit()

    def _crop_changed(self):
        self.output.dirty = True
        self.job_changed.emit()

    def _view_toggled(self, page: int, checked: bool):
        if not checked:
            return
        self.pages.setCurrentIndex(page)
        self._show_scale()
        if self.pages.widget(page) is self.output and self.output.dirty and self.output.script:
            self.output.build(ask=False)

    @staticmethod
    def _window_settings() -> QSettings:
        """The app's window.ini, in the AviSynth task's group."""
        state = window_settings()
        state.beginGroup("avisynth")
        return state

    def done(self, result):
        self.output.stop()
        self.source.stop()
        state = self._window_settings()
        state.setValue("preview_geometry", self.saveGeometry())
        state.setValue("preview_scripts", self.output.scripts_button.isChecked())
        if self.output.scripts.width() and self.output in self.fitted:
            state.setValue("preview_scripts_width", self.output.scripts.width())
        super().done(result)
