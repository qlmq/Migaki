"""The AviSynth task's shared settings in the app's Preferences: AvsBatch's options
pages (its gui/options_dialog.py, not copied) without its dialog. General (chapters of
new jobs), the plugin folders, the preview's background, the AVS editors' font and
colors, and the templates (saved by the page itself)."""

from __future__ import annotations

from studio.taskkit.base import SettingsPage, TaskSettings

from .gui.settings_dialog import SettingsPages
from .gui.template_editor import TemplatePage

# (key, title, description), in the sidebar's order
PAGES = (
    ("general", "General", "Chapters of new jobs."),
    ("avisynth", "Plugin folders",
     "Every generated script calls AddAutoloadDir() for them, in this order."),
    ("appearance", "Preview", "The preview's background."),
    ("editor", "Editor", "Font and colors of the AVS editors."),
    ("templates", "Templates",
     "The scripts AviSynth tasks start from. Save changes a template at once, for all the "
     "jobs and workflows that use it."),
)


class AvisynthSettings(TaskSettings):
    def __init__(self):
        self.general = SettingsPages()
        self.templates = TemplatePage()
        widgets = {"general": self.general, "avisynth": self.general.plugins_page,
                   "appearance": self.general.appearance_page,
                   "editor": self.general.editor_page, "templates": self.templates}
        super().__init__([SettingsPage(key, title, description, widgets[key])
                          for key, title, description in PAGES])

    def apply(self) -> bool:
        self.general.save()
        return True

    def can_close(self) -> bool:
        if self.templates.editor.document().isModified():
            self.show_page("templates")
        return self.templates.confirm_discard()

    def show_detail(self, key: str, detail: str) -> None:
        if key == "templates":
            self.templates.select(detail)
