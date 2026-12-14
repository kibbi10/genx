"""Matplotlib canvases for the Qt desktop."""
import numpy as np

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from PySide6.QtWidgets import QVBoxLayout, QWidget


class Plot(QWidget):
    def __init__(self, xlabel, ylabel, legend=False, residuals=False):
        super().__init__()
        self.figure = Figure(layout="tight")
        self.figure.get_layout_engine().set(pad=0.6)
        self.residual_axes = None
        if residuals:
            self.figure.get_layout_engine().set(h_pad=0)
            grid = self.figure.add_gridspec(2, 1, height_ratios=(3, 1))
            self.axes = self.figure.add_subplot(grid[0])
            self.residual_axes = self.figure.add_subplot(grid[1], sharex=self.axes)
            self.axes.tick_params(axis="x", labelbottom=False)
            self.axes.set_ylabel(ylabel)
            self.residual_axes.set(xlabel=xlabel, ylabel="FOM")
        else:
            self.axes = self.figure.subplots()
            self.axes.set(xlabel=xlabel, ylabel=ylabel)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.toolbar = NavigationToolbar2QT(self.canvas, self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.toolbar)
        self.canvas.setMinimumSize(0, 0)
        self.lines = {}
        self.residual_lines = {}
        self.autoscale = True
        self.legend = legend
        self.foreground = None

    def theme(self, background, foreground):
        self.foreground = foreground
        self.figure.set_facecolor(background)
        for axes in self.figure.axes:
            axes.set_facecolor(background)
            axes.tick_params(colors=foreground)
            axes.xaxis.label.set_color(foreground)
            axes.yaxis.label.set_color(foreground)
            axes.grid(visible=True, linestyle="--", color=foreground, alpha=0.23, linewidth=0.6)
            for spine in axes.spines.values():
                spine.set_color(foreground)
            if axes.legend_ is not None:
                axes.legend_.get_frame().set_facecolor(background)
                for label in axes.legend_.get_texts():
                    label.set_color(foreground)
        self.canvas.draw_idle()

    @staticmethod
    def sync_lines(axes, lines, series):
        for key in lines.keys() - series.keys():
            lines.pop(key).remove()
        for key, (x, y, style) in series.items():
            if key in lines:
                line = lines[key]
                line.set_data(x, y)
                line.set(**style)
            else:
                lines[key], = axes.plot(x, y, **style)

    def update_lines(self, series, residuals=None):
        self.sync_lines(self.axes, self.lines, series)
        if self.residual_axes is not None:
            self.sync_lines(self.residual_axes, self.residual_lines, residuals or {})
        if self.legend:
            if self.axes.legend_ is not None:
                self.axes.legend_.remove()
            if series:
                self.axes.legend(labelcolor=self.foreground, facecolor=self.axes.get_facecolor())
        if self.autoscale and not self.toolbar.mode:
            self.zoom_all()
        else:
            self.canvas.draw_idle()

    def zoom_all(self):
        for axes in self.figure.axes:
            axes.set_autoscale_on(True)
            axes.relim()
        for axes in self.figure.axes:
            axes.autoscale_view()
        self.canvas.draw_idle()


def data_series(data):
    curves = {}
    for index, dataset in enumerate(data):
        if not dataset.show:
            continue
        for key, y, style in (
            ("data", dataset.y, dataset.data_kwds),
            ("simulation", dataset.y_sim, dataset.sim_kwds),
        ):
            if np.size(y) and np.shape(y) == np.shape(dataset.x):
                curves[index, key] = dataset.x, y, style
        if dataset.use_error and np.shape(dataset.error) == np.shape(dataset.y) and np.size(dataset.error):
            low = dataset.y - dataset.error
            high = dataset.y + dataset.error
            x = np.column_stack((dataset.x, dataset.x, np.full(np.shape(dataset.error), np.nan))).ravel()
            y = np.column_stack((low, high, np.full(np.shape(dataset.error), np.nan))).ravel()
            curves[index, "error"] = x, y, {"color": dataset.data_color, "lw": 0.7}
    return curves


def residual_series(data):
    return {
        index: (dataset.x, np.ma.fix_invalid(dataset.y_fom, fill_value=0), dataset.sim_kwds)
        for index, dataset in enumerate(data)
        if dataset.show and np.size(dataset.y_fom) and np.shape(dataset.y_fom) == np.shape(dataset.x)
    }


def parameter_series(info):
    if not len(info.values) or not len(info.population):
        return {}
    population = np.asarray(info.population)
    lower = np.asarray(info.min_val)
    width = np.asarray(info.max_val) - lower
    with np.errstate(divide="ignore", invalid="ignore"):
        best = (np.asarray(info.values) - lower) / width
        minimum = (population.min(axis=0) - lower) / width
        maximum = (population.max(axis=0) - lower) / width
    positions = np.arange(len(best))
    return {
        "population": (np.repeat(positions, 3), np.column_stack((minimum, maximum, np.full(len(best), np.nan))).ravel(),
                       {"color": "tab:blue", "lw": 5, "solid_capstyle": "butt"}),
        "best": (positions, best, {"color": "tab:red", "ls": "none", "marker": "o"}),
    }
