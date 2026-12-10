"""Qt add-on tabs and the legacy Load and Unload menus."""

from importlib import import_module

from PySide6.QtWidgets import QLabel

from .qt_materials import MaterialsPanel


def reflectivity_tabs(window):
    from .qt_refl_tabs import SampleTab, SimulationsTab

    return ((SampleTab(window), "Sample"), (SimulationsTab(window), "Simulations"))


def test_tab(window):
    return QLabel("Test plugin loaded."), "Test"


def materials_tab(window):
    return MaterialsPanel(window.apply_material, window.show_error), "Materials"


class Plugins:
    factories = {"Reflectivity": reflectivity_tabs, "SimpleLayer": materials_tab, "Test": test_tab}

    def __init__(self, window, directory):
        self.window = window
        self.directory = directory
        self.tabs = {}

    def attach(self, menu):
        self.load_menu = menu.addMenu("Load")
        self.unload_menu = menu.addMenu("Unload")
        menu.addSeparator()
        self.window.action(menu, "Update module list", self.refresh)
        settings = self.window.settings
        configured = settings.value("qt_plugins", ["SimpleLayer"], type=list)
        if "SimpleLayer" in configured and settings.value("simple_layer_sidebar", True, type=bool):
            self.tabs["SimpleLayer"] = (self.window.materials,)
        else:
            materials = self.window.materials
            self.window.materials_tabs.removeTab(self.window.materials_tabs.indexOf(materials))
            self.window.materials = None
            materials.deleteLater()
        for name in configured:
            if name in self.factories or (self.directory / f"qt_{name}.py").is_file():
                self.load(name, select=False, persist=False)
        self.refresh()

    def refresh(self):
        self.load_menu.clear()
        self.unload_menu.clear()
        legacy = {path.stem for path in self.directory.glob("*.py") if not path.stem.startswith(("_", "qt_"))}
        native = {path.stem[3:] for path in self.directory.glob("qt_*.py")}
        supported = self.factories.keys() | native
        self.load_menu.setToolTipsVisible(True)
        for name in sorted((legacy | supported) - self.tabs.keys()):
            item = self.load_menu.addAction(name)
            item.triggered.connect(lambda checked=False, name=name: self.load(name))
            item.setEnabled(name in supported)
            if name not in supported:
                item.setToolTip("This add-on still requires a Qt port.")
        for name in sorted(self.tabs):
            item = self.unload_menu.addAction(name)
            item.triggered.connect(lambda checked=False, name=name: self.unload(name))
        self.load_menu.setEnabled(bool(self.load_menu.actions()))
        self.unload_menu.setEnabled(bool(self.tabs))

    def load(self, name, select=True, persist=True):
        if name in self.tabs:
            return
        try:
            factory = self.factories.get(name)
            if factory is None:
                factory = import_module(f"..plugins.add_ons.qt_{name}", __package__).create_tab
            pages = factory(self.window)
            if isinstance(pages[1], str):
                pages = (pages,)
        except Exception as error:
            self.window.show_error(error)
            return
        self.tabs[name] = tuple(page for page, _ in pages)
        if name == "SimpleLayer":
            self.window.materials = pages[0][0]
        indices = [self.window.input_tabs.addTab(page, title) for page, title in pages]
        if select:
            self.window.input_tabs.setCurrentIndex(indices[0])
        if persist:
            self.save()

    def unload(self, name):
        for tab in self.tabs.pop(name):
            for container in (self.window.input_tabs, self.window.materials_tabs):
                index = container.indexOf(tab)
                if index >= 0:
                    container.removeTab(index)
                    break
            if self.window.materials is tab:
                self.window.materials = None
            tab.deleteLater()
        self.save()

    def save(self):
        settings = self.window.settings
        settings.setValue("qt_plugins", list(self.tabs))
        materials = self.window.materials
        settings.setValue("simple_layer_sidebar", materials is not None and self.window.materials_tabs.indexOf(materials) >= 0)
        self.refresh()
