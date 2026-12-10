import numpy as np

from genx.core.custom_logging import iprint

from ..data_loader_framework import Template
from ..utils import ShowErrorDialog
from .help_modules import spec

class Plugin(Template):
    def __init__(self, parent):
        Template.__init__(self, parent)
        self.specfile = None
        self.specfile_name = None
        self.scan = None

    def LoadData(self, dataset, filename, data_id=0):
        from PySide6.QtWidgets import QInputDialog

        from ...gui.qt_settings import edit_values

        entries = self.load_specfile(filename)
        if not entries:
            raise ValueError("The SPEC file has no scans.")
        selected, accepted = QInputDialog.getItem(self.parent, "SPEC Scan", "Scan", entries, editable=False)
        if not accepted:
            return
        key = sorted(self.specfile.findex)[entries.index(selected)]
        self.dataset = dataset
        self.load_scans([key])
        choices = list(self.get_data_choices())
        if not choices:
            return
        detector = "Detector" if "Detector" in choices else choices[0]
        monitor = "Monitor" if "Monitor" in choices else "None"
        optional = ["None", *choices]
        fields = {
            "x": (choices[0], {"label": "X counter", "selection": choices}),
            "detector": (detector, {"selection": choices}),
            "monitor": (monitor, {"selection": optional}),
            "error": ("None", {"selection": optional}),
            "automerge": (False, {"label": "Auto merge data"}),
        }
        counters = edit_values(self.parent, "SPEC Counters", fields)
        if counters is None:
            return
        self.update_data_cols(
            [counters[name] for name in ("x", "detector", "monitor", "error")],
            counters["automerge"],
        )
        commands = {
            "name": (dataset.name, {"label": "Dataset name"}),
            "x": ("x", {}),
            "y": ("det" if self.mon_val == "None" else "det/mon", {}),
            "e": (self.default_error_command(), {"label": "Error"}),
        }
        while True:
            values = edit_values(self.parent, "SPEC Data Commands", commands)
            if values is None:
                dataset.x_raw = np.array([])
                return
            name = values.pop("name")
            if self.set_commands(values):
                dataset.name = name
                return
            commands.update({key: (value, commands[key][1]) for key, value in values.items()})

    def default_error_command(self):
        if self.error_val != "None":
            return "e"
        if self.mon_val == "None":
            return "sqrt(det)"
        return "sqrt(1.0/det + 1.0/mon)*det/mon"

    def load_specfile(self, filename):
        self.specfile = spec.SpecDataFile(filename)
        names = list(self.specfile.findex.keys())
        names.sort()
        try:
            sc = self.specfile.scan_commands
            names = ["%s " % (name,) + sc[name] for name in names]
        except Exception as e:
            iprint("Could not create full names, error: ", e.__str__())
            ShowErrorDialog(self.parent, "Could not create full names, error:\n %s" % e.__str__())
            names = ["%s " % name for name in names]
        self.specfile_name = filename
        self.scan_names = names
        return self.scan_names

    def load_scans(self, scanlist):
        """Function to load the spec scans as a list of scan numbers"""
        # self.dataset = data.DataSet()
        try:
            self.scan = self.specfile[scanlist[0]]
        except Exception as e:
            iprint("Could not load the desired scans")
            iprint("Error: ", e.__str__())
            iprint("scanlist: ", scanlist)
            ShowErrorDialog(self.parent, "Could not load the desired scans, error:\n%s " % e.__str__())
        # for key in self.scan.values:
        #    try:
        #        self.dataset.set_extra_data(key, self.scan.values[key])
        #    except Exception, e:
        #        print "Could not load ", key
        #        print error

    def get_data_choices(self):
        """Function to return the data choices"""
        try:
            choices = self.scan.cols
        except Exception as e:
            iprint("Could not load the scan cols error: ", e.__str__())
            ShowErrorDialog(self.parent, "Could not load the scan cols, error:\n%s " % e.__str__())
            choices = []

        return choices

    def update_data_cols(self, cols, autom=False):
        """Update the choices for the different values"""
        iprint(cols)
        self.x_val = cols[0]
        self.det_val = cols[1]
        self.mon_val = cols[2]
        self.error_val = cols[3]
        xval = self.scan.values[self.x_val]
        yvals = [
            self.scan.values[self.det_val],
        ]
        if self.mon_val != "None":
            yvals.append(self.scan.values[self.mon_val])
        if self.error_val != "None" and self.error_val != "":
            yvals.append(self.scan.values[self.error_val])
        if autom:
            xval, yvals = automerge(xval, yvals)
        # self.dataset.set_extra_data('det', self.scan.values[self.det_val])
        self.dataset.set_extra_data("det", yvals[0])
        if self.mon_val != "None":
            # self.dataset.set_extra_data('mon', self.scan.values[self.mon_val])
            self.dataset.set_extra_data("mon", yvals[1])

            if self.error_val != "None" and self.error_val != "":
                self.dataset.error_raw = yvals[2]
        elif self.error_val != "None" and self.error_val != "":
            self.dataset.error_raw = yvals[1]

        for key, val in self.scan.values.items():
            if key in [self.mon_val, self.error_val, self.det_val, self.x_val] or val.shape!=yvals[0].shape:
                continue
            sanit_key = key.strip().replace('-', '_').replace(' ', '_').replace('/', '_')
            if sanit_key.isidentifier():
                self.dataset.set_extra_data(sanit_key, yvals[1])

        # self.dataset.x_raw = self.scan.values[self.x_val]
        self.dataset.x_raw = xval
        # if self.error_val != 'None' and self.error_val != '':
        #    self.dataset.error_raw = self.scan.values[self.error_val]

    def set_commands(self, commands):
        """Sets the data commands if valid to commands"""
        result = self.dataset.try_commands(commands)
        if result != "":
            ShowErrorDialog(self.parent, result)
            return False
        self.dataset.set_commands(commands)
        self.dataset.run_command()
        return True


def automerge(xval, yvals, rel_cond=100.0):
    """Merges the values according to rel_cond where the
    the merging criterion is the distance between the two first datapoints divided by
    rel_cond.

    xval - an arraray of x values
    y-vals a tuple of yvals
    rel_cond as above
    """
    min_size = np.abs(xval[1] - xval[0]) / rel_cond
    xarg = xval.argsort()
    xnew = np.array([xval[xarg[0]]]) * 1.0
    ynew = []
    for yval in yvals:
        ynew.append(np.array([yval[xarg[0]]]) * 1.0)
    inew = 0
    for i in range(len(xarg))[1:]:
        if np.abs(xnew[-1] - xval[xarg[i]]) <= min_size:
            for j in range(len(ynew)):
                ynew[j][-1] += yvals[j][xarg[i]]
        else:
            xnew = np.append(xnew, xval[xarg[i]])
            for j in range(len(ynew)):
                ynew[j] = np.append(ynew[j], yvals[j][xarg[i]])
            inew += 1

    return xnew, ynew
