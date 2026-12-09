# PERSIST
### Experimental Measurement and Positioning System

PERSIST is an ongoing project focused on developing a measurement system for experimental investigations involving geometric positioning and optical power measurements.

The system combines a Python-based application with measurement instruments and motorized positioning hardware. The aim is to simplify the setup and execution of measurements, allow controlled positioning of components, and collect measurement data in a consistent format.

The project includes software development, hardware integration and mechanical design, with further development of dedicated electronics planned.

---

## Overview

The current system consists of several interconnected parts:

- **Python application:** Main interface for operating the system and managing measurements.
- **Geometric positioning:** Control of the positioning mechanism used to place and move components during experiments.
- **Measurement instruments:** Integration with optical measurement equipment, including Ophir Centauri and Thorlabs console-based instruments.
- **Data handling:** Recording, organizing and processing measurement data.
- **Hardware:** Motor controllers, electronics and mechanical components used in the experimental setup.

## Software

The application is written in Python.

- Windows 10/11 (current development environment)
- Python 3.11 or later

Python packages required by the application are listed in `requirements.txt`.

Install them using:

```bash
pip install -r requirements.txt
```

The software is organized into separate modules for the user interface, hardware communication and data handling.

## Application Interface

The main window is centered on the live measurement graph, with the current
reading, cycle statistics and experiment controls alongside it. Use **Setup**
to open the configuration window, where acquisition, sensor, data output and
display options are grouped into tabs. Controls that do not apply to the
selected acquisition mode are hidden. For example, cycle count is shown for a
batch run, while the power threshold and stop direction are shown for Limit
mode.

During a timed acquisition, the experiment progress bar shows the completion
percentage and estimated time remaining. During irradiation, it switches to an
amber color and reports irradiation progress and remaining time. Select the
graph's logarithmic X/Y option under **Graph options** to use logarithmic axes;
the elapsed-time axis is labeled in hours in this mode.

The Hardware tab in Setup is hidden by default. To show it, open **Settings →
Preferences** and select **Enable additional hardware connections**. This tab
contains the serial-port selectors and connection controls for the additional
hardware.

```text
PERSIST/
│
├── main.py
├── requirements.txt
├── README.md
│
├── hardware/
│   ├── rotation_controller.py
│   ├── ophir_worker.py
│   └── diagnostics/
│
├── ui/
│   ├── main_window.py
│   ├── preferences.py
│   └── themes.py
│
└── data/
    └── csv_utils.py
```

## Hardware and Instrumentation

The project involves the integration of several hardware components:

- Motorized positioning mechanism controlled through an Arduino-based system.
- Stepper motor and associated driver electronics.
- Ophir Centauri measurement console.
- Thorlabs measurement consoles and associated instrumentation.
- Mechanical components designed for accurate and repeatable geometric positioning.

The exact hardware configuration depends on the experimental setup.

## Current Development Status

PERSIST is currently in the development and testing stage, with initial experimental use beginning.

| Area | Status |
|---|---|
| Python application | Implemented |
| Graphical interface | Implemented |
| Hardware communication | Under development and testing |
| Geometric positioning | Under development and testing |
| Ophir integration | Under development and testing |
| Thorlabs integration | Planned / under development |
| Measurement data handling | Implemented |
| Dedicated PCB | Planned |

## Development Plans

The next development steps include:

- Testing the complete measurement workflow.
- Improving geometric positioning and movement control.
- Expanding compatibility with measurement instruments.
- Improving measurement recording and data processing.
- Developing dedicated electronics and a custom PCB.
- Further refining the mechanical positioning system.

## Repository Structure

```text
PERSIST/
│
├── main.py
├── requirements.txt
├── README.md
│
├── hardware/       # Hardware communication and control
├── ui/             # Graphical interface
├── data/           # Data handling utilities
├── firmware/       # Embedded controller software
├── electronics/    # Schematics and PCB design
├── mechanical/     # CAD models and drawings
└── documentation/  # Technical notes and documentation
```

## Notes

PERSIST is an evolving project, and its software and hardware components are continuously being tested and improved.

