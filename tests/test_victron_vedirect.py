"""Tests for the Victron VE.Direct integration: config flow, options flow, setup."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import patch

import serial
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry
from vedirect_frames import DAMAGED_FRAME, MPPT_FRAME

from custom_components.victron_vedirect.const import (
    CONF_BAUDRATE,
    CONF_DEVICE_KIND,
    CONF_PORT,
    DOMAIN,
    KIND_AUTO,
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


def _entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="HQ2012ABCDE",
        title="Victron MPPT (HQ2012ABCDE)",
        data={CONF_PORT: PORT, CONF_BAUDRATE: 19200, CONF_DEVICE_KIND: KIND_MPPT},
    )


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
