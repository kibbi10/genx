"""Qt implementations of desktop commands that operate on existing GenX objects."""
import logging
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QTextDocument
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

from ..core import config as config_module
from ..core.colors import COLOR_CYCLES
from .qt_settings import edit_values


class DesktopCommands:
    def copy_text(self, text):
        QApplication.clipboard().setText(text)

    def show_history(self):
        undo, redo = self.controller.history_stacks()
        row = [f"Undo: {action}" for action in reversed(undo)] + [f"Redo: {action}" for action in reversed(redo)]
        QMessageBox.information(self, "History", "\n".join(row) or "No model changes.")

    def find_replace(self):
        fields = {"find": ("", {}), "replace": ("", {})}
        values = edit_values(self, "Find/Replace", fields)
        if values and values["find"]:
            self.input_tabs.setCurrentWidget(self.script)
            if values["replace"]:
                cursor = self.script.textCursor()
                cursor.beginEditBlock()
                document = self.script.document()
                match = document.find(values["find"], 0)
                while not match.isNull():
                    match.insertText(values["replace"])
                    match = document.find(values["find"], match.position())
                cursor.endEditBlock()
            elif not self.script.find(values["find"]):
                self.statusBar().showMessage("No further matches.")

    def select_editor(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select External Editor")
        if path:
            self.settings.setValue("editor", path)

    def open_in_editor(self):
        from tempfile import TemporaryDirectory
        from PySide6.QtCore import QFileSystemWatcher, QProcess

        if hasattr(self, "external_watcher"):
            self.close_external_editor()
            self.statusBar().showMessage("Stopped watching the external script.")
            return
        if not self.settings.value("editor", ""):
            self.select_editor()
        program = self.settings.value("editor", "")
        if not program:
            return
        self.external_directory = TemporaryDirectory(prefix="genx-script-")
        path = Path(self.external_directory.name) / "model.py"
        path.write_text(self.script.toPlainText(), encoding="utf-8")
        self.external_watcher = QFileSystemWatcher([str(path)], self)

        def reload_script(filename):
            try:
                text = Path(filename).read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                return
            self.script.setPlainText(text)
            self.script.document().setModified(True)
            if filename not in self.external_watcher.files():
                self.external_watcher.addPath(filename)

        self.external_watcher.fileChanged.connect(reload_script)
        if not QProcess.startDetached(program, [str(path)])[0]:
            self.close_external_editor()
            self.show_error("The external editor could not be started.")

    def close_external_editor(self):
        if hasattr(self, "external_watcher"):
            self.external_watcher.blockSignals(True)
            self.external_watcher.deleteLater()
            del self.external_watcher
            self.external_directory.cleanup()
            del self.external_directory

    def publish_plot(self):
        path, _ = QFileDialog.getSaveFileName(self, "Publish Plot", "", "PDF (*.pdf);;SVG (*.svg);;PNG (*.png)")
        if path:
            try:
                self.plots.currentWidget().figure.savefig(path, dpi=300)
            except Exception as error:
                self.show_error(error)

    def print_item(self, kind):
        from PySide6.QtGui import QPainter
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter

        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        if not QPrintDialog(printer, self).exec():
            return
        if kind == "plot":
            image = self.plots.currentWidget().canvas.grab()
            painter = QPainter(printer)
            page = painter.viewport()
            image = image.scaled(page.size(), Qt.AspectRatioMode.KeepAspectRatio)
            painter.drawPixmap(0, 0, image)
            painter.end()
        else:
            text = self.script.toPlainText() if kind == "script" else self.controller.get_parameters().get_ascii_output()
            document = QTextDocument()
            document.setPlainText(text)
            document.print_(printer)

    def move_datasets(self, direction):
        rows = self.selected_rows(self.dataset_table)
        if not rows:
            return
        data = self.controller.get_data()
        if min(rows) + direction < 0 or max(rows) + direction >= len(data):
            return
        order = rows if direction > 0 else reversed(rows)
        for row in order:
            (data.move_down if direction > 0 else data.move_up)(row)
        self.data_changed()
        for row in rows:
            index = self.dataset_model.index(row + direction, 0)
            selection = self.dataset_table.selectionModel()
            selection.select(index, selection.SelectionFlag.Select | selection.SelectionFlag.Rows)

    def toggle_datasets(self, field):
        rows = self.selected_rows(self.dataset_table)
        for row in rows:
            dataset = self.controller.get_data()[row]
            setattr(dataset, field, not getattr(dataset, field))
            first = self.dataset_model.index(row, 0)
            self.dataset_model.dataChanged.emit(first, self.dataset_model.index(row, 3))
        if rows:
            self.controller.saved = False
            self.update_title()
            self.queue_plot()

    def toggle_show_mode(self, enabled):
        self.settings.setValue("toggle_show", enabled)
        if not enabled:
            self.show_selected_datasets()

    def show_selected_datasets(self, *_):
        if self.settings.value("toggle_show", True, type=bool):
            return
        rows = self.selected_rows(self.dataset_table)
        if rows:
            self.controller.get_data().show_items(rows)
            self.queue_plot()

    def color_cycle(self, key):
        self.controller.update_color_cycle(COLOR_CYCLES[key])
        self.queue_plot()
        self.update_title()

    def plot_markers(self):
        rows = self.selected_rows(self.dataset_table)
        if not rows:
            self.statusBar().showMessage("Select data sets first.")
            return
        dataset = self.controller.get_data()[rows[0]]
        fields = {}
        for prefix, properties in (("data", dataset.get_data_plot_items()), ("simulation", dataset.get_sim_plot_items())):
            for name, value in properties.items():
                if name != "color":
                    fields[f"{prefix} {name}"] = value, {}
        values = edit_values(self, "Plot Markers", fields)
        if values is not None:
            data = {name.removeprefix("data "): value for name, value in values.items() if name.startswith("data ")}
            sim = {name.removeprefix("simulation "): value for name, value in values.items() if name.startswith("simulation ")}
            self.controller.set_data_plotsettings(rows, {"color": None, **sim}, {"color": None, **data})
            self.queue_plot()
            self.update_title()

    def set_cuda(self, enabled):
        from PySide6.QtCore import QSignalBlocker

        def apply():
            from ..models.lib import neutron_refl, paratt

            if enabled:
                from ..models.lib import neutron_cuda as neutron, paratt_cuda as reflectivity
            else:
                from ..models.lib import neutron_numba as neutron, paratt_numba as reflectivity
            paratt.Refl = reflectivity.Refl
            paratt.ReflQ = reflectivity.ReflQ
            paratt.Refl_nvary2 = reflectivity.Refl_nvary2
            neutron_refl.Refl = neutron.Refl

        def done(error):
            if error is not None:
                with QSignalBlocker(self.cuda_action):
                    self.cuda_action.setChecked(not enabled)
                self.show_error(error)
            else:
                self.statusBar().showMessage("CUDA enabled" if enabled else "CUDA disabled")

        def change():
            try:
                apply()
            except Exception as error:
                return error

        self.submit(change, done, "Switching CUDA mode…")

    def startup_profile(self):
        profiles = sorted((self.package / "profiles").glob("*.profile"))
        name, accepted = QInputDialog.getItem(self, "Startup Profile", "Profile", [path.stem for path in profiles],
                                             editable=False)
        if accepted:
            config_module.config.load_default(self.package / "profiles" / f"{name}.profile")
            self.settings.setValue("startup_profile", name)
            self.controller.ReadConfig()

    def select_theme(self, name):
        from PySide6.QtGui import QPalette

        self.settings.setValue("theme", name)
        dark = name == "dark" or (name == "system" and self.system_palette.color(QPalette.ColorRole.Window).lightness() < 128)
        self.dark_action.setChecked(dark)

    def open_help_url(self, url):
        QDesktopServices.openUrl(QUrl(url))

    def show_help(self, topic):
        from .. import fom_funcs

        if topic == "fom":
            text = "\n".join(fom_funcs.func_names)
        else:
            where = {"models": "models", "plugins": "plugins/add_ons", "loaders": "plugins/data_loaders"}
            text = "\n".join(sorted(path.stem for path in (self.package / where[topic]).glob("*.py")
                                    if not path.stem.startswith("_")))
        QMessageBox.information(self, {"fom": "FOM Help", "models": "Models Help",
                                "plugins": "Plugins Help", "loaders": "Data Loaders Help"}[topic], text)

    def about(self):
        from ..version import __version__

        QMessageBox.about(self, "About GenX", f"GenX {__version__}\nX-ray and neutron reflectivity fitting")

    def collect_debug(self):
        path, _ = QFileDialog.getSaveFileName(self, "Collect Debug Info", "", "Log (*.log)")
        if path:
            logger = logging.getLogger()
            if getattr(self, "debug_handler", None) is not None:
                logger.removeHandler(self.debug_handler)
                self.debug_handler.close()
            try:
                handler = logging.FileHandler(path, encoding="utf-8")
            except OSError as error:
                self.show_error(error)
                return
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
            logger.addHandler(handler)
            logger.setLevel(logging.DEBUG)
            self.debug_handler = handler
            logger.info("GenX debug logging enabled")
            self.statusBar().showMessage(f"Recording debug information to {path}")

    def evaluate_model(self):
        from .qt_reflectivity import sld_series

        self.sync_script()

        def compare():
            self.controller.simulate(recompile=True)
            first = [dataset.y_sim.copy() for dataset in self.controller.get_data()]
            self.controller.simulate(recompile=False)
            changed = [index for index, (initial, dataset) in enumerate(zip(first, self.controller.get_data()))
                       if not np.array_equal(initial, dataset.y_sim, equal_nan=True)]
            return changed, sld_series(self.controller.get_model())

        def done(result):
            changed, profiles = result
            self.simulated(profiles)
            if changed:
                QMessageBox.warning(self, "Evaluate", f"Repeated evaluation differed for data sets {changed}.")

        self.submit(compare, done, "Evaluating…")


def scan_parameter(controller, row, points):
    """Evaluate the same parameter grid used by the legacy scan dialog."""
    controller.compile_if_needed()
    model = controller.get_model()
    functions, values = model.get_sim_pars()
    index = model.parameters.get_sim_pos_from_row(row)
    _, _, _, start, stop, _ = controller.get_parameter_data(row)
    step = (stop - start) / points
    if step == 0:
        raise ValueError("The selected parameter needs different minimum and maximum values.")
    coordinates = np.arange(start, stop + step, step)
    for function, value in zip(functions, values):
        function(value)
    previous_mode = model.script_module._sim
    try:
        evaluations = []
        for value in coordinates:
            functions[index](value)
            evaluations.append(model.evaluate_fit_func())
    finally:
        model.script_module._sim = previous_mode
        functions[index](values[index])
    return coordinates, np.asarray(evaluations)
