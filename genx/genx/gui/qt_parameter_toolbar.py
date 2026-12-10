"""Legacy parameter-grid tools for the Qt workspace."""

from math import isfinite
from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon

from ..model_actions import ModelAction, ModelInfluence
from ..parameters import ParameterRow, SortSplitItem


def create_parameter_tools(window, slider):
    toolbar = window.parameter_toolbar
    toolbar.setIconSize(QSize(20, 20))
    directory = Path(__file__).with_name("parameter_icons")

    def add(icon, label, tooltip, callback):
        action = window.action(toolbar, label, callback)
        action.setIcon(QIcon(str(directory / f"{icon}.png")))
        action.setToolTip(tooltip)

    add("add", "Add a new row", "Insert new row", window.add_parameter)
    add("delete", "Delete row", "Delete row", window.delete_parameters)
    add("move_up", "Move row up", "Move row up", lambda: window.move_parameter(-1))
    add("move_down", "Move row down", "Move row down", lambda: window.move_parameter(1))
    add("sort", "Sort parameters", "Sort the rows by class, attribute and name",
        lambda: window.sort_parameters(SortSplitItem.ATTRIBUTE))
    add("sort2", "Sort parameters", "Sort the rows by class, name and attribute",
        lambda: window.sort_parameters(SortSplitItem.OBJ_NAME))
    toolbar.addSeparator()
    slider.setIcon(QIcon(str(directory / "slider.png")))
    slider.setIconVisibleInMenu(False)
    slider.setIconText("Show sliders")
    slider.setToolTip("Show the parameter values as sliders")
    window.edit_actions.append(slider)
    toolbar.addAction(slider)
    add("par_proj", "Project FOM evals", "Project FOM on parameter axis", window.project_evaluations)
    add("par_scan", "Scan parameter", "Scan FOM", window.scan_parameter)
    toolbar.addSeparator()
    add("add_defaults", "Fill Defaults", "Fill the grid with default fit parameters for current model",
        window.fill_default_parameters)


class FillDefaults(ModelAction):
    name = "fill default parameters"
    description = "fill the parameter grid with model defaults"
    influences = ModelInfluence.PARAM

    def __init__(self, model, rows):
        self.model = model
        self.original = model.parameters.get_data()
        self.rows = rows

    def execute(self):
        self.model.parameters.data = self.rows

    def undo(self):
        self.model.parameters.data = self.original


def default_parameter_rows(controller):
    controller.compile_if_needed()
    current = controller.get_parameters().get_data()
    existing = {entry[0] for entry in current}
    rows = list(current)
    while rows and rows[-1] == ParameterRow.empty():
        rows.pop()
    changed = False
    for group in controller.get_possible_parameters().values():
        for name in group:
            if name == "Amb":
                continue
            component = controller.eval_in_model(name)
            additions = []
            for field in getattr(component, "DEFAULT_FIT_PARAMS", ()):
                parameter = f"{name}.set{field.capitalize()}"
                if parameter in existing or (name == "Sub" and field == "d"):
                    continue
                getter = getattr(component, f"get{field.capitalize()}", None)
                if not callable(getter):
                    continue
                try:
                    value = float(getter().real)
                except (AttributeError, TypeError, ValueError):
                    continue
                if not isfinite(value):
                    continue
                endpoints = value * 0.75, value * 1.25
                additions.append(ParameterRow((parameter, value, False, min(endpoints), max(endpoints), "-")))
                existing.add(parameter)
            if additions:
                changed = True
                if rows and rows[-1][0]:
                    rows.append(ParameterRow.empty())
                rows.extend(additions)
    return rows if changed else None


class ChooseParameter(ModelAction):
    name = "choose parameter"
    description = "choose {parameter} for the parameter grid"
    influences = ModelInfluence.PARAM

    def __init__(self, model, row, parameter, value):
        self.model = model
        self.row = row
        self.parameter = parameter
        self.original = ParameterRow(model.parameters.data[row])
        self.entry = ParameterRow(self.original)
        self.entry[0] = parameter
        if value is not None:
            low, high = sorted((value * 0.75, value * 1.25))
            self.entry[1] = value
            self.entry[3] = low
            self.entry[4] = high

    def execute(self):
        self.model.parameters.data[self.row] = ParameterRow(self.entry)

    def undo(self):
        self.model.parameters.data[self.row] = ParameterRow(self.original)


def current_parameter_value(controller, name):
    prefix = controller.get_model().opt.set_func
    obj, separator, setter = name.rpartition(".")
    try:
        if separator and setter.startswith(prefix):
            getter = controller.eval_in_model(f"{obj}.get{setter[len(prefix):]}")
            value = getter()
        else:
            value = controller.eval_in_model(f"{name}.value")
        value = float(getattr(value, "real", value))
    except (ArithmeticError, AttributeError, NameError, TypeError, ValueError):
        return None
    return value if isfinite(value) else None
