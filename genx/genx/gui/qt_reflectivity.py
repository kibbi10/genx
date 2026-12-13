"""Frontend tools for reflectivity models and simulated SLD profiles."""
from textwrap import dedent

import numpy as np

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QInputDialog, QPlainTextEdit, QTabWidget, QVBoxLayout,
)

from ..model import Model
from ..plugins.add_ons.help_modules.reflectivity_utils import SampleBuilder, avail_models
from .qt_diagnostics import report_error


def new_script(parent, number_of_datasets):
    model_name, accepted = QInputDialog.getItem(
        parent, "New Reflectivity Model", "Model type", avail_models, editable=False
    )
    if not accepted:
        return None
    builder = SampleBuilder(Model())
    builder.BuildNewModel(builder.GetNewModelScript(f"models.{model_name}", number_of_datasets))
    builder.write_model_script(
        ["Specular"] * number_of_datasets,
        ["inst"] * number_of_datasets,
        [["d.x"] for _ in range(number_of_datasets)],
        [[] for _ in range(number_of_datasets)],
        [],
        {"inst": builder.model.Instrument()},
    )
    return builder.GetModel().get_script()


def edit_sections(parent, script, number_of_datasets):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Reflectivity Model")
    tabs = QTabWidget()
    layout = QVBoxLayout(dialog)
    layout.addWidget(tabs)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    builder = SampleBuilder(None)
    editors = {}
    for name in ["Sample", "Instrument", "Parameters", *(f"Dataset {i}" for i in range(number_of_datasets))]:
        try:
            segment = builder.find_code_segment(script, name)
        except LookupError:
            continue
        editor = QPlainTextEdit(dedent(segment).rstrip("\n"))
        tabs.addTab(editor, name)
        editors[name] = editor
    if not editors:
        raise ValueError("The current script has no GenX reflectivity sections.")
    dialog.resize(750, 480)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    for name, editor in editors.items():
        if editor.document().isModified():
            script = builder.insert_code_segment(script, name, editor.toPlainText().rstrip() + "\n")
    return script


def sld_series(model):
    module = model.script_module
    profiles = getattr(module, "SLD", ())
    if isinstance(profiles, dict):
        profiles = [profiles]
    if not isinstance(profiles, (tuple, list)) or not profiles:
        sample, instrument = getattr(module, "sample", None), getattr(module, "inst", None)
        if sample is not None and instrument is not None and hasattr(sample, "SimSLD"):
            profiles = [sample.SimSLD(None, None, instrument)]

    series = {}
    units = []
    for index, profile in enumerate(profiles):
        if not isinstance(profile, dict) or "z" not in profile:
            continue
        if index >= len(model.data):
            break
        dataset = model.data[index]
        if not dataset.show:
            continue
        unit = profile.get("SLD unit")
        if unit and unit not in units:
            units.append(unit)
        for key, values in profile.items():
            if key in ("z", "SLD unit", "Mass Density"):
                continue
            if np.shape(values) == np.shape(profile["z"]) and np.any(values):
                series[index, key] = profile["z"], values, {"label": f"{dataset.name} · {key}"}
    return series, ", ".join(units)


def read_sample(model, compile_script=True):
    from ..models.lib.refl_base import ReflBase
    from ..plugins.add_ons.help_modules.reflectivity_utils import SampleHandler

    builder = SampleBuilder(model)
    section = builder.find_sample_section()
    if section is None:
        raise ValueError("The model script needs a GenX Sample section.")
    if compile_script:
        builder.CompileScript()
    names, expressions = builder.find_layers_stacks(section)
    module = model.script_module
    if not isinstance(module.sample, ReflBase):
        raise ValueError("Use Edit Reflectivity Script Sections for this model type.")
    for name, keywords in expressions.items():
        getattr(module, name)._ca.update(keywords)
    handler = SampleHandler(module.sample, names)
    handler.set_model(module.model)
    return handler


def edit_sample(parent, script, handler, material=None):
    import ast
    import keyword

    from PySide6.QtWidgets import QHBoxLayout, QListWidget, QMessageBox, QPushButton

    from .qt_settings import edit_values

    dialog = QDialog(parent)
    dialog.setWindowTitle("Reflectivity Sample")
    layout = QVBoxLayout(dialog)
    components = QListWidget()
    layout.addWidget(components)
    controls = QHBoxLayout()
    layout.addLayout(controls)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    changed = False

    if material is not None:
        formula, density = material
        layers = {
            name: row for row, name in enumerate(handler.names)
            if {"sld_x", "sld_n"} <= handler.getItem(row)._ca.keys()
            or {"f", "b", "dens"} <= handler.getItem(row)._ca.keys()
        }
        if not layers:
            raise ValueError("This sample has no layers that accept a material from the database.")
        name, accepted = QInputDialog.getItem(
            parent, "Apply Material", f"Apply {formula} to layer", list(layers), editable=False
        )
        if not accepted:
            return None
        layer = handler.getItem(layers[name])
        if "sld_n" in layer._ca:
            layer._ca.update(sld_x=f"10*{density}*({formula.f()})", sld_n=f"10*{density}*({formula.b()})")
        else:
            layer._ca.update(f=formula.f(), b=formula.b(), dens=density)
        return SampleBuilder(None).insert_code_segment(script, "Sample", "\n".join(handler.getCode()))

    def populate(row):
        components.clear()
        components.addItems(handler.getStringList())
        components.setCurrentRow(min(max(0, row), len(handler) - 1))

    def apply(change):
        nonlocal changed
        if change is not None and change is not False:
            changed = True
            populate(components.currentRow())

    def edit(item=None):
        nonlocal changed
        row = components.currentRow()
        component = handler.getItem(row)
        fields = {
            name: (str(value), {}) for name, value in component._ca.items()
            if name not in {"Layers", "Stacks", "Ambient", "Substrate"}
        }
        if not fields:
            return
        values = edit_values(dialog, f"Edit {handler.getName(row)}", fields)
        if values is None:
            return
        try:
            for value in values.values():
                ast.parse(value, mode="eval")
        except SyntaxError as error:
            report_error(error)
            QMessageBox.warning(dialog, "Invalid Expression", error.msg)
            return
        if any(values[key] != fields[key][0] for key in values):
            component._ca.update(values)
            changed = True
            populate(row)

    def insert(kind):
        name, accepted = QInputDialog.getText(dialog, f"Add {kind}", "Python variable name")
        if not accepted:
            return
        if not name.isidentifier() or keyword.iskeyword(name) or handler.checkName(name):
            QMessageBox.warning(dialog, "Invalid Name", "Enter an unused Python identifier.")
            return
        if kind == "Layer" and not handler.sample.Stacks:
            QMessageBox.information(dialog, "Add Layer", "Add a stack before adding a layer.")
            return
        apply(handler.insertItem(components.currentRow(), kind, name))
        if name in handler.names:
            components.setCurrentRow(handler.names.index(name))

    def delete():
        row = components.currentRow()
        if row in (0, len(handler) - 1):
            return
        name = handler.getName(row)
        if QMessageBox.question(dialog, "Delete Sample Component", f"Delete {name}?") == QMessageBox.StandardButton.Yes:
            apply(handler.deleteItem(row))

    for label, callback in (
        ("Edit…", edit), ("Add Stack…", lambda: insert("Stack")), ("Add Layer…", lambda: insert("Layer")),
        ("Delete", delete), ("Up", lambda: apply(handler.moveUp(components.currentRow()))),
        ("Down", lambda: apply(handler.moveDown(components.currentRow()))),
    ):
        button = QPushButton(label)
        button.clicked.connect(callback)
        controls.addWidget(button)
    components.itemDoubleClicked.connect(edit)
    populate(0)
    dialog.resize(850, 480)
    if dialog.exec() != QDialog.DialogCode.Accepted or not changed:
        return None
    return SampleBuilder(None).insert_code_segment(script, "Sample", "\n".join(handler.getCode()))
