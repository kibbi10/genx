"""Terminal diagnostics for the Qt desktop."""
import sys
import traceback

from PySide6.QtCore import Qt, qInstallMessageHandler
from PySide6.QtWidgets import QMessageBox

from ..exceptions import ModelError


TRACEBACK_HEADER = "Traceback (most recent call last):"


def report_error(error):
    stream = sys.stderr or sys.__stderr__
    if stream is None:
        return
    if isinstance(error, ModelError) and TRACEBACK_HEADER in str(error):
        summary, _, details = str(error).partition(TRACEBACK_HEADER)
        print(f"GenX: {summary.rstrip()}\n\n{TRACEBACK_HEADER}{details}", file=stream)
    elif isinstance(error, BaseException):
        traceback.print_exception(type(error), error, error.__traceback__, file=stream)
    else:
        print(f"GenX: {error}", file=stream)
    stream.flush()



def open_error_dialog(parent, title, error, icon=QMessageBox.Icon.Critical):
    dialog = QMessageBox(parent)
    dialog.setOption(QMessageBox.Option.DontUseNativeDialog)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle(title)
    dialog.setIcon(icon)
    message = str(error)
    if isinstance(error, ModelError) and TRACEBACK_HEADER in message:
        message, _, details = message.partition(TRACEBACK_HEADER)
        dialog.setDetailedText(TRACEBACK_HEADER + details)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setText(message.strip())
    dialog.setStandardButtons(QMessageBox.StandardButton.Ok)
    dialog.open()
    return dialog


def qt_message(kind, context, message):
    stream = sys.stderr or sys.__stderr__
    if stream is not None:
        location = f" ({context.file}:{context.line})" if context.file else ""
        print(f"Qt {kind.name}{location}: {message}", file=stream, flush=True)


def install_qt_diagnostics():
    qInstallMessageHandler(qt_message)
