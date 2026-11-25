"""Serial interface for the existing Arduino rotation-controller firmware."""

import time

import serial


class RotationController:
    """Talk to the legacy Arduino using its existing <A,value> protocol."""

    BAUD_RATE = 9600
    COMMAND_DELAY_S = 0.1
    RESET_SETTLE_S = 2.0

    def __init__(self, port: str, command_callback=None):
        self.port = str(port).strip()
        if not self.port:
            raise ValueError("No COM port selected for the rotation controller.")
        self.connection = None
        self.position = "unknown"
        self.command_callback = command_callback

    @property
    def is_open(self):
        return self.connection is not None and self.connection.is_open

    def open(self):
        if self.is_open:
            return
        self.connection = serial.Serial(
            port=self.port,
            baudrate=self.BAUD_RATE,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=1,
            write_timeout=1,
        )
        # Opening a USB serial port can reset an Arduino through DTR.
        time.sleep(self.RESET_SETTLE_S)
        self.connection.reset_input_buffer()
        self.connection.reset_output_buffer()

    def send(self, command: str, value: int):
        if not self.is_open:
            raise RuntimeError("Rotation controller serial port is not open.")
        if command != "A" or value not in (0, 1):
            raise ValueError(f"Unsupported rotation command: {command},{value}")
        payload = f"<{command},{value}>".encode("ascii")
        written = self.connection.write(payload)
        self.connection.flush()
        if written != len(payload):
            raise IOError(
                f"Incomplete serial write to {self.port}: "
                f"{written}/{len(payload)} bytes."
            )
        if self.command_callback is not None:
            self.command_callback(payload.decode("ascii"))
        time.sleep(self.COMMAND_DELAY_S)

    def rotate_to_source(self):
        # Legacy firmware: A,0 selects DIR LOW and executes 400 pulses.
        self.send("A", 0)
        self.position = "source"

    def rotate_to_detector(self):
        # Legacy firmware: A,1 selects DIR HIGH and executes 400 pulses.
        self.send("A", 1)
        self.position = "detector"

    def close(self):
        if self.connection is not None:
            try:
                if self.connection.is_open:
                    self.connection.close()
            finally:
                self.connection = None
