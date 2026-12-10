"""Qt Materials panel backed by the SimpleLayer materials database."""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QMessageBox, QTableView, QToolBar, QVBoxLayout, QWidget

from .qt_settings import edit_values


class MaterialsTable(QAbstractTableModel):
    headers = ("Chemical Formula", "Neutron SLD", "X-ray SLD", "FU/Å³", "g/cm³")

    def __init__(self, database):
        super().__init__()
        self.database = database
        self.rows = []
        self.reload()

    def reload(self):
        rows = []
        counts = {}
        for index, (formula, _) in enumerate(self.database):
            name = str(formula)
            counts[name] = counts.get(name, 0) + 1
            label = name if counts[name] == 1 else f"{name}-{counts[name]}"
            try:
                values = (f"{self.database.SLDn(index).real:.3f}", f"{self.database.SLDx(index).real:.3f}",
                          f"{self.database.dens_FU(index).real:.4f}", f"{self.database.dens_mass(index):.3f}")
            except (ValueError, KeyError, ArithmeticError, NameError, TypeError, AttributeError):
                values = ("", "", "", "")
            rows.append((label, *values))
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headers[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self.rows[index.row()][index.column()]
        return None


class MaterialsPanel(QWidget):
    def __init__(self, apply_material, show_error):
        super().__init__()
        from ..plugins.add_ons.help_modules.materials_db import Formula, mdb

        self.formula = Formula
        self.database = mdb
        self.apply_material = apply_material
        self.show_error = show_error
        self.model = MaterialsTable(mdb)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.verticalHeader().setDefaultSectionSize(23)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setColumnWidth(0, 112)
        for column in range(1, len(self.model.headers)):
            self.table.setColumnWidth(column, 82)
        self.table.doubleClicked.connect(self.apply_selected)

        toolbar = QToolBar()
        toolbar.addAction("Add", self.add_material)
        self.remove_action = toolbar.addAction("Remove", self.remove_material)
        self.apply_action = toolbar.addAction("Apply", self.apply_selected)
        self.table.selectionModel().selectionChanged.connect(self.update_actions)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(toolbar)
        layout.addWidget(self.table)
        self.update_actions()

    def selected_row(self):
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else None

    def update_actions(self):
        selected = self.selected_row() is not None
        self.remove_action.setEnabled(selected)
        self.apply_action.setEnabled(selected)

    def add_material(self):
        values = edit_values(self, "Add Material", {
            "formula": ("", {"label": "Chemical formula"}),
            "density": (0.0, {"label": "Formula units per Å³", "pmin": 0.0}),
        })
        if values is None:
            return
        try:
            formula = self.formula.from_str(values["formula"])
            if not formula or not values["density"] > 0:
                raise ValueError("Enter a chemical formula and a positive density.")
            index = next((row for row, (entry, _) in enumerate(self.database) if not entry < formula),
                         len(self.database))
            self.database.insert(index, (formula, repr(values["density"])))
        except Exception as error:
            self.show_error(error)
        finally:
            self.model.reload()
            self.update_actions()

    def remove_material(self):
        row = self.selected_row()
        if row is None:
            return
        name = self.model.rows[row][0]
        if QMessageBox.question(self, "Remove Material", f"Remove {name}?") != QMessageBox.StandardButton.Yes:
            return
        try:
            self.database.pop(row)
        except OSError as error:
            self.show_error(error)
        finally:
            self.model.reload()
            self.update_actions()

    def apply_selected(self):
        row = self.selected_row()
        if row is not None:
            self.apply_material(self.database[row])
