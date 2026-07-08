#!/usr/bin/env python3
"""
Read temperature from a Maxim/Dallas DS18B20 1-Wire digital thermometer
and report it in degrees Fahrenheit.

Requires the Linux kernel 1-Wire drivers (w1-gpio + w1-therm), which expose
each sensor as /sys/bus/w1/devices/28-xxxxxxxxxxxx/w1_slave. On a Raspberry Pi:

    sudo modprobe w1-gpio
    sudo modprobe w1-therm
    # or add "dtoverlay=w1-gpio" to /boot/config.txt and reboot

This script does not trust the driver's precomputed "t=" value blindly; it
re-derives the temperature from the raw scratchpad bytes and independently
verifies the scratchpad CRC8, per the DS18B20 datasheet:
  - Family code 0x28 identifies a DS18B20 on the bus.
  - The 9-byte scratchpad is: [Temp LSB, Temp MSB, TH, TL, Config,
    Reserved, Reserved, Reserved, CRC].
  - Temp LSB/MSB form a signed 16-bit value; at the default 12-bit
    resolution each LSB step is 0.0625 degrees C.
  - The CRC byte is a CRC-8/MAXIM (poly x^8 + x^5 + x^4 + 1) over the
    first 8 scratchpad bytes.
"""

import argparse
import glob
import sys

W1_DEVICES_PATH = "/sys/bus/w1/devices"
FAMILY_CODE_PREFIX = "28-"


def _crc8_maxim(data: bytes) -> int:
    """CRC-8/MAXIM (Dallas/Maxim 1-Wire) checksum, per DS18B20 appendix."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x01:
                crc = (crc >> 1) ^ 0x8C
            else:
                crc >>= 1
    return crc


def find_sensors():
    """Return device IDs (e.g. '28-000123456789') for all DS18B20s found."""
    paths = glob.glob(f"{W1_DEVICES_PATH}/{FAMILY_CODE_PREFIX}*")
    return sorted(p.rsplit("/", 1)[-1] for p in paths)


def read_scratchpad(sensor_id: str) -> bytes:
    """Read and return the raw 9-byte scratchpad for the given sensor."""
    path = f"{W1_DEVICES_PATH}/{sensor_id}/w1_slave"
    with open(path, "r") as f:
        lines = f.read().split("\n")

    hex_bytes = lines[0].split(" ")[:9]
    if len(hex_bytes) != 9:
        raise ValueError(f"Malformed scratchpad read for {sensor_id}: {lines[0]!r}")
    return bytes(int(b, 16) for b in hex_bytes)


def celsius_from_scratchpad(scratchpad: bytes) -> float:
    """Decode Celsius temperature from the raw scratchpad, verifying CRC8."""
    payload, crc_byte = scratchpad[:8], scratchpad[8]
    if _crc8_maxim(payload) != crc_byte:
        raise ValueError("Scratchpad CRC check failed")

    temp_lsb, temp_msb, _th, _tl, config = scratchpad[0:5]

    resolution = 9 + ((config >> 5) & 0x03)  # R1:R0 live in config bits 6:5

    raw = (temp_msb << 8) | temp_lsb
    # At reduced resolution, the low-order bits are undefined per the
    # datasheet and must be cleared before scaling.
    undefined_bits = 12 - resolution
    if undefined_bits:
        raw &= ~((1 << undefined_bits) - 1) & 0xFFFF

    if raw & 0x8000:  # sign bit set -> negative temperature
        raw -= 0x10000

    return raw * 0.0625


def celsius_to_fahrenheit(celsius: float) -> float:
    return celsius * 9.0 / 5.0 + 32.0


def read_temp_f(sensor_id: str = None) -> float:
    """
    Read the current temperature in degrees Fahrenheit from a DS18B20.

    If sensor_id is None, the first detected sensor is used.
    Raises FileNotFoundError if no sensor is found, ValueError on a CRC
    mismatch or malformed read.
    """
    if sensor_id is None:
        sensors = find_sensors()
        if not sensors:
            raise FileNotFoundError(
                "No DS18B20 sensors found under "
                f"{W1_DEVICES_PATH}. Is the w1-gpio/w1-therm driver loaded?"
            )
        sensor_id = sensors[0]

    scratchpad = read_scratchpad(sensor_id)
    celsius = celsius_from_scratchpad(scratchpad)
    return celsius_to_fahrenheit(celsius)


def main():
    parser = argparse.ArgumentParser(description="Read DS18B20 temperature in Fahrenheit.")
    parser.add_argument(
        "-s", "--sensor",
        help="Sensor device ID (e.g. 28-000123456789). Defaults to the first sensor found.",
    )
    parser.add_argument(
        "--list", action="store_true",
        help="List detected DS18B20 sensor IDs and exit.",
    )
    args = parser.parse_args()

    if args.list:
        sensors = find_sensors()
        if not sensors:
            print("No DS18B20 sensors found.", file=sys.stderr)
            return 1
        for sensor_id in sensors:
            print(sensor_id)
        return 0

    try:
        fahrenheit = read_temp_f(args.sensor)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"{fahrenheit:.2f}°F")
    return 0


if __name__ == "__main__":
    sys.exit(main())
