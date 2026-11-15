"""End-to-end test: run the integration inside a real Home Assistant instance.

A fake BLE device is injected so no hardware is needed. It checks that the
config flow, the entry setup, the coordinator and all entity platforms work.

Run: .venv/bin/python tests/test_ha_integration.py
"""

from __future__ import annotations

import asyncio
import sys
import unicodedata
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "tests"))

from homeassistant import runner  # noqa: E402
from homeassistant.bootstrap import async_setup_hass  # noqa: E402
from homeassistant.components import bluetooth  # noqa: E402
from homeassistant.config_entries import ConfigEntryState  # noqa: E402
from homeassistant.helpers import device_registry as dr  # noqa: E402

from custom_components.radiacodeplus import protocol  # noqa: E402
from test_protocol_mock import FakeClient  # noqa: E402

CONFIG_DIR = BASE / ".ha-test"
ADDRESS = "8AA1D7A4-D2BA-36DA-24D7-03FFD2ED228C"
SERVICE_UUID = "e63215e5-7003-49d8-96b0-b024798fb901"

EXPECTED = {
    "sensor.lab_rc_103_count_rate": ("10.0", "cps"),
    "sensor.lab_rc_103_dose_rate": ("0.3", "µSv/h"),
    "sensor.lab_rc_103_accumulated_dose": ("10.0", "µSv"),
    "sensor.lab_rc_103_battery": ("95", "%"),
    "sensor.lab_rc_103_device_temperature": ("21.5", "°C"),
    "sensor.lab_rc_103_spectrum_total_counts": ("54", "counts"),
    "binary_sensor.lab_rc_103_alarm_level_1": ("on", ""),
    "binary_sensor.lab_rc_103_alarm_level_2": ("off", ""),
    # Buttons have no state of their own.
    "button.lab_rc_103_reset_accumulated_dose": ("unknown", ""),
    "button.lab_rc_103_reset_spectrum": ("unknown", ""),
}


class FakeBleDevice:
    """Stands in for a bleak BLEDevice discovered by Home Assistant."""

    address = ADDRESS
    name = "RadiaCode-103#RC-103-008574"
    rssi = -60

    @property
    def service_uuids(self) -> list[str]:
        return [SERVICE_UUID]


class FakeAdvertisement(FakeBleDevice):
    """Minimal advertisement passed to the bluetooth discovery flow."""

    connectable = True


async def main() -> None:
    runtime_conf = runner.RuntimeConfig(
        config_dir=str(CONFIG_DIR),
        verbose=False,
        log_rotate_days=None,
        log_file=None,
        log_no_color=True,
        skip_pip=True,
        skip_pip_packages=[],
        recovery_mode=False,
        debug=False,
        open_ui=False,
        safe_mode=False,
    )

    hass = await async_setup_hass(runtime_conf)
    if hass is None:
        print("HA bootstrap failed")
        return 1

    # Mock transport: no hardware, deterministic readings (firmware 4.15).
    protocol.BleakClient = FakeClient
    bluetooth.async_ble_device_from_address = (
        lambda hass, address, connectable=False: FakeBleDevice()
    )

    failures: list[str] = []

    def check(condition: bool, message: str) -> None:
        if condition:
            print(f"OK   {message}")
        else:
            failures.append(message)
            print(f"FAIL {message}")

    # 1. Manual setup through the user step
    result = await hass.config_entries.flow.async_init(
        "radiacodeplus", context={"source": "user"}
    )
    check(result["type"] == "form" and result["step_id"] == "user", "user step shows form")

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"address": ADDRESS, "name": "Lab-RC-103"}
    )
    check(result["type"] == "create_entry", f"manual flow created entry ({result['type']})")

    entry = hass.config_entries.async_entries("radiacodeplus")[0]

    for _ in range(10):
        if entry.state == ConfigEntryState.LOADED:
            break
        await asyncio.sleep(1)
    check(entry.state == ConfigEntryState.LOADED, f"config entry loaded ({entry.state})")

    # 2. Bluetooth discovery must abort for an already configured device
    result = await hass.config_entries.flow.async_init(
        "radiacodeplus", context={"source": "bluetooth"}, data=FakeAdvertisement()
    )
    check(
        result["type"] == "abort" and result["reason"] == "already_configured",
        f"bluetooth discovery aborts for known device ({result['type']}: {result.get('reason')})",
    )

    await asyncio.sleep(3)

    # 3. Entities and their states
    states = {
        state.entity_id: (
            state.state,
            unicodedata.normalize("NFKC", state.attributes.get("unit_of_measurement") or ""),
        )
        for state in hass.states.async_all()
        if state.entity_id.startswith(
            ("sensor.lab_rc_103", "binary_sensor.lab_rc_103", "button.lab_rc_103")
        )
    }
    check(len(states) == len(EXPECTED), f"{len(EXPECTED)} entities created (got {len(states)})")

    for entity_id, (state, unit) in sorted(states.items()):
        print(f"     {entity_id}: {state} unit={unit}")

    for entity_id, (expected_state, expected_unit) in EXPECTED.items():
        actual = states.get(entity_id)
        if actual is None:
            failures.append(f"missing entity {entity_id}")
            continue
        check(
            actual[0] == expected_state
            and actual[1] == unicodedata.normalize("NFKC", expected_unit),
            f"{entity_id} = {expected_state} ({expected_unit})",
        )

    # 4. Options flow: switch the dose unit and check the sensor follows
    result = await hass.config_entries.options.async_init(entry.entry_id)
    check(result["type"] == "form" and result["step_id"] == "init", "options flow shows form")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"poll_interval": 2, "dose_unit": "µR/h"},
    )
    check(result["type"] == "create_entry", f"options saved ({result['type']})")
    print(f"     entry options now: {dict(entry.options)}")
    await asyncio.sleep(8)
    coordinator = hass.data["radiacodeplus"][entry.entry_id]
    print(
        f"     coordinator: interval={coordinator.update_interval} "
        f"last_success={coordinator.last_update_success} dose_unit={coordinator.dose_unit}"
    )
    dose_state = hass.states.get("sensor.lab_rc_103_dose_rate")
    check(
        dose_state is not None
        and unicodedata.normalize("NFKC", dose_state.attributes.get("unit_of_measurement") or "")
        == unicodedata.normalize("NFKC", "µR/h")
        and dose_state.state == "30.0",
        f"dose unit option applied (state={dose_state and dose_state.state})",
    )

    # 5. Device registry
    devices = [
        device
        for device in hass.data[dr.DATA_REGISTRY].async_get_devices(
            connections={("bluetooth", ADDRESS)}
        )
    ]
    check(len(devices) == 1, "one device in the device registry")
    if devices:
        device = devices[0]
        print(f"     device: {device.name} model={device.model} sw={device.sw_version}")

    # 6. Spectrum details
    spectrum_state = hass.states.get("sensor.lab_rc_103_spectrum_total_counts")
    check(
        spectrum_state is not None and spectrum_state.attributes.get("channels") == 3,
        "spectrum attributes expose the channel counts",
    )
    print(f"     spectrum attributes: {spectrum_state.attributes if spectrum_state else None}")

    # 7. Buttons can be pressed
    for entity_id in ("button.lab_rc_103_reset_accumulated_dose", "button.lab_rc_103_reset_spectrum"):
        try:
            await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)
            check(True, f"{entity_id} pressed")
        except Exception as exc:  # noqa: BLE001
            check(False, f"{entity_id} press failed: {exc}")

    await hass.async_stop(force=True)

    if failures:
        print(f"\n{len(failures)} check(s) failed:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("\nAll Home Assistant integration checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
