"""PySide6 desktop entry point and coordination of the GenX model."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from importlib import import_module
from math import isfinite
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Lock

from PySide6.QtCore import QEvent, QObject, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontDatabase, QPalette
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHeaderView, QInputDialog, QLabel, QMainWindow, QMessageBox, QPlainTextEdit,
    QHBoxLayout, QMenu, QSplitter, QTabWidget, QTableView, QToolBar, QVBoxLayout, QWidget,
)

from ..core.config import config
from ..core.custom_logging import numpy_set_options
from ..diffev import DiffEv
from ..model_actions import NoOp
from ..model_control import ModelController
from ..solver_basis import GenxOptimizerCallback
from .qt_commands import DesktopCommands
from .qt_diagnostics import install_qt_diagnostics, open_error_dialog, report_error
from .qt_materials import MaterialsPanel
from .qt_menus import create_menus
from .qt_plugins import Plugins
from .qt_parameter_toolbar import ChooseParameter, FillDefaults, current_parameter_value, default_parameter_rows
from .qt_plot import Plot, data_series, parameter_series, residual_series
from .qt_settings import edit_values
from .qt_tables import Datasets, Parameters, ParameterValueSlider
from .single_instance import SingleInstanceClient, SingleInstanceServer

PACKAGE = Path(__file__).resolve().parents[1]
SOLVERS = {
    "Differential Evolution": ("diffev", "DiffEv"),
    "Levenberg-Marquardt": ("levenberg_marquardt", "LMOptimizer"),
    "Bumps": ("bumps_optimizer", "BumpsOptimizer"),
    "Remote Differential Evolution": ("remote.optimizer", "RemoteOptimizer"),
}
DATA_LOADERS = {
    "Automatic": "auto", "Text Columns": "default", "Text Columns with Resolution": "resolution",
    "AMOR": "amor", "Bruker": "bruker", "D17 COSMOS": "d17_cosmos", "D17 Legacy": "d17_legacy",
    "GSECARS CTR": "gsecars_ctr", "NICOS ASCII": "nicos_ascii", "ORSO": "orso", "Rigaku": "rigaku",
    "Seifert NJA": "seifert_nja", "SINQ SIX": "sinq_six", "SLS SXRD": "sls_sxrd",
    "SNS Magnetism Reflectometer": "sns_mr", "SPEC": "specloader", "XRDML": "xrdml",
}


class RefreshSignal(QObject):
    requested = Signal()
    worker_finished = Signal()
    instance_message = Signal(list)


class FitCallbacks(GenxOptimizerCallback):
    """Keep only the latest fit display update between GUI refreshes."""

    def __init__(self, request_refresh):
        self.request_refresh = request_refresh
        self.lock = Lock()
        self.latest = {}
        self.events = SimpleQueue()

    def publish(self, key, value):
        with self.lock:
            needs_refresh = not self.latest
            self.latest[key] = value
        if needs_refresh:
            self.request_refresh()

    def take_latest(self):
        with self.lock:
            latest, self.latest = self.latest, {}
        return latest

    def text_output(self, text):
        # Preserve the last progress message even if the solver posts its
        # completion message before the next display refresh.
        if "Speed:" in text and ("Generation:" in text or "Iteration:" in text):
            self.publish("fit_status", text)
        self.publish("status", text)

    def plot_output(self, update_data):
        self.publish("fit_progress", (update_data.fom_log, update_data.fom_name, update_data.fom_value))
        if update_data.new_best:
            self.publish("fit_curves", (data_series(update_data.data), residual_series(update_data.data)))

    def parameter_output(self, param_info):
        self.publish("parameters", param_info)

    def fitting_ended(self, result_data):
        self.events.put(("finished", result_data))
        self.request_refresh()

    def autosave(self):
        self.events.put(("autosave", None))
        self.request_refresh()


class MainWindow(QMainWindow, DesktopCommands):
    package = PACKAGE

    def __init__(self):
        super().__init__()
        self.settings = QSettings("GenX", "GenX")
        self.system_palette = QApplication.palette()
        self.controller = ModelController(DiffEv())
        profile = self.settings.value("startup_profile", "", type=str)
        profile_path = PACKAGE / "profiles" / f"{profile}.profile"
        if profile and profile_path.is_file():
            config.load_default(profile_path)
        self.controller.ReadConfig()
        self.solvers = {"DiffEv": self.controller.optimizer}
        self.refresh_signal = RefreshSignal(self)
        self.callbacks = FitCallbacks(self.refresh_signal.requested.emit)
        self.controller.set_callbacks(self.callbacks)
        self.controller.set_action_callback(self.model_changed)
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="genx-model")
        self.operation = None
        self.instance_server = None
        self.batch = None
        self.fitting = False
        self.fit_prompt = None
        self.plot_dirty = False
        self.data_curves = {}
        self.residual_curves = {}
        self.fit_curves = {}
        self.fit_residuals = {}
        self.fom_curves = {}
        self.pars_curves = {}
        self.sld_curves = {}
        self.parameter_model = Parameters(self.controller)
        self.dataset_model = Datasets(self.controller)
        self.parameter_table = self.table(self.parameter_model)
        self.dataset_table = self.table(self.dataset_model)
        for table, widths in (
            (self.parameter_table, (82, 42, 72, 72, 106)),
            (self.dataset_table, (54, 46, 58, 62)),
        ):
            for column, width in enumerate(widths, 1):
                table.setColumnWidth(column, width)
        self.script = QPlainTextEdit()
        self.script.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.script.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.script.document().modificationChanged.connect(self.update_title)

        self.create_workspace()
        self.setAcceptDrops(True)
        self.loaders = {}
        self.loader_name = self.settings.value("data_loader", "Automatic", type=str)
        if self.loader_name not in DATA_LOADERS:
            self.loader_name = "Automatic"
        self.edit_actions = []
        self.plugins = Plugins(self, PACKAGE / "plugins" / "add_ons")
        create_menus(self)
        self.toggle_value_slider(self.settings.value("value_slider", False, type=bool))
        self.parameter_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.parameter_table.customContextMenuRequested.connect(self.parameter_context_menu)
        header = self.parameter_table.verticalHeader()
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self.parameter_header_menu)
        self.dataset_table.selectionModel().selectionChanged.connect(self.show_selected_datasets)
        self.dataset_model.dataChanged.connect(self.queue_plot)
        self.dataset_model.dataChanged.connect(self.update_title)
        self.parameter_model.dataChanged.connect(self.update_title)
        self.parameter_model.dataChanged.connect(lambda *_: self.update_history_actions())

        self.auto_sim_timer = QTimer(self, interval=180, singleShot=True)
        self.auto_sim_timer.timeout.connect(self.simulate)
        self.parameter_model.dataChanged.connect(self.schedule_simulation)
        self.timer = QTimer(self, interval=50, singleShot=True)
        self.timer.timeout.connect(self.refresh)
        self.refresh_signal.requested.connect(self.schedule_refresh, Qt.ConnectionType.QueuedConnection)
        self.refresh_signal.worker_finished.connect(self.refresh, Qt.ConnectionType.QueuedConnection)
        self.refresh_signal.instance_message.connect(self.receive_instance_message, Qt.ConnectionType.QueuedConnection)
        if self.settings.value("single_instance", False, type=bool):
            self.set_single_instance(True)
        self.fit_status = QLabel()
        self.fit_status.setObjectName("fitStatistics")
        self.fit_status.setContentsMargins(8, 0, 8, 0)
        self.statusBar().addPermanentWidget(self.fit_status)
        self.fit_status.hide()
        self.reload_views()
        self.statusBar().showMessage("Ready")

    def create_workspace(self):
        self.parameter_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.parameter_table.horizontalHeader().setStretchLastSection(True)
        self.parameter_table.setColumnWidth(0, 230)
        self.dataset_toolbar = QToolBar()
        self.dataset_toolbar.setIconSize(QSize(18, 18))
        dataset_panel = QWidget()
        layout = QVBoxLayout(dataset_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.dataset_toolbar)
        layout.addWidget(self.dataset_table)
        self.dataset_table.setColumnHidden(4, True)
        self.dataset_table.verticalHeader().hide()
        data_tabs = QTabWidget()
        data_tabs.addTab(dataset_panel, "Data")

        self.materials = MaterialsPanel(self.apply_material, self.show_error)
        material_tabs = QTabWidget()
        material_tabs.addTab(self.materials, "Materials")
        self.materials_tabs = material_tabs
        sidebar = self.splitter(Qt.Orientation.Vertical, "sidebar", data_tabs, material_tabs)

        self.parameter_toolbar = QToolBar("Parameter Grid")
        self.parameter_toolbar.setOrientation(Qt.Orientation.Vertical)
        self.parameter_toolbar.setMovable(False)
        grid_panel = QWidget()
        grid_layout = QHBoxLayout(grid_panel)
        grid_layout.setContentsMargins(0, 0, 0, 0)
        grid_layout.addWidget(self.parameter_toolbar)
        grid_layout.addWidget(self.parameter_table, 1)
        inputs = QTabWidget(tabPosition=QTabWidget.TabPosition.South)
        inputs.addTab(grid_panel, "Grid")
        inputs.addTab(self.script, "Script")
        self.input_tabs = inputs

        self.data_plot = Plot("x", "Intensity", residuals=True)
        self.data_plot.axes.set_yscale("log")
        self.fom_plot = Plot("Generation", "Figure of merit")
        self.pars_plot = Plot("Parameter Index (only fittable)", "Relative value in min/max range")
        self.scan_plot = Plot("Parameter", "FOM")
        self.sld_plot = Plot("Depth (Å)", "SLD", legend=True)
        self.plots = QTabWidget(tabPosition=QTabWidget.TabPosition.South)
        self.plots.addTab(self.data_plot, "Data")
        self.plots.addTab(self.fom_plot, "FOM")
        self.plots.addTab(self.pars_plot, "Pars")
        self.plots.addTab(self.scan_plot, "FOM scans")
        self.plots.currentChanged.connect(self.redraw)
        sld_tabs = QTabWidget(tabPosition=QTabWidget.TabPosition.South)
        sld_tabs.addTab(self.sld_plot, "SLD")
        plot_row = self.splitter(Qt.Orientation.Horizontal, "plots", self.plots, sld_tabs)
        main = self.splitter(Qt.Orientation.Vertical, "grid", plot_row, inputs)
        workspace = self.splitter(Qt.Orientation.Horizontal, "workspace", sidebar, main)
        self.setCentralWidget(workspace)
        self.resize(1400, 880)
        for splitter, sizes in ((sidebar, [450, 360]), (plot_row, [820, 300]),
                                (main, [450, 360]), (workspace, [275, 1125])):
            state = self.settings.value(f"layout/{splitter.objectName()}")
            if state is None or not splitter.restoreState(state):
                splitter.setSizes(sizes)

    def splitter(self, orientation, name, first, second):
        splitter = QSplitter(orientation)
        splitter.setObjectName(name)
        splitter.setChildrenCollapsible(False)
        splitter.setOpaqueResize(False)
        splitter.setHandleWidth(6)
        splitter.addWidget(first)
        splitter.addWidget(second)
        splitter.splitterMoved.connect(
            lambda *_: self.settings.setValue(f"layout/{name}", splitter.saveState())
        )
        return splitter

    def table(self, model):
        table = QTableView()
        table.setModel(model)
        table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setDefaultSectionSize(25)
        table.setAlternatingRowColors(True)
        return table

    def action(self, menu, label, callback, shortcut=None, edits=True):
        action = menu.addAction(label)
        action.triggered.connect(callback)
        if shortcut:
            action.setShortcut(shortcut)
        if edits:
            self.edit_actions.append(action)
        return action

    def apply_theme(self, dark):
        palette = QPalette(self.system_palette)
        colors = {
            "Window": "#242830", "WindowText": "#e7eaf0", "Base": "#191d24", "AlternateBase": "#292e38",
            "Text": "#e7eaf0", "Button": "#2e3440", "ButtonText": "#e7eaf0",
            "Highlight": "#456eae", "HighlightedText": "#ffffff",
        } if dark else {
            "Window": "#f5f6f8", "WindowText": "#22252b", "Base": "#ffffff", "AlternateBase": "#eceff3",
            "Text": "#22252b", "Button": "#e8ebf0", "ButtonText": "#22252b",
            "Highlight": "#3567ad", "HighlightedText": "#ffffff",
        }
        for role, color in colors.items():
            palette.setColor(getattr(QPalette.ColorRole, role), QColor(color))
        for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
            palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#858890"))
        QApplication.setPalette(palette)
        self.settings.setValue("dark", dark)
        for plot in (self.data_plot, self.fom_plot, self.pars_plot, self.scan_plot, self.sld_plot):
            plot.theme(colors["Base"], colors["Text"])

    def copy_plot(self):
        QApplication.clipboard().setPixmap(self.plots.currentWidget().canvas.grab())

    def toggle_autoscale(self, enabled):
        for plot in (self.data_plot, self.fom_plot, self.pars_plot, self.scan_plot, self.sld_plot):
            plot.autoscale = enabled
        if enabled:
            self.redraw()

    def set_scale(self, axis, logarithmic):
        setter = self.data_plot.axes.set_xscale if axis == "x" else self.data_plot.axes.set_yscale
        setter("log" if logarithmic else "linear")
        self.data_plot.zoom_all()

    def update_history_actions(self):
        undo, redo = self.controller.history_stacks()
        editable = self.operation is None and not self.fitting and self.fit_prompt is None
        self.undo_action.setEnabled(editable and bool(undo))
        self.redo_action.setEnabled(editable and bool(redo))

    def model_changed(self, action):
        if not isinstance(action, NoOp):
            self.controller.saved = False

    def schedule_simulation(self, _first, _last, roles):
        if roles and self.autosim_action.isChecked() and self.operation is None and not self.fitting:
            self.auto_sim_timer.start()

    def update_title(self, *_):
        path = self.controller.get_filename()
        dirty = not self.controller.saved or self.script.document().isModified()
        self.setWindowTitle(f"{Path(path).name if path else 'Untitled'}{' *' if dirty else ''} · GenX")

    def update_toolbar_optimizer(self):
        optimizer = type(self.controller.optimizer).__name__
        name = next((name for name, (_, cls) in SOLVERS.items() if cls == optimizer), optimizer)
        self.toolbar_optimizer.setText(name)

    def update_toolbar_fom(self, name, value):
        if value is None:
            display = "—"
        elif not isfinite(value):
            display = str(value)
        else:
            mantissa, exponent = f"{value:.2e}".split("e")
            display = f"{mantissa}e{int(exponent):+d}"
        self.toolbar_fom.setText(f"FOM: {name} {display}")

    def reset_fit_status(self):
        self.fit_status.hide()
        self.fit_statistics_text = ""
        self.fit_fom_text = ""
        self.fit_population = None

    def update_fit_status(self, updates):
        if progress := updates.get("fit_status"):
            self.fit_statistics_text = progress + " eval/s"
        if "fit_progress" in updates:
            _, name, value = updates["fit_progress"]
            if value is not None:
                self.fit_fom_text = f"FOM: {name} {value:.5g}"
        if "parameters" in updates:
            population = updates["parameters"].population
            self.fit_population = len(population) if population is not None else None
        status = self.fit_statistics_text or self.fit_fom_text
        parts = [status] if status else []
        if self.fit_population:
            parts.append(f"Population: {self.fit_population}")
        if parts:
            self.fit_status.setText("  |  ".join(parts))
            self.fit_status.show()

    def reload_views(self):
        self.reset_fit_status()
        self.close_external_editor()
        self.update_toolbar_optimizer()
        self.update_toolbar_fom(self.controller.get_fom_name(), None)
        self.auto_sim_timer.stop()
        self.script.setPlainText(self.controller.get_model_script())
        self.script.document().setModified(False)
        self.parameter_model.reset()
        self.dataset_model.reset()
        self.fit_curves = {}
        self.fit_residuals = {}
        self.fom_curves = {}
        self.pars_curves = {}
        self.scan_plot.update_lines({})
        self.sld_curves = {}
        self.sld_plot.update_lines({})
        self.queue_plot()
        self.update_history_actions()
        self.update_title()

    def schedule_refresh(self):
        if not self.timer.isActive():
            self.timer.start()

    def queue_plot(self, *_):
        self.plot_dirty = True
        self.schedule_refresh()

    def redraw(self, *_):
        if self.plots.currentWidget() is self.data_plot:
            curves = self.fit_curves if self.fitting else self.data_curves
            residuals = self.fit_residuals if self.fitting else self.residual_curves
            self.data_plot.update_lines(curves, residuals)
        elif self.plots.currentWidget() is self.fom_plot:
            self.fom_plot.update_lines(self.fom_curves)
        elif self.plots.currentWidget() is self.pars_plot:
            self.pars_plot.update_lines(self.pars_curves)
            if self.pars_curves and self.pars_plot.autoscale:
                self.pars_plot.axes.set_ylim(0, 1)

    def refresh(self):
        self.timer.stop()
        if self.operation is not None and self.operation[0].done():
            future, done = self.operation
            self.operation = None
            try:
                done(future.result())
            except Exception as error:
                self.fitting = False
                if self.batch is not None:
                    self.batch.running = False
                self.parameter_model.fit_values.clear()
                self.parameter_model.reset()
                self.show_error(error)
            self.update_enabled()
        updates = self.callbacks.take_latest()
        if "status" in updates:
            status = updates["status"]
            self.statusBar().showMessage("Fitting…" if status == updates.get("fit_status") else status)
        if self.fitting or "fit_status" in updates:
            self.update_fit_status(updates)
        if "fit_curves" in updates:
            self.fit_curves, self.fit_residuals = updates["fit_curves"]
            self.plot_dirty |= self.plots.currentWidget() is self.data_plot
        if "fit_progress" in updates:
            log, name, value = updates["fit_progress"]
            self.update_toolbar_fom(name, value)
            self.fom_curves = {"fom": (log[:, 0], log[:, 1], {})} if getattr(log, "ndim", 0) == 2 else {}
            self.plot_dirty |= self.plots.currentWidget() is self.fom_plot
        if "parameters" in updates and self.fitting:
            info = updates["parameters"]
            self.display_fit_parameters(info.values)
            self.pars_curves = parameter_series(info)
            self.plot_dirty |= self.plots.currentWidget() is self.pars_plot
        while self.operation is None:
            try:
                event, value = self.callbacks.events.get_nowait()
            except Empty:
                break
            if event == "finished":
                self.finish_fit(value)
            elif self.controller.get_filename():
                self.autosave()
        if self.plot_dirty and self.operation is None:
            self.plot_dirty = False
            if not self.fitting:
                data = self.controller.get_data()
                self.data_curves = data_series(data)
                self.residual_curves = residual_series(data)
            self.redraw()

    def submit(self, operation, done, status):
        if self.operation is not None:
            return
        self.auto_sim_timer.stop()

        def run():
            numpy_set_options()
            return operation()

        future = self.worker.submit(run)
        self.operation = future, done
        future.add_done_callback(lambda _: self.refresh_signal.worker_finished.emit())
        self.update_enabled()
        self.statusBar().showMessage(status)

    def update_enabled(self):
        editable = self.operation is None and not self.fitting and self.fit_prompt is None
        for action in self.edit_actions:
            action.setEnabled(editable)
        for widget in (self.script, self.parameter_table, self.dataset_table):
            widget.setEnabled(editable)
        for pages in self.plugins.tabs.values():
            for tab in pages:
                tab.setEnabled(editable)
        self.plugins.load_menu.setEnabled(editable and bool(self.plugins.load_menu.actions()))
        self.plugins.unload_menu.setEnabled(editable and bool(self.plugins.tabs))
        self.update_history_actions()
        self.stop_action.setEnabled(self.fitting and self.operation is None)
        if self.batch is not None:
            self.batch.refresh()

    def show_error(self, error):
        report_error(error)
        self.statusBar().showMessage("Operation failed")
        open_error_dialog(self, "GenX", error)

    def sync_script(self):
        self.controller.set_model_script(self.script.toPlainText())
        self.script.document().setModified(False)
        self.update_title()

    def simulate(self):
        if self.operation is not None or self.fitting or self.fit_prompt is not None:
            return
        self.sync_script()

        def run_simulation():
            from .qt_reflectivity import sld_series

            self.controller.simulate(recompile=True)
            return sld_series(self.controller.get_model())

        self.submit(run_simulation, self.simulated, "Simulating…")

    def simulated(self, result):
        self.sld_curves, units = result
        self.sld_plot.axes.set_ylabel(f"SLD ({units})" if units else "SLD")
        self.sld_plot.update_lines(self.sld_curves)
        self.queue_plot()
        value = self.controller.get_fom()
        self.update_toolbar_fom(self.controller.get_fom_name(), value)
        self.statusBar().showMessage("Simulation complete" if value is None else f"FOM {value:.5g}")

    def start_fit(self, operation):
        self.reset_fit_status()
        self.sync_script()
        self.fitting = True
        data = self.controller.get_data()
        self.fit_curves = data_series(data)
        self.fit_residuals = residual_series(data)
        self.submit(operation, lambda _: None, "Starting fit…")

    def open_batch(self):
        from .qt_batch import BatchDialog

        if self.batch is None:
            self.batch = BatchDialog(self)
        self.batch.refresh()
        self.batch.show()
        self.batch.raise_()

    def controller_stop(self):
        if self.batch is not None and self.batch.running:
            self.batch.stopping = True
        self.controller.StopFit()
        self.stop_action.setEnabled(False)
        if self.batch is not None:
            self.batch.refresh()

    def finish_fit(self, result):
        self.fitting = False
        self.parameter_model.fit_values.clear()
        self.parameter_model.reset()
        batch_running = self.batch is not None and self.batch.running
        if batch_running and self.batch.handle_fit_result(result):
            return
        if batch_running and not result.error_message:
            self.complete_fit()
            return

        # Native modal Cocoa alerts can abort while laying out the fit prompt.
        # Use a Qt widget and return to the main event loop before it is shown.
        prompt = QMessageBox(self)
        prompt.setOption(QMessageBox.Option.DontUseNativeDialog)
        if result.error_message:
            report_error(result.error_message)
            prompt.setWindowTitle("GenX")
            prompt.setIcon(QMessageBox.Icon.Critical)
            prompt.setText(result.error_message)
            prompt.setStandardButtons(QMessageBox.StandardButton.Ok)
        else:
            prompt.setWindowTitle("Fit Complete")
            prompt.setIcon(QMessageBox.Icon.Question)
            prompt.setText("Keep the fitted parameter values?")
            prompt.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            prompt.setDefaultButton(QMessageBox.StandardButton.No)
        self.fit_prompt = prompt
        self.update_enabled()
        prompt.finished.connect(lambda choice: self.resolve_fit_prompt(result, choice))
        QTimer.singleShot(0, prompt.open)

    def resolve_fit_prompt(self, result, choice):
        self.fit_prompt.deleteLater()
        self.fit_prompt = None
        if choice == int(QMessageBox.StandardButton.Yes) and not result.error_message:
            self.controller.set_value_pars(result.values)
        self.complete_fit()

    def complete_fit(self):
        self.update_enabled()
        self.update_title()
        self.simulate()

    def display_fit_parameters(self, values):
        rows, *_ = self.controller.get_parameters().get_fit_pars()
        self.parameter_model.fit_values = dict(zip(rows, values))
        if rows:
            self.parameter_model.dataChanged.emit(
                self.parameter_model.index(rows[0], 1), self.parameter_model.index(rows[-1], 1)
            )

    def error_bars(self):
        def apply(result):
            if (result[:, 0] > 0).any() or (result[:, 1] < 0).any():
                QMessageBox.warning(self, "Error Bar Estimation", "Some estimated bounds have unexpected signs.")
            self.controller.set_error_pars([f"({low:.3e}, {high:.3e})" for low, high in result])
            self.parameter_model.reset()
            self.statusBar().showMessage("Error bars calculated")
        self.submit(self.controller.CalcErrorBars, apply, "Calculating error bars…")

    def parameter_menu_available(self):
        return self.operation is None and not self.fitting and self.fit_prompt is None

    def parameter_context_menu(self, point):
        table = self.parameter_table
        index = table.indexAt(point)
        if not index.isValid() or not self.parameter_menu_available():
            return
        row = index.row()
        table.selectRow(row)
        position = table.viewport().mapToGlobal(point)
        if index.column() != 0:
            self.show_parameter_row_menu(row, position)
            return
        model = self.controller.get_model()
        options = {}
        source = model.get_script().replace("\r\n", "\n").replace("\r", "\n")
        if model.compiled and source == self.script.toPlainText():
            try:
                options = self.controller.get_possible_parameters()
            except Exception as error:
                self.statusBar().showMessage(f"Could not list model parameters: {error}")

        menu = QMenu(self)
        parameters = {}
        for group, members in sorted(options.items(), key=lambda item: item[0].casefold()):
            group_menu = menu.addMenu(group.replace("&", "&&"))
            if isinstance(members, dict):
                for name, setters in sorted(members.items(), key=lambda item: item[0].casefold()):
                    if setters:
                        object_menu = group_menu.addMenu(name.replace("&", "&&"))
                        for setter in sorted(setters, key=str.casefold):
                            parameter = f"{name}.{setter}"
                            parameters[object_menu.addAction(parameter.replace("&", "&&"))] = parameter
            else:
                for name in sorted(members, key=str.casefold):
                    parameters[group_menu.addAction(name.replace("&", "&&"))] = name
            if not group_menu.actions():
                menu.removeAction(group_menu.menuAction())

        simulate = menu.addAction("Simulate to see parameters") if not parameters else None
        manual = menu.addAction("Manual Edit")
        common = menu.addAction("Common pars")
        chosen = menu.exec(position)
        if chosen is None:
            return
        if chosen == manual:
            table.edit(self.parameter_model.index(row, 0))
        elif chosen == common:
            self.fill_default_parameters()
        elif chosen == simulate:
            self.simulate()
        elif chosen in parameters:
            self.choose_parameter(row, parameters[chosen])

    def choose_parameter(self, row, name):
        value = current_parameter_value(self.controller, name)
        self.controller.perform_action(ChooseParameter, row, name, value)
        model = self.parameter_model
        model.dataChanged.emit(model.index(row, 0), model.index(row, 4),
                               [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole])

    def parameter_header_menu(self, point):
        header = self.parameter_table.verticalHeader()
        row = header.logicalIndexAt(point)
        if row < 0 or not self.parameter_menu_available():
            return
        if row not in self.selected_rows(self.parameter_table):
            self.parameter_table.selectRow(row)
        self.show_parameter_row_menu(row, header.viewport().mapToGlobal(point))

    def show_parameter_row_menu(self, row, position):
        menu = QMenu(self)
        insert = menu.addAction("Insert Row")
        delete = menu.addAction("Delete Row(s)")
        parameter = self.controller.get_parameter_data(row)
        project = menu.addAction("Project FOM") if parameter[2] else None
        scan = menu.addAction("Scan FOM") if parameter[0] else None
        chosen = menu.exec(position)
        if chosen is None:
            return
        if chosen == insert:
            self.controller.insert_parameter(row)
            self.refresh_parameter_grid(row)
        elif chosen == delete:
            self.delete_parameters()
        elif chosen in (project, scan):
            self.parameter_table.selectRow(row)
            (self.project_evaluations if chosen == project else self.scan_parameter)()

    def selected_parameter(self):
        rows = self.selected_rows(self.parameter_table)
        if len(rows) == 1 and self.controller.get_parameter_data(rows[0])[0]:
            return rows[0]
        self.statusBar().showMessage("Select one named parameter first.")
        return None

    def display_scan(self, row, result, projection=False):
        from math import isfinite

        if result is None or not len(result[0]):
            self.statusBar().showMessage("No parameter evaluations are available.")
            return
        x, y = result
        best = self.controller.get_parameter_data(row)[1]
        fom = self.controller.get_fom()
        curves = {"scan": (x, y, {"color": "tab:blue", "ls": "none" if projection else "-",
                                  "marker": "." if projection else ""})}
        if fom is not None and isfinite(fom):
            curves["current"] = ([best], [fom], {"color": "tab:red", "ls": "none", "marker": "o"})
            scale = getattr(self.controller.optimizer.opt, "errorbar_level", 0)
            if scale:
                curves["threshold"] = ((min(x), max(x)), [fom * scale] * 2, {"color": "tab:red", "ls": "--"})
        self.scan_plot.axes.set_xlabel(self.controller.get_parameter_name(row))
        self.scan_plot.update_lines(curves)
        self.plots.setCurrentWidget(self.scan_plot)

    def project_evaluations(self):
        row = self.selected_parameter()
        if row is None:
            return
        if not self.controller.get_parameter_data(row)[2]:
            self.statusBar().showMessage("Select a fitted parameter to plot its evaluations.")
            return
        self.submit(lambda: self.controller.ProjectEvals(row),
                    lambda result: self.display_scan(row, result, projection=True), "Loading parameter evaluations…")

    def scan_parameter(self):
        from .qt_commands import scan_parameter

        row = self.selected_parameter()
        if row is None:
            return
        points, accepted = QInputDialog.getInt(self, "Scan Parameter", "Steps", 50, 2, 1000)
        if accepted:
            self.sync_script()
            self.submit(lambda: scan_parameter(self.controller, row, points),
                        lambda result: self.display_scan(row, result), "Scanning parameter…")

    def analyze_fit(self):
        self.error_bars()

    def select_optimizer(self):
        current = type(self.controller.optimizer).__name__
        self.solvers[current] = self.controller.optimizer
        names = list(SOLVERS)
        index = next((i for i, (_, class_name) in enumerate(SOLVERS.values()) if class_name == current), 0)
        name, accepted = QInputDialog.getItem(self, "Optimizer", "Choose optimizer", names, index, editable=False)
        if not accepted:
            return
        module_name, class_name = SOLVERS[name]
        try:
            if class_name not in self.solvers:
                module = import_module(f"..{module_name}", __package__)
                self.solvers[class_name] = getattr(module, class_name)()
            optimizer = self.solvers[class_name]
            optimizer.ReadConfig()
        except Exception as error:
            self.show_error(error)
            return
        if optimizer is not self.controller.optimizer:
            self.controller.optimizer = optimizer
            self.controller.set_callbacks(self.callbacks)
            self.controller.saved = False
            self.fom_curves = {}
            self.queue_plot()
            self.update_title()
        self.update_toolbar_optimizer()
        self.statusBar().showMessage(f"Optimizer: {name}")

    def optimizer_settings(self):
        from .qt_optimizer import OptimizerDialog

        dialog = OptimizerDialog(self, self.controller.get_combined_options())
        if dialog.exec() == OptimizerDialog.DialogCode.Accepted:
            self.controller.update_combined_options(dialog.values())
            self.update_history_actions()
            self.update_title()

    def can_discard(self):
        if self.controller.saved and not self.script.document().isModified():
            return True
        choice = QMessageBox.warning(self, "Unsaved Changes", "Save changes to the current model?",
                                     QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                                     | QMessageBox.StandardButton.Cancel)
        return choice == QMessageBox.StandardButton.Discard or (
            choice == QMessageBox.StandardButton.Save and self.save())

    def new_model(self):
        if self.can_discard():
            self.controller.new_model()
            self.reload_views()

    def new_reflectivity(self):
        from .qt_reflectivity import new_script

        if self.can_discard():
            try:
                script = new_script(self, 1)
            except Exception as error:
                self.show_error(error)
                return
            if script is not None:
                self.controller.new_model()
                self.controller.set_model_script(script)
                self.reload_views()

    def apply_material(self, material):
        self.edit_sample(material)

    def edit_sample(self, material=None):
        from .qt_reflectivity import edit_sample, read_sample

        script = self.script.toPlainText()

        def compile_sample():
            model = self.controller.get_model().deepcopy()
            model.set_script(script)
            return read_sample(model)

        def apply(handler):
            candidate = edit_sample(self, script, handler, material)
            if candidate is not None:
                self.controller.set_model_script(candidate)
                self.reload_views()

        self.submit(compile_sample, apply, "Reading sample…")

    def edit_reflectivity(self):
        from .qt_reflectivity import edit_sections

        try:
            script = edit_sections(self, self.script.toPlainText(), len(self.controller.get_data()))
        except ValueError as error:
            self.show_error(error)
            return
        if script is not None and script != self.script.toPlainText():
            self.controller.set_model_script(script)
            self.reload_views()

    def open_dialog(self, directory=""):
        if not self.can_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open GenX Model", str(directory), "GenX Models (*.hgx *.gx)")
        if path:
            self.open_model(path)

    def open_model(self, path):
        def loaded(_):
            self.reload_views()
            QTimer.singleShot(0, self.simulate)
        self.submit(lambda: self.controller.load_file(str(path)), loaded, "Opening model…")

    def save(self, as_new=False):
        path = self.controller.get_filename()
        if not path or as_new:
            path, _ = QFileDialog.getSaveFileName(self, "Save GenX Model", path, "GenX Models (*.hgx *.gx)")
            if not path:
                return False
            if Path(path).suffix.lower() not in (".gx", ".hgx"):
                path += ".hgx"
        self.sync_script()
        try:
            self.controller.save_file(path)
        except Exception as error:
            self.show_error(error)
            return False
        self.update_title()
        return True

    def autosave(self):
        try:
            self.controller.save()
        except Exception as error:
            self.statusBar().showMessage(f"Autosave failed: {error}")

    def import_script(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import Script", "", "Python (*.py);;All Files (*)")
        if path:
            try:
                self.controller.import_script(path)
            except Exception as error:
                self.show_error(error)
            else:
                self.controller.saved = False
                self.reload_views()

    def import_parameters(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import Parameters", "", "All Files (*)")
        if path:
            try:
                self.controller.import_table(path)
            except Exception as error:
                self.show_error(error)
            else:
                self.controller.saved = False
                self.parameter_model.reset()
                self.update_title()

    def export(self, operation, pattern):
        path, _ = QFileDialog.getSaveFileName(self, "Export", "", pattern)
        if path:
            try:
                self.sync_script()
                operation(path)
            except Exception as error:
                self.show_error(error)

    def selected_rows(self, table):
        return sorted((index.row() for index in table.selectionModel().selectedRows()), reverse=True)

    def history(self, operation):
        self.sync_script()
        try:
            operation()
        except Exception as error:
            self.show_error(error)
        else:
            self.reload_views()

    def refresh_parameter_grid(self, row=None):
        self.parameter_model.reset()
        if row is not None and self.parameter_model.rowCount():
            self.parameter_table.selectRow(min(row, self.parameter_model.rowCount() - 1))
        self.update_history_actions()
        self.update_title()

    def add_parameter(self):
        index = self.parameter_table.currentIndex()
        row = index.row() if index.isValid() else self.parameter_model.rowCount()
        self.controller.insert_parameter(row)
        self.refresh_parameter_grid(row)
        self.parameter_table.edit(self.parameter_model.index(row, 0))

    def delete_parameters(self):
        rows = self.selected_rows(self.parameter_table)
        if rows:
            self.controller.delete_parameter(rows)
            self.refresh_parameter_grid(min(rows))

    def move_parameter(self, direction):
        index = self.parameter_table.currentIndex()
        row = index.row()
        if index.isValid() and 0 <= row + direction < self.parameter_model.rowCount():
            self.controller.move_parameter(row, direction)
            self.refresh_parameter_grid(row + direction)

    def sort_parameters(self, order):
        self.sync_script()
        self.submit(lambda: self.controller.sort_and_group_parameters(order),
                    lambda _: self.refresh_parameter_grid(), "Sorting parameters…")

    def fill_default_parameters(self):
        self.sync_script()

        def apply(rows):
            if rows is None:
                self.statusBar().showMessage("No additional default parameters are available.")
                return
            self.controller.perform_action(FillDefaults, rows)
            self.refresh_parameter_grid()
            self.statusBar().showMessage("Default parameters added")

        self.submit(lambda: default_parameter_rows(self.controller), apply, "Reading default parameters…")

    def data_changed(self):
        self.controller.saved = False
        self.dataset_model.reset()
        self.queue_plot()
        self.update_title()

    def edit_data_commands(self):
        rows = self.selected_rows(self.dataset_table)
        if not rows:
            self.statusBar().showMessage("Select one or more data sets first.")
            return
        data = self.controller.get_data()
        command_map = {name: (value, {}) for name, value in data[rows[0]].get_commands().items()}
        commands = edit_values(self, "Data Commands", command_map)
        if commands is None:
            return

        def apply_commands():
            updated = []
            for row in rows:
                dataset = deepcopy(data[row])
                dataset_commands = dataset.get_commands()
                dataset_commands.update({name: value for name, value in commands.items() if name in dataset_commands})
                error = dataset.try_commands(dataset_commands)
                if error:
                    raise ValueError(f"{dataset.name}: {error}")
                dataset.set_commands(dataset_commands)
                dataset.run_command()
                updated.append((row, dataset))
            for row, dataset in updated:
                data[row] = dataset

        self.submit(apply_commands, lambda _: self.data_changed(), "Applying data commands…")

    def add_dataset(self):
        self.controller.get_data().add_new()
        self.data_changed()

    def delete_datasets(self):
        for row in self.selected_rows(self.dataset_table):
            self.controller.get_data().delete_item(row)
        self.data_changed()

    def select_loader(self):
        names = list(DATA_LOADERS)
        name, accepted = QInputDialog.getItem(
            self, "Select Data Loader", "Format", names, names.index(self.loader_name), editable=False
        )
        if accepted:
            self.loader_name = name
            self.settings.setValue("data_loader", name)
            self.statusBar().showMessage(f"Data loader: {name}")

    def get_loader(self):
        if self.loader_name not in self.loaders:
            module = import_module(f"..plugins.data_loaders.{DATA_LOADERS[self.loader_name]}", __package__)
            loader = module.Plugin(None)
            loader.parent = self
            for specialized in getattr(loader, "loaders", ()):
                specialized.parent = self
            self.loaders[self.loader_name] = loader
        return self.loaders[self.loader_name]

    def loader_settings(self):
        try:
            self.get_loader().SettingsDialog()
        except Exception as error:
            self.show_error(error)

    def toggle_value_slider(self, enabled):
        self.settings.setValue("value_slider", enabled)
        if not hasattr(self, "value_slider"):
            self.value_slider = ParameterValueSlider(self.parameter_table)
        self.parameter_table.setItemDelegateForColumn(1, self.value_slider if enabled else None)

    def new_from_data(self):
        from ..data import DataList
        from .qt_reflectivity import new_script

        if not self.can_discard():
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "New from file", "", "All Files (*)")
        if not paths:
            return
        data = DataList()
        if not self.load_datasets(data, paths, [0]):
            return
        try:
            script = new_script(self, len(data))
        except Exception as error:
            self.show_error(error)
            return
        if script is not None:
            self.controller.new_model()
            self.controller.set_data(data)
            self.controller.set_model_script(script)
            self.reload_views()

    def import_data(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Import Data", "", "All Files (*)")
        if not paths:
            return
        data = self.controller.get_data()
        selected = list(reversed(self.selected_rows(self.dataset_table)))
        if not selected and len(data) == 1 and not data[0].has_data():
            selected.append(0)
        if self.load_datasets(data, paths, selected):
            self.data_changed()

    def load_datasets(self, data, paths, selected):
        from ..data import DataSet

        rows = iter(selected)
        changed = False
        try:
            loader = self.get_loader()
            loader.SetData(data)
            for specialized in getattr(loader, "loaders", ()):
                specialized.SetData(data)
            for path in paths:
                for data_id in range(loader.CountDatasets(path)):
                    row = next(rows, None)
                    original = data[row] if row is not None else data[-1]
                    dataset = DataSet(name=Path(path).stem, copy_from=original)
                    loader.LoadDataset(dataset, path, data_id=data_id)
                    if not dataset.has_data():
                        continue
                    if row is None:
                        data.add_new()
                        row = len(data) - 1
                    data[row] = dataset
                    changed = True
        except Exception as error:
            self.show_error(error)
        return changed

    def SetStatusText(self, text):
        self.statusBar().showMessage(text)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile() and Path(urls[0].toLocalFile()).suffix.lower() in (".hgx", ".gx"):
            event.acceptProposedAction()

    def dropEvent(self, event):
        path = event.mimeData().urls()[0].toLocalFile()
        if self.open_external_file(path):
            event.acceptProposedAction()

    def open_external_file(self, path):
        if self.operation is not None or self.fitting or self.fit_prompt is not None or not self.can_discard():
            return False
        self.open_model(path)
        return True

    def set_single_instance(self, enabled):
        self.settings.setValue("single_instance", enabled)
        if enabled and self.instance_server is None:
            self.instance_server = SingleInstanceServer(
                self.receive_instance_message,
                dispatch=lambda _, messages: self.refresh_signal.instance_message.emit(messages),
            )
            self.instance_server.start()
        elif not enabled and self.instance_server is not None:
            self.instance_server.stop()
            self.instance_server = None

    def receive_instance_message(self, messages):
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if messages:
            self.open_external_file(messages[0])

    def closeEvent(self, event):
        if self.operation is not None or self.fitting or self.fit_prompt is not None or not self.can_discard():
            event.ignore()
            return
        self.auto_sim_timer.stop()
        self.close_external_editor()
        self.worker.shutdown(wait=False)
        if self.instance_server is not None:
            self.instance_server.stop()
        event.accept()


class DesktopApplication(QApplication):
    def __init__(self):
        super().__init__([])
        self.filename = None
        self.window = None

    def event(self, event):
        if event.type() == QEvent.Type.FileOpen and event.file():
            if self.window is None:
                self.filename = event.file()
            else:
                QTimer.singleShot(0, lambda filename=event.file(): self.window.open_external_file(filename))
            return True
        return super().event(event)


def run_desktop(filename, config_path):
    install_qt_diagnostics()
    client = SingleInstanceClient()
    if client.is_server_running() and client.send_message([str(Path(filename).absolute())] if filename else []):
        return 0
    app = DesktopApplication()
    app.setApplicationName("GenX")
    app.setStyle("Fusion")
    config_file = Path(config_path) / "genx.conf"
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config.load_default(config_file if config_file.exists() else PACKAGE / "profiles" / "default.profile")
    window = MainWindow()
    app.window = window
    window.show()
    filename = filename or app.filename
    if filename:
        window.open_model(Path(filename).absolute())
    return app.exec()
