"""Minimal VE.Direct protocol parser.

The parser is stateful — feed it bytes with ``feed`` and read completed
frames from ``pop_frame``. No asyncio, no serial, no HA imports here —
so it is trivial to unit-test.

A text frame is a run of fields, each ``\\r\\n<label>\\t<value>``. The last field is
``Checksum``, whose value is one raw byte. The device picks that byte so that all bytes
of the frame — from the first line break up to and including the checksum byte — add up
to 0 modulo 256. A frame is only handed out when its bytes do. A damaged frame is
dropped and counted, so a flipped digit never shows up as a wrong measurement.

The checksum byte can have any value, also a line break, a tab or ``:``. So the parser
reads the stream byte by byte and does not split it into lines.

HEX messages start with ``:`` and end with a line feed. A device can send one at any
time, also between two fields of a text frame. They are skipped and are not part of the
text checksum.
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Iterable

_LOGGER = logging.getLogger(__name__)

_CHECKSUM_LABEL = b"Checksum"

# Longest label or value that is kept. A real field has a few characters. The limit only
# keeps a stream of garbage (wrong baud rate, floating line) from growing the buffers.
_MAX_FIELD_LENGTH = 256

_CR = 0x0D
_LF = 0x0A
_TAB = 0x09
_COLON = 0x3A

# Parser states.
_BETWEEN_FIELDS = 0  # waiting for the line feed that opens the next label
_LABEL = 1  # reading a label, up to the tab
_VALUE = 2  # reading a value, up to the line feed
_CHECKSUM = 3  # the next byte is the checksum byte
_HEX = 4  # inside a HEX message, up to its line feed


class VEDirectParser:
    """Incremental parser for VE.Direct text frames."""

    def __init__(self) -> None:
        """Initialize a new parser."""
        self._state = _BETWEEN_FIELDS
        self._state_before_hex = _BETWEEN_FIELDS
        self._sum = 0  # bytes of the current frame added up, modulo 256
        self._label = bytearray()
        self._value = bytearray()
        self._fields: dict[str, str] = {}
        self._frames: deque[dict[str, str]] = deque(maxlen=8)
        #: Frames that passed the checksum, since the parser was created.
        self.frames_ok = 0
        #: Frames dropped because their bytes did not add up to the checksum.
        self.frames_dropped = 0

    def feed(self, chunk: bytes | bytearray) -> None:
        """Feed raw bytes into the parser."""
        for byte in chunk:
            self._feed_byte(byte)

    def _feed_byte(self, byte: int) -> None:
        if self._state == _HEX:
            if byte == _LF:
                self._state = self._state_before_hex
            return
        if byte == _COLON and self._state != _CHECKSUM:
            # A HEX message. It is no part of the text frame, so not of its sum either.
            self._state_before_hex = self._state
            self._state = _HEX
            return

        self._sum = (self._sum + byte) & 0xFF

        if self._state == _BETWEEN_FIELDS:
            if byte == _LF:
                self._state = _LABEL
        elif self._state == _LABEL:
            if byte == _TAB:
                if self._label == _CHECKSUM_LABEL:
                    self._state = _CHECKSUM
                else:
                    self._state = _VALUE
            elif byte == _LF:
                # A label never contains a line break: start over.
                self._label.clear()
            elif byte != _CR:
                _append(self._label, byte)
        elif self._state == _VALUE:
            if byte == _LF:
                self._end_field()
            elif byte != _CR:
                _append(self._value, byte)
        else:  # _CHECKSUM
            self._end_frame()

    def _end_field(self) -> None:
        label = self._label.decode("utf-8", errors="ignore")
        if label:
            self._fields[label] = self._value.decode("utf-8", errors="ignore")
        self._label.clear()
        self._value.clear()
        self._state = _LABEL

    def _end_frame(self) -> None:
        if self._sum == 0 and self._fields:
            self._frames.append(self._fields)
            self.frames_ok += 1
        else:
            self.frames_dropped += 1
            _LOGGER.debug("Dropped a VE.Direct frame: its checksum does not match")
        self._fields = {}
        self._label.clear()
        self._value.clear()
        self._sum = 0
        self._state = _BETWEEN_FIELDS

    def pop_frame(self) -> dict[str, str] | None:
        """Return the most recent complete frame, or None."""
        if not self._frames:
            return None
        # Keep only the latest frame — older ones are stale.
        latest = self._frames[-1]
        self._frames.clear()
        return latest

    def frames(self) -> Iterable[dict[str, str]]:
        """Drain and return all pending frames (rarely needed)."""
        while self._frames:
            yield self._frames.popleft()


def _append(buffer: bytearray, byte: int) -> None:
    if len(buffer) < _MAX_FIELD_LENGTH:
        buffer.append(byte)
