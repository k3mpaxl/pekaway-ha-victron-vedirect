<p align="center">
  <img src="https://raw.githubusercontent.com/k3mpaxl/pekaway-ha-victron-vedirect/main/custom_components/victron_vedirect/brand/icon@2x.png" width="120" alt="Victron VE.Direct">
</p>

# Victron VE.Direct for Home Assistant

**Your solar charger and battery monitor, live in Home Assistant.**

Reads Victron MPPT solar chargers and SmartShunt/BMV battery monitors over the VE.Direct serial port. The device type is detected automatically. One of the [Pekaway VAN PI CORE](https://github.com/k3mpaxl/pekaway-vanpi-homeassistant) integrations.

[![Add to HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=k3mpaxl&repository=pekaway-ha-victron-vedirect&category=integration)

[![Release](https://img.shields.io/github/v/release/k3mpaxl/pekaway-ha-victron-vedirect)](https://github.com/k3mpaxl/pekaway-ha-victron-vedirect/releases)
[![Validate](https://github.com/k3mpaxl/pekaway-ha-victron-vedirect/actions/workflows/validate.yml/badge.svg)](https://github.com/k3mpaxl/pekaway-ha-victron-vedirect/actions/workflows/validate.yml)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-%E2%89%A52024.12-blue)](https://www.home-assistant.io/)

## Features

- **Auto-detection** of the device type (MPPT or SmartShunt/BMV)
- **MPPT sensors** – PV voltage and power, battery voltage and current, charge state, yield (today, yesterday, 30 days, total), MPPT mode
- **SmartShunt/BMV sensors** – state of charge, consumed Ah, time to go, battery voltage and current, energy charged and discharged, discharge statistics
- **Binary sensors** – alarm and relay state
- **Checked data** – every frame is verified by its checksum, a damaged one is dropped instead of showing a wrong value
- **Honest when the device goes quiet** – no valid frame for 30 seconds (cable pulled, device off) and the sensors show *unavailable* instead of old values
- **Configurable poll interval** (default 5 s)
- Set up completely in the UI, no YAML

## Why you need it

| ❌ Without | ✅ With |
| :--- | :--- |
| Charger and battery data only in the Victron app | State of charge, PV power and yield on your dashboard, with history |
| No reaction to the battery state | Automations on the state of charge or an alarm (e.g. switch loads, send a notification) |

## Supported hardware

| Hardware | Notes |
| :--- | :--- |
| Victron MPPT solar chargers with a VE.Direct port | detected by product ID |
| Victron SmartShunt and BMV battery monitors with a VE.Direct port | detected by product ID |
| Connection | VE.Direct-to-USB cable, or the UART of the Pekaway VAN PI CORE board (`dtoverlay=uart4` for the MPPT, `dtoverlay=uart5` for the SmartShunt) |

Needs Home Assistant 2024.12 or newer. The [VAN PI CORE setup guide](https://github.com/k3mpaxl/pekaway-vanpi-homeassistant#2-configtxt-anpassen) explains the `config.txt` for the UART.

## Quick start

1. Click **Add to HACS** above (or HACS → ⋮ → *Custom repositories* → `https://github.com/k3mpaxl/pekaway-ha-victron-vedirect`, category *Integration*), download, restart Home Assistant.
2. **Settings → Devices & Services → Add integration → Victron VE.Direct**.
3. Enter the serial port (e.g. `/dev/ttyUSB0` or `/dev/serial/by-id/…`). The baud rate defaults to 19200 and the device type is detected automatically.

## Good to know

- Use the `/dev/serial/by-id/…` path when you have several USB adapters – it stays the same after a reboot.
- Add one entry per Victron device.
- A frame damaged on the line (noise, a long cable) is dropped. The previous values stay until the next good frame, usually a second later. **Diagnostics** show how many frames passed the check and how many were dropped.
- When no valid frame arrives for 30 seconds (cable pulled, device switched off, wrong port) the sensors turn *unavailable* and the log names the port. They come back with the next valid frame.

## Removal

1. **Settings → Devices & Services** → open the integration → **Delete**.
2. Optionally uninstall it in HACS.

## Credits

Merges and continues the `victron_mppt` and `victron_smartshunt` components of [maxlin1's Pekaway repository](https://github.com/maxlin1/PekawayVANPICORE_homeassistant). Those YAML-configured components are replaced by this UI-configured integration.

## License

MIT – see [LICENSE](./LICENSE).
