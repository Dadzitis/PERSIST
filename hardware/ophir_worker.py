import sys
import csv
import time
import traceback
from pathlib import Path
from datetime import datetime

from PySide6.QtCore import QThread, Signal

from data.csv_utils import format_power, interpolate_cycle, prepare_csv_file
from hardware.rotation_controller import RotationController

if sys.platform == "win32":
    import pythoncom
    import win32com.client
else:
    pythoncom = None
    win32com = None


class OphirWorker(QThread):
    samples = Signal(list)
    cycle_started = Signal(int, int)
    status = Signal(str)
    error = Signal(str)
    reason = Signal(str)
    wavelength_options = Signal(list, str)
    average_curve = Signal(list, list)
    rotation_status = Signal(str)

    def __init__(
        self, filename, mode, duration, threshold_mw, direction,
        filter_setting, wavelength_setting, batch_enabled=False,
        cycle_count=1, average_step_ms=1.0, output_directory=None,
        base_name="measurement", rotation_port="COM3", irradiation_duration=5.0,
        xray_controller=None, xray_enabled=False, xray_inhibit=False,
        rotation_log_callback=None
    ):
        super().__init__()
        self.filename = filename
        self.mode = mode
        self.duration = duration
        self.threshold_w = threshold_mw / 1000.0
        self.direction = direction
        self.filter_setting = filter_setting
        self.wavelength_setting = wavelength_setting
        self.batch_enabled = batch_enabled
        self.cycle_count = cycle_count
        self.average_step_ms = average_step_ms
        self.output_directory = Path(output_directory) if output_directory else Path(self.filename).parent
        self.base_name = base_name
        self.rotation_port = rotation_port
        self.irradiation_duration = max(0.0, float(irradiation_duration))
        self.xray_controller = xray_controller
        self.xray_enabled = bool(xray_enabled)
        self.xray_inhibit = bool(xray_inhibit)
        self.rotation_log_callback = rotation_log_callback
        self.stop_requested = False

    def stop(self):
        self.stop_requested = True

    @staticmethod
    def read_index_and_options(result, setting_name):
        if not isinstance(result, (tuple, list)) or len(result) < 2:
            raise RuntimeError(
                f"Unexpected {setting_name} response from Ophir: {result!r}"
            )
        current_index = int(result[0])
        options = [str(option).strip() for option in result[1]]
        return current_index, options

    @staticmethod
    def normalize_option(option):
        return (
            str(option).upper()
            .replace("FILTER", "")
            .replace(" ", "")
            .replace("NM", "")
            .strip()
        )

    def run(self):
        if sys.platform != "win32":
            self.error.emit(
                "Ophir acquisition is not available on this operating system.\n\n"
                "PERSIST can run its GUI on Linux, but the current Ophir "
                "LMMeasurement COM interface requires Windows and the "
                "Ophir COM/StarLab components. Use a Windows PC for "
                "Ophir measurements."
            )
            self.status.emit("Ophir unavailable on this platform")
            return
        ophir = None
        handle = None
        started = False
        initialized = False
        rotation = None
        count = 0
        limit_hit = False
        try:
            pythoncom.CoInitialize()
            initialized = True
            self.status.emit("Connecting to Ophir COM Object...")
            ophir = win32com.client.Dispatch("OphirLMMeasurement.CoLMMeasurement")
            ophir.StopAllStreams()
            ophir.CloseAll()

            self.status.emit("Scanning USB devices...")
            devices = ophir.ScanUSB()
            if not devices:
                raise RuntimeError("No Ophir USB device found.")

            device = devices[0]
            self.status.emit(f"Opening device {device}...")
            handle = ophir.OpenUSBDevice(device)
            if not ophir.IsSensorExists(handle, 0):
                raise RuntimeError(
                    f"Device {device} found, but no sensor is detected on channel 0."
                )

            # Configure the photodiode filter before streaming.
            filter_index, filter_options = self.read_index_and_options(
                ophir.GetFilter(handle, 0), "GetFilter"
            )
            filter_map = {
                self.normalize_option(option): index
                for index, option in enumerate(filter_options)
            }
            target_filter = filter_map.get(self.normalize_option(self.filter_setting))
            if target_filter is None:
                raise RuntimeError(
                    f"Filter {self.filter_setting} is not among the sensor options: "
                    f"{filter_options}"
                )
            if filter_index != target_filter:
                ophir.SetFilter(handle, 0, target_filter)

            verified_filter, verified_filter_options = self.read_index_and_options(
                ophir.GetFilter(handle, 0), "GetFilter verification"
            )
            if verified_filter != target_filter:
                raise RuntimeError(
                    f"Filter verification failed. Requested {self.filter_setting}; "
                    f"sensor returned index {verified_filter} "
                    f"({verified_filter_options})."
                )

            # Read the wavelength choices actually exposed by this sensor.
            wavelength_index, wavelength_options = self.read_index_and_options(
                ophir.GetWavelengths(handle, 0), "GetWavelengths"
            )
            if not wavelength_options:
                raise RuntimeError("The sensor returned no wavelength options.")

            if wavelength_index < 0 or wavelength_index >= len(wavelength_options):
                raise RuntimeError(
                    f"Sensor returned invalid current wavelength index "
                    f"{wavelength_index}; options: {wavelength_options}"
                )

            current_wavelength = wavelength_options[wavelength_index]

            # First run can leave the instrument's current wavelength unchanged.
            # After options are loaded into the GUI, a user can select one for
            # subsequent acquisitions.
            if self.wavelength_setting != "Use current sensor setting":
                requested = self.normalize_option(self.wavelength_setting)
                wavelength_map = {
                    self.normalize_option(option): index
                    for index, option in enumerate(wavelength_options)
                }
                if requested not in wavelength_map:
                    raise RuntimeError(
                        f"Selected wavelength {self.wavelength_setting!r} is not "
                        f"available. Sensor options: {wavelength_options}"
                    )

                target_wavelength = wavelength_map[requested]
                if wavelength_index != target_wavelength:
                    ophir.SetWavelength(handle, 0, target_wavelength)

                verified_wavelength, _ = self.read_index_and_options(
                    ophir.GetWavelengths(handle, 0),
                    "GetWavelengths verification"
                )
                if verified_wavelength != target_wavelength:
                    raise RuntimeError(
                        f"Wavelength verification failed. Requested "
                        f"{self.wavelength_setting}; sensor index is "
                        f"{verified_wavelength}."
                    )
                current_wavelength = wavelength_options[target_wavelength]

            self.wavelength_options.emit(
                wavelength_options, str(current_wavelength)
            )

            ranges = ophir.GetRanges(handle, 0)
            self.status.emit(
                f"Connected: {device} | Filter: {self.filter_setting} | "
                f"Wavelength: {current_wavelength} | Ranges: {ranges}"
            )

            # Open the legacy Arduino controller only after Ophir has been
            # successfully configured. Its firmware has no acknowledgement
            # response, so status confirms serial writes, not physical motion.
            self.rotation_status.emit(
                f"Rotation controller: Connecting on {self.rotation_port}…"
            )
            rotation = RotationController(self.rotation_port, command_callback=self.rotation_log_callback)
            rotation.open()
            if self.xray_enabled:
                if self.xray_controller is None or not self.xray_controller.is_open:
                    raise RuntimeError("X-ray controller is enabled for this run, but its separate COM connection is not open.")
                # Match the original VB.NET sequence: enable INP1 before the
                # first irradiation cycle, followed by its additional 100 ms pause.
                self.xray_controller.send_command("B", 1)
                time.sleep(0.1)
            self.rotation_status.emit(
                f"Rotation controller: Serial connected · {self.rotation_port} · 9600 baud"
            )

            # The GUI pre-creates the CSV with an exclusive-create check.
            # Append mode preserves its header and avoids overwriting data.
            cycle_total = self.cycle_count if self.batch_enabled else 1
            all_cycles = []
            cycle_grid = None
            average_path = self.output_directory / "averaged_measurement.csv"

            for cycle_number in range(1, cycle_total + 1):
                if self.stop_requested:
                    break

                if self.batch_enabled:
                    cycle_path = self.output_directory / f"{self.base_name}_{cycle_number}.csv"
                else:
                    cycle_path = Path(self.filename)

                self.status.emit(
                    f"Cycle {cycle_number}/{cycle_total} — preparing irradiation"
                    if self.batch_enabled else "Preparing irradiation"
                )
                self.rotation_status.emit(
                    f"Rotation controller: Moving to source position · cycle {cycle_number}"
                )
                rotation.rotate_to_source()
                if self.xray_enabled:
                    self.xray_controller.send_command("C", 1)
                    if self.xray_inhibit:
                        self.xray_controller.send_command("D", 0)

                irradiation_t0 = time.monotonic()
                while (time.monotonic() - irradiation_t0 < self.irradiation_duration
                       and not self.stop_requested):
                    remaining = self.irradiation_duration - (time.monotonic() - irradiation_t0)
                    self.status.emit(
                        f"Irradiating · {max(0.0, remaining):.1f} s remaining"
                    )
                    time.sleep(min(0.05, max(0.0, remaining)))

                if self.stop_requested:
                    break

                self.rotation_status.emit(
                    "Rotation controller: Moving to detector position"
                )
                rotation.rotate_to_detector()
                if self.xray_enabled:
                    if self.xray_inhibit:
                        self.xray_controller.send_command("D", 1)
                    else:
                        self.xray_controller.send_command("C", 0)
                self.rotation_status.emit(
                    f"Rotation controller: Detector position commanded · {self.rotation_port}"
                )

                self.status.emit(
                    f"Cycle {cycle_number}/{cycle_total} — acquiring"
                    if self.batch_enabled else "Acquiring"
                )
                self.cycle_started.emit(cycle_number, cycle_total)

                # Start a fresh optical stream only after the sample is facing
                # the detector, so irradiation-phase readings cannot leak into
                # the measurement data. Each batch cycle gets its own stream.
                ophir.StartStream(handle, 0)
                started = True

                cycle_samples = []
                cycle_t0 = time.monotonic()
                with open(cycle_path, "x" if self.batch_enabled else "a",
                          newline="", encoding="utf-8") as file:
                    writer = csv.writer(file)
                    if self.batch_enabled:
                        writer.writerow(["computer_time", "elapsed_s", "power_W"])
                    file.flush()

                    while not self.stop_requested:
                        time.sleep(0.05)
                        batch = ophir.GetData(handle, 0)
                        values = batch[0] if len(batch) > 0 else []
                        timestamps = batch[1] if len(batch) > 1 else []
                        statuses = batch[2] if len(batch) > 2 else []

                        display_batch = []
                        for i, raw in enumerate(values):
                            watts = float(raw)
                            ophir_timestamp = (
                                float(timestamps[i]) if i < len(timestamps)
                                else float("nan")
                            )
                            status_code = (
                                int(statuses[i]) if i < len(statuses) else -1
                            )
                            elapsed = time.monotonic() - cycle_t0
                            computer_time = datetime.now().astimezone().isoformat(
                                timespec="milliseconds"
                            )
                            writer.writerow([
                                computer_time, f"{elapsed:.6f}", f"{watts:.12g}"
                            ])
                            cycle_samples.append((elapsed, watts))
                            display_batch.append(
                                (watts, ophir_timestamp, status_code, elapsed)
                            )
                            if self.mode == "Threshold":
                                crossed = (
                                    watts >= self.threshold_w
                                    if self.direction == "Above"
                                    else watts <= self.threshold_w
                                )
                                if crossed:
                                    limit_hit = True
                                    break

                        # Keep the GUI event queue bounded under high-rate
                        # acquisition while CSV writing still retains every sample.
                        if display_batch:
                            self.samples.emit(display_batch)

                        if values:
                            file.flush()

                        elapsed = time.monotonic() - cycle_t0
                        if self.mode == "Timed" and elapsed >= self.duration:
                            break
                        if self.mode == "Threshold" and limit_hit:
                            break

                if started and handle is not None:
                    ophir.StopStream(handle, 0)
                    started = False

                if self.stop_requested:
                    break

                if self.batch_enabled and len(cycle_samples) >= 2:
                    all_cycles.append(cycle_samples)
                    # Use a common time grid, based on the requested resolution.
                    max_end = min(cycle[-1][0] for cycle in all_cycles)
                    step = max(self.average_step_ms / 1000.0, 0.0001)
                    number = int(max_end / step) + 1
                    cycle_grid = [i * step for i in range(number)]
                    aligned = [
                        interpolate_cycle(cycle, cycle_grid)
                        for cycle in all_cycles
                    ]
                    means, stds, counts = [], [], []
                    for column in zip(*aligned):
                        valid = [v for v in column if v == v]
                        counts.append(len(valid))
                        if valid:
                            mean = sum(valid) / len(valid)
                            variance = (
                                sum((v - mean) ** 2 for v in valid) /
                                (len(valid) - 1)
                                if len(valid) > 1 else 0.0
                            )
                            means.append(mean)
                            stds.append(variance ** 0.5)
                        else:
                            means.append(float("nan"))
                            stds.append(float("nan"))

                    with open(average_path, "w", newline="", encoding="utf-8") as avg_file:
                        writer = csv.writer(avg_file)
                        writer.writerow([
                            "elapsed_s", "average_power_W",
                            "standard_deviation_W", "cycles"
                        ])
                        for row in zip(cycle_grid, means, stds, counts):
                            writer.writerow([
                                f"{row[0]:.6f}", f"{row[1]:.12g}",
                                f"{row[2]:.12g}", row[3]
                            ])

                    self.average_curve.emit(cycle_grid, means)
                    self.status.emit(
                        f"Cycle {cycle_number}/{cycle_total} complete — "
                        f"average updated ({len(all_cycles)} cycles)"
                    )

            if self.batch_enabled:
                self.reason.emit(
                    f"Batch finished: {len(all_cycles)} completed cycles. "
                    f"Average: {average_path}"
                )
            else:
                if limit_hit:
                    limit_value, limit_unit, _ = format_power(self.threshold_w)
                    self.reason.emit(
                        f"Power limit reached: {self.direction.lower()} "
                        f"{limit_value:.6g} {limit_unit}. "
                        f"{len(cycle_samples)} samples saved."
                    )
                else:
                    self.reason.emit(
                        f"Measurement finished. {len(cycle_samples)} samples saved."
                    )

        except PermissionError as exc:
            self.error.emit(
                "Windows denied access to the CSV file while acquiring.\n\n"
                "The file may have been opened in Excel or another program, "
                "or its folder may no longer be writable. Close the CSV and "
                "try again, or choose a different filename/folder.\n\n"
                f"File: {self.filename}\nDetails: {exc}"
            )
        except Exception as exc:
            self.error.emit(f"{exc}\n\n{traceback.format_exc()}")
        finally:
            # Mirror the original VB.NET end-of-run reset. This is a software
            # command sequence, not confirmation of physical relay state.
            if self.xray_enabled and self.xray_controller is not None and self.xray_controller.is_open:
                for index, (command, value) in enumerate((("B", 0), ("C", 0), ("D", 0))):
                    try:
                        self.xray_controller.send_command(command, value)
                    except Exception as xray_exc:
                        self.rotation_status.emit(
                            f"X-ray controller: cleanup command {command},{value} failed — {xray_exc}"
                        )
                    if index < 2:
                        time.sleep(0.1)  # Original VB.NET pauses between cleanup writes.
            # If Stop was pressed during irradiation, return the sample to its
            # detector-facing home position before releasing the serial port.
            if rotation is not None:
                try:
                    if rotation.is_open and rotation.position == "source":
                        self.rotation_status.emit(
                            "Rotation controller: Returning to detector position…"
                        )
                        rotation.rotate_to_detector()
                except Exception as rotation_exc:
                    self.rotation_status.emit(
                        f"Rotation controller: Return-to-detector failed — {rotation_exc}"
                    )
                try:
                    rotation.close()
                except Exception:
                    pass
            if ophir is not None:
                try:
                    if started and handle is not None:
                        ophir.StopStream(handle, 0)
                except Exception:
                    pass
                try:
                    ophir.StopAllStreams()
                    ophir.CloseAll()
                except Exception:
                    pass
            if initialized and pythoncom is not None:
                pythoncom.CoUninitialize()
            self.rotation_status.emit("Rotation controller: Disconnected")
            self.status.emit("Idle")
