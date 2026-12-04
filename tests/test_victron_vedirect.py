"""Tests for the Victron VE.Direct integration: config flow, options flow, setup."""

from __future__ import annotations

import asyncio
import queue
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from unittest.mock import patch

import pytest
import serial
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_SCAN_INTERVAL, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant.common import MockConfigEntry
from vedirect_frames import (
    BLOCK_WITH_ENERGY,
    BLOCK_WITH_VOLTAGE,
    DAMAGED_FRAME,
    MPPT_FRAME,
    mppt_frame,
)

from custom_components.victron_vedirect.config_flow import _probe_serial
from custom_components.victron_vedirect.const import (
    CONF_BAUDRATE,
    CONF_DEVICE_KIND,
    CONF_PORT,
    DOMAIN,
    KIND_AUTO,
    KIND_BMV,
    KIND_MPPT,
)
from custom_components.victron_vedirect.coordinator import VEDirectCoordinator
from custom_components.victron_vedirect.diagnostics import (
    async_get_config_entry_diagnostics,
)

PORT = "/dev/ttyUSB1"
FRAME = {"PID": "0xA042", "SER#": "HQ2012ABCDE"}


class FakeSerial:
    """A VE.Direct port that delivers its data once and then stays quiet."""

    data = MPPT_FRAME

    def __init__(self, *args: object, **kwargs: object) -> None:
        self._pending = self.data
        self.closed = False

    def read(self, size: int = 1) -> bytes:
        if self._pending:
            data, self._pending = self._pending, b""
            return data
        time.sleep(0.05)  # behave like a read timeout
        return b""

    def close(self) -> None:
        self.closed = True


class DamagedFrameSerial(FakeSerial):
    """A good frame, one damaged on the line (13.5 V became 13.9 V), a good frame."""

    data = MPPT_FRAME + DAMAGED_FRAME + MPPT_FRAME


async def _wait_for_the_reader(coordinator: VEDirectCoordinator) -> None:
    """Wait until the reader task has parsed the first frame the port delivered."""
    for _ in range(40):
        await asyncio.sleep(0.05)
        if coordinator._latest:  # noqa: SLF001
            return


def _entry(kind: str = KIND_MPPT) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="HQ2012ABCDE",
        title="Victron MPPT (HQ2012ABCDE)",
        data={CONF_PORT: PORT, CONF_BAUDRATE: 19200, CONF_DEVICE_KIND: kind},
    )


class HandFedPort:
    """A VE.Direct port the test feeds by hand while the reader task is running."""

    def __init__(self) -> None:
        self._incoming: queue.SimpleQueue[bytes] = queue.SimpleQueue()
        self.closed = False

    def send(self, data: bytes) -> None:
        """Deliver ``data`` with the next read."""
        self._incoming.put(data)

    def read(self, size: int = 1) -> bytes:
        try:
            return self._incoming.get(timeout=0.05)  # a read that times out
        except queue.Empty:
            return b""

    def close(self) -> None:
        self.closed = True


class Clock:
    """The clock of the coordinator, in seconds, moved by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def port() -> Iterator[HandFedPort]:
    """The serial port the integration under test opens."""
    hand_fed = HandFedPort()
    with patch(
        "custom_components.victron_vedirect.coordinator.serial.Serial",
        return_value=hand_fed,
    ):
        yield hand_fed


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """Replace the clock of the coordinator by one the test moves by hand."""
    hand_moved = Clock()
    monkeypatch.setattr(
        "custom_components.victron_vedirect.coordinator.monotonic", hand_moved
    )
    return hand_moved


@asynccontextmanager
async def _running(
    hass: HomeAssistant, kind: str = KIND_MPPT
) -> AsyncIterator[VEDirectCoordinator]:
    """Set the integration up, hand out its coordinator, unload it at the end."""
    entry = _entry(kind)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    try:
        yield entry.runtime_data.coordinator
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def _wait_until(condition: Callable[[], bool], what: str) -> None:
    for _ in range(100):
        if condition():
            return
        await asyncio.sleep(0.05)
    pytest.fail(f"gave up waiting for {what}")


async def _wait_for_frames(
    coordinator: VEDirectCoordinator, ok: int = 0, dropped: int = 0
) -> None:
    """Wait until the reader has taken in this many frames in total."""
    await _wait_until(
        lambda: coordinator.frames_ok >= ok and coordinator.frames_dropped >= dropped,
        f"{ok} good and {dropped} dropped frames",
    )


async def _update(hass: HomeAssistant, coordinator: VEDirectCoordinator) -> list[str]:
    """Let the coordinator poll once and return the states of all sensors."""
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    return [state.state for state in hass.states.async_all("sensor")]


def _binary_sensor_states(hass: HomeAssistant) -> list[str]:
    return [state.state for state in hass.states.async_all("binary_sensor")]


async def test_user_flow_detects_the_device(hass: HomeAssistant) -> None:
    """The first frame tells MPPT from SmartShunt."""
    with patch(
        "custom_components.victron_vedirect.config_flow._probe_serial",
        return_value=FRAME,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_PORT: PORT, CONF_BAUDRATE: 19200, CONF_DEVICE_KIND: KIND_AUTO},
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DEVICE_KIND] == KIND_MPPT
    assert result["title"] == "Victron MPPT (HQ2012ABCDE)"


async def test_user_flow_reports_errors(hass: HomeAssistant) -> None:
    """Serial errors and silent ports are shown as form errors."""
    user_input = {CONF_PORT: PORT, CONF_BAUDRATE: 19200, CONF_DEVICE_KIND: KIND_AUTO}
    cases = (
        ({"side_effect": serial.SerialException("busy")}, "cannot_connect"),
        ({"return_value": {}}, "no_frame"),
    )
    for patch_args, error in cases:
        with patch(
            "custom_components.victron_vedirect.config_flow._probe_serial",
            **patch_args,
        ):
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": "user"}
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], user_input
            )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": error}


@pytest.mark.parametrize(
    "reads",
    [
        (BLOCK_WITH_ENERGY, BLOCK_WITH_VOLTAGE),
        (BLOCK_WITH_VOLTAGE + BLOCK_WITH_ENERGY,),
        (BLOCK_WITH_ENERGY + BLOCK_WITH_VOLTAGE,),
    ],
    ids=["PID last, in two reads", "PID first, in one read", "PID last, in one read"],
)
async def test_probe_puts_the_blocks_together(
    hass: HomeAssistant, port: HandFedPort, reads: tuple[bytes, ...]
) -> None:
    """The first block may not carry the PID: detection must not stop at that block."""
    for read in reads:
        port.send(read)

    heard = await hass.async_add_executor_job(_probe_serial, PORT, 19200, 2.0)

    assert heard.get("PID") == "0x203"  # which names the device
    assert heard.get("H17") == "1234"  # and the other block is not lost


async def test_probe_does_not_wait_longer_than_needed(
    hass: HomeAssistant, port: HandFedPort
) -> None:
    """Once a block has named the device the probe is done, not at the time limit."""
    port.send(BLOCK_WITH_VOLTAGE)

    async with asyncio.timeout(3):
        heard = await hass.async_add_executor_job(_probe_serial, PORT, 19200, 8.0)

    assert heard.get("PID") == "0x203"


async def test_probe_returns_what_it_heard_when_no_block_names_the_device(
    hass: HomeAssistant, port: HandFedPort
) -> None:
    """Whoever picks the device type by hand needs no PID: the probe gives up politely."""
    port.send(BLOCK_WITH_ENERGY)

    heard = await hass.async_add_executor_job(_probe_serial, PORT, 19200, 0.3)

    assert heard == {"H17": "1234", "H18": "5678"}


async def test_probe_of_a_silent_port_returns_nothing(
    hass: HomeAssistant, port: HandFedPort
) -> None:
    """A port that says nothing within the time limit gives an empty answer."""
    heard = await hass.async_add_executor_job(_probe_serial, PORT, 19200, 0.3)

    assert heard == {}


async def test_options_flow_saves_scan_interval(hass: HomeAssistant) -> None:
    """The options dialog opens and stores the scan interval."""
    entry = _entry()
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 10}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CONF_SCAN_INTERVAL: 10}


async def test_setup_reads_a_frame_and_unloads(hass: HomeAssistant) -> None:
    """The reader task picks up the frame; sensors show it; unload stops the reader."""
    entry = _entry()
    entry.add_to_hass(hass)

    with patch("custom_components.victron_vedirect.coordinator.serial.Serial", FakeSerial):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED

        coordinator = entry.runtime_data.coordinator
        await _wait_for_the_reader(coordinator)
        await coordinator.async_refresh()
        await hass.async_block_till_done()

        assert entry.runtime_data.kind == KIND_MPPT
        states = {s.entity_id: s.state for s in hass.states.async_all("sensor")}
        assert states, "no sensors created"
        assert "13.5" in states.values()  # battery voltage, mV -> V

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_a_damaged_frame_never_reaches_the_sensors(hass: HomeAssistant) -> None:
    """A frame with a wrong checksum arrives between good ones: its voltage never shows."""
    entry = _entry()
    entry.add_to_hass(hass)

    with patch(
        "custom_components.victron_vedirect.coordinator.serial.Serial",
        DamagedFrameSerial,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = entry.runtime_data.coordinator
        await _wait_for_the_reader(coordinator)
        await coordinator.async_refresh()
        await hass.async_block_till_done()

        values = [s.state for s in hass.states.async_all("sensor")]
        assert "13.5" in values  # battery voltage of the good frame
        assert "13.9" not in values  # the damaged digit

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_diagnostics_count_good_and_dropped_frames(hass: HomeAssistant) -> None:
    """Diagnostics show how many frames passed the check and how many were dropped."""
    entry = _entry()
    entry.add_to_hass(hass)

    with patch(
        "custom_components.victron_vedirect.coordinator.serial.Serial",
        DamagedFrameSerial,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await _wait_for_the_reader(entry.runtime_data.coordinator)

        diagnostics = await async_get_config_entry_diagnostics(hass, entry)

        assert diagnostics["coordinator"]["frames_ok"] == 2
        assert diagnostics["coordinator"]["frames_dropped"] == 1

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_sensors_turn_unavailable_when_no_valid_frame_arrives(
    hass: HomeAssistant, port: HandFedPort, clock: Clock
) -> None:
    """A device that goes quiet (cable pulled, device off) stops showing old values."""
    async with _running(hass) as coordinator:
        port.send(MPPT_FRAME)
        await _wait_for_frames(coordinator, ok=1)
        assert "13.5" in await _update(hass, coordinator)

        clock.advance(29)  # a short gap is normal
        assert "13.5" in await _update(hass, coordinator)

        clock.advance(2)  # 31 seconds without a valid frame
        assert set(await _update(hass, coordinator)) == {STATE_UNAVAILABLE}


async def test_sensors_return_with_the_next_valid_frame(
    hass: HomeAssistant, port: HandFedPort, clock: Clock
) -> None:
    """When the device talks again, the sensors show its new values at once."""
    async with _running(hass) as coordinator:
        port.send(MPPT_FRAME)
        await _wait_for_frames(coordinator, ok=1)
        await _update(hass, coordinator)
        clock.advance(31)
        assert set(await _update(hass, coordinator)) == {STATE_UNAVAILABLE}

        port.send(mppt_frame(13600))
        await _wait_for_frames(coordinator, ok=2)

        assert "13.6" in await _update(hass, coordinator)


async def test_binary_sensors_turn_unavailable_too(
    hass: HomeAssistant, port: HandFedPort, clock: Clock
) -> None:
    """The alarm and relay flags follow the same rule as the sensors."""
    async with _running(hass, KIND_BMV) as coordinator:
        port.send(BLOCK_WITH_VOLTAGE)
        await _wait_for_frames(coordinator, ok=1)
        await _update(hass, coordinator)
        assert "off" in _binary_sensor_states(hass)  # the alarm flag

        clock.advance(31)
        await _update(hass, coordinator)

        assert set(_binary_sensor_states(hass)) == {STATE_UNAVAILABLE}


async def test_the_newest_value_wins(hass: HomeAssistant, port: HandFedPort) -> None:
    """While the device talks, a sensor shows the latest value, not the first one."""
    async with _running(hass) as coordinator:
        port.send(mppt_frame(13500))
        await _wait_for_frames(coordinator, ok=1)
        port.send(mppt_frame(13600))
        await _wait_for_frames(coordinator, ok=2)

        states = await _update(hass, coordinator)

        assert "13.6" in states
        assert "13.5" not in states


async def test_damaged_frames_are_no_sign_of_life(
    hass: HomeAssistant, port: HandFedPort, clock: Clock
) -> None:
    """Noise on the line is not data: only frames that pass the checksum count."""
    async with _running(hass) as coordinator:
        port.send(MPPT_FRAME)
        await _wait_for_frames(coordinator, ok=1)
        await _update(hass, coordinator)

        clock.advance(31)
        port.send(DAMAGED_FRAME)
        await _wait_for_frames(coordinator, ok=1, dropped=1)

        assert set(await _update(hass, coordinator)) == {STATE_UNAVAILABLE}


async def test_a_port_that_stays_silent_is_reported_with_its_name(
    hass: HomeAssistant, port: HandFedPort, clock: Clock
) -> None:
    """No valid frame since the start counts as silence too, and the log names the port."""
    async with _running(hass) as coordinator:
        clock.advance(29)
        await _update(hass, coordinator)
        assert coordinator.last_update_success  # still within the first 30 seconds

        clock.advance(2)
        await _update(hass, coordinator)

        assert not coordinator.last_update_success
        assert isinstance(coordinator.last_exception, UpdateFailed)
        assert PORT in str(coordinator.last_exception)


@pytest.mark.parametrize(
    "reads",
    [
        (BLOCK_WITH_VOLTAGE + BLOCK_WITH_ENERGY,),
        (BLOCK_WITH_VOLTAGE, BLOCK_WITH_ENERGY),
    ],
    ids=["in one read", "in two reads"],
)
async def test_blocks_with_different_fields_add_up(
    hass: HomeAssistant, port: HandFedPort, reads: tuple[bytes, ...]
) -> None:
    """The second block must not make the fields of the first one unavailable."""
    async with _running(hass, KIND_BMV) as coordinator:
        for read in reads:
            port.send(read)
        await _wait_for_frames(coordinator, ok=2)

        states = await _update(hass, coordinator)

        assert "13.5" in states  # battery voltage, from the first block
        assert "12.34" in states  # energy discharged, from the second one


async def test_a_value_that_does_not_come_again_is_not_shown_as_current(
    hass: HomeAssistant, port: HandFedPort, clock: Clock
) -> None:
    """After a silence only what was heard again is shown, not what is 30 s old."""
    async with _running(hass, KIND_BMV) as coordinator:
        port.send(BLOCK_WITH_VOLTAGE + BLOCK_WITH_ENERGY)
        await _wait_for_frames(coordinator, ok=2)
        states = await _update(hass, coordinator)
        assert "13.5" in states
        assert "12.34" in states

        clock.advance(31)
        assert set(await _update(hass, coordinator)) == {STATE_UNAVAILABLE}

        port.send(BLOCK_WITH_VOLTAGE)  # the block with the energy stays away
        await _wait_for_frames(coordinator, ok=3)
        states = await _update(hass, coordinator)

        assert "13.5" in states  # the voltage is back
        assert "12.34" not in states  # the energy was last heard of 31 seconds ago
