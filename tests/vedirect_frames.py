"""VE.Direct text frames for the tests, with their checksums worked out by hand.

A text frame ends with ``Checksum<tab><byte>``. All bytes of the frame, from the first
line break up to and including that byte, add up to 0 modulo 256.
"""

from __future__ import annotations

# The fields of one MPPT frame, without the checksum.
_FIELDS = (
    b"\r\nPID\t0xA042\r\nV\t13500\r\nI\t4000\r\nVPV\t17000\r\nPPV\t55\r\n"
    b"CS\t3\r\nERR\t0\r\nSER#\tHQ2012ABCDE"
)

# Complete frame. The bytes before the checksum byte add up to 251 modulo 256, so the
# checksum byte is 256 - 251 = 5.
MPPT_FRAME = _FIELDS + b"\r\nChecksum\t\x05"
MPPT_FIELDS = {
    "PID": "0xA042",
    "V": "13500",
    "I": "4000",
    "VPV": "17000",
    "PPV": "55",
    "CS": "3",
    "ERR": "0",
    "SER#": "HQ2012ABCDE",
}

# The same frame after one digit was damaged on the line: 13.5 V became 13.9 V. The
# checksum byte is still the old one, so the bytes no longer add up to 0 modulo 256.
DAMAGED_FRAME = MPPT_FRAME.replace(b"V\t13500", b"V\t13900")
assert DAMAGED_FRAME != MPPT_FRAME

# The same frame with a blank line between two fields. The two extra bytes are part of
# the sum, which now is 18 modulo 256 before the checksum byte, so that byte is 238.
BLANK_LINE_FRAME = _FIELDS.replace(b"\r\nCS\t3", b"\r\n\r\nCS\t3") + b"\r\nChecksum\t\xee"

# A frame that has nothing but the checksum field. Its checksum byte is 173.
EMPTY_FRAME = b"\r\nChecksum\t\xad"


def with_checksum(fields: bytes) -> bytes:
    """Return ``fields`` closed by a checksum field that makes the sum 0 modulo 256.

    For the frames that are too long to write down by hand.
    """
    body = fields + b"\r\nChecksum\t"
    return body + bytes([-sum(body) % 256])


# The example text frame (a BMV-700) from Victron's VE.Direct protocol FAQ, byte for byte,
# with Victron's own checksum byte 0xd8. The one frame here that was not made up for these
# tests. https://www.victronenergy.com/live/vedirect_protocol:faq
VICTRON_FAQ_FRAME = bytes.fromhex(
    """
    0d 0a 50 49 44 09 30 78  32 30 33 0d 0a 56 09 32
    36 32 30 31 0d 0a 49 09  30 0d 0a 50 09 30 0d 0a
    43 45 09 30 0d 0a 53 4f  43 09 31 30 30 30 0d 0a
    54 54 47 09 2d 31 0d 0a  41 6c 61 72 6d 09 4f 46
    46 0d 0a 52 65 6c 61 79  09 4f 46 46 0d 0a 41 52
    09 30 0d 0a 42 4d 56 09  37 30 30 0d 0a 46 57 09
    30 33 30 37 0d 0a 43 68  65 63 6b 73 75 6d 09 d8
    """
)
VICTRON_FAQ_FIELDS = {
    "PID": "0x203",
    "V": "26201",
    "I": "0",
    "P": "0",
    "CE": "0",
    "SOC": "1000",
    "TTG": "-1",
    "Alarm": "OFF",
    "Relay": "OFF",
    "AR": "0",
    "BMV": "700",
    "FW": "0307",
}

# An asynchronous HEX message: starts with ':' and ends with a line feed. Devices may
# send one at any time, between text frames or between two fields of one.
HEX_MESSAGE = b":7F0ED0000A\n"

# Frames whose checksum byte happens to be a separator itself. The firmware version
# field was picked so that the sum works out to exactly that byte.
# (name, frame, firmware version)
SEPARATOR_FRAMES = (
    ("line feed", _FIELDS + b"\r\nFW\t1.0UZ\r\nChecksum\t\n", "1.0UZ"),
    ("carriage return", _FIELDS + b"\r\nFW\t1.0RZ\r\nChecksum\t\r", "1.0RZ"),
    ("tab", _FIELDS + b"\r\nFW\t1.0VZ\r\nChecksum\t\t", "1.0VZ"),
    ("colon", _FIELDS + b"\r\nFW\t1.UZ\r\nChecksum\t:", "1.UZ"),
)


def mppt_frame(millivolt: int) -> bytes:
    """A complete MPPT frame like ``MPPT_FRAME``, with another battery voltage."""
    return with_checksum(_FIELDS.replace(b"V\t13500", b"V\t%d" % millivolt))


# The data of a battery monitor can come in two blocks with different fields (Victron:
# "Multiple blocks are sent containing different fields"). Which field a real device
# puts into which block is up to the device: these two are made up, so that each one
# feeds a sensor of its own (battery voltage 13.5 V, energy discharged 12.34 kWh); the
# first one also carries the alarm flag (off).
BLOCK_WITH_VOLTAGE = with_checksum(
    b"\r\nPID\t0x203\r\nV\t13500\r\nI\t-1500\r\nSOC\t950\r\nAlarm\tOFF"
)
BLOCK_WITH_ENERGY = with_checksum(b"\r\nH17\t1234\r\nH18\t5678")
