"""Tests for the VE.Direct text parser: a frame counts only when its checksum fits."""

from __future__ import annotations

import pytest
from vedirect_frames import (
    BLANK_LINE_FRAME,
    DAMAGED_FRAME,
    EMPTY_FRAME,
    HEX_MESSAGE,
    MPPT_FIELDS,
    MPPT_FRAME,
    SEPARATOR_FRAMES,
    VICTRON_FAQ_FIELDS,
    VICTRON_FAQ_FRAME,
    with_checksum,
)

from custom_components.victron_vedirect.vedirect import VEDirectParser


def test_a_frame_is_complete_with_its_checksum_byte() -> None:
    """The values are there as soon as the checksum byte arrived, without a checksum field."""
    parser = VEDirectParser()
    parser.feed(MPPT_FRAME)

    assert parser.pop_frame() == MPPT_FIELDS
    assert parser.pop_frame() is None


def test_the_example_frame_from_victrons_faq_passes_the_check() -> None:
    """A frame Victron published, with Victron's own checksum byte, is taken as it is."""
    parser = VEDirectParser()
    parser.feed(VICTRON_FAQ_FRAME)

    assert parser.pop_frame() == VICTRON_FAQ_FIELDS


def test_a_damaged_frame_is_dropped() -> None:
    """A digit changed on the line must not show up as a wrong voltage."""
    parser = VEDirectParser()
    parser.feed(MPPT_FRAME + DAMAGED_FRAME + MPPT_FRAME)

    assert list(parser.frames()) == [MPPT_FIELDS, MPPT_FIELDS]


def test_pop_frame_does_not_return_a_damaged_frame_after_a_good_one() -> None:
    """The reader keeps the values of the newest frame that passed the check."""
    parser = VEDirectParser()
    # The two bytes at the end are the line break that opens the next frame.
    parser.feed(MPPT_FRAME + DAMAGED_FRAME + b"\r\n")

    assert parser.pop_frame() == MPPT_FIELDS


def test_the_next_good_frame_is_accepted_after_a_damaged_one() -> None:
    """One bad frame must not leave the parser stuck or its sum off."""
    parser = VEDirectParser()
    parser.feed(DAMAGED_FRAME + MPPT_FRAME)

    assert list(parser.frames()) == [MPPT_FIELDS]


def test_a_frame_arriving_byte_by_byte_is_parsed() -> None:
    """Serial reads cut frames anywhere; the sum and the state survive the cuts."""
    parser = VEDirectParser()
    for byte in MPPT_FRAME:
        parser.feed(bytes([byte]))

    assert parser.pop_frame() == MPPT_FIELDS


@pytest.mark.parametrize(
    ("frame", "firmware"),
    [(frame, firmware) for _, frame, firmware in SEPARATOR_FRAMES],
    ids=[name for name, _, _ in SEPARATOR_FRAMES],
)
def test_a_separator_as_checksum_byte_does_not_break_the_frame(
    frame: bytes, firmware: str
) -> None:
    """The checksum byte can be any value. Two frames in a row, as on a real line."""
    parser = VEDirectParser()
    parser.feed(frame + frame)

    expected = {**MPPT_FIELDS, "FW": firmware}
    assert list(parser.frames()) == [expected, expected]


def test_a_hex_message_between_frames_is_skipped() -> None:
    """HEX traffic is neither a field of the next frame nor a reason to drop one."""
    parser = VEDirectParser()
    parser.feed(MPPT_FRAME + HEX_MESSAGE + MPPT_FRAME)

    assert list(parser.frames()) == [MPPT_FIELDS, MPPT_FIELDS]


def test_a_hex_message_inside_a_frame_does_not_count_for_the_checksum() -> None:
    """The device computes the text checksum without the HEX message in the middle."""
    parser = VEDirectParser()
    parser.feed(MPPT_FRAME.replace(b"CS\t3", HEX_MESSAGE + b"CS\t3"))

    assert list(parser.frames()) == [MPPT_FIELDS]


def test_a_blank_line_between_fields_is_tolerated() -> None:
    """A stray blank line makes no junk field; the other fields are read as usual."""
    parser = VEDirectParser()
    parser.feed(BLANK_LINE_FRAME)

    assert parser.pop_frame() == MPPT_FIELDS


def test_a_frame_without_fields_does_not_replace_the_last_good_one() -> None:
    """A lone checksum field would otherwise wipe the values the sensors show."""
    parser = VEDirectParser()
    parser.feed(MPPT_FRAME + EMPTY_FRAME)

    assert parser.pop_frame() == MPPT_FIELDS


@pytest.mark.parametrize(
    "endless_field",
    [b"\r\nSER#\t" + b"Z" * 100_000, b"\r\n" + b"L" * 100_000 + b"\t1"],
    ids=["value", "label"],
)
def test_an_endless_field_does_not_grow_the_frame_without_limit(
    endless_field: bytes,
) -> None:
    """A stuck line must not fill the memory, even inside a frame that checks out."""
    parser = VEDirectParser()
    parser.feed(with_checksum(b"\r\nPID\t0xA042" + endless_field))

    frame = parser.pop_frame()
    assert frame is not None
    assert frame["PID"] == "0xA042"
    assert all(len(label) + len(value) < 1_000 for label, value in frame.items())


@pytest.mark.parametrize(
    "garbage",
    [b"x" * 100_001, b"\r\n" + b"y" * 100_000],
    ids=["no line break", "endless label"],
)
def test_a_flood_of_garbage_does_not_poison_later_frames(garbage: bytes) -> None:
    """A wrong baud rate or line noise must leave no junk fields in later frames."""
    parser = VEDirectParser()
    parser.feed(garbage)
    parser.feed(MPPT_FRAME * 3)

    frames = list(parser.frames())
    assert frames, "no frame got through after the garbage"
    assert all(frame == MPPT_FIELDS for frame in frames)
