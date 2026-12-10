"""Batch model list and sequential fitting window for Qt."""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .qt_plot import Plot


class BatchDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.controller = window.controller
        self.setWindowTitle("Model/dataset list for batch fitting")
        self.resize(860, 420)
        self.table = QTableWidget()
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.cellChanged.connect(self.update_model)
        self.table.verticalHeader().sectionDoubleClicked.connect(self.activate)
        self.keep_last = QCheckBox("Keep result values from last")
        self.adjust_bounds = QCheckBox("Adjust boundaries around last values")
        self.views = {}
        self.fit_rows = []
        self.fit_names = []
        self.completed = set()
        self.running = False
        self.stopping = False
        layout = QVBoxLayout(self)
        layout.addWidget(self.table)
        layout.addWidget(self.keep_last)
        layout.addWidget(self.adjust_bounds)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.buttons = []
        for label, callback in (
            ("Import Data...", self.import_data), ("Clear list", self.clear),
            ("Fit All", lambda: self.start(0)), ("Fit From Here", self.start_here),
            ("Sort by Value", self.sort), ("Extract Value", self.extract),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            bar.addWidget(button)
            self.buttons.append(button)
        self.stop_button = QPushButton("Halt Fit")
        self.stop_button.clicked.connect(self.window.controller_stop)
        bar.addWidget(self.stop_button)
        self.refresh()

    def refresh(self):
        models = self.controller.model_store
        self.table.blockSignals(True)
        self.table.clear()
        self.table.setColumnCount(2 + len(self.fit_names))
        self.table.setHorizontalHeaderLabels(("item", "index/value", *self.fit_names))
        self.table.setRowCount(len(models))
        for row, model in enumerate(models):
            self.table.setItem(row, 0, QTableWidgetItem(model.h5group_name))
            self.table.setItem(row, 1, QTableWidgetItem(f"{model.sequence_value:.7g}"))
            for column, parameter in enumerate(self.fit_rows, 2):
                value = f"{model.parameters.get_value(parameter, 1):.7g}" if row in self.completed else ""
                cell = QTableWidgetItem(value)
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row, column, cell)
        active = self.controller.active_index()
        if 0 <= active < len(models):
            self.table.selectRow(active)
        self.table.blockSignals(False)
        busy = (self.running or self.window.operation is not None or self.window.fitting
                or self.window.fit_prompt is not None)
        self.table.setEnabled(not busy)
        for button in (*self.buttons, self.keep_last, self.adjust_bounds):
            button.setEnabled(not busy)
        self.stop_button.setEnabled(self.running and not self.stopping and self.window.stop_action.isEnabled())

    def changed(self):
        self.controller.saved = False
        self.window.update_title()
        self.refresh()

    def update_model(self, row, column):
        model = self.controller.model_store[row]
        text = self.table.item(row, column).text()
        if column == 0 and text and not any(other is not model and other.h5group_name == text
                                            for other in self.controller.model_store):
            model.h5group_name = text
        elif column == 1:
            try:
                model.sequence_value = float(text)
            except ValueError:
                self.refresh()
                return
        else:
            self.refresh()
            return
        self.changed()

    def activate(self, row):
        self.window.sync_script()
        self.controller.activate_model(row)
        self.window.reload_views()
        self.window.simulate()
        self.refresh()

    def import_data(self):
        paths = []
        for dataset in self.controller.get_data():
            matched, _ = QFileDialog.getOpenFileNames(self, f"Select data files for {dataset.name}")
            if not matched:
                return
            paths.append(matched)
        if len({len(column) for column in paths}) != 1:
            self.window.show_error("Select the same number of files for each data set.")
            return
        try:
            loader = self.window.get_loader()
            if self.window.loader_name == "SPEC":
                raise ValueError("Choose a data loader that can import a sequence without a scan dialog.")
            self.window.sync_script()
            self.controller.read_sequence(loader, paths, name_by_file=True)
        except Exception as error:
            self.window.show_error(error)
        self.completed.clear()
        self.window.reload_views()
        self.changed()

    def clear(self):
        if not self.controller.model_store:
            return
        if QMessageBox.question(self, "Clear list", "Remove all stored batch models?") == QMessageBox.StandardButton.Yes:
            self.controller.model_store.clear()
            self.completed.clear()
            self.changed()

    def sort(self):
        self.controller.model_store.sort(key=lambda model: model.sequence_value)
        self.completed.clear()
        self.changed()

    def extract(self):
        if not self.controller.model_store:
            return
        fields = {}

        def collect(dataset, node, path=()):
            if isinstance(node, dict):
                for key, value in node.items():
                    collect(dataset, value, (*path, key))
            elif isinstance(node, (int, float)) and not isinstance(node, bool):
                fields[f"{dataset}: {' / '.join(map(str, path))}"] = dataset, path

        for index, data in enumerate(self.controller.model_store[0].data):
            collect(index, data.meta)
        if not fields:
            return
        key, accepted = QInputDialog.getItem(self, "Extract Value", "Metadata", list(fields), editable=False)
        if not accepted:
            return
        dataset, path = fields[key]
        for model in self.controller.model_store:
            try:
                value = model.data[dataset].meta
                for part in path:
                    value = value[part]
                model.sequence_value = float(value)
            except (IndexError, KeyError, TypeError, ValueError):
                model.sequence_value = 0.0
        self.changed()

    def start_here(self):
        active = self.controller.active_index()
        self.start(max(0, active), from_here=active >= 0)

    def start(self, row, from_here=False):
        models = self.controller.model_store
        if not models:
            self.window.statusBar().showMessage("Import data before starting a batch fit.")
            return
        self.window.sync_script()
        script = self.controller.get_model_script()
        params = self.controller.get_model_params()
        self.fit_rows, self.fit_names, *_ = params.get_fit_pars()
        self.completed = set(range(row)) if from_here else set()
        for model in models[row + int(from_here):]:
            model.set_script(script)
            model.parameters = deepcopy(params)
        if self.controller.active_index() != row:
            self.controller.activate_model(row)
        self.running = True
        self.stopping = False
        self.row = row
        self.start_current()

    def start_current(self):
        self.window.reload_views()
        self.window.start_fit(self.controller.StartFit)
        self.refresh()

    def handle_fit_result(self, result):
        if self.stopping or result.error_message:
            self.running = False
            self.refresh()
            return False
        self.controller.set_value_pars(result.values)
        self.completed.add(self.row)
        self.update_plots()
        next_row = self.row + 1
        if next_row >= len(self.controller.model_store):
            self.running = False
            self.changed()
            return False
        parameters = self.controller.get_parameters()
        self.controller.activate_model(next_row)
        next_parameters = self.controller.get_parameters()
        if self.keep_last.isChecked():
            rows, _, values, *_ = parameters.get_fit_pars()
            for row, value in zip(rows, values):
                next_parameters.set_value(row, 1, value)
        if self.adjust_bounds.isChecked():
            rows, _, values, lower, upper = next_parameters.get_fit_pars()
            for row, value, lo, hi in zip(rows, values, lower, upper):
                half_range = (hi - lo) / 2.0
                next_parameters.set_value(row, 3, value - half_range)
                next_parameters.set_value(row, 4, value + half_range)
        self.row = next_row
        self.start_current()
        return True

    def update_plots(self):
        models = [self.controller.model_store[index] for index in sorted(self.completed)]
        x = [model.sequence_value for model in models]
        for row, name in zip(self.fit_rows, self.fit_names):
            if name not in self.views:
                dialog = QDialog(self)
                dialog.setWindowTitle(f"Batch parameter {name} fit")
                layout = QVBoxLayout(dialog)
                plot = Plot("batch index/value", name)
                palette = QApplication.palette()
                plot.theme(palette.color(QPalette.ColorRole.Base).name(), palette.color(QPalette.ColorRole.Text).name())
                layout.addWidget(plot)
                dialog.resize(550, 370)
                self.views[name] = dialog, plot
            dialog, plot = self.views[name]
            y = [model.parameters.get_value(row, 1) for model in models]
            plot.update_lines({"batch": (x, y, {"marker": "o"})})
            dialog.show()
