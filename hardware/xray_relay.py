"""Serial interface for the separate X-ray controller Arduino.

This mirrors the original VB.NET Com2_Write implementation: raw ASCII
<command,value> frames at 9600 8N1, no line ending, then a 200 ms delay.
It controls generator interface inputs only; it is not a safety interlock.
"""

import time
import serial


class XRayRelayController:
    BAUD_RATE = 9600
    RESET_SETTLE_S = 2.0
    COMMAND_DELAY_S = 0.2  # Original VB.NET Sleep(200) after every Com2_Write.
    VALID_COMMANDS = {"B", "C", "D"}

    def __init__(self, port: str, command_callback=None):
        self.port = str(port).strip()
        if not self.port:
            raise ValueError("No COM port selected for the X-ray controller.")
        self.connection = None
        self.last_command = None
        self.command_callback = command_callback

    @property
    def is_open(self):
        return self.connection is not None and self.connection.is_open

    def open(self):
        if self.is_open:
            return
        self.connection = serial.Serial(
            port=self.port, baudrate=self.BAUD_RATE,
            bytesize=serial.EIGHTBITS, parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE, timeout=1, write_timeout=1,
        )
        # Opening a USB serial port may reset the Arduino. Match the original
        # application's 200 ms settle period after opening.
        time.sleep(0.2)
        self.connection.reset_input_buffer()
        self.connection.reset_output_buffer()
        self.last_command = None

    def send_command(self, command: str, value: int):
        if not self.is_open:
            raise RuntimeError("X-ray controller serial port is not open.")
        command = str(command).upper()
        if command not in self.VALID_COMMANDS or value not in (0, 1):
            raise ValueError(f"Unsupported X-ray command: {command},{value}")
        payload = f"<{command},{value}>".encode("ascii")
        written = self.connection.write(payload)
        self.connection.flush()
        if written != len(payload):
            raise IOError(
                f"Incomplete serial write to {self.port}: {written}/{len(payload)} bytes."
            )
        if self.command_callback is not None:
            self.command_callback(payload.decode("ascii"))
        time.sleep(self.COMMAND_DELAY_S)
        self.last_command = (command, value)

    def set_power(self, enabled: bool):
        if not isinstance(enabled, bool):
            raise ValueError("Power state must be True (ON) or False (OFF).")
        self.send_command("B", 1 if enabled else 0)

    def close(self):
        if self.connection is not None:
            try:
                if self.connection.is_open:
                    self.connection.close()
            finally:
                self.connection = None
                self.last_command = None
