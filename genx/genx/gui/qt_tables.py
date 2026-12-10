"""Qt views over the existing GenX parameter and dataset objects."""
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import QSlider, QStyledItemDelegate

DISPLAY = Qt.ItemDataRole.DisplayRole
EDIT = Qt.ItemDataRole.EditRole
CHECK = Qt.ItemDataRole.CheckStateRole
TOOLTIP = Qt.ItemDataRole.ToolTipRole


class Table(QAbstractTableModel):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller

    def headerData(self, section, orientation, role=DISPLAY):
        if role == DISPLAY:
            return self.headers[section] if orientation == Qt.Orientation.Horizontal else section + 1

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def reset(self):
        self.beginResetModel()
        self.endResetModel()

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid():
            if index.column() in self.check_columns:
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            elif index.column() in self.edit_columns:
                flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def data(self, index, role=DISPLAY):
        if not index.isValid():
            return None
        column = index.column()
        if column in self.check_columns:
            if role == CHECK:
                return Qt.CheckState.Checked if self.value(index.row(), column) else Qt.CheckState.Unchecked
        elif role in (DISPLAY, EDIT, TOOLTIP):
            value = self.value(index.row(), column)
            return f"{value:.8g}" if role == DISPLAY and isinstance(value, float) else str(value)
        return None

    def setData(self, index, value, role=EDIT):
        if not index.isValid():
            return False
        column = index.column()
        try:
            if role == CHECK and column in self.check_columns:
                self.set_value(index.row(), column, value == Qt.CheckState.Checked.value)
            elif role == EDIT and column in self.edit_columns:
                self.set_value(index.row(), column, value)
            else:
                return False
        except ValueError:
            return False
        self.dataChanged.emit(index, index, [role, DISPLAY])
        return True


class Parameters(Table):
    headers = ("Parameter", "Value", "Fit", "Minimum", "Maximum", "Error")
    check_columns = (2,)
    edit_columns = (0, 1, 3, 4)

    def __init__(self, controller):
        super().__init__(controller)
        self.fit_values = {}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.controller.get_parameters().get_data())

    def value(self, row, column):
        if column == 1 and row in self.fit_values:
            return self.fit_values[row]
        return self.controller.get_parameter_data(row)[column]

    def set_value(self, row, column, value):
        if column in (1, 3, 4):
            value = float(value)
        self.controller.set_parameter_value(row, column, value)


class Datasets(Table):
    headers = ("Dataset", "Show", "Use", "Errors", "Points")
    check_columns = (1, 2, 3)
    edit_columns = (0,)
    attributes = ("name", "show", "use", "use_error")

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.controller.get_data())

    def value(self, row, column):
        dataset = self.controller.get_data()[row]
        if column == 4:
            return len(dataset.x)
        return getattr(dataset, self.attributes[column])

    def set_value(self, row, column, value):
        setattr(self.controller.get_data()[row], self.attributes[column], value)
        self.controller.saved = False


class ParameterValueSlider(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        row = index.model().controller.get_parameter_data(index.row())
        if not row[3] < row[4] or not row[3] <= row[1] <= row[4]:
            return super().createEditor(parent, option, index)
        editor = QSlider(Qt.Orientation.Horizontal, parent)
        editor.setRange(0, 1000)
        editor.bounds = row[3], row[4]
        editor.sliderReleased.connect(lambda: self.commitData.emit(editor))
        return editor

    def setEditorData(self, editor, index):
        if not isinstance(editor, QSlider):
            return super().setEditorData(editor, index)
        low, high = editor.bounds
        editor.setValue(round(1000 * (float(index.data(EDIT)) - low) / (high - low)))

    def setModelData(self, editor, model, index):
        if not isinstance(editor, QSlider):
            return super().setModelData(editor, model, index)
        low, high = editor.bounds
        model.setData(index, low + (high - low) * editor.value() / 1000, EDIT)
