"""Desktop menu organization shared with the legacy GenX workflow."""

from pathlib import Path

from PySide6.QtGui import QActionGroup, QIcon, QKeySequence, QPalette
from PySide6.QtWidgets import QLabel, QSizePolicy, QStyle, QWidget

from ..core.colors import COLOR_CYCLES
from .qt_parameter_toolbar import create_parameter_tools


def create_menus(window):
    action = window.action
    menu = window.menuBar()

    def check(parent, label, selected, callback):
        item = parent.addAction(label)
        item.setCheckable(True)
        item.setChecked(selected)
        item.toggled.connect(callback)
        return item

    file = menu.addMenu("File")
    new = action(file, "New...", window.new_reflectivity, QKeySequence.StandardKey.New)
    action(file, "New from file...", window.new_from_data, "Ctrl+Shift+N")
    open_model = action(file, "Open...", lambda: window.open_dialog(), QKeySequence.StandardKey.Open)
    save = action(file, "Save...", lambda: window.save(), QKeySequence.StandardKey.Save)
    action(file, "Save As...", lambda: window.save(as_new=True))
    file.addSeparator()
    action(file, "Batch dialog...", window.open_batch)
    file.addSeparator()
    imports = file.addMenu("Import")
    import_data = action(imports, "Import Data...", window.import_data, "Ctrl+D")
    action(imports, "Import Table...", window.import_parameters)
    action(imports, "Import Script...", window.import_script)
    exports = file.addMenu("Export")
    for label, operation, pattern in (
        ("Export ORSO...", window.controller.export_orso, "ORSO (*.ort)"),
        ("Export Data...", window.controller.export_data, "Text (*.txt)"),
        ("Export Table...", window.controller.export_table, "Text (*.txt)"),
        ("Export Script...", window.controller.export_script, "Python (*.py)"),
    ):
        action(exports, label, lambda checked=False, op=operation, pattern=pattern: window.export(op, pattern))
    file.addSeparator()
    action(file, "Publish Plot...", window.publish_plot, "Ctrl+Shift+P", edits=False)
    prints = file.addMenu("Print")
    action(prints, "Print Plot...", lambda: window.print_item("plot"), QKeySequence.StandardKey.Print, edits=False)
    action(prints, "Print Grid...", lambda: window.print_item("grid"), edits=False)
    action(prints, "Print Script...", lambda: window.print_item("script"), edits=False)
    file.addSeparator()
    action(file, "&Quit", window.close, "Alt+Q", edits=False)

    edit = menu.addMenu("Edit")
    window.undo_action = action(edit, "Undo", lambda: window.history(window.controller.undo_action), "Ctrl+Z")
    window.redo_action = action(edit, "Redo", lambda: window.history(window.controller.redo_action), "Ctrl+Shift+Z")
    action(edit, "History...", window.show_history)
    edit.addSeparator()
    action(edit, "Copy Graph", window.copy_plot, edits=False)
    action(edit, "Copy Simulation", lambda: window.copy_text(window.controller.get_data_as_asciitable()), edits=False)
    action(edit, "Copy Table", lambda: window.copy_text(window.controller.get_parameters().get_ascii_output()), edits=False)
    edit.addSeparator()
    action(edit, "&Find/Replace...", window.find_replace, "Ctrl+F")
    action(edit, "Open in Editor", window.open_in_editor, "Ctrl+E")
    data = edit.addMenu("Data")
    add_data = action(data, "&New data set", window.add_dataset, "Alt+N")
    delete_data = action(data, "&Delete", window.delete_datasets, "Alt+D")
    lower = action(data, "&Lower item", lambda: window.move_datasets(1), "Alt+L")
    raise_ = action(data, "&Raise item", lambda: window.move_datasets(-1), "Alt+R")
    data.addSeparator()
    for label, shortcut, field in (("Toggle &Show", "Alt+S", "show"), ("Toggle &Use", "Alt+U", "use"),
                                    ("Toggle &Error", "Alt+E", "use_error")):
        action(data, label, lambda checked=False, field=field: window.toggle_datasets(field), shortcut)
    data.addSeparator()
    calculations = action(data, "&Calculations", window.edit_data_commands, "Alt+C")

    view = menu.addMenu("View")
    slider = check(view, "Value as slider", window.settings.value("value_slider", False, type=bool),
                   window.toggle_value_slider)
    view.addSeparator()
    markers = action(view, "Plot Markers", window.plot_markers, "Ctrl+Shift+P")
    colors = view.addMenu("Auto Color")
    group = QActionGroup(colors)
    for key in COLOR_CYCLES:
        item = action(colors, key, lambda checked=False, key=key: window.color_cycle(key))
        item.setCheckable(True)
        group.addAction(item)
        item.setChecked(key == "none")
    view.addSeparator()
    check(view, "Use Toggle Show", window.settings.value("toggle_show", True, type=bool), window.toggle_show_mode)
    view.addSeparator()
    for axis in ("y", "x"):
        scales = view.addMenu(f"{axis} scale")
        group = QActionGroup(scales)
        for logarithmic in (True, False):
            item = action(scales, "log" if logarithmic else "lin",
                          lambda checked=False, axis=axis, log=logarithmic: window.set_scale(axis, log), edits=False)
            item.setCheckable(True)
            group.addAction(item)
            item.setChecked(logarithmic == (axis == "y"))

    model = menu.addMenu("Model")
    window.autosim_action = check(model, "Simulate Automatically", window.settings.value("auto_sim", False, type=bool),
                                  lambda enabled: window.settings.setValue("auto_sim", enabled))
    model.addSeparator()
    simulate = action(model, "&Simulate", window.simulate, "F9")
    action(model, "&Evaluate", window.evaluate_model, "F5")
    window.cuda_action = check(model, "Use CUDA", False, window.set_cuda)
    window.edit_actions.append(window.cuda_action)
    model.addSeparator()
    start = action(model, "Start &Fit", lambda: window.start_fit(window.controller.StartFit), "Ctrl+F")
    window.stop_action = action(model, "&Halt Fit", window.controller_stop, "Ctrl+H", edits=False)
    window.stop_action.setEnabled(False)
    resume = action(model, "&Resume Fit", lambda: window.start_fit(window.controller.ResumeFit), "Ctrl+R")
    model.addSeparator()
    analyze = action(model, "Analyze fit", window.analyze_fit)

    settings = menu.addMenu("Settings")
    plugins = settings.addMenu("Plugins")
    window.plugins.attach(plugins)
    settings.addSeparator()
    optimizer = action(settings, "Optimizer", window.optimizer_settings, "Ctrl+Shift+O")
    action(settings, "Data Loader", window.select_loader, "Ctrl+Shift+D")
    action(settings, "Import", window.loader_settings, "Ctrl+Shift+I")
    settings.addSeparator()
    action(settings, "Startup Profile...", window.startup_profile)
    action(settings, "Select External Editor...", window.select_editor)
    theme = settings.addMenu("Theme")
    theme_group = QActionGroup(theme)
    previous = window.settings.value("theme", "system", type=str)
    for name in ("Light", "Dark", "System"):
        item = theme.addAction(name)
        item.setCheckable(True)
        theme_group.addAction(item)
        item.setChecked(name.lower() == previous)
        item.triggered.connect(lambda checked=False, name=name: window.select_theme(name.lower()))
    check(settings, "Single Instance", window.settings.value("single_instance", False, type=bool),
          window.set_single_instance)
    system_dark = window.system_palette.color(QPalette.ColorRole.Window).lightness() < 128
    dark = check(view, "Dark Mode", window.settings.value("dark", system_dark, type=bool), window.apply_theme)
    window.dark_action = dark
    window.apply_theme(dark.isChecked())

    help_menu = menu.addMenu("Help")
    for label, topic in (("Models Help...", "models"), ("FOM Help", "fom"),
                         ("Plugins Helps...", "plugins"), ("Data loaders Help...", "loaders")):
        action(help_menu, label, lambda checked=False, topic=topic: window.show_help(topic), edits=False)
    help_menu.addSeparator()
    action(help_menu, "Open Examples...", lambda: window.open_dialog(window.package / "examples"))
    action(help_menu, "Open Manual...", lambda: window.open_help_url("https://aglavic.github.io/genx/doc/"), edits=False)
    action(help_menu, "Open Homepage...", lambda: window.open_help_url("https://aglavic.github.io/genx/"), edits=False)
    action(help_menu, "About...", window.about, edits=False)
    help_menu.addSeparator()
    action(help_menu, "Collect Debug Info...", window.collect_debug, "Ctrl+L", edits=False)

    toolbar = window.addToolBar("Model")
    toolbar.setMovable(False)
    for item, icon, label in (
        (new, QStyle.StandardPixmap.SP_FileIcon, "New"),
        (open_model, QStyle.StandardPixmap.SP_DialogOpenButton, "Open"),
        (save, QStyle.StandardPixmap.SP_DialogSaveButton, "Save"),
        (add_data, QStyle.StandardPixmap.SP_FileIcon, "Add"),
        (import_data, QStyle.StandardPixmap.SP_DialogOpenButton, "Import"),
        (delete_data, QStyle.StandardPixmap.SP_TrashIcon, "Delete"),
    ):
        item.setIcon(window.style().standardIcon(icon))
        item.setIconText(label)
    toolbar.addActions((new, open_model, save))
    toolbar.addSeparator()
    toolbar.addActions((simulate, start, window.stop_action, resume, optimizer, analyze))
    action(toolbar, "Select Optimizer", window.select_optimizer)

    height = toolbar.sizeHint().height()
    icons = Path(__file__).with_name("toolbar_icons")
    for item, icon in (
        (new, "new"), (open_model, "open"), (save, "save"), (simulate, "simulate"),
        (start, "start_fit"), (window.stop_action, "stop_fit"), (resume, "restart_fit"),
        (analyze, "calc_error_bar"),
    ):
        item.setIcon(QIcon(str(icons / f"{icon}.png")))
        item.setIconVisibleInMenu(False)
    toolbar.setIconSize(window.dataset_toolbar.iconSize())
    spacer = QWidget()
    spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    toolbar.addWidget(spacer)
    window.toolbar_optimizer = QLabel()
    window.toolbar_optimizer.setObjectName("toolbarOptimizer")
    toolbar.addWidget(window.toolbar_optimizer)
    window.toolbar_fom = QLabel()
    window.toolbar_fom.setObjectName("toolbarFom")
    window.toolbar_fom.setContentsMargins(10, 0, 8, 0)
    toolbar.addWidget(window.toolbar_fom)
    toolbar.setMinimumHeight(height)
    window.update_toolbar_optimizer()

    arrow_icons = Path(__file__).with_name("parameter_icons")
    for item, icon, tooltip in ((raise_, "move_up", "Move data set up"),
                                (lower, "move_down", "Move data set down")):
        item.setIcon(QIcon(str(arrow_icons / f"{icon}.png")))
        item.setIconVisibleInMenu(False)
        item.setToolTip(tooltip)
    window.dataset_toolbar.addActions((add_data, import_data, raise_, lower, delete_data, calculations, markers))
    create_parameter_tools(window, slider)
