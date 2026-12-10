"""Qt forms for GenX configuration."""
from PySide6.QtCore import QLocale
from PySide6.QtGui import QDoubleValidator, QIntValidator
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QLineEdit,
    QMessageBox, QScrollArea, QVBoxLayout, QWidget,
)


def edit_values(parent, title, fields, sections=None):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    container = QWidget()
    forms = {}
    if sections:
        panel = QVBoxLayout(container)
        for section, names in sections.items():
            box = QGroupBox(section)
            form = QFormLayout(box)
            panel.addWidget(box)
            forms.update((name, form) for name in names)
    else:
        form = QFormLayout(container)
        forms = dict.fromkeys(fields, form)
    controls = {}
    for name, (value, metadata) in fields.items():
        if "selection" in metadata:
            widget = QComboBox()
            choices = list(metadata["selection"])
            if value not in choices:
                choices.insert(0, value)
            for item in choices:
                widget.addItem(str(item), item)
            widget.setCurrentText(str(value))
        elif isinstance(value, bool):
            widget = QCheckBox()
            widget.setChecked(value)
        else:
            widget = QLineEdit("" if value is None else str(value))
            if type(value) is int:
                validator = QIntValidator(metadata.get("pmin", -2147483648), metadata.get("pmax", 2147483647), widget)
                validator.setLocale(QLocale.c())
                widget.setValidator(validator)
            elif type(value) is float:
                validator = QDoubleValidator(widget)
                validator.setBottom(metadata.get("pmin", -float("inf")))
                validator.setTop(metadata.get("pmax", float("inf")))
                validator.setLocale(QLocale.c())
                widget.setValidator(validator)
        widget.setToolTip(metadata.get("description", ""))
        forms[name].addRow(metadata.get("label", name.replace("_", " ").capitalize()), widget)
        controls[name] = widget
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(container)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout = QVBoxLayout(dialog)
    layout.addWidget(scroll)
    layout.addWidget(buttons)
    dialog.resize(460, min(620, 95 + len(fields) * 32))

    while dialog.exec() == QDialog.DialogCode.Accepted:
        values = {}
        for name, widget in controls.items():
            value, metadata = fields[name]
            if isinstance(widget, QCheckBox):
                values[name] = widget.isChecked()
            elif isinstance(widget, QComboBox):
                values[name] = widget.currentData()
            elif widget.hasAcceptableInput():
                text = widget.text()
                values[name] = (text or None) if value is None else type(value)(text)
            else:
                QMessageBox.warning(dialog, title, f"Check the value for {name.replace('_', ' ')}.")
                break
        else:
            return values
    return None


def edit_loader_settings(loader, columns, has_text_options=False, minimum_column=0):
    fields = {
        name: (getattr(loader, name), {"label": label, "pmin": minimum_column})
        for name, label in columns.items()
    }
    if has_text_options:
        fields.update({
            "comment": (loader.comment, {}),
            "skip_rows": (loader.skip_rows, {"pmin": 0}),
            "delimiter": (loader.delimiter, {"description": "Leave empty for whitespace-separated data."}),
        })
    values = edit_values(loader.parent, "Data Loader Settings", fields)
    if values is not None:
        if has_text_options:
            for option in ("comment", "delimiter"):
                values[option] = values[option] or None
        for name, value in values.items():
            setattr(loader, name, value)
