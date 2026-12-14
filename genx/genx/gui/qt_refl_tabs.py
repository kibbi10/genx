"""Editable Sample and Simulations tabs for the Reflectivity add-on."""

import ast
import keyword
from html import escape
from pathlib import Path
from textwrap import dedent

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFontDatabase, QIcon
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QStyle, QToolBar, QVBoxLayout, QWidget,
)

from ..plugins.add_ons.help_modules.reflectivity_utils import SampleBuilder
from .qt_refl_editors import (
    ComponentDialog, CustomParametersDialog, InstrumentDialog, ParameterExpressionDialog, SimulationDialog,
    apply_fit_changes,
)
from .qt_reflectivity import read_sample


def section(source, name):
    return dedent(SampleBuilder(None).find_code_segment(source, name))


def replace_section(source, name, body):
    return SampleBuilder(None).insert_code_segment(source, name, body.rstrip() + "\n")


def assignments(body):
    return {
        node.targets[0].id: node.value
        for node in ast.parse(body).body
        if isinstance(node, ast.Assign) and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Call)
    }


def keywords(node):
    return {argument.arg: argument.value for argument in node.keywords}


def rename_identifier(source, previous, name):
    positions = [(node.lineno - 1, node.col_offset, node.end_col_offset)
                 for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Name) and node.id == previous]
    lines = source.encode("utf-8").splitlines(keepends=True)
    for line, start, end in sorted(positions, reverse=True):
        lines[line] = lines[line][:start] + name.encode("utf-8") + lines[line][end:]
    return b"".join(lines).decode("utf-8")


def rename_parameters(parameters, previous, name):
    for entry in parameters.get_data():
        if entry[0].startswith(previous + "."):
            entry[0] = name + entry[0][len(previous):]


def sample_rows(source):
    body = section(source, "Sample")
    nodes = assignments(body)
    root = keywords(nodes["sample"])
    rows = []

    def append(node, kind, indent=""):
        if not isinstance(node, ast.Name) or node.id not in nodes:
            raise ValueError("Sample components need a name in the Sample section.")
        name = node.id
        code = nodes[name]
        if kind == "Stack":
            opts = [f"{item.arg} = {ast.unparse(item.value)}" for item in code.keywords if item.arg != "Layers"]
            detail = "Stack: " + ", ".join(opts)
        else:
            detail = ast.unparse(code).removeprefix("model.")
        rows.append((name, kind, f"{indent}{name} = {detail}"))

    append(root["Ambient"], "Layer")
    for stack in reversed(root["Stacks"].elts):
        append(stack, "Stack")
        for layer in reversed(keywords(nodes[stack.id])["Layers"].elts):
            append(layer, "Layer", "   ")
    append(root["Substrate"], "Layer")
    return rows


def edit_text(parent, title, original):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    editor = QPlainTextEdit(original)
    editor.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    layout = QVBoxLayout(dialog)
    layout.addWidget(editor)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.resize(620, 320)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return editor.toPlainText()
    return None


class ReflectivityTab(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.tools = QToolBar()
        self.tools.setIconSize(window.dataset_toolbar.iconSize())
        self.list = QListWidget()
        self.list.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tools)
        layout.addWidget(self.list, 1)
        self.timer = QTimer(self, interval=100, singleShot=True)
        self.timer.timeout.connect(self.refresh)
        window.script.textChanged.connect(self.schedule_refresh)
        window.dataset_model.modelReset.connect(self.schedule_refresh)
        window.dataset_model.dataChanged.connect(self.schedule_refresh)

    def tool(self, icon, title, callback, fallback):
        path = Path(__file__).with_name("reflectivity_icons") / f"{icon}.png"
        image = QIcon(str(path)) if path.is_file() else self.style().standardIcon(fallback)
        action = self.tools.addAction(image, title)
        action.triggered.connect(callback)
        return action

    def schedule_refresh(self, *_):
        self.timer.start()

    def refresh(self):
        raise NotImplementedError

    def apply(self, source, parameters=None):
        self.window.controller.set_model_script(source)
        self.window.script.setPlainText(source)
        self.window.script.document().setModified(False)
        if parameters is not None:
            self.window.controller.set_model_params(parameters)
            self.window.controller.saved = False
            self.window.parameter_model.reset()
        self.window.update_history_actions()
        self.window.update_title()
        self.refresh()
        if self.window.autosim_action.isChecked():
            self.window.auto_sim_timer.start()

    def with_compiled_model(self, callback):
        source = self.window.script.toPlainText()

        def compile_model():
            model = self.window.controller.get_model().deepcopy()
            model.set_script(source)
            model.compile_script()
            return model

        self.window.submit(compile_model, lambda model: callback(model, source), "Reading reflectivity model…")


class SampleTab(ReflectivityTab):
    def __init__(self, window):
        super().__init__(window)
        style = QStyle.StandardPixmap
        for icon, title, callback, fallback in (
            ("insert_layer", "Insert Layer", lambda: self.mutate("Layer"), style.SP_FileIcon),
            ("insert_stack", "Insert Stack", lambda: self.mutate("Stack"), style.SP_DirIcon),
            ("delete", "Delete", lambda: self.mutate("Delete"), style.SP_TrashIcon),
            ("change_name", "Rename", lambda: self.mutate("Rename"), style.SP_FileDialogDetailedView),
            ("move_up", "Move up", lambda: self.mutate("Up"), style.SP_ArrowUp),
            ("move_down", "Move down", lambda: self.mutate("Down"), style.SP_ArrowDown),
            ("sample", "Edit Sample", lambda: self.edit_component("sample", "Sample"), style.SP_FileDialogContentsView),
            ("instrument", "Edit Instrument", self.edit_instruments, style.SP_ComputerIcon),
        ):
            self.tool(icon, title, callback, fallback)
        self.list.itemDoubleClicked.connect(self.edit_item)
        window.parameter_model.modelReset.connect(self.schedule_refresh)
        window.parameter_model.dataChanged.connect(self.schedule_refresh)
        self.refresh()

    def refresh(self):
        selected = self.list.currentItem()
        name = selected.data(Qt.ItemDataRole.UserRole) if selected else None
        self.list.clear()
        try:
            rows = sample_rows(self.window.script.toPlainText())
        except (AttributeError, KeyError, LookupError, SyntaxError, TypeError, ValueError):
            return
        entries = self.window.controller.get_parameters().get_data()
        for label, kind, text in rows:
            # The rich-text widget renders the row. Keep accessible text
            # separate so Qt's default item delegate doesn't paint it again.
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.AccessibleTextRole, text)
            item.setData(Qt.ItemDataRole.UserRole, label)
            item.setData(Qt.ItemDataRole.UserRole + 1, kind)
            self.list.addItem(item)
            params = {
                name[len(label) + 4:].lower(): (value, fitted)
                for name, value, fitted, *_ in entries if name.startswith(f"{label}.set")
            }
            prefix = text[:len(text) - len(text.lstrip())]
            _, _, details = text.partition(" = ")
            summary = self.format_row(prefix, label, kind, details, params)
            widget = QLabel(summary)
            widget.setFont(self.list.font())
            widget.setMargin(2)
            widget.setTextFormat(Qt.TextFormat.RichText)
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            item.setSizeHint(widget.sizeHint())
            self.list.setItemWidget(item, widget)
            if label == name:
                self.list.setCurrentItem(item)
        if not self.list.currentItem() and self.list.count():
            self.list.setCurrentRow(0)

    @staticmethod
    def format_row(indent, name, kind, detail, params):
        parts = ['&nbsp;' * len(indent), f'<b>{escape(name)}</b>', " = "]
        if kind == "Stack":
            parts[1] = f'<b style="color:#5b92c9">{escape(name)}</b>'
        if not params or kind != "Layer":
            parts.append(escape(detail))
            return "".join(parts)
        call = ast.parse(detail, mode="eval").body
        if not isinstance(call, ast.Call):
            parts.append(escape(detail))
            return "".join(parts)
        result = [escape(ast.unparse(arg)) for arg in call.args]
        for kw in call.keywords:
            if kw.arg and kw.arg.lower() in params:
                value, fitted = params[kw.arg.lower()]
                color = "#dd721c" if fitted else "#5b92c9"
                result.append(f'<b style="color:{color}">{escape(kw.arg)}={value:.2e}</b>')
            else:
                result.append(escape(ast.unparse(kw)))
        parts.append(f"{escape(ast.unparse(call.func))}({', '.join(result)})")
        return "".join(parts)

    def edit_item(self, item):
        self.edit_component(item.data(Qt.ItemDataRole.UserRole), item.data(Qt.ItemDataRole.UserRole + 1))

    def edit_component(self, name, kind):
        def show(model, source):
            component = getattr(model.script_module, name)
            title = f"{kind} Editor ({name})"
            dialog = ComponentDialog(self, title, name, component, model.parameters, model.eval_in_model)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                changes, fit = dialog.result_values
                if changes:
                    source = update_call(source, "Sample", name, changes)
                if fit:
                    apply_fit_changes(model.parameters, fit)
                if changes or fit:
                    self.apply(source, model.parameters if fit else None)

        self.with_compiled_model(show)

    def mutate(self, verb):
        item = self.list.currentItem()
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)

        def change(model, source):
            handler = read_sample(model, compile_script=False)
            row = handler.names.index(name)
            if verb in {"Delete", "Rename"} and row in {0, len(handler) - 1}:
                return
            updated_params = None
            if verb == "Delete":
                if QMessageBox.question(self, "Delete", f"Delete {name}?") != QMessageBox.StandardButton.Yes:
                    return
                names = set(handler.names)
                result = handler.deleteItem(row)
                removed = names - set(handler.names)
                model.parameters.set_data([entry for entry in model.parameters.get_data()
                                           if entry[0].partition(".")[0] not in removed])
                updated_params = model.parameters
            elif verb == "Rename":
                new = self.ask_name("Rename", model)
                if not new:
                    return
                rename_parameters(model.parameters, name, new)
                self.apply(rename_identifier(source, name, new), model.parameters)
                return
            elif verb in {"Layer", "Stack"}:
                new = self.ask_name(f"Insert {verb}", model)
                if not new:
                    return
                if verb == "Layer" and not handler.sample.Stacks:
                    QMessageBox.information(self, "Insert Layer", "Insert a stack first.")
                    return
                result = handler.insertItem(row, verb, new)
            else:
                result = (handler.moveUp if verb == "Up" else handler.moveDown)(row)
            if result is not None:
                self.apply(replace_section(source, "Sample", "\n".join(handler.getCode())), updated_params)

        self.with_compiled_model(change)

    def ask_name(self, title, model):
        name, accepted = QInputDialog.getText(self, title, "Python variable name")
        if not accepted:
            return None
        if not name.isidentifier() or keyword.iskeyword(name) or hasattr(model.script_module, name):
            QMessageBox.warning(self, title, "Enter an unused Python identifier.")
            return None
        return name

    def edit_instruments(self):
        def show(model, source):
            builder = SampleBuilder(model)
            module = model.script_module
            names = builder.find_instrument_names()
            instruments = {name: getattr(module, name) for name in names}
            if not instruments:
                raise ValueError("The model needs a GenX Instrument section.")
            dialog = InstrumentDialog(self, instruments, module.model.Instrument, model.parameters, model.eval_in_model)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            output = update_instruments(source, dialog.result_values, dialog.deleted, model)
            if output is not None:
                candidate, grid_changed = output
                self.apply(candidate, model.parameters if grid_changed else None)

        self.with_compiled_model(show)


def update_call(source, section_name, name, changes):
    body = section(source, section_name)
    call = assignments(body)[name]
    previous = keywords(call)
    previous.update({field: ast.parse(expression, mode="eval").body for field, expression in changes.items()})
    call.keywords = [ast.keyword(arg=field, value=value) for field, value in previous.items()]
    original = ast.get_source_segment(body, assignments(body)[name])
    lines = body.splitlines(keepends=True)
    start = sum(map(len, lines[:call.lineno - 1])) + len(lines[call.lineno - 1].encode()[:call.col_offset].decode())
    body = body[:start] + ast.unparse(call) + body[start + len(original):]
    return replace_section(source, section_name, body)


def update_instruments(source, result, deleted, model):
    candidate = source
    grid_changed = False
    for name, original, component, values, fit in result:
        if fit:
            apply_fit_changes(model.parameters, fit)
            grid_changed = True
        if original is None:
            component._ca.update(values)
            body = section(candidate, "Instrument")
            addition = (f"{name} = model.{component._repr_call()}\n"
                        f"{name}_fp = create_fp({name}.wavelength); {name}_fw = create_fw({name}.wavelength)\n")
            if "create_fp" not in body:
                addition = "from models.utils import create_fp, create_fw\n" + addition
            candidate = replace_section(candidate, "Instrument", body.rstrip() + "\n\n" + addition)
            continue
        if values:
            candidate = update_call(candidate, "Instrument", original, values)
        if name != original:
            for suffix in ("", "_fp", "_fw"):
                candidate = rename_identifier(candidate, original + suffix, name + suffix)
            rename_parameters(model.parameters, original, name)
            grid_changed = True

    for name in deleted:
        body = section(candidate, "Instrument")
        # Drop the constructor and the per-instrument wavelength helpers. Keep
        # surrounding initialization and custom expressions in the section.
        lines = body.splitlines(keepends=True)
        removed = set()
        for node in ast.parse(body).body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in {name, f"{name}_fp", f"{name}_fw"}
                for target in node.targets
            ):
                removed.update(range(node.lineno - 1, node.end_lineno))
        body = "".join(line for index, line in enumerate(lines) if index not in removed)
        candidate = replace_section(candidate, "Instrument", body)
        if any(isinstance(node, ast.Name) and node.id in {name, f"{name}_fp", f"{name}_fw"}
               for node in ast.walk(ast.parse(candidate))):
            raise ValueError(f"Instrument {name} is still used by the script.")
        model.parameters.set_data([entry for entry in model.parameters.get_data()
                                   if entry[0].partition(".")[0] != name])
        grid_changed = True
    return (candidate, grid_changed) if candidate != source or grid_changed else None


def simulation_parts(source, index):
    body = section(source, f"Dataset {index}")
    setup, commands, tail = [], [], []
    simulation = None
    for node in ast.parse(body).body:
        code = ast.get_source_segment(body, node)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and ast.unparse(node.value.func) == "I.append":
            if len(node.value.args) != 1 or not isinstance(node.value.args[0], ast.Call):
                raise ValueError("The dataset section needs a call to I.append(sample.Sim…(...)).")
            simulation = node.value.args[0]
        elif isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "d" for target in node.targets):
            setup.append(code)
        elif simulation is not None:
            tail.append(code)
        else:
            commands.append(code)
    if simulation is None:
        raise ValueError("No simulation call was found.")
    return setup, commands, simulation, tail


class SimulationsTab(ReflectivityTab):
    def __init__(self, window):
        super().__init__(window)
        style = QStyle.StandardPixmap
        self.tool("add", "Insert", lambda: self.edit_command(insert=True), style.SP_FileIcon)
        self.tool("delete", "Delete", self.delete_command, style.SP_TrashIcon)
        self.tool("custom_parameters", "User Variables", self.edit_variables, style.SP_FileDialogInfoView)
        self.list.itemDoubleClicked.connect(self.edit_selected)
        self.refresh()

    def refresh(self):
        selection = self.selection()
        self.list.clear()
        script = self.window.script.toPlainText()
        for index, dataset in enumerate(self.window.controller.get_data()):
            try:
                _, commands, simulation, _ = simulation_parts(script, index)
            except (LookupError, SyntaxError, ValueError):
                continue
            prefix = ast.unparse(simulation).removeprefix("sample.Sim")
            self.add_item(f"{dataset.name}: {prefix}", index, -1, selection)
            for number, command in enumerate(commands):
                self.add_item(f"   {command}", index, number, selection)
        if not self.list.currentItem() and self.list.count():
            self.list.setCurrentRow(0)

    def add_item(self, text, dataset, command, selection):
        item = QListWidgetItem(text)
        item.setData(Qt.ItemDataRole.UserRole, (dataset, command))
        self.list.addItem(item)
        if selection == (dataset, command):
            self.list.setCurrentItem(item)

    def selection(self):
        item = self.list.currentItem()
        if item is not None:
            return tuple(item.data(Qt.ItemDataRole.UserRole))
        return None

    def commit(self, source, index, setup, commands, simulation, tail):
        body = "\n".join((*setup, *commands, f"I.append({ast.unparse(simulation)})", *tail))
        self.apply(replace_section(source, f"Dataset {index}", body))

    def edit_selected(self, *_):
        selection = self.selection()
        if selection is None:
            return
        index, row = selection
        if row >= 0:
            self.edit_command()
            return

        def show(model, source):
            setup, commands, call, tail = simulation_parts(source, index)
            if not call.args:
                raise ValueError("Select an instrument and include it as the last simulation argument.")
            current = ast.unparse(call.func).removeprefix("sample.Sim")
            args = [ast.unparse(arg) for arg in call.args[:-1]]
            instrument = ast.unparse(call.args[-1])
            instruments = SampleBuilder(model).find_instrument_names()
            dialog = SimulationDialog(self, model, current, args, instrument, instruments)
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.result_values == (current, args, instrument):
                return
            function, arguments, selected = dialog.result_values
            expressions = ", ".join((*arguments, selected, *(ast.unparse(kw) for kw in call.keywords)))
            revised = ast.parse(f"sample.Sim{function}({expressions})", mode="eval").body
            if selected != instrument:
                tail = [rename_identifier(line, instrument, selected) for line in tail]
            self.commit(source, index, setup, commands, revised, tail)

        self.with_compiled_model(show)

    def edit_command(self, insert=False):
        selection = self.selection()
        if selection is None:
            return
        index, row = selection
        def show(model, source):
            setup, commands, call, tail = simulation_parts(source, index)
            original = None if insert else commands[row]
            try:
                dialog = ParameterExpressionDialog(self, model, original)
            except (SyntaxError, ValueError):
                value = edit_text(self, "Parameter Expression", original or "")
            else:
                value = dialog.result_value if dialog.exec() == QDialog.DialogCode.Accepted else None
            if not value or value == original:
                return
            ast.parse(value)
            if insert:
                commands.insert(max(0, row), value.rstrip())
            else:
                commands[row] = value.rstrip()
            self.commit(source, index, setup, commands, call, tail)

        self.with_compiled_model(show)

    def delete_command(self):
        selection = self.selection()
        if selection is None or selection[1] < 0:
            return
        index, row = selection
        source = self.window.script.toPlainText()
        setup, commands, call, tail = simulation_parts(source, index)
        commands.pop(row)
        self.commit(source, index, setup, commands, call, tail)

    def edit_variables(self):
        def show(model, source):
            old = section(source, "Parameters").splitlines()
            initial = next((index for index, text in enumerate(old) if text.strip()), 0)
            prefix, commands = old[:initial + 1], old[initial + 1:]
            dialog = CustomParametersDialog(self, model, commands)
            if dialog.exec() == QDialog.DialogCode.Accepted and commands != dialog.values():
                self.apply(replace_section(source, "Parameters", "\n".join((*prefix, *dialog.values()))))

        self.with_compiled_model(show)
