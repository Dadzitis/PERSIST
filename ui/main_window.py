import sys
import time
import re
import math

from serial.tools import list_ports
from pathlib import Path
from datetime import datetime

import pyqtgraph as pg
from PySide6.QtCore import Qt, Slot, Signal, QSettings, QTimer
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel, QPushButton, QComboBox,
    QDoubleSpinBox, QLineEdit, QFileDialog, QHBoxLayout, QVBoxLayout,
    QGridLayout, QGroupBox, QMessageBox, QTabWidget, QProgressBar,
    QDialog, QSizePolicy, QTextEdit, QCheckBox, QInputDialog, QToolButton, QMenu
)

from data.csv_utils import make_unique_csv_path, prepare_csv_file, format_power
from data.project_manager import ProjectManager
from hardware.ophir_worker import OphirWorker
from hardware.xray_relay import XRayRelayController
from ui.preferences import PreferencesDialog
from ui.themes import THEMES, apply_theme


class ElapsedTimeAxis(pg.AxisItem):
    """Display elapsed seconds as seconds, minutes, or hours without SI prefixes."""

    UNITS = ((1.0, "s"), (60.0, "min"), (3600.0, "h"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.display_divisor = 1.0
        self.display_unit = "s"

    def set_display_unit(self, visible_span):
        if visible_span >= 3600.0:
            divisor, unit = self.UNITS[2]
        elif visible_span > 60.0:
            divisor, unit = self.UNITS[1]
        else:
            divisor, unit = self.UNITS[0]
        changed = (divisor, unit) != (self.display_divisor, self.display_unit)
        self.display_divisor, self.display_unit = divisor, unit
        if changed:
            self.picture = None
            self.update()
        return changed

    def set_display_unit_name(self, unit):
        divisor = {"s": 1.0, "min": 60.0, "h": 3600.0}[unit]
        changed = (divisor, unit) != (self.display_divisor, self.display_unit)
        self.display_divisor, self.display_unit = divisor, unit
        if changed:
            self.picture = None
            self.update()
        return changed

    @staticmethod
    def _format_tick(value):
        if abs(value) < 0.01 and value != 0:
            return f"{value:.2g}"
        return f"{value:.3g}"

    def tickStrings(self, values, scale, spacing):
        if self.logMode:
            return self.logTickStrings(values, scale, spacing)
        return [self._format_tick(value * scale / self.display_divisor)
                for value in values]

    def logTickStrings(self, values, scale, spacing):
        return [self._format_tick((10.0 ** value) * scale / self.display_divisor)
                for value in values]


class MainWindow(QMainWindow):
    console_log = Signal(str, str)
    GRAPH_UPDATE_INTERVAL_MS = 100
    MAX_GRAPH_POINTS = 2500

    def __init__(self):
        super().__init__()
        self.setWindowTitle("PERSIST")
        self.resize(1280, 820)
        self.setMinimumSize(760, 520)
        self.app_settings = QSettings("PERSIST", "PERSIST")
        self.project_path = None
        self.project_dirty = False
        self._base_output_filename = None
        self._last_active_filename_display = None
        self.theme = "Dark+"
        self.build_menu_bar()
        self.worker = None
        self.xray_relay = None
        self.console_log.connect(self._append_console_log)
        self.x, self.y = [], []
        self.average_x, self.average_y = [], []
        self.current_cycle_number = 0
        self.current_cycle_total = 1
        self.t0 = None
        self.last_sample_name = ""
        self.graph_traces = []
        self.trace_color_index = 0
        self.active_trace = None
        self.active_average_trace = None
        self.active_batch_run = False
        self.active_trace_label = ""
        self.active_trace_color_index = 0
        self._sample_count = 0
        self._power_sum = 0.0
        self._power_min = None
        self._power_max = None
        self._last_graph_scale = None
        self.graph_update_timer = QTimer(self)
        self.graph_update_timer.setSingleShot(True)
        self.graph_update_timer.setInterval(self.GRAPH_UPDATE_INTERVAL_MS)
        self.graph_update_timer.timeout.connect(self.redraw_graph)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # Header
        header = QHBoxLayout()
        brand = QVBoxLayout()
        title = QLabel("PERSIST")
        title.setStyleSheet("font-size: 25px; font-weight: 800; letter-spacing: 2px;")
        brand.addWidget(title)
        header.addLayout(brand)
        header.addStretch()
        self.setup_button = QPushButton("Setup")
        self.setup_button.clicked.connect(lambda: self.open_settings("Acquisition"))
        header.addWidget(self.setup_button)
        self.status = QLabel("Idle — ready to connect", self)
        self.status.hide()
        self.status.setMinimumWidth(0)
        self.status.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.status.setStyleSheet(
            "padding: 9px 12px; border-radius: 6px; "
            "background: #30343b; color: #e8eaed;"
        )
        root.addLayout(header)
        self.statusBar().showMessage("Idle — ready to connect")

        # Main overview: live measurement/graph on the left, run controls on the right.
        overview = QHBoxLayout()
        overview.setSpacing(10)
        left = QVBoxLayout()
        left.setSpacing(10)

        cards = QHBoxLayout()
        readout_box = QGroupBox("READING")
        readout_layout = QVBoxLayout(readout_box)
        self.readout = QLabel("--")
        self.readout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.readout.setStyleSheet("font-size: 40px; font-weight: 700;")
        self.readout_unit = QLabel("W")
        self.readout_unit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.readout_unit.setStyleSheet("color: #9aa3ad; font-size: 13px;")
        readout_layout.addWidget(self.readout)
        readout_layout.addWidget(self.readout_unit)
        cards.addWidget(readout_box, 1)

        stats_box = QGroupBox("CURRENT CYCLE")
        stats = QGridLayout(stats_box)
        self.avg = QLabel("--")
        self.minimum = QLabel("--")
        self.maximum = QLabel("--")
        self.samples = QLabel("0")
        for row, (label, widget) in enumerate([
            ("Mean", self.avg),
            ("Minimum", self.minimum),
            ("Maximum", self.maximum),
            ("Samples", self.samples),
        ]):
            stats.addWidget(QLabel(label), row, 0)
            stats.addWidget(widget, row, 1)
        cards.addWidget(stats_box, 2)
        left.addLayout(cards)

        graph_box = QGroupBox("MEASUREMENT TRACE")
        graph_layout = QVBoxLayout(graph_box)

        # Compact graph toolbar: recover the view after mouse-wheel zooming,
        # fit all recorded data, and optionally keep the newest data in view.
        graph_toolbar = QHBoxLayout()
        graph_toolbar.setContentsMargins(0, 0, 0, 2)
        graph_toolbar.setSpacing(6)
        self.fit_graph_button = QPushButton("Fit all")
        self.reset_graph_button = QPushButton("Reset view")
        self.zoom_out_button = QPushButton("−")
        self.zoom_in_button = QPushButton("+")
        self.zoom_out_button.setToolTip("Zoom out")
        self.zoom_in_button.setToolTip("Zoom in")
        self.zoom_out_button.setFixedWidth(34)
        self.zoom_in_button.setFixedWidth(34)
        self.follow_live = QCheckBox("Follow live")
        self.follow_live.setChecked(True)
        self.box_zoom_button = QPushButton("Box zoom")
        self.box_zoom_button.setCheckable(True)
        self.box_zoom_button.setToolTip(
            "Drag a rectangle on the graph to zoom into that region"
        )
        self.cursor_enabled = QCheckBox("Cursor")
        self.cursor_enabled.setToolTip(
            "Show exact time and power coordinates when hovering over the graph"
        )
        self.cursor_readout = QLabel("t: —    P: —")
        self.cursor_readout.setMinimumWidth(130)
        self.cursor_readout.setVisible(False)
        self.log_scale_enabled = QCheckBox("Log X/Y")
        self.log_scale_enabled.setToolTip(
            "Use logarithmic scales on both axes. Only positive time and power values are shown."
        )
        advanced_graph_button = QToolButton()
        advanced_graph_button.setText("Graph options ▾")
        advanced_graph_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        graph_options_menu = QMenu(advanced_graph_button)
        for label, control in (("Box zoom", self.box_zoom_button),
                               ("Cursor readout", self.cursor_enabled),
                               ("Logarithmic X and Y", self.log_scale_enabled)):
            action = graph_options_menu.addAction(label)
            action.setCheckable(True)
            action.toggled.connect(control.setChecked)
            control.toggled.connect(action.setChecked)
        advanced_graph_button.setMenu(graph_options_menu)
        graph_toolbar.addWidget(self.fit_graph_button)
        graph_toolbar.addWidget(self.reset_graph_button)
        graph_toolbar.addWidget(self.zoom_out_button)
        graph_toolbar.addWidget(self.zoom_in_button)
        graph_toolbar.addWidget(advanced_graph_button)
        graph_toolbar.addWidget(self.cursor_readout)
        graph_toolbar.addStretch(1)
        graph_toolbar.addWidget(self.follow_live)
        graph_layout.addLayout(graph_toolbar)

        self.time_axis = ElapsedTimeAxis(orientation="bottom")
        self.graph = pg.PlotWidget(axisItems={"bottom": self.time_axis})
        self.graph.setBackground("#171a20")
        self.graph.showGrid(x=True, y=True, alpha=0.25)
        self.update_axis_labels("W")
        self.graph.getViewBox().sigXRangeChanged.connect(self.update_time_axis_unit)
        self.graph.getPlotItem().getAxis("left").setStyle(tickTextOffset=9)
        self.graph.getPlotItem().getAxis("bottom").setStyle(tickTextOffset=9)
        self.graph.getPlotItem().layout.setContentsMargins(18, 10, 18, 14)
        self.curve = self.graph.plot(
            pen=pg.mkPen("#55c7a5", width=2), name="Current cycle"
        )
        self.average_curve_plot = self.graph.plot(
            pen=pg.mkPen("#e0a44f", width=2), name="Batch average"
        )
        self.graph_legend = self.graph.addLegend()
        self.current_sample_name = "Current measurement"
        self.current_power_unit = "W"

        # Non-movable crosshair used by the optional graph cursor.
        self.cursor_v_line = pg.InfiniteLine(
            angle=90, movable=False, pen=pg.mkPen("#d8dee9", width=1, style=Qt.PenStyle.DashLine)
        )
        self.cursor_h_line = pg.InfiniteLine(
            angle=0, movable=False, pen=pg.mkPen("#d8dee9", width=1, style=Qt.PenStyle.DashLine)
        )
        self.graph.addItem(self.cursor_v_line, ignoreBounds=True)
        self.graph.addItem(self.cursor_h_line, ignoreBounds=True)
        self.cursor_v_line.hide()
        self.cursor_h_line.hide()

        graph_layout.addWidget(self.graph, 1)
        self.fit_graph_button.clicked.connect(self.fit_graph_to_data)
        self.reset_graph_button.clicked.connect(self.reset_graph_view)
        self.zoom_in_button.clicked.connect(lambda: self.zoom_graph(0.8))
        self.zoom_out_button.clicked.connect(lambda: self.zoom_graph(1.25))
        self.follow_live.toggled.connect(self.on_follow_live_changed)
        self.box_zoom_button.toggled.connect(self.set_box_zoom_enabled)
        self.cursor_enabled.toggled.connect(self.set_graph_cursor_enabled)
        self.cursor_enabled.toggled.connect(self.cursor_readout.setVisible)
        self.log_scale_enabled.toggled.connect(self.set_graph_log_scale)
        self.graph.scene().sigMouseMoved.connect(self.update_graph_cursor)
        left.addWidget(graph_box, 1)
        overview.addLayout(left, 4)

        side = QVBoxLayout()
        run_box = QGroupBox("EXPERIMENT CONTROL")
        run_layout = QVBoxLayout(run_box)
        self.run_mode_summary = QLabel("Timed acquisition")
        self.run_mode_summary.setStyleSheet("font-weight: 600;")
        self.cycle_progress_label = QLabel("Waiting to start")
        self.cycle_progress = QProgressBar()
        self.cycle_progress.setRange(0, 100)
        self.cycle_progress.setValue(0)
        self.cycle_progress.setFormat("Waiting")
        self._progress_phase = "idle"
        self._progress_deadline = None
        self.progress_timer = QTimer(self)
        self.progress_timer.setInterval(100)
        self.progress_timer.timeout.connect(self.update_progress_display)
        progress_row = QHBoxLayout()
        progress_column = QVBoxLayout()
        progress_column.addWidget(self.cycle_progress_label)
        progress_column.addWidget(self.cycle_progress)
        progress_row.addLayout(progress_column, 1)
        run_layout.addWidget(QLabel("Acquisition"))
        run_layout.addWidget(self.run_mode_summary)
        run_layout.addSpacing(4)
        run_layout.addWidget(QLabel("Batch progress"))
        run_layout.addLayout(progress_row)
        run_layout.addSpacing(6)

        self.start_button = QPushButton("Start experiment")
        self.start_button.setMinimumHeight(42)
        self.stop_button = QPushButton("Stop")
        self.stop_button.setMinimumHeight(38)
        self.clear_button = QPushButton("Clear graph")
        self.stop_button.setEnabled(False)
        self.start_button.clicked.connect(self.start)
        self.stop_button.clicked.connect(self.stop)
        self.clear_button.clicked.connect(self.clear)
        run_layout.addWidget(self.start_button)
        run_layout.addWidget(self.stop_button)
        run_layout.addWidget(self.clear_button)
        run_layout.addStretch()
        run_box.setMinimumWidth(260)
        run_box.setMaximumWidth(330)
        run_box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        side.addWidget(run_box, 0)

        hardware_box = QGroupBox("CONNECTED HARDWARE")
        hardware_layout = QVBoxLayout(hardware_box)
        hardware_layout.setContentsMargins(14, 12, 14, 12)
        hardware_layout.setSpacing(9)

        self.ophir_status = QLabel("Ophir Centauri: Not checked")
        self.arduino_status = QLabel("Rotation controller: Disconnected")
        self.controller_status = QLabel("X-ray relay: Disconnected")
        for status_label in (
            self.ophir_status, self.arduino_status, self.controller_status
        ):
            status_label.setWordWrap(True)
            status_label.setStyleSheet("padding: 7px 10px; border-radius: 4px;")
            hardware_layout.addWidget(status_label)

        # Keep the serial-port selectors compact and in the same flat layout
        # used by the original hardware panel (no nested device cards).
        rotation_port_row = QHBoxLayout()
        rotation_port_row.setSpacing(8)
        rotation_label = QLabel("Rotation COM port")
        rotation_label.setMinimumWidth(132)
        rotation_port_row.addWidget(rotation_label)
        self.rotation_port = QComboBox()
        self.rotation_port.setEditable(True)
        self.rotation_port.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.rotation_port.setToolTip(
            "Serial port for the rotation Arduino (9600 baud, 8-N-1)."
        )
        self.refresh_rotation_ports_button = QPushButton("Refresh")
        self.refresh_rotation_ports_button.setMinimumWidth(84)
        self.refresh_rotation_ports_button.setMaximumWidth(96)
        self.refresh_rotation_ports_button.clicked.connect(self.refresh_rotation_ports)
        rotation_port_row.addWidget(self.rotation_port, 1)
        rotation_port_row.addWidget(self.refresh_rotation_ports_button)
        hardware_layout.addLayout(rotation_port_row)

        xray_port_row = QHBoxLayout()
        xray_port_row.setSpacing(8)
        xray_label = QLabel("X-ray relay COM port")
        xray_label.setMinimumWidth(132)
        xray_port_row.addWidget(xray_label)
        self.xray_port = QComboBox()
        self.xray_port.setEditable(True)
        self.xray_port.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.xray_port.setToolTip(
            "Separate serial port for the X-ray relay Arduino (9600 baud, 8-N-1)."
        )
        self.refresh_xray_ports_button = QPushButton("Refresh")
        self.refresh_xray_ports_button.setMinimumWidth(84)
        self.refresh_xray_ports_button.setMaximumWidth(96)
        self.refresh_xray_ports_button.clicked.connect(self.refresh_xray_ports)
        xray_port_row.addWidget(self.xray_port, 1)
        xray_port_row.addWidget(self.refresh_xray_ports_button)
        hardware_layout.addLayout(xray_port_row)

        xray_connection_row = QHBoxLayout()
        xray_connection_row.setSpacing(8)
        self.xray_connect_button = QPushButton("Connect X-ray relay")
        self.xray_disconnect_button = QPushButton("Disconnect")
        self.xray_disconnect_button.setEnabled(False)
        self.xray_connect_button.clicked.connect(self.connect_xray_relay)
        self.xray_disconnect_button.clicked.connect(self.disconnect_xray_relay)
        xray_connection_row.addWidget(self.xray_connect_button)
        xray_connection_row.addWidget(self.xray_disconnect_button)
        hardware_layout.addLayout(xray_connection_row)

        hardware_box.setMaximumHeight(390)
        side.addStretch(1)
        overview.addLayout(side, 0)
        root.addLayout(overview, 1)

        # Settings are kept out of the live overview.
        self.tabs = QTabWidget()
        self.tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.tabs.setMinimumHeight(0)
        self.tabs.setMaximumHeight(16777215)

        acquisition_tab = QWidget()
        acquisition_grid = QGridLayout(acquisition_tab)
        acquisition_grid.setContentsMargins(14, 12, 14, 12)
        acquisition_grid.setHorizontalSpacing(14)
        acquisition_grid.setVerticalSpacing(8)
        acquisition_grid.setColumnStretch(0, 0)
        acquisition_grid.setColumnStretch(1, 1)
        acquisition_grid.setColumnStretch(2, 0)
        acquisition_grid.setColumnStretch(3, 1)
        self.mode = QComboBox()
        self.mode.addItems(["Timed", "Continuous", "Limit"])
        self.mode.setMaximumWidth(420)
        self.duration = QDoubleSpinBox()
        self.duration.setMaximumWidth(420)
        self.duration.setRange(0.1, 86400)
        self.duration.setValue(60)
        self.duration.setSuffix(" s")
        self.duration_label = QLabel("Measurement duration")
        self.limit_label = QLabel("Power limit")
        self.limit_direction_label = QLabel("Stop when power is")
        self.limit_value = QDoubleSpinBox()
        self.limit_value.setDecimals(3)
        self.limit_value.setRange(0.001, 1e15)
        self.limit_value.setValue(1.0)
        self.limit_value.setMaximumWidth(420)
        self.limit_unit = QComboBox()
        self.limit_unit.addItems(["pW", "nW", "\u00b5W", "mW", "W"])
        self.limit_unit.setCurrentText("nW")
        self.limit_direction = QComboBox()
        self.limit_direction.addItems(["Above", "Below"])
        self.limit_direction.setMaximumWidth(420)
        self.irradiation_duration = QDoubleSpinBox()
        self.irradiation_duration.setMaximumWidth(420)
        self.irradiation_duration.setRange(0.1, 86400)
        self.irradiation_duration.setValue(5.0)
        self.irradiation_duration.setSuffix(" s")
        self.irradiation_duration.setToolTip(
            "Time spent facing the source before rotating to the detector. "
            "The VBE project used 5 seconds as its default."
        )
        self.batch_enabled = QComboBox()
        self.batch_enabled.addItems(["Single measurement", "Batch"])
        self.batch_enabled.setMaximumWidth(420)
        self.cycle_count = QDoubleSpinBox()
        self.cycle_count.setMaximumWidth(420)
        self.cycle_count.setDecimals(0)
        self.cycle_count.setRange(1, 10000)
        self.cycle_count.setValue(10)
        self.cycle_count_label = QLabel("Number of cycles")
        self.average_step = QDoubleSpinBox()
        self.average_step.setMaximumWidth(420)
        self.average_step.setRange(0.1, 100)
        self.average_step.setValue(1.0)
        self.average_step.setSuffix(" ms")
        self.average_step_label = QLabel("Average time step")
        self.run_type_label = QLabel("Run type")
        self.irradiation_duration_label = QLabel("Irradiation duration")
        self.acquisition_mode_label = QLabel("Acquisition mode")

        acquisition_grid.addWidget(self.acquisition_mode_label, 0, 0)
        acquisition_grid.addWidget(self.mode, 0, 1)
        acquisition_grid.addWidget(self.duration_label, 0, 2)
        acquisition_grid.addWidget(self.duration, 0, 3)
        acquisition_grid.addWidget(self.limit_label, 1, 2)
        limit_input = QWidget()
        limit_input_layout = QHBoxLayout(limit_input)
        limit_input_layout.setContentsMargins(0, 0, 0, 0)
        limit_input_layout.setSpacing(8)
        limit_input_layout.addWidget(self.limit_value, 1)
        limit_input_layout.addWidget(self.limit_unit)
        limit_input.setMaximumWidth(520)
        acquisition_grid.addWidget(limit_input, 1, 3)
        acquisition_grid.addWidget(self.irradiation_duration_label, 1, 0)
        acquisition_grid.addWidget(self.irradiation_duration, 1, 1)
        acquisition_grid.addWidget(self.run_type_label, 2, 0)
        acquisition_grid.addWidget(self.batch_enabled, 2, 1)
        acquisition_grid.addWidget(self.cycle_count_label, 2, 2)
        acquisition_grid.addWidget(self.cycle_count, 2, 3)
        acquisition_grid.addWidget(self.average_step_label, 3, 0)
        acquisition_grid.addWidget(self.average_step, 3, 1)
        acquisition_grid.addWidget(self.limit_direction_label, 3, 2)
        acquisition_grid.addWidget(self.limit_direction, 3, 3)

        # These are acquisition behaviour options, not hardware connection settings.
        self.xray_cycle_enabled = QCheckBox("Control X-ray relay during cycles")
        self.xray_inhibit_enabled = QCheckBox("Use inhibit sequence")
        self.xray_cycle_enabled.setToolTip(
            "Runs the original VB.NET B/C/D command sequence during cyclic measurements. "
            "Requires the separate X-ray Arduino connection."
        )
        self.xray_inhibit_enabled.setToolTip(
            "Selects the original VB.NET inhibit sequence for irradiation/measurement transitions."
        )
        self.xray_inhibit_enabled.setEnabled(False)
        self.xray_cycle_enabled.toggled.connect(self.xray_inhibit_enabled.setEnabled)
        acquisition_grid.addWidget(self.xray_cycle_enabled, 4, 0, 1, 2)
        acquisition_grid.addWidget(self.xray_inhibit_enabled, 4, 2, 1, 2)

        acquisition_note = QLabel(
            "Each cycle rotates to the source (A,0), waits for irradiation, "
            "rotates to the detector (A,1), then acquires. Continuous mode performs "
            "one irradiation followed by continuous acquisition. COM3 uses 9600 baud; "
            "the current Arduino firmware does not send motion acknowledgements."
        )
        acquisition_note.setWordWrap(True)
        acquisition_note.setStyleSheet("color: #9aa3ad; font-size: 10px;")
        acquisition_grid.addWidget(acquisition_note, 5, 0, 1, 4)
        self.hardware_page = hardware_box
        self.tabs.addTab(acquisition_tab, "Acquisition")
        self.refresh_rotation_ports()
        self.refresh_xray_ports()

        sensor_tab = QWidget()
        sensor_grid = QGridLayout(sensor_tab)
        sensor_grid.setContentsMargins(14, 12, 14, 12)
        sensor_grid.setHorizontalSpacing(14)
        sensor_grid.setVerticalSpacing(8)
        self.filter_setting = QComboBox()
        self.filter_setting.addItems(["OUT", "IN"])
        self.filter_setting.setCurrentText("OUT")
        self.wavelength_setting = QComboBox()
        self.wavelength_setting.addItem("Use current sensor setting")
        sensor_grid.addWidget(QLabel("Photodiode filter"), 0, 0)
        sensor_grid.addWidget(self.filter_setting, 0, 1)
        sensor_grid.addWidget(QLabel("Wavelength correction"), 1, 0)
        sensor_grid.addWidget(self.wavelength_setting, 1, 1)
        filter_note = QLabel(
            "The physical sensor filter must match this software setting. "
            "Normal use: filter OUT."
        )
        filter_note.setWordWrap(True)
        filter_note.setStyleSheet("color: #d6ad60; font-size: 10px;")
        sensor_grid.addWidget(filter_note, 2, 0, 1, 3)
        wavelength_note = QLabel(
            "Wavelength options are read from the Centauri. The selected value "
            "is applied before acquisition starts."
        )
        wavelength_note.setWordWrap(True)
        wavelength_note.setStyleSheet("color: #9aa3ad; font-size: 10px;")
        sensor_grid.addWidget(wavelength_note, 3, 0, 1, 3)
        self.tabs.addTab(sensor_tab, "Sensor")

        data_tab = QWidget()
        data_grid = QGridLayout(data_tab)
        data_grid.setContentsMargins(14, 12, 14, 12)
        data_grid.setHorizontalSpacing(12)
        data_grid.setVerticalSpacing(8)
        default_csv = Path.cwd() / (
            "PERSIST_measurement_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".csv"
        )
        self.filename = QLineEdit(str(default_csv))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.browse)
        data_grid.addWidget(QLabel("Output filename"), 0, 0)
        data_grid.addWidget(self.filename, 0, 1)
        data_grid.addWidget(browse, 0, 2)
        data_note = QLabel(
            "Measurements are saved as CSV. Batch runs create a dedicated folder "
            "containing individual cycle files and an updated average file. "
            "Existing files are not overwritten."
        )
        data_note.setWordWrap(True)
        data_note.setStyleSheet("color: #9aa3ad; font-size: 10px;")
        data_grid.addWidget(data_note, 1, 0, 1, 3)
        self.tabs.addTab(data_tab, "Data")

        display_tab = QWidget()
        display_grid = QGridLayout(display_tab)
        display_grid.setContentsMargins(14, 12, 14, 12)
        display_grid.setHorizontalSpacing(14)
        display_grid.setVerticalSpacing(8)
        self.window = QDoubleSpinBox()
        self.window.setRange(1, 86400)
        self.window.setValue(60)
        self.window.setSuffix(" s")
        display_grid.addWidget(QLabel("Visible graph window"), 0, 0)
        display_grid.addWidget(self.window, 0, 1)
        display_note = QLabel(
            "This controls the visible time range of the live graph; it does not "
            "change the duration of data saved to disk."
        )
        display_note.setWordWrap(True)
        display_note.setStyleSheet("color: #9aa3ad; font-size: 10px;")
        display_grid.addWidget(display_note, 1, 0, 1, 3)
        self.tabs.addTab(display_tab, "Display")

        self.settings_dialog = QDialog(self)
        self.settings_dialog.setWindowTitle("PERSIST setup")
        self.settings_dialog.setMinimumSize(620, 420)
        self.settings_dialog.resize(820, 560)
        settings_layout = QVBoxLayout(self.settings_dialog)
        settings_layout.addWidget(self.tabs)
        self._settings_pages = {
            self.tabs.tabText(i): self.tabs.widget(i)
            for i in range(self.tabs.count())
        }
        self.set_additional_hardware_enabled(
            self.app_settings.value("hardware/additional_connections", False, type=bool)
        )

        # Debug console is hosted in a separate, resizable pop-out window.
        self.debug_console_panel = QWidget()
        debug_layout = QVBoxLayout(self.debug_console_panel)
        debug_layout.setContentsMargins(8, 8, 8, 8)
        debug_layout.setSpacing(6)

        console_top = QHBoxLayout()
        console_top.addWidget(QLabel("Target device"))
        self.console_target = QComboBox()
        self.console_target.addItems(["Rotation Controller", "X-ray Controller"])
        self.console_target.setMinimumWidth(170)
        console_top.addWidget(self.console_target)
        console_top.addStretch()
        self.console_clear_button = QPushButton("Clear console")
        self.console_clear_button.clicked.connect(self.clear_console)
        console_top.addWidget(self.console_clear_button)
        debug_layout.addLayout(console_top)

        self.console_output = QTextEdit()
        self.console_output.setReadOnly(True)
        self.console_output.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.console_output.setPlaceholderText("Device messages and command history will appear here.")
        # Let the transcript consume only the space above the command row.
        # A hard minimum here can force the command input below the visible tab
        # when the application window is shortened.
        self.console_output.setMinimumHeight(45)
        self.console_output.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.console_output.setStyleSheet(
            "QTextEdit { background: #101820; color: #d7e0e8; "
            "font-family: Consolas, 'Courier New', monospace; font-size: 10pt; }"
        )
        debug_layout.addWidget(self.console_output, 1)

        command_row = QHBoxLayout()
        self.console_prompt = QLabel("rotation>")
        self.console_prompt.setStyleSheet("font-family: Consolas, monospace; font-weight: 600;")
        self.console_command = QLineEdit()
        self.console_command.setPlaceholderText("Enter raw command, e.g. <A,1>")
        self.console_command.returnPressed.connect(self.send_console_command)
        self.console_send_button = QPushButton("Send")
        self.console_send_button.clicked.connect(self.send_console_command)
        command_row.addWidget(self.console_prompt)
        command_row.addWidget(self.console_command, 1)
        command_row.addWidget(self.console_send_button)
        # Keep the command row at the bottom of the console panel while the
        # transcript above it expands or contracts with the available height.
        command_row_widget = QWidget()
        command_row_widget.setLayout(command_row)
        command_row_widget.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        debug_layout.addWidget(command_row_widget, 0)

        console_note = QLabel(
            "X-ray Controller accepts <B,0/1>, <C,0/1> and <D,0/1> when connected. "
            "Rotation Controller console commands remain preview-only."
        )
        console_note.setWordWrap(True)
        console_note.setStyleSheet("color: #d6ad60; font-size: 9px;")
        console_note.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        debug_layout.addWidget(console_note, 0)
        self.debug_console_dialog = QDialog(self)
        self.debug_console_dialog.setWindowTitle("PERSIST — Debug Console")
        self.debug_console_dialog.resize(850, 430)
        popup_layout = QVBoxLayout(self.debug_console_dialog)
        popup_layout.setContentsMargins(8, 8, 8, 8)
        popup_layout.addWidget(self.debug_console_panel)
        self.debug_console_panel.show()

        self.mode.currentTextChanged.connect(self.update_mode)
        self.batch_enabled.currentTextChanged.connect(self.update_mode)
        self.update_mode()
        self.apply_theme(self.theme)
        self.load_application_settings()
        self.update_mode()
        for widget, signal_name in (
            (self.mode, "currentTextChanged"),
            (self.duration, "valueChanged"),
            (self.irradiation_duration, "valueChanged"),
            (self.batch_enabled, "currentTextChanged"),
            (self.cycle_count, "valueChanged"),
            (self.average_step, "valueChanged"),
            (self.xray_cycle_enabled, "toggled"),
            (self.xray_inhibit_enabled, "toggled"),
            (self.filter_setting, "currentTextChanged"),
            (self.wavelength_setting, "currentTextChanged"),
            (self.window, "valueChanged"),
        ):
            getattr(widget, signal_name).connect(self.mark_project_dirty)

    def mark_project_dirty(self, *_args):
        if self.project_path:
            self.project_dirty = True
            self._set_project_title()

    def build_menu_bar(self):
        file_menu = self.menuBar().addMenu("&File")
        self.new_project_action = file_menu.addAction("New Project…")
        self.new_project_action.triggered.connect(self.new_project)
        self.open_project_action = file_menu.addAction("Open Project…")
        self.open_project_action.triggered.connect(self.open_project)
        self.save_project_action = file_menu.addAction("Save Project")
        self.save_project_action.triggered.connect(self.save_project)
        self.save_project_as_action = file_menu.addAction("Save Project As…")
        self.save_project_as_action.triggered.connect(self.save_project_as)
        file_menu.addSeparator()
        exit_action = file_menu.addAction("Exit")
        exit_action.triggered.connect(self.close)

        settings_menu = self.menuBar().addMenu("&Settings")
        preferences_action = settings_menu.addAction("Preferences…")
        preferences_action.triggered.connect(self.open_preferences)

        help_menu = self.menuBar().addMenu("&Help")
        self.debug_console_action = help_menu.addAction("Debug Console…")
        self.debug_console_action.triggered.connect(self.open_debug_console)
        about_action = help_menu.addAction("About PERSIST")
        about_action.triggered.connect(self.show_about)

    def set_debug_console_enabled(self, enabled):
        self.debug_console_action.setVisible(bool(enabled))
        if not enabled:
            self.debug_console_dialog.hide()

    def set_additional_hardware_enabled(self, enabled):
        """Show or hide hardware setup based on the saved preference."""
        index = self.tabs.indexOf(self.hardware_page)
        if enabled and index < 0:
            self.tabs.insertTab(0, self.hardware_page, "Hardware")
            self._settings_pages["Hardware"] = self.hardware_page
        elif not enabled and index >= 0:
            self.tabs.removeTab(index)
            self._settings_pages.pop("Hardware", None)

    def open_debug_console(self):
        self.debug_console_dialog.show()
        self.debug_console_dialog.raise_()
        self.debug_console_dialog.activateWindow()

    def _append_console_log(self, device, message):
        timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        safe_device = (device.replace("&", "&amp;").replace("<", "&lt;")
                       .replace(">", "&gt;"))
        safe_message = (message.replace("&", "&amp;").replace("<", "&lt;")
                        .replace(">", "&gt;"))
        self.console_output.append(
            f'<span style="color:#8cd6a5">{timestamp} [{safe_device}] '
            f'{safe_message}</span>'
        )

    def log_serial_command(self, device, direction, payload, result=""):
        detail = f"{direction} {payload}"
        if result:
            detail += f" — {result}"
        self.console_log.emit(device, detail)

    def clear_console(self):
        self.console_output.clear()

    def open_settings(self, page="Acquisition"):
        """Open the setup dialog on the requested configuration page."""
        index = self.tabs.indexOf(self._settings_pages.get(page))
        if index >= 0:
            self.tabs.setCurrentIndex(index)
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def send_console_command(self):
        command = self.console_command.text().strip()
        if not command:
            return
        target = self.console_target.currentText()
        if target == "X-ray Controller":
            match = re.fullmatch(r"<\s*([BCD])\s*,\s*([01])\s*>", command, re.IGNORECASE)
            if not match:
                self.log_serial_command(target, "INFO", "", "Rejected: expected <B/C/D,0/1>")
            elif self.xray_relay is None or not self.xray_relay.is_open:
                self.log_serial_command(target, "INFO", "", "Not sent: controller disconnected")
            else:
                try:
                    command_id = match.group(1).upper()
                    command_value = int(match.group(2))
                    self.xray_relay.send_command(command_id, command_value)
                    self.controller_status.setText(
                        f"X-ray controller: <{command_id},{command_value}> sent · "
                        f"{self.xray_relay.port} (acknowledgement not verified)"
                    )
                except Exception as exc:
                    self.log_serial_command(target, "ERROR", "", str(exc))
        else:
            self.log_serial_command(target, "INFO", "", "Rotation raw console transmission is not enabled")
        self.console_command.clear()

    def open_preferences(self):
        dialog = PreferencesDialog(
            self.theme,
            self.debug_console_action.isVisible(),
            self.app_settings.value(
                "hardware/additional_connections", False, type=bool
            ),
            self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.apply_theme(dialog.selected_theme())
            self.set_debug_console_enabled(dialog.debug_console_enabled())
            enabled = dialog.additional_hardware_enabled()
            self.set_additional_hardware_enabled(enabled)
            self.app_settings.setValue("hardware/additional_connections", enabled)
            self.app_settings.sync()

    def show_about(self):
        QMessageBox.about(
            self,
            "About PERSIST",
            "<b>PERSIST</b><br>"
            "Version 0.12<br><br>"
            "Persistent luminescence power measurement and experiment control."
        )

    def apply_theme(self, theme):
        self.theme = theme
        apply_theme(
            QApplication.instance(),
            self.graph,
            self.curve,
            self.average_curve_plot,
            self.status,
            theme
        )
        palette = self._trace_palette()
        for trace in self.graph_traces:
            color = palette[trace.get("color_index", 0) % len(palette)]
            is_batch_mean = "batch mean" in trace.get("label", "").lower()
            style = Qt.PenStyle.DashLine if is_batch_mean else Qt.PenStyle.SolidLine
            trace["plot"].setPen(pg.mkPen(color, width=2, style=style))
        if self.active_trace is not None:
            color = palette[self.active_trace_color_index % len(palette)]
            self.active_trace.setPen(pg.mkPen(color, width=2))
        if self.active_average_trace is not None:
            color = palette[self.active_trace_color_index % len(palette)]
            self.active_average_trace.setPen(
                pg.mkPen(color, width=2, style=Qt.PenStyle.DashLine)
            )
        # Preserve the current measurement unit when changing themes.
        self.update_axis_labels("W" if not self.y else format_power(self.y[-1])[1])

    def refresh_rotation_ports(self):
        """Refresh the editable port selector from currently enumerated serial ports."""
        previous = self.rotation_port.currentText().strip()
        ports = sorted(
            list_ports.comports(),
            key=lambda item: (
                0 if (item.vid is not None and item.pid is not None) else 1,
                item.device.casefold(),
            ),
        )
        self.rotation_port.blockSignals(True)
        self.rotation_port.clear()
        for port in ports:
            description = (port.description or "Serial device").strip()
            self.rotation_port.addItem(
                f"{port.device} — {description}", userData=port.device
            )

        # Keep an explicitly chosen port if it is still present. Otherwise,
        # automatically select the first detected port (COM9, etc.).
        available = [
            self.rotation_port.itemData(i)
            for i in range(self.rotation_port.count())
        ]
        if previous in available:
            self.rotation_port.setCurrentIndex(available.index(previous))
        elif previous.upper().split(" — ")[0] in available:
            self.rotation_port.setCurrentIndex(
                available.index(previous.upper().split(" — ")[0])
            )
        elif ports:
            self.rotation_port.setCurrentIndex(0)
        else:
            self.rotation_port.setEditText(previous or "COM3")
        self.rotation_port.blockSignals(False)

        if ports:
            self.arduino_status.setText(
                f"Rotation controller: {len(ports)} serial port(s) found · "
                f"selected {self.rotation_port.currentData() or self.rotation_port.currentText()}"
            )
        else:
            self.arduino_status.setText(
                "Rotation controller: No serial ports detected · connect USB and Refresh"
            )

    def refresh_xray_ports(self):
        """Refresh the independently selectable X-ray relay serial port."""
        previous = self.xray_port.currentText().strip()
        ports = sorted(
            list_ports.comports(),
            key=lambda item: (
                0 if (item.vid is not None and item.pid is not None) else 1,
                item.device.casefold(),
            ),
        )
        self.xray_port.blockSignals(True)
        self.xray_port.clear()
        for port in ports:
            description = (port.description or "Serial device").strip()
            self.xray_port.addItem(
                f"{port.device} — {description}", userData=port.device
            )
        available = [self.xray_port.itemData(i) for i in range(self.xray_port.count())]
        if previous in available:
            self.xray_port.setCurrentIndex(available.index(previous))
        elif previous.upper().split(" — ")[0] in available:
            self.xray_port.setCurrentIndex(
                available.index(previous.upper().split(" — ")[0])
            )
        elif ports:
            self.xray_port.setCurrentIndex(0)
        else:
            self.xray_port.setEditText(previous or "COM4")
        self.xray_port.blockSignals(False)

    def connect_xray_relay(self):
        if self.xray_relay is not None and self.xray_relay.is_open:
            return
        port = self.xray_port.currentData() or self.xray_port.currentText().strip()
        rotation_port = (
            self.rotation_port.currentData() or self.rotation_port.currentText().strip()
        )
        if port.upper() == rotation_port.upper():
            QMessageBox.warning(
                self, "Serial port conflict",
                "The X-ray relay and rotation controller cannot use the same COM port."
            )
            return
        try:
            controller = XRayRelayController(port, command_callback=lambda payload: self.log_serial_command("X-ray Arduino", "TX", payload))
            controller.open()
            self.xray_relay = controller
            self.controller_status.setText(
                f"X-ray relay: Serial connected · {port} · 9600 baud · state unknown"
            )
            self.xray_connect_button.setEnabled(False)
            self.xray_disconnect_button.setEnabled(True)
        except Exception as exc:
            self.xray_relay = None
            self.controller_status.setText(f"X-ray relay: Connection failed · {exc}")
            QMessageBox.critical(self, "X-ray relay connection failed", str(exc))

    def disconnect_xray_relay(self):
        if self.xray_relay is not None:
            try:
                self.xray_relay.close()
            except Exception as exc:
                QMessageBox.warning(
                    self, "X-ray relay disconnect warning",
                    f"Could not cleanly close the relay connection: {exc}"
                )
            finally:
                self.xray_relay = None
        self.controller_status.setText("X-ray relay: Disconnected · OFF command attempted")
        self.xray_connect_button.setEnabled(True)
        self.xray_disconnect_button.setEnabled(False)
    def _project_settings(self):
        return {
            "mode": self.mode.currentText(),
            "duration": self.duration.value(),
            "limit_value": self.limit_value.value(),
            "limit_unit": self.limit_unit.currentText(),
            "limit_direction": self.limit_direction.currentText(),
            "irradiation_duration": self.irradiation_duration.value(),
            "batch_enabled": self.batch_enabled.currentText(),
            "cycle_count": self.cycle_count.value(),
            "average_step": self.average_step.value(),
            "xray_cycle_enabled": self.xray_cycle_enabled.isChecked(),
            "xray_inhibit_enabled": self.xray_inhibit_enabled.isChecked(),
            "filter_setting": self.filter_setting.currentText(),
            "wavelength_setting": self.wavelength_setting.currentText(),
            "graph_window": self.window.value(),
        }

    def _apply_project_settings(self, values):
        widgets = {
            "mode": self.mode.setCurrentText,
            "batch_enabled": self.batch_enabled.setCurrentText,
            "filter_setting": self.filter_setting.setCurrentText,
            "wavelength_setting": self.wavelength_setting.setCurrentText,
            "limit_unit": self.limit_unit.setCurrentText,
            "limit_direction": self.limit_direction.setCurrentText,
        }
        for key, setter in widgets.items():
            if values.get(key) is not None:
                setter(str(values[key]))
        numeric = {
            "duration": self.duration.setValue,
            "limit_value": self.limit_value.setValue,
            "irradiation_duration": self.irradiation_duration.setValue,
            "cycle_count": self.cycle_count.setValue,
            "average_step": self.average_step.setValue,
            "graph_window": self.window.setValue,
        }
        for key, setter in numeric.items():
            if key in values:
                setter(float(values[key]))
        self.xray_cycle_enabled.setChecked(bool(values.get("xray_cycle_enabled", False)))
        self.xray_inhibit_enabled.setChecked(bool(values.get("xray_inhibit_enabled", False)))
        self.update_mode()

    def load_application_settings(self):
        q = self.app_settings
        self.theme = q.value("appearance/theme", self.theme, type=str)
        self.rotation_port.setCurrentText(q.value("hardware/rotation_port", "", type=str))
        self.xray_port.setCurrentText(q.value("hardware/xray_port", "", type=str))
        base_filename = q.value("data/base_csv_path", "", type=str)
        if not base_filename:
            # Migrate the older preference key. New versions save the unprefixed
            # base separately from the per-run filename shown in the UI.
            base_filename = q.value(
                "data/last_csv_path", self.filename.text(), type=str
            )
        self._base_output_filename = base_filename
        self.filename.setText(base_filename)
        self.restoreGeometry(q.value("window/geometry", b""))
        self.follow_live.setChecked(q.value("display/follow_live", True, type=bool))
        self.cursor_enabled.setChecked(q.value("display/cursor", False, type=bool))
        self.log_scale_enabled.setChecked(q.value("display/log_scale", False, type=bool))
        self.window.setValue(q.value("display/graph_window", self.window.value(), type=float))
        self.apply_theme(self.theme)

    def save_application_settings(self):
        q = self.app_settings
        q.setValue("appearance/theme", self.theme)
        q.setValue("hardware/rotation_port", self.rotation_port.currentText())
        q.setValue("hardware/xray_port", self.xray_port.currentText())
        q.setValue(
            "hardware/additional_connections",
            self.tabs.indexOf(self.hardware_page) >= 0,
        )
        displayed_filename = self.filename.text().strip()
        active_path = self._last_active_filename_display
        if active_path and displayed_filename == active_path:
            base_filename = self._base_output_filename or displayed_filename
        else:
            base_filename = displayed_filename or self._base_output_filename or ""
        self._base_output_filename = base_filename
        q.setValue("data/base_csv_path", base_filename)
        # Keep the older key useful for downgrades; it now contains the base.
        q.setValue("data/last_csv_path", base_filename)
        q.setValue("window/geometry", self.saveGeometry())
        q.setValue("display/follow_live", self.follow_live.isChecked())
        q.setValue("display/cursor", self.cursor_enabled.isChecked())
        q.setValue("display/log_scale", self.log_scale_enabled.isChecked())
        q.setValue("display/graph_window", self.window.value())
        q.sync()

    def _set_project_title(self):
        name = self.project_path.name if self.project_path else "No project"
        dirty = " *" if self.project_dirty else ""
        self.setWindowTitle(f"PERSIST — {name}{dirty}")

    def new_project(self):
        path, _ = QFileDialog.getSaveFileName(self, "Create PERSIST project", "", "PERSIST project (*.per)")
        if not path:
            return
        if not path.lower().endswith(".per"):
            path += ".per"
        try:
            ProjectManager.create(path)
            self.project_path = Path(path)
            self.project_dirty = False
            self._set_project_title()
        except Exception as exc:
            QMessageBox.critical(self, "New project failed", str(exc))

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open PERSIST project", "", "PERSIST project (*.per)")
        if not path:
            return
        try:
            ProjectManager.validate(path)
            records = ProjectManager.list_measurements(path)
            self.clear()
            self.project_path = Path(path)
            for record in records:
                plot = self.graph.plot([], [], pen=pg.mkPen(self._trace_palette()[len(self.graph_traces) % len(self._trace_palette())], width=2), name=record["label"])
                self.graph_traces.append({"plot": plot, "x": record["x"], "y": record["y"], "label": record["label"], "color_index": len(self.graph_traces)})
            project_settings = ProjectManager.load_settings(path)
            if project_settings:
                self._apply_project_settings(project_settings)
            elif records:
                self._apply_project_settings(records[-1]["settings"])
            self.project_dirty = False
            self._set_project_title()
            self.redraw_graph()
        except Exception as exc:
            QMessageBox.critical(self, "Could not open project", str(exc))

    def save_project(self):
        if not self.project_path:
            self.save_project_as()
            return
        try:
            # Completed traces are committed immediately when a run finishes.
            ProjectManager.save_settings(self.project_path, self._project_settings())
            self.project_dirty = False
            self._set_project_title()
        except Exception as exc:
            QMessageBox.critical(self, "Save project failed", str(exc))

    def save_project_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save PERSIST project", "", "PERSIST project (*.per)")
        if not path:
            return
        if not path.lower().endswith(".per"):
            path += ".per"
        try:
            ProjectManager.create(path)
            self.project_path = Path(path)
            ProjectManager.save_settings(self.project_path, self._project_settings())
            for trace in self.graph_traces:
                ProjectManager.add_measurement(self.project_path, trace["label"], self._project_settings(), trace["x"], trace["y"])
            self.project_dirty = False
            self._set_project_title()
        except Exception as exc:
            QMessageBox.critical(self, "Save project failed", str(exc))

    def closeEvent(self, event):
        if self.project_dirty:
            choice = QMessageBox.question(
                self, "Unsaved project changes",
                "Save the current project settings before closing?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save,
            )
            if choice == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
            if choice == QMessageBox.StandardButton.Save:
                self.save_project()
                if self.project_dirty:
                    event.ignore()
                    return
        # Application preferences are per-user; relay state is deliberately never restored.
        self.save_application_settings()
        self.disconnect_xray_relay()
        event.accept()

    def browse(self):
        name, _ = QFileDialog.getSaveFileName(
            self, "Save CSV", self.filename.text(), "CSV files (*.csv)"
        )
        if name:
            if not name.lower().endswith(".csv"):
                name += ".csv"
            self.filename.setText(name)

    def update_mode(self):
        timed_mode = self.mode.currentText() == "Timed"
        limit_mode = self.mode.currentText() == "Limit"
        batch_mode = self.batch_enabled.currentText() == "Batch"
        self.duration.setVisible(timed_mode)
        self.duration_label.setVisible(timed_mode)
        self.limit_label.setVisible(limit_mode)
        self.limit_direction_label.setVisible(limit_mode)
        self.limit_value.parentWidget().setVisible(limit_mode)
        self.limit_direction.setVisible(limit_mode)
        self.cycle_count.setVisible(batch_mode)
        self.cycle_count_label.setVisible(batch_mode)
        self.average_step.setVisible(batch_mode and timed_mode)
        self.average_step_label.setVisible(batch_mode and timed_mode)
        if batch_mode and not timed_mode:
            self.run_mode_summary.setText("Continuous batch (not supported)")
        else:
            mode_text = "Timed" if timed_mode else ("Limit" if limit_mode else "Continuous")
            run_text = "batch" if batch_mode else "single"
            self.run_mode_summary.setText(f"{mode_text} · {run_text}")
        # Batch averaging currently requires a finite cycle duration.
        if not timed_mode and batch_mode:
            self.batch_enabled.setCurrentText("Single measurement")

    def start(self):
        if self.worker and self.worker.isRunning():
            return

        rotation_port = (
            self.rotation_port.currentData() or self.rotation_port.currentText()
        ).strip().split(" — ", 1)[0]
        if (
            self.xray_relay is not None
            and self.xray_relay.is_open
            and rotation_port.upper() == self.xray_relay.port.upper()
        ):
            QMessageBox.warning(
                self, "Serial port conflict",
                "The rotation controller and X-ray relay are configured on the same "
                "COM port. Select separate ports before starting an experiment."
            )
            return

        if self.xray_cycle_enabled.isChecked():
            if self.xray_relay is None or not self.xray_relay.is_open:
                QMessageBox.warning(
                    self, "X-ray controller not connected",
                    "Connect the separate X-ray controller Arduino before starting a run with X-ray control enabled."
                )
                return
            if self.xray_relay.port.upper() == rotation_port.upper():
                QMessageBox.warning(
                    self, "Serial port conflict",
                    "The X-ray and rotation controllers must use different COM ports."
                )
                return

        sample_name = self.prompt_for_sample_name()
        if sample_name is None:
            return
        self.last_sample_name = sample_name

        displayed_filename = self.filename.text().strip()
        previous_active_path = getattr(self, "_last_active_filename_display", None)
        if previous_active_path and displayed_filename == previous_active_path:
            requested = self._base_output_filename or displayed_filename
        else:
            requested = displayed_filename
            self._base_output_filename = requested
        if not requested:
            QMessageBox.warning(
                self, "Output filename required",
                "Please choose an output filename before starting."
            )
            self.open_settings("Data")
            return

        requested_path = Path(requested).expanduser()
        sample_part = self.sample_filename_part(sample_name)
        named_stem = f"{sample_part}_{requested_path.stem}"
        requested = str(requested_path.with_name(named_stem + ".csv"))

        batch_requested = self.batch_enabled.currentText() == "Batch"
        try:
            path = make_unique_csv_path(requested)
            if batch_requested:
                path.parent.mkdir(parents=True, exist_ok=True)
                probe = path.parent / f".persist_write_test_{int(time.time() * 1000)}.tmp"
                with probe.open("x", encoding="utf-8") as test_file:
                    test_file.write("test")
                probe.unlink()
            else:
                prepare_csv_file(path)
        except PermissionError as exc:
            QMessageBox.critical(
                self, "Cannot create output file",
                "Windows denied access to the selected file or folder.\n\n"
                "Close the CSV if it is open elsewhere, or choose another "
                f"filename/folder.\n\nDetails: {exc}"
            )
            return
        except FileExistsError:
            QMessageBox.warning(
                self, "Filename already in use",
                "That filename was just created by another process. Please retry."
            )
            return
        except OSError as exc:
            QMessageBox.critical(
                self, "Output file error", f"Could not prepare the output file:\n\n{exc}"
            )
            return

        batch = batch_requested
        output_dir = path.parent / (
            f"{path.stem}_batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        )
        if batch:
            try:
                output_dir.mkdir(parents=True, exist_ok=False)
            except OSError as exc:
                QMessageBox.critical(
                    self, "Batch folder error",
                    f"Could not create batch folder:\n{output_dir}\n\n{exc}"
                )
                return
            active_path = output_dir / f"{path.stem}_1.csv"
        else:
            active_path = path

        self.filename.setText(str(active_path))
        self._last_active_filename_display = str(active_path)
        # Keep completed traces on screen. Only reset the buffers for this run.
        self.x.clear()
        self.y.clear()
        self.average_x.clear()
        self.average_y.clear()
        self.begin_graph_run(sample_name, batch_requested)
        self.cycle_progress.setValue(0)
        self.cycle_progress_label.setText("Connecting…")
        self.t0 = time.monotonic()

        selected_mode = self.mode.currentText()
        worker_mode = "Threshold" if selected_mode == "Limit" else selected_mode
        limit_scale = {"pW": 1e-12, "nW": 1e-9, "\u00b5W": 1e-6,
                       "mW": 1e-3, "W": 1.0}[self.limit_unit.currentText()]
        limit_watts = self.limit_value.value() * limit_scale
        selected_rotation_port = self.rotation_port.currentData()
        visible_rotation_port = self.rotation_port.currentText().strip()
        if (not selected_rotation_port
                or not visible_rotation_port.startswith(str(selected_rotation_port))):
            selected_rotation_port = visible_rotation_port.split(" — ", 1)[0].strip()
        self.worker = OphirWorker(
            str(active_path),
            worker_mode,
            self.duration.value(),
            limit_watts * 1000.0,        # Worker threshold input is milliwatts.
            self.limit_direction.currentText(),
            self.filter_setting.currentText(),
            self.wavelength_setting.currentText(),
            batch_enabled=batch,
            cycle_count=int(self.cycle_count.value()),
            average_step_ms=self.average_step.value(),
            output_directory=output_dir if batch else path.parent,
            base_name=path.stem,
            rotation_port=selected_rotation_port,
            irradiation_duration=self.irradiation_duration.value(),
            xray_controller=self.xray_relay,
            xray_enabled=self.xray_cycle_enabled.isChecked(),
            xray_inhibit=self.xray_inhibit_enabled.isChecked(),
            rotation_log_callback=lambda payload: self.log_serial_command("Rotation Arduino", "TX", payload)
        )
        self.worker.samples.connect(self.on_samples)
        self.worker.cycle_started.connect(self.on_cycle_started)
        self.worker.wavelength_options.connect(self.update_wavelength_options)
        self.worker.average_curve.connect(self.update_average_curve)
        self.worker.status.connect(self.update_run_status)
        self.worker.rotation_status.connect(self.on_rotation_status)
        self.worker.error.connect(
            lambda msg: QMessageBox.critical(self, "PERSIST — Hardware error", msg)
        )
        self.worker.reason.connect(self.show_run_reason)
        self.worker.finished.connect(self.done)
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.progress_timer.stop()
        self._progress_phase = "connecting"
        self._progress_deadline = None
        self.cycle_progress.setRange(0, 100)
        self.cycle_progress.setStyleSheet("")
        self.cycle_progress.setValue(0)
        self.cycle_progress.setFormat("Connecting…")
        self.cycle_progress_label.setText("Preparing experiment")
        self.worker.start()

    @Slot(list, str)
    def update_wavelength_options(self, options, current_wavelength):
        selected = self.wavelength_setting.currentText()
        self.wavelength_setting.blockSignals(True)
        self.wavelength_setting.clear()
        self.wavelength_setting.addItem("Use current sensor setting")
        for option in options:
            self.wavelength_setting.addItem(str(option))
        available_items = [
            self.wavelength_setting.itemText(i)
            for i in range(self.wavelength_setting.count())
        ]
        if selected in available_items and selected != "Use current sensor setting":
            self.wavelength_setting.setCurrentText(selected)
        elif str(current_wavelength) in available_items:
            self.wavelength_setting.setCurrentText(str(current_wavelength))
        else:
            self.wavelength_setting.setCurrentText("Use current sensor setting")
        self.wavelength_setting.blockSignals(False)
        self.ophir_status.setText(
            f"Ophir Centauri: Connected · Filter {self.filter_setting.currentText()} "
            f"· {current_wavelength}"
        )

    @Slot(int, int)
    def on_cycle_started(self, cycle_number, total_cycles):
        self.current_cycle_number = cycle_number
        self.current_cycle_total = total_cycles
        self.x.clear()
        self.y.clear()
        self._sample_count = 0
        self._power_sum = 0.0
        self._power_min = None
        self._power_max = None
        if self.active_trace is not None:
            self.active_trace.setData([], [])
        self.cycle_progress_label.setText(
            f"Cycle {cycle_number} of {total_cycles} · Acquisition"
        )
        self.cycle_progress.setStyleSheet("")
        if self.mode.currentText() == "Timed":
            self._progress_phase = "acquisition"
            self.cycle_progress.setRange(0, 100)
            self._progress_deadline = time.monotonic() + self.duration.value()
            self.progress_timer.start()
            self.update_progress_display()
        else:
            self.progress_timer.stop()
            self._progress_phase = "acquisition_unbounded"
            self.cycle_progress.setRange(0, 0)
            self.cycle_progress.setFormat("Acquiring…")

    @Slot(str)
    def update_run_status(self, message):
        """Reflect worker phase changes in the compact status and progress area."""
        self.statusBar().showMessage(message)
        cycle = re.search(r"Cycle\s+(\d+)\s*/\s*(\d+)", message, re.IGNORECASE)
        if cycle:
            self.current_cycle_number = int(cycle.group(1))
            self.current_cycle_total = int(cycle.group(2))

        if message.startswith("Irradiating"):
            remaining_match = re.search(r"([\d.]+)\s*s remaining", message)
            if not remaining_match:
                return
            remaining = max(0.0, float(remaining_match.group(1)))
            duration = max(self.irradiation_duration.value(), 0.001)
            self._progress_phase = "irradiation"
            self._progress_deadline = time.monotonic() + remaining
            self.progress_timer.start()
            self.cycle_progress.setRange(0, 100)
            self.cycle_progress.setStyleSheet(
                "QProgressBar::chunk { background-color: #e0a13a; border-radius: 3px; }"
            )
            if self.current_cycle_total > 1:
                self.cycle_progress_label.setText(
                    f"Cycle {self.current_cycle_number} of "
                    f"{self.current_cycle_total} · Irradiation"
                )
            else:
                self.cycle_progress_label.setText("Irradiation")
            self._set_phase_progress(remaining, duration)
        elif "preparing irradiation" in message.lower():
            self.progress_timer.stop()
            self._progress_phase = "preparing_irradiation"
            self.cycle_progress.setStyleSheet("")
            self.cycle_progress.setRange(0, 0)
            self.cycle_progress.setFormat("Preparing irradiation…")
            if self.current_cycle_total > 1:
                self.cycle_progress_label.setText(
                    f"Cycle {self.current_cycle_number} of "
                    f"{self.current_cycle_total} · Preparing"
                )
            else:
                self.cycle_progress_label.setText("Preparing irradiation")
        elif "acquiring" in message.lower():
            self.cycle_progress.setStyleSheet("")
            if self.current_cycle_total > 1:
                self.cycle_progress_label.setText(
                    f"Cycle {self.current_cycle_number} of "
                    f"{self.current_cycle_total} · Acquisition"
                )

    def update_progress_display(self):
        if self._progress_phase not in ("acquisition", "irradiation"):
            return
        remaining = max(0.0, self._progress_deadline - time.monotonic())
        duration = (
            self.duration.value() if self._progress_phase == "acquisition"
            else self.irradiation_duration.value()
        )
        self._set_phase_progress(remaining, max(duration, 0.001))

    def _set_phase_progress(self, remaining, duration):
        progress = max(0, min(100, round(100 * (duration - remaining) / duration)))
        self.cycle_progress.setValue(progress)
        self.cycle_progress.setFormat(f"%p% · {remaining:.1f} s remaining")

    @Slot(str)
    def show_run_reason(self, message):
        self.statusBar().showMessage(message)

    @Slot(str)
    def on_rotation_status(self, message):
        self.arduino_status.setText(message)

    def _trace_palette(self):
        """Return a theme-appropriate palette with clearly separated hues."""
        palettes = {
            "Dark+": ["#55c7a5", "#78a9ff", "#f2b36d", "#d98bd8", "#e6d36f", "#70c6d8", "#f08a8a"],
            "Light+": ["#087f68", "#2864b4", "#b66a12", "#984aa3", "#8a7900", "#147f91", "#bd4545"],
            "Solarized Dark": ["#2aa198", "#268bd2", "#cb4b16", "#d33682", "#b58900", "#6c9fbd", "#859900"],
            "Monokai": ["#a6e22e", "#66d9ef", "#fd971f", "#f92672", "#ae81ff", "#e6db74", "#75d5a5"],
            "Quiet Light": ["#407a52", "#3568a8", "#b36b24", "#9b579f", "#8c7b20", "#26818d", "#b34e4e"],
        }
        return palettes.get(self.theme, palettes["Dark+"])

    def begin_graph_run(self, sample_name, batch_mode):
        """Create fresh live plot items without disturbing completed traces."""
        palette = self._trace_palette()
        color = palette[self.trace_color_index % len(palette)]
        self.active_trace_color_index = self.trace_color_index
        self.trace_color_index += 1
        self.current_sample_name = sample_name
        self.active_batch_run = batch_mode

        # Retire the initial empty placeholders or any prior active items.
        retained_items = {id(trace["plot"]) for trace in self.graph_traces}
        for old_item in (getattr(self, "curve", None), getattr(self, "average_curve_plot", None)):
            if old_item is not None and id(old_item) not in retained_items:
                self._remove_plot_item(old_item)

        self.curve = self.graph.plot(pen=pg.mkPen(color, width=2))
        self.average_curve_plot = self.graph.plot(
            pen=pg.mkPen(color, width=2, style=Qt.PenStyle.DashLine)
        )
        if batch_mode:
            legend_label = self._unique_trace_label(f"{sample_name} — batch mean")
            self.graph_legend.addItem(self.average_curve_plot, legend_label)
        else:
            legend_label = self._unique_trace_label(sample_name)
            self.graph_legend.addItem(self.curve, legend_label)
        self.active_trace_label = legend_label
        self.active_trace = self.curve
        self.active_average_trace = self.average_curve_plot
        self._last_graph_scale = None

    def _unique_trace_label(self, label):
        existing = {trace.get("label", "") for trace in self.graph_traces}
        suffix = 2
        candidate = label
        while candidate in existing:
            candidate = f"{label} ({suffix})"
            suffix += 1
        return candidate

    def _remove_plot_item(self, item):
        if item is None:
            return
        try:
            self.graph_legend.removeItem(item)
        except Exception:
            pass
        self.graph.removeItem(item)

    def request_graph_redraw(self):
        """Schedule at most one graph refresh per display interval."""
        if not self.graph_update_timer.isActive():
            self.graph_update_timer.start()

    def redraw_graph(self, latest_watts=None):
        # Prefer the active run when choosing units; archived traces must not
        # override the live detector's scale.
        reference = latest_watts
        if self.y:
            reference = self.y[-1]
        elif self.average_y:
            finite_average = [
                value for value in self.average_y
                if isinstance(value, (int, float)) and math.isfinite(value)
            ]
            if finite_average:
                reference = finite_average[-1]
        if reference is None:
            for trace in reversed(self.graph_traces):
                if trace["y"]:
                    reference = trace["y"][-1]
                    break
        if reference is None:
            reference = 0.0
        _, unit, scale = format_power(reference)
        self.current_power_unit = unit

        # Re-scale all retained traces together so a new measurement with a
        # different magnitude never leaves older traces in the wrong unit.
        # Completed traces are static. Re-scale them only when the display unit
        # changes; live acquisition must not repeatedly redraw old measurements.
        if scale != self._last_graph_scale:
            for trace in self.graph_traces:
                tx, ty = self._graph_values(trace["x"], trace["y"], scale)
                trace["plot"].setData(tx, ty)
            self._last_graph_scale = scale

        if self.x and self.active_trace is not None:
            gx, gy = self._graph_values(self.x, self.y, scale)
            self.active_trace.setData(gx, gy)
            if self.follow_live.isChecked() and not self.log_scale_enabled.isChecked():
                cutoff = max(0.0, self.x[-1] - self.window.value())
                self.graph.setXRange(
                    cutoff, max(self.window.value(), self.x[-1]), padding=0
                )

        if (self.average_x and self.average_y
                and self.active_average_trace is not None):
            average_points = [
                (x, value) for x, value in zip(self.average_x, self.average_y)
                if isinstance(value, (int, float)) and value == value
            ]
            ax, ay = self._graph_values(
                [point[0] for point in average_points],
                [point[1] for point in average_points], scale
            )
            self.active_average_trace.setData(ax, ay)

        self.update_axis_labels(unit)

    def _graph_values(self, x_values, y_values, scale=1.0):
        """Return a bounded min/max envelope for plotting, retaining raw data elsewhere."""
        log_mode = self.log_scale_enabled.isChecked()
        pairs = []
        for x, y in zip(x_values, y_values):
            try:
                x, y = float(x), float(y) * scale
            except (TypeError, ValueError, OverflowError):
                continue
            if not (math.isfinite(x) and math.isfinite(y)):
                continue
            if log_mode and (x <= 0 or y <= 0):
                continue
            pairs.append((x, y))

        count = len(pairs)
        if count <= self.MAX_GRAPH_POINTS:
            return [p[0] for p in pairs], [p[1] for p in pairs]

        # Keep each bucket's low and high readings in time order. This limits
        # drawing work while preserving narrow peaks and dips in the display.
        bucket_count = max(1, self.MAX_GRAPH_POINTS // 2)
        result = []
        for bucket_index in range(bucket_count):
            start = bucket_index * count // bucket_count
            end = (bucket_index + 1) * count // bucket_count
            bucket = pairs[start:end]
            if not bucket:
                continue
            low_index = min(range(len(bucket)), key=lambda i: bucket[i][1])
            high_index = max(range(len(bucket)), key=lambda i: bucket[i][1])
            for index in sorted({low_index, high_index}):
                result.append(bucket[index])
        return [p[0] for p in result], [p[1] for p in result]

    def set_graph_log_scale(self, enabled):
        """Switch both graph axes between linear and logarithmic scales."""
        plot_item = self.graph.getPlotItem()
        plot_item.setLogMode(x=enabled, y=enabled)
        # The live-follow window is expressed in linear seconds; it is not
        # meaningful in transformed log coordinates, so pause it in log mode.
        self.follow_live.setEnabled(not enabled)
        if enabled:
            self.follow_live.setChecked(False)
            self.box_zoom_button.setChecked(False)
        self._last_graph_scale = None
        self.redraw_graph()
        plot_item.enableAutoRange()
        plot_item.autoRange(padding=0.05)
        self.update_time_axis_unit()
        self.update_axis_labels(self.current_power_unit)

    def set_box_zoom_enabled(self, enabled):
        """Enable drag-to-zoom rectangle selection in the graph."""
        view_box = self.graph.getViewBox()
        if enabled:
            self.follow_live.setChecked(False)
            view_box.setMouseMode(pg.ViewBox.RectMode)
            self.box_zoom_button.setText("Box zoom: ON")
        else:
            view_box.setMouseMode(pg.ViewBox.PanMode)
            self.box_zoom_button.setText("Box zoom")

    def set_graph_cursor_enabled(self, enabled):
        self.cursor_v_line.setVisible(enabled)
        self.cursor_h_line.setVisible(enabled)
        if not enabled:
            self.cursor_readout.setText("t: —    P: —")

    def update_graph_cursor(self, scene_position):
        if not self.cursor_enabled.isChecked():
            return
        view_box = self.graph.getPlotItem().getViewBox()
        if not view_box.sceneBoundingRect().contains(scene_position):
            return
        point = view_box.mapSceneToView(scene_position)
        self.cursor_v_line.setPos(point.x())
        self.cursor_h_line.setPos(point.y())
        if self.log_scale_enabled.isChecked():
            time_value = 10 ** point.x()
            power_value = 10 ** point.y()
            time_value /= 3600.0
            time_unit = "h"
        else:
            time_value, power_value = point.x(), point.y()
            time_unit = "s"
        self.cursor_readout.setText(
            f"t: {time_value:.5g} {time_unit}    "
            f"P: {power_value:.5g} {self.current_power_unit}"
        )

    def prompt_for_sample_name(self):
        """Ask for a sample name before creating output files for a run."""
        sample_name, accepted = QInputDialog.getText(
            self,
            "Sample name",
            "Enter the sample name for this experiment:",
            text=self.last_sample_name
        )
        if not accepted:
            return None
        sample_name = sample_name.strip()
        if not sample_name:
            QMessageBox.warning(
                self, "Sample name required",
                "Please enter a sample name before starting the experiment."
            )
            return None
        return sample_name

    @staticmethod
    def sample_filename_part(sample_name):
        """Convert a sample label into a Windows-safe filename component."""
        safe = re.sub(r'[<>:"/\\\\|?*]+', "_", sample_name.strip())
        safe = re.sub(r"\s+", "_", safe).strip(" ._")
        return safe or "Sample"

    def fit_graph_to_data(self):
        """Show the complete available trace, including older samples."""
        self.box_zoom_button.setChecked(False)
        self.follow_live.setChecked(False)
        self.graph.getPlotItem().enableAutoRange()
        self.graph.getPlotItem().autoRange(padding=0.05)

    def reset_graph_view(self):
        """Return to the latest configured time window and automatic Y scale."""
        self.box_zoom_button.setChecked(False)
        self.follow_live.setChecked(True)
        plot_item = self.graph.getPlotItem()
        plot_item.enableAutoRange(axis=pg.ViewBox.YAxis, enable=True)
        plot_item.enableAutoRange(axis=pg.ViewBox.XAxis, enable=False)
        if self.x:
            right = self.x[-1]
            left = max(0.0, right - self.window.value())
            self.graph.setXRange(left, max(self.window.value(), right), padding=0)
        else:
            self.graph.setXRange(0, self.window.value(), padding=0)
        plot_item.enableAutoRange(axis=pg.ViewBox.YAxis, enable=True)

    def zoom_graph(self, factor):
        """Zoom both axes around the current view centre."""
        self.follow_live.setChecked(False)
        self.graph.getViewBox().scaleBy((factor, factor))

    def on_follow_live_changed(self, enabled):
        if enabled:
            self.reset_graph_view()

    def update_time_axis_unit(self, *_args):
        """Choose a human time unit from the currently visible X range."""
        if self.log_scale_enabled.isChecked():
            changed = self.time_axis.set_display_unit_name("h")
        else:
            x_range = self.graph.getViewBox().viewRange()[0]
            visible_span = abs(x_range[1] - x_range[0])
            changed = self.time_axis.set_display_unit(visible_span)
        if changed:
            self.update_axis_labels(self.current_power_unit)

    def update_axis_labels(self, power_unit):
        # Larger, accent-coloured labels with extra separation from tick labels.
        theme_colors = {
            "Dark+": "#007acc",
            "Light+": "#176b9a",
            "Solarized Dark": "#268bd2",
            "Monokai": "#a6e22e",
            "Quiet Light": "#407a52",
        }
        accent = theme_colors.get(self.theme, "#007acc")
        label_style = {"font-size": "12pt", "color": accent}
        log_mode = getattr(self, "log_scale_enabled", None)
        is_log = bool(log_mode and log_mode.isChecked())
        power_label = (
            f"Optical power ({power_unit}, log₁₀)" if is_log
            else f"Optical power ({power_unit})"
        )
        self.graph.setLabel(
            "left", power_label, units="", siPrefixEnableRanges=(),
            **label_style
        )
        self.graph.setLabel(
            "bottom", f"Elapsed time ({self.time_axis.display_unit})",
            **label_style
        )

    @Slot(list, list)
    def update_average_curve(self, times, values):
        self.average_x = list(times)
        self.average_y = list(values)
        self.request_graph_redraw()

    def stop(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.progress_timer.stop()
            self._progress_phase = "stopping"
            self.cycle_progress.setRange(0, 100)
            self.cycle_progress.setFormat("Stopping…")
            self.statusBar().showMessage("Stopping…")

    @Slot(list)
    def on_samples(self, samples):
        if not samples:
            return
        for watts, _timestamp, _status_code, elapsed in samples:
            self.x.append(elapsed)
            self.y.append(watts)
            self._sample_count += 1
            self._power_sum += watts
            self._power_min = watts if self._power_min is None else min(self._power_min, watts)
            self._power_max = watts if self._power_max is None else max(self._power_max, watts)

        watts = samples[-1][0]
        display_value, unit, scale = format_power(watts)
        self.readout.setText(f"{display_value:.7g}")
        self.readout_unit.setText(unit)
        self.samples.setText(str(self._sample_count))
        self.avg.setText(f"{self._power_sum / self._sample_count * scale:.7g} {unit}")
        self.minimum.setText(f"{self._power_min * scale:.7g} {unit}")
        self.maximum.setText(f"{self._power_max * scale:.7g} {unit}")
        self.request_graph_redraw()

    @Slot()
    def done(self):
        self.graph_update_timer.stop()
        self.progress_timer.stop()
        self._progress_phase = "finished"
        self._progress_deadline = None
        # Freeze only the result appropriate to this run: a single trace for a
        # single measurement, or the batch mean for a batch acquisition.
        if self.active_batch_run:
            self._remove_plot_item(self.active_trace)
            if self.average_x and self.average_y:
                self.graph_traces.append({
                    "plot": self.active_average_trace,
                    "x": list(self.average_x),
                    "y": list(self.average_y),
                    "label": self.active_trace_label,
                    "color_index": self.active_trace_color_index,
                })
            else:
                self._remove_plot_item(self.active_average_trace)
        else:
            self._remove_plot_item(self.active_average_trace)
            if self.x and self.y:
                self.graph_traces.append({
                    "plot": self.active_trace,
                    "x": list(self.x),
                    "y": list(self.y),
                    "label": self.active_trace_label,
                    "color_index": self.active_trace_color_index,
                })
            else:
                self._remove_plot_item(self.active_trace)

        if self.project_path and self.graph_traces:
            latest = self.graph_traces[-1]
            ProjectManager.add_measurement(
                self.project_path, latest["label"], self._project_settings(),
                latest["x"], latest["y"]
            )
            self.project_dirty = False
            self._set_project_title()

        self.active_trace = None
        self.active_average_trace = None
        self.worker = None
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.cycle_progress.setStyleSheet("")
        self.cycle_progress.setRange(0, 100)
        self.cycle_progress.setValue(100)
        self.cycle_progress.setFormat("Finished")
        if self.current_cycle_total > 1:
            self.cycle_progress_label.setText(
                f"{self.current_cycle_number} of {self.current_cycle_total} cycles finished"
            )
        else:
            self.cycle_progress_label.setText("Acquisition finished")
        self._last_graph_scale = None
        self.redraw_graph()

    def clear(self):
        """Clear the comparison history without touching any saved CSV data."""
        for trace in self.graph_traces:
            self._remove_plot_item(trace["plot"])
        self.graph_traces.clear()
        self.x.clear()
        self.y.clear()
        self.average_x.clear()
        self.average_y.clear()
        self._sample_count = 0
        self._power_sum = 0.0
        self._power_min = None
        self._power_max = None
        self._last_graph_scale = None
        running = self.worker is not None and self.worker.isRunning()
        if running:
            # Keep the current run visible and let it continue from a clean slate.
            if self.active_trace is not None:
                self.active_trace.setData([], [])
            if self.active_average_trace is not None:
                self.active_average_trace.setData([], [])
        else:
            self._remove_plot_item(self.active_trace)
            self._remove_plot_item(self.active_average_trace)
            self.active_trace = None
            self.active_average_trace = None
        self.readout.setText("--")
        self.readout_unit.setText("W")
        self.graph.setLabel("left", "Optical power", units="W")
        self.avg.setText("--")
        self.minimum.setText("--")
        self.maximum.setText("--")
        self.samples.setText("0")
        self.cursor_readout.setText("t: —    P: —")
        self.trace_color_index = 0

