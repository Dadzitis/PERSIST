from pathlib import Path
from datetime import datetime
import csv


def make_unique_csv_path(requested_path):
    """Return a CSV path that does not overwrite an existing measurement."""
    path = Path(requested_path).expanduser()

    if path.suffix.lower() != ".csv":
        path = path.with_suffix(".csv")

    if not path.exists():
        return path

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = path.with_name(f"{path.stem}_{timestamp}{path.suffix}")
    counter = 1

    while candidate.exists():
        candidate = path.with_name(
            f"{path.stem}_{timestamp}_{counter:03d}{path.suffix}"
        )
        counter += 1

    return candidate


def prepare_csv_file(path):
    """Create a new CSV and its header, failing early if it is not writable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["computer_time", "elapsed_s", "power_W"])
        file.flush()


def format_power(watts):
    """Choose a readable power unit for a value stored internally in watts."""
    magnitude = abs(watts)
    if magnitude >= 1:
        return watts, "W", 1.0
    if magnitude >= 1e-3:
        return watts * 1e3, "mW", 1e3
    if magnitude >= 1e-6:
        return watts * 1e6, "\N{MICRO SIGN}W", 1e6
    if magnitude >= 1e-9:
        return watts * 1e9, "nW", 1e9
    return watts * 1e12, "pW", 1e12


def interpolate_cycle(samples, grid):
    """Interpolate one cycle onto a shared elapsed-time grid."""
    if len(samples) < 2:
        return None
    times = [item[0] for item in samples]
    values = [item[1] for item in samples]
    result = []
    j = 0
    for target in grid:
        if target < times[0] or target > times[-1]:
            result.append(float("nan"))
            continue
        while j < len(times) - 2 and times[j + 1] < target:
            j += 1
        t0, t1 = times[j], times[j + 1]
        v0, v1 = values[j], values[j + 1]
        if t1 <= t0:
            result.append(v0)
        else:
            fraction = (target - t0) / (t1 - t0)
            result.append(v0 + fraction * (v1 - v0))
    return result
