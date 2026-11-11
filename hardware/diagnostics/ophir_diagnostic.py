
import win32com.client
import traceback
import time

ophir = None

print("=" * 50)
print("OPHIR CENTAURI COMMUNICATION TEST")
print("=" * 50)

try:
    # Connect to Ophir COM Object
    print("\nConnecting to Ophir COM Object...")

    ophir = win32com.client.Dispatch(
        "OphirLMMeasurement.CoLMMeasurement"
    )

    print("COM Object: CONNECTED")

    # Close any previously opened sessions
    ophir.StopAllStreams()
    ophir.CloseAll()

    # Scan USB devices
    print("\nScanning USB devices...")

    devices = ophir.ScanUSB()

    print("Devices found:", len(devices))

    # Inspect each detected device
    for device in devices:

        print("\n--------------------------------")
        print("Device:", device)

        try:
            handle = ophir.OpenUSBDevice(device)
            print("USB communication: SUCCESS")

            # Check sensor channel 0
            sensor = ophir.IsSensorExists(handle, 0)

            print("Channel 0 sensor:", sensor)

            if sensor:
                print("Sensor detected!")

                ranges = ophir.GetRanges(handle, 0)
                print("Available ranges:", ranges)

                print("\nStarting measurement stream...")
                ophir.StartStream(handle, 0)

                for i in range(10):
                    time.sleep(0.2)

                    data = ophir.GetData(handle, 0)

                    if len(data[0]) > 0:
                        print(
                            "Reading:", data[0][-1],
                            "Timestamp:", data[1][-1],
                            "Status:", data[2][-1]
                        )
                    else:
                        print("Waiting for measurement...")

                ophir.StopStream(handle, 0)

            else:
                print("No sensor detected on channel 0.")

        except Exception as error:
            print("Device error:", error)

except Exception:
    traceback.print_exc()

finally:
    if ophir is not None:
        try:
            ophir.StopAllStreams()
            ophir.CloseAll()
        except Exception:
            pass

    print("\nDiagnostic finished.")
    input("Press Enter to exit...")
