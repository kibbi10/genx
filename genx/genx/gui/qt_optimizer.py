"""Grouped optimizer settings using the model and solver configuration metadata."""

from PySide6.QtCore import QLocale
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGroupBox, QHBoxLayout, QLineEdit, QRadioButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)


class FloatSpinBox(QDoubleSpinBox):
    def textFromValue(self, value):
        text = super().textFromValue(value)
        separator = self.locale().decimalPoint()
        if separator in text:
            whole, fraction = text.split(separator, 1)
            return whole + separator + fraction.rstrip("0").ljust(4, "0")
        return text


class OptimizerDialog(QDialog):
    def __init__(self, parent, options):
        super().__init__(parent)
        self.setWindowTitle("Optimizer Settings")
        self.controls = {}
        self.fields = {
            field.name: (getattr(options, field.name), field.metadata.get("genx", {}))
            for field in options.get_fields()
            if isinstance(getattr(options, field.name), (bool, int, float, str))
        }
        contents = QWidget()
        columns = QHBoxLayout(contents)
        left, right = QVBoxLayout(), QVBoxLayout()
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)
        left.addStretch()
        for index, (title, entries) in enumerate(options.groups.items()):
            target = left if title in {"FOM", "Fitting"} or (not title and index == 0) else right
            self.add_section(target, title or "General", entries)
        left.addStretch()
        right.addStretch()
        scroll = QScrollArea()
        scroll.setWidget(contents)
        scroll.setWidgetResizable(True)
        layout = QVBoxLayout(self)
        layout.addWidget(scroll)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(740, min(680, contents.sizeHint().height() + 76))

    def add_section(self, target, title, entries):
        box = QGroupBox(title)
        form = QFormLayout(box)
        target.addWidget(box)
        for entry in entries:
            if isinstance(entry, str):
                if entry in self.fields and entry not in self.controls:
                    label, control = self.add_control(entry)
                    form.addRow(label, control) if label else form.addRow(control)
            elif self.is_choice_row(entry):
                self.add_choice_row(form, entry)
            else:
                row = QWidget()
                layout = QHBoxLayout(row)
                layout.setContentsMargins(0, 0, 0, 0)
                for name in entry:
                    if name not in self.fields or name in self.controls:
                        continue
                    label, control = self.add_control(name)
                    pair = QFormLayout()
                    pair.setContentsMargins(0, 0, 0, 0)
                    pair.addRow(label, control) if label else pair.addRow(control)
                    layout.addLayout(pair)
                form.addRow(row)

    def is_choice_row(self, entry):
        return (
            len(entry) == 4 and entry[0] not in self.fields
            and isinstance(self.fields.get(entry[1], (None,))[0], bool)
            and all(name in self.fields and name not in self.controls for name in entry[1:])
        )

    def add_choice_row(self, form, entry):
        label, choice, first, second = entry
        box = QGroupBox(label.rstrip(":"))
        fields = QFormLayout(box)
        buttons = QButtonGroup(box)
        options = []
        for name in (first, second):
            title, widget = self.add_control(name)
            radio = QRadioButton(title)
            buttons.addButton(radio)
            fields.addRow(radio, widget)
            radio.toggled.connect(widget.setEnabled)
            widget.setEnabled(False)
            options.append(radio)
        options[0 if self.fields[choice][0] else 1].setChecked(True)
        self.controls[choice] = options[0].isChecked
        form.addRow(box)

    def add_control(self, name):
        value, meta = self.fields[name]
        label = meta.get("label", name.replace("_", " "))
        if "selection" in meta:
            control = QComboBox()
            choices = list(meta["selection"])
            if value not in choices:
                choices.insert(0, value)
            for choice in choices:
                control.addItem(str(choice), choice)
            control.setCurrentIndex(choices.index(value))
            read = control.currentData
        elif isinstance(value, bool):
            control = QCheckBox(label)
            label = ""
            control.setChecked(value)
            read = control.isChecked
        elif isinstance(value, int):
            control = QSpinBox()
            control.setRange(min(meta.get("pmin", -2147483648), value), max(meta.get("pmax", 2147483647), value))
            control.setValue(value)
            read = control.value
        elif isinstance(value, float):
            control = FloatSpinBox()
            control.setLocale(QLocale.c())
            control.setDecimals(15)
            control.setRange(min(meta.get("pmin", -1e100), value), max(meta.get("pmax", 1e100), value))
            control.setSingleStep(meta.get("step", 0.01))
            control.setValue(value)
            initial = control.value()
            read = lambda: value if control.value() == initial else control.value()
        else:
            control = QLineEdit(str(value))
            read = control.text
        control.setObjectName(name)
        control.setToolTip(meta.get("description", ""))
        self.controls[name] = read
        return label, control

    def values(self):
        return {name: value() for name, value in self.controls.items()}
