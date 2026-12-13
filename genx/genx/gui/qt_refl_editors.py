"""Layer, sample and instrument parameter forms."""
from dataclasses import dataclass
from numbers import Number
from operator import index

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QTabWidget, QToolBar, QToolButton,
    QVBoxLayout, QWidget, QInputDialog,
)

from ..models.lib.base import AltStrEnum
from .qt_diagnostics import open_error_dialog, report_error


@dataclass
class ParameterField:
    name: str
    setter: str
    control: QWidget
    original: str
    state: int
    fit: QToolButton | None
    split_complex: bool

    def text(self):
        if isinstance(self.control, QComboBox):
            return self.control.currentData()
        return self.control.text().strip()


class ComponentForm(QWidget):
    def __init__(self, name, component, parameters, evaluator):
        super().__init__()
        self.name = name
        self.component = component
        self.parameters = parameters
        self.evaluate = evaluator
        self.fields = []
        known = component._parameter_info()
        ignored = {"Layers", "Stacks", "Ambient", "Substrate"}
        groups = [(title, [key for key in keys if key in known and key not in ignored])
                  for title, keys in getattr(component, "Groups", ())]
        listed = {key for _, keys in groups for key in keys}
        extras = [key for key in known if key not in ignored | listed]
        if extras:
            groups.append(("General" if not groups else "Other", extras))
        layout = QGridLayout(self)
        for index, (title, fields) in enumerate(groups):
            if not fields:
                continue
            box = QGroupBox(title)
            form = QFormLayout(box)
            layout.addWidget(box, index // 2, index % 2)
            for field in fields:
                self.add_field(form, field)
        layout.setColumnStretch(0, 1)
        layout.setColumnStretch(1, 1)

    def add_field(self, form, name):
        component = self.component
        value = getattr(component, name)
        expression = str(component._ca.get(name, repr(value)))
        setter = f"{self.name}.set{name.capitalize()}"
        split = (isinstance(value, complex) or
                 any(self.parameters.get_fit_state_by_name(setter + part) for part in ("real", "imag")))
        setters = [setter + "real", setter + "imag"] if split else [setter]
        states = [self.parameters.get_fit_state_by_name(key) for key in setters]
        state = states[0] if len(set(states)) == 1 else 3
        if any(states):
            vals = [self.parameters.get_value_by_name(key) for key in setters]
            if split:
                value = complex(vals[0] if vals[0] is not None else value.real,
                                vals[1] if vals[1] is not None else value.imag)
            else:
                value = vals[0]
            expression = repr(value)

        fit = None
        if isinstance(value, (AltStrEnum, bool)):
            control = QComboBox()
            choices = [item.value for item in type(value)] if isinstance(value, AltStrEnum) else [True, False]
            for choice in choices:
                control.addItem(str(choice), repr(choice))
            control.setCurrentText(str(value))
        else:
            control = QLineEdit(expression)
            if name == "respoints":
                control.setToolTip("Positive integer. Set in the instrument script.")
            elif isinstance(value, Number):
                fit = QToolButton()
                fit.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
                menu = QMenu(fit)
                fit.setMenu(menu)
                for index, label in ((0, "Set in script"), (1, "Fit"), (2, "Set in grid")):
                    option = menu.addAction(label)
                    option.triggered.connect(
                        lambda checked=False, index=index: self.set_fit_state(fit, control, index)
                    )
                self.set_fit_state(fit, control, state)
        control.setObjectName(name)
        row = QHBoxLayout()
        row.addWidget(control, 1)
        if fit is not None:
            row.addWidget(fit)
        unit = getattr(component, "Units", {}).get(name, "")
        if unit:
            row.addWidget(QLabel(unit))
        form.addRow(f"{name}:", row)
        self.fields.append(ParameterField(name, setter, control, expression, state, fit, split))

    @staticmethod
    def set_fit_state(button, control, state):
        button.setProperty("fitState", state)
        button.setText("F")
        button.setToolTip(("Set in script", "Fit", "Set in grid", "Mixed fit states")[state])
        colors = {1: "#dd721c", 2: "#5b92c9", 3: "#dd721c"}
        control.setStyleSheet(f"color: {colors[state]}; font-weight: bold;" if state in colors else "")

    def changes(self):
        script = {}
        fit = []
        for field in self.fields:
            text = field.text()
            state = int(field.fit.property("fitState")) if field.fit is not None else 0
            if isinstance(field.control, QComboBox):
                if self.evaluate(text) != getattr(self.component, field.name):
                    script[field.name] = text
                continue
            unchanged = text == field.original and state == field.state
            if unchanged and field.name != "respoints":
                continue
            value = self.evaluate(text)
            if field.name == "respoints":
                try:
                    count = index(value) if not isinstance(value, bool) else 0
                except TypeError:
                    count = 0
                if count < 1:
                    raise ValueError("Resolution points (respoints) must be a positive integer, such as 5.")
                if unchanged:
                    continue
            if state == 3:
                raise ValueError(f"Choose a fit state for {field.name} before changing its value.")
            if field.fit is not None and not isinstance(value, Number):
                raise ValueError(f"{field.name} needs a numeric value.")
            if not state:
                script[field.name] = text
            split = field.split_complex or isinstance(value, complex)
            if state or field.state:
                if split:
                    value = complex(value)
                    fit.extend(((field.setter + "real", value.real, state),
                                (field.setter + "imag", value.imag, state)))
                else:
                    fit.append((field.setter, value, state))
        return script, fit


def apply_fit_changes(parameters, changes):
    for name, value, state in changes:
        if state:
            endpoints = value * 0.75, value * 1.25
            parameters.set_fit_state_by_name(name, value, state, min(endpoints), max(endpoints))
        else:
            parameters.set_fit_state_by_name(name, 0, 0, 0, 0)


class ComponentDialog(QDialog):
    def __init__(self, parent, title, name, component, parameters, evaluator):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.form = ComponentForm(name, component, parameters, evaluator)
        layout = QVBoxLayout(self)
        help_button = QPushButton("Show Help")
        help_button.clicked.connect(
            lambda: QMessageBox.information(self, title, component.__class__.__doc__ or "")
        )
        layout.addWidget(help_button, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(620, self.sizeHint().height())

    def accept(self):
        try:
            self.result_values = self.form.changes()
        except Exception as error:
            report_error(error)
            open_error_dialog(self, self.windowTitle(), error, QMessageBox.Icon.Warning)
            return
        super().accept()


class InstrumentDialog(QDialog):
    def __init__(self, parent, instruments, instrument_type, parameters, evaluator):
        super().__init__(parent)
        self.setWindowTitle("Instrument Editor")
        self.instrument_type = instrument_type
        self.parameters = parameters
        self.evaluator = evaluator
        self.source_names = {}
        self.deleted = set()
        layout = QVBoxLayout(self)
        help_button = QPushButton("Show Help")
        help_button.clicked.connect(
            lambda: QMessageBox.information(self, "Instrument Help", instrument_type.__doc__ or "")
        )
        layout.addWidget(help_button, alignment=Qt.AlignmentFlag.AlignRight)
        tools = QToolBar()
        tools.addAction("Insert", self.add_instrument)
        tools.addAction("Delete", self.delete_instrument)
        tools.addAction("Rename", self.rename_instrument)
        layout.addWidget(tools)
        self.tabs = QTabWidget()
        for name, instrument in instruments.items():
            self.add_form(name, name, instrument)
        layout.addWidget(self.tabs)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(760, 515)

    def add_form(self, name, source, instrument):
        form = ComponentForm(source or name, instrument, self.parameters, self.evaluator)
        self.source_names[form] = source
        self.tabs.setCurrentIndex(self.tabs.addTab(form, name))

    def ask_name(self):
        import keyword

        name, accepted = QInputDialog.getText(self, "Instrument", "Instrument name")
        if not accepted:
            return None
        if (not name.isidentifier() or keyword.iskeyword(name) or name in self.deleted
                or name in self.source_names.values()
                or any(self.tabs.tabText(i) == name for i in range(self.tabs.count()))):
            QMessageBox.warning(self, "Instrument", "Enter an unused Python identifier.")
            return None
        return name

    def add_instrument(self):
        name = self.ask_name()
        if name:
            self.add_form(name, None, self.instrument_type())

    def delete_instrument(self):
        index = self.tabs.currentIndex()
        if index < 0 or self.tabs.tabText(index) == "inst":
            return
        form = self.tabs.widget(index)
        source = self.source_names.pop(form)
        if source:
            self.deleted.add(source)
        self.tabs.removeTab(index)
        form.deleteLater()

    def rename_instrument(self):
        index = self.tabs.currentIndex()
        if index >= 0 and self.tabs.tabText(index) != "inst":
            name = self.ask_name()
            if name:
                self.tabs.setTabText(index, name)

    def accept(self):
        result = []
        try:
            for index in range(self.tabs.count()):
                form = self.tabs.widget(index)
                result.append((self.tabs.tabText(index), self.source_names[form], form.component, *form.changes()))
        except Exception as error:
            report_error(error)
            open_error_dialog(self, self.windowTitle(), error, QMessageBox.Icon.Warning)
            return
        self.result_values = result
        super().accept()


class ParameterExpressionDialog(QDialog):
    def __init__(self, parent, model, text):
        import ast

        super().__init__(parent)
        self.setWindowTitle("Parameter editor")
        self.model = model
        self.parameters = {name: funcs for group in model.get_possible_parameters().values()
                           for name, funcs in group.items()}
        self.objects = QComboBox()
        self.objects.addItems(sorted(self.parameters))
        self.function = QComboBox()
        self.expression = QLineEdit()
        self.expression.setMinimumWidth(260)
        self.objects.currentTextChanged.connect(self.update_functions)
        self.update_functions(self.objects.currentText())
        if text:
            tree = ast.parse(text.strip(), mode="eval").body
            if not isinstance(tree, ast.Call) or not isinstance(tree.func, ast.Attribute):
                raise ValueError("The command does not use an object parameter setter.")
            name = ast.unparse(tree.func.value)
            self.objects.setCurrentText(name)
            self.function.setCurrentText(tree.func.attr)
            if self.objects.currentText() != name or self.function.currentText() != tree.func.attr:
                raise ValueError("The command's parameter setter is unavailable.")
            self.expression.setText(", ".join(ast.unparse(item) for item in (*tree.args, *tree.keywords)))
        layout = QVBoxLayout(self)
        grid = QGridLayout()
        for column, (label, widget) in enumerate(
            (("Object", self.objects), ("Parameter", self.function), ("Expression", self.expression))
        ):
            grid.addWidget(QLabel(label), 0, column)
            grid.addWidget(widget, 1, column)
        layout.addLayout(grid)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def update_functions(self, name):
        self.function.clear()
        self.function.addItems(list(self.parameters.get(name, ())))

    def accept(self):
        expression = f"{self.objects.currentText()}.{self.function.currentText()}({self.expression.text().strip()})"
        try:
            self.model.eval_in_model(expression)
        except Exception as error:
            report_error(error)
            open_error_dialog(self, self.windowTitle(), error, QMessageBox.Icon.Warning)
            return
        self.result_value = expression
        super().accept()


class CustomParametersDialog(QDialog):
    def __init__(self, parent, model, lines):
        super().__init__(parent)
        from PySide6.QtWidgets import QListWidget

        self.model = model
        self.setWindowTitle("Custom parameter editor")
        self.name, self.value, self.sigma = QLineEdit(), QLineEdit(), QLineEdit()
        layout = QVBoxLayout(self)
        fields = QGridLayout()
        for column, (label, widget) in enumerate(
            (("Name", self.name), ("Value", self.value), ("Sigma (for systematic error)", self.sigma))
        ):
            fields.addWidget(QLabel(label), 0, column)
            fields.addWidget(widget, 1, column)
        add = QPushButton("Add")
        add.clicked.connect(self.add_variable)
        fields.addWidget(add, 1, 3)
        layout.addLayout(fields)
        self.list = QListWidget()
        self.list.addItems(lines)
        layout.addWidget(self.list, 1)
        delete = QPushButton("Delete")
        delete.clicked.connect(self.remove_variable)
        layout.addWidget(delete, alignment=Qt.AlignmentFlag.AlignHCenter)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(640, 310)

    def add_variable(self):
        name = self.name.text().strip()
        value = self.value.text().strip()
        sigma = self.sigma.text().strip()
        if not name.isidentifier() or not value:
            QMessageBox.warning(self, self.windowTitle(), "Enter a variable name and a value.")
            return
        source = f"cp.new_sys_err({name!r}, {value}, {sigma})" if sigma else f"cp.new_var({name!r}, {value})"
        try:
            self.model.eval_in_model(source)
        except Exception as error:
            report_error(error)
            open_error_dialog(self, self.windowTitle(), error, QMessageBox.Icon.Warning)
            return
        self.list.addItem(source)
        for entry in (self.name, self.value, self.sigma):
            entry.clear()

    def remove_variable(self):
        row = self.list.currentRow()
        if row >= 0:
            self.list.takeItem(row)

    def values(self):
        return [self.list.item(index).text() for index in range(self.list.count())]


class SimulationDialog(QDialog):
    def __init__(self, parent, model, function, arguments, instrument, instruments):
        from ..plugins.add_ons.help_modules.reflectivity_utils import find_code_segment

        super().__init__(parent)
        self.setWindowTitle("Simulation Editor")
        self.definitions = {}
        available = model.script_module.model.SimulationFunctions
        for name, method in available.items():
            try:
                lines = find_code_segment(method.__doc__ or "", "Parameters").splitlines()
            except LookupError:
                continue
            self.definitions[name] = [(parts[0], parts[1].replace("data", "d"))
                                      for line in lines if len(parts := line.split()) >= 2]
        if function not in self.definitions or len(self.definitions[function]) != len(arguments):
            self.definitions[function] = [(f"Argument {index + 1}", "")
                                          for index in range(len(arguments))]
        self.previous_args = {function: list(arguments)}
        self.function = QComboBox()
        self.function.addItems(list(self.definitions))
        self.function.setCurrentText(function)
        self.instrument = QComboBox()
        self.instrument.addItems(list(dict.fromkeys((*instruments, instrument))))
        self.instrument.setCurrentText(instrument)
        layout = QVBoxLayout(self)
        header = QFormLayout()
        header.addRow("Simulation", self.function)
        header.addRow("Instrument", self.instrument)
        layout.addLayout(header)
        self.arguments = QFormLayout()
        layout.addLayout(self.arguments)
        self.argument_controls = []
        self.active_function = None
        self.function.currentTextChanged.connect(self.load_arguments)
        self.load_arguments(function)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(475, self.sizeHint().height())

    def load_arguments(self, name):
        if self.active_function is not None:
            self.previous_args[self.active_function] = [field.text() for field in self.argument_controls]
        self.argument_controls.clear()
        while self.arguments.rowCount():
            self.arguments.removeRow(0)
        defaults = self.definitions[name]
        previous = self.previous_args.get(name, [value for _, value in defaults])
        for (label, _), text in zip(defaults, previous):
            control = QLineEdit(text)
            self.arguments.addRow(label, control)
            self.argument_controls.append(control)
        self.active_function = name

    def accept(self):
        import ast

        args = [control.text().strip() for control in self.argument_controls]
        try:
            for expression in args:
                ast.parse(expression, mode="eval")
        except SyntaxError as error:
            report_error(error)
            open_error_dialog(self, self.windowTitle(), error.msg, QMessageBox.Icon.Warning)
            return
        self.result_values = self.function.currentText(), args, self.instrument.currentText()
        super().accept()
