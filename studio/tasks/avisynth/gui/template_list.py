"""The templates in the lists that show them (the task's settings, Preferences): their
categories, the Organize dialog (``grouped_choice.ArrangeDialog``: categories, order, rename,
delete) and the name to save one under. As the presets', but none is built in."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QMessageBox, QWidget

from studio import grouped_choice
from studio.arrangement import UNSORTED, Arrangement
from studio.grouped_choice import Organizer, PresetHeading, arranged_items

from ..core.storage import app_dir
from ..core.templates import TemplateStore
from ..i18n import tr


def template_arrangement() -> Arrangement:
    return Arrangement(app_dir() / "template_groups.json")


def template_items(top=()) -> list:
    """``fill_choices`` items: ``top``, then the templates in their categories."""
    return arranged_items(template_arrangement(), {
        name: (name, name, False) for name in TemplateStore.current().names()}, top)


def confirm_delete(parent: QWidget, name: str) -> bool:
    return QMessageBox.question(parent, tr("Delete template"), tr(
        "Delete the template {name}? Jobs and workflows that use it cannot start until they "
        "are given another one.").format(name=name)) == QMessageBox.StandardButton.Yes


def template_organizer() -> Organizer:
    def entries():
        return [(name, name, QIcon()) for name in TemplateStore.current().names()]

    def rename(old: str, new: str) -> str:
        store = TemplateStore()
        if new in store.names():
            return tr("A template named {name} already exists.").format(name=new)
        store.rename(old, new)
        return ""

    def delete(parent: QWidget, name: str) -> bool:
        if not confirm_delete(parent, name):
            return False
        TemplateStore().delete(name)
        return True

    return Organizer(template_arrangement(), tr("Templates"), entries, rename, delete)


def ask_template_name(parent: QWidget, title: str, current: str) -> str | None:
    """The name to save a script under: a template to replace (``current`` is offered
    first; asked before) or a new one. None: canceled."""
    names = TemplateStore.current().names()
    name = grouped_choice.ask_name(parent, title, tr("Template name:"), template_items(),
                                   current if current in names else None,
                                   organizer=template_organizer(), refresh=template_items)
    if name is None:
        return None
    if name in TemplateStore.current().names() and QMessageBox.question(
            parent, title, tr("Replace the template {name}?").format(name=name)) \
            != QMessageBox.StandardButton.Yes:
        return None
    return name


def save_template(name: str, text: str, near: str = "") -> None:
    """Save the script; a new one goes to the category of ``near`` (the one it was made
    from)."""
    store = TemplateStore()
    template_arrangement().place(name, near, store.names())
    store.save(name, text)


# -- the list in Preferences ---------------------------------------------------------------
def fill_list(widget: QListWidget) -> None:
    """The templates in their categories, under headings once there are any."""
    widget.clear()
    items = template_items()
    plain = all(item.key == UNSORTED for item in items if isinstance(item, PresetHeading))
    for item in items:
        if isinstance(item, PresetHeading):
            if plain:
                continue
            row = QListWidgetItem(str(item))
            row.setFlags(Qt.ItemFlag.NoItemFlags)
            font = widget.font()
            font.setBold(True)
            row.setFont(font)
        else:
            row = QListWidgetItem(item[0])
            row.setData(Qt.ItemDataRole.UserRole, item[1])
        widget.addItem(row)


def select_in_list(widget: QListWidget, name: str) -> bool:
    for row in range(widget.count()):
        if widget.item(row).data(Qt.ItemDataRole.UserRole) == name:
            widget.setCurrentRow(row)
            return True
    return False
