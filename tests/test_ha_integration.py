"""End-to-end test: run the integration inside a real Home Assistant instance.

A fake BLE device is injected so no hardware is needed. It checks that the
config flow, the entry setup, the coordinator and all entity platforms work.

Run: .venv/bin/python tests/test_ha_integration.py
Against a real device: .venv/bin/python tests/test_ha_integration.py --live
"""

from __future__ import annotations

import asyncio
import re
import shutil
import struct
import sys
import unicodedata
from datetime import timedelta
from pathlib import Path

import yaml

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "tests"))

from homeassistant import runner  # noqa: E402
from homeassistant.bootstrap import async_setup_hass  # noqa: E402
from homeassistant.components import bluetooth  # noqa: E402
from homeassistant.config_entries import ConfigEntryState  # noqa: E402
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.template import Template  # noqa: E402

from custom_components.radiacodeplus import const, protocol  # noqa: E402
from test_protocol_mock import FULL_REGISTERS, FakeClient  # noqa: E402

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
    # Full register set (firmware 4.15 mock) has DEVICE_CTRL = PWR|SOUND,
    # LIGHT off.
    "switch.lab_rc_103_indicator_led": ("off", ""),
}


class FakeClientNoAlarm(FakeClient):
    """Firmware 4.15-style device that reports no alarm threshold registers."""

    def __init__(self, device=None, registers=None, firmware=None, disconnected_callback=None):
        if registers is None:
            alarm_ids = {
                const.VSFR_CR_LEV1_cp10s,
                const.VSFR_CR_LEV2_cp10s,
                const.VSFR_DR_LEV1_uR_h,
                const.VSFR_DR_LEV2_uR_h,
            }
            registers = {k: v for k, v in FULL_REGISTERS.items() if k not in alarm_ids}
        super().__init__(device, registers, firmware, disconnected_callback)


class FakeClientPartialRegisters(FakeClient):
    """Real RC-103 firmware 4.15: CPS + TEMP exist, dose registers are missing.

    Regression test for the sensor-platform crash when dose values are None
    ("unsupported operand type(s) for *: 'NoneType' and 'float'").
    """

    def __init__(self, device=None, registers=None, firmware=None, disconnected_callback=None):
        if registers is None:
            registers = {
                const.VSFR_CPS: 12,
                const.VSFR_TEMP_degC: struct.unpack("<I", struct.pack("<f", 22.4))[0],
            }
        super().__init__(device, registers, firmware, disconnected_callback)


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


def find_real_device(hass) -> object | None:
    """Return the first RadiaCode advertisement Home Assistant has seen."""
    for info in bluetooth.async_discovered_service_info(hass, connectable=True):
        name = (info.name or "").lower()
        if SERVICE_UUID in info.service_uuids or name.startswith("radiacode"):
            return info
    return None


async def main() -> None:
    live = "--live" in sys.argv
    no_alarms = "--no-alarms" in sys.argv
    partial = "--partial-registers" in sys.argv
    if CONFIG_DIR.exists():
        shutil.rmtree(CONFIG_DIR)
    CONFIG_DIR.mkdir(parents=True)
    (CONFIG_DIR / "configuration.yaml").write_text(
        "bluetooth:\n" if live else "default: {}\n", encoding="utf-8"
    )
    target = CONFIG_DIR / "custom_components"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(
        BASE / "custom_components",
        target,
        ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"),
    )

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
    if live:
        advertisement = None
        for _ in range(30):
            advertisement = find_real_device(hass)
            if advertisement is not None:
                break
            await asyncio.sleep(1)
        if advertisement is None:
            print("No RadiaCode device discovered - is it switched on?")
            await hass.async_stop(force=True)
            return 1
        address = advertisement.address
        name = advertisement.name or "RadiaCode"
        print(f"Live device: {name} ({address})")
    else:
        if partial:
            protocol.BleakClient = FakeClientPartialRegisters
        elif no_alarms:
            protocol.BleakClient = FakeClientNoAlarm
        else:
            protocol.BleakClient = FakeClient
        bluetooth.async_ble_device_from_address = (
            lambda hass, address, connectable=False: FakeBleDevice()
        )
        address = ADDRESS
        name = "Lab-RC-103"

    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    prefixes = tuple(
        f"{domain}.{slug}" for domain in ("sensor", "binary_sensor", "button", "switch")
    )

    expected = dict(EXPECTED)
    if no_alarms:
        expected[f"binary_sensor.{slug}_alarm_level_1"] = ("unknown", "")
        expected[f"binary_sensor.{slug}_alarm_level_2"] = ("unknown", "")
    if partial:
        # Device with only CPS + TEMP registers: dose/battery are topped up
        # from DATA_BUF, all ten entities must still be created.  The real
        # RC-103 exposes no DEVICE_CTRL register, so no LED switch either.
        expected.pop(f"switch.{slug}_indicator_led")
        expected[f"sensor.{slug}_count_rate"] = ("12.0", "cps")
        expected[f"sensor.{slug}_dose_rate"] = ("0.3", "µSv/h")
        expected[f"sensor.{slug}_accumulated_dose"] = ("1.08", "µSv")
        expected[f"sensor.{slug}_device_temperature"] = ("22.4", "°C")
        expected[f"binary_sensor.{slug}_alarm_level_1"] = ("unknown", "")
        expected[f"binary_sensor.{slug}_alarm_level_2"] = ("unknown", "")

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
        result["flow_id"],
        {"address": address, "name": name, "poll_interval": 15},
    )
    check(result["type"] == "create_entry", f"manual flow created entry ({result['type']})")

    entry = hass.config_entries.async_entries("radiacodeplus")[0]
    check(
        entry.data.get("poll_interval") == 15,
        f"poll interval from the setup form stored ({entry.data.get('poll_interval')})",
    )

    for _ in range(10):
        if entry.state == ConfigEntryState.LOADED:
            break
        await asyncio.sleep(1)
    check(entry.state == ConfigEntryState.LOADED, f"config entry loaded ({entry.state})")

    # 2. Bluetooth discovery must abort for an already configured device
    result = await hass.config_entries.flow.async_init(
        "radiacodeplus",
        context={"source": "bluetooth"},
        data=advertisement if live else FakeAdvertisement(),
    )
    check(
        result["type"] == "abort" and result["reason"] == "already_configured",
        f"bluetooth discovery aborts for known device ({result['type']}: {result.get('reason')})",
    )

    # 2b. Same detector discovered under a rotated BLE address: the existing
    # entry is updated instead of creating a duplicate (BLE allows only one
    # connection per device, duplicates fight over it). Tested with an entry
    # created through bluetooth discovery (the advertised device name).
    first_address = "CCDD3344-5566-7788-9900-AABBCCDDEEFF"
    rotated_address = "11AA22BB-CCDD-4455-6677-889900112233"
    first = type(
        "FirstAdvertisement", (FakeAdvertisement,), {"address": first_address}
    )
    result = await hass.config_entries.flow.async_init(
        "radiacodeplus", context={"source": "bluetooth"}, data=first()
    )
    check(result["type"] == "form" and result["step_id"] == "confirm", "confirm step for discovered device")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    check(result["type"] == "create_entry", "discovered device created via bluetooth flow")

    rotated = type(
        "RotatedAdvertisement",
        (FakeAdvertisement,),
        {"address": rotated_address},
    )
    result = await hass.config_entries.flow.async_init(
        "radiacodeplus",
        context={"source": "bluetooth"},
        data=rotated(),
    )
    check(
        result["type"] == "abort" and result["reason"] == "already_configured",
        "rotated-address discovery deduplicates by device name",
    )
    entries = hass.config_entries.async_entries("radiacodeplus")
    check(len(entries) == 2, f"no duplicate entry from rotated address ({len(entries)} entries)")
    second = next(e for e in entries if e.data.get("name") != name)
    check(
        second.data.get("address") == rotated_address,
        f"entry address updated to the new address ({second.data.get('address')})",
    )

    await asyncio.sleep(3)

    # 3. Entities and their states
    states = {
        state.entity_id: (
            state.state,
            unicodedata.normalize("NFKC", state.attributes.get("unit_of_measurement") or ""),
        )
        for state in hass.states.async_all()
        if state.entity_id.startswith(prefixes)
    }
    check(len(states) >= 10, f"{len(states)} entities created")

    for entity_id, (state, unit) in sorted(states.items()):
        print(f"     {entity_id}: {state} unit={unit}")

    for entity_id, (expected_state, expected_unit) in (expected if not live else {}).items():
        actual = states.get(entity_id)
        if actual is None:
            failures.append(f"missing entity {entity_id}")
            continue
        check(
            actual[0] == expected_state
            and actual[1] == unicodedata.normalize("NFKC", expected_unit),
            f"{entity_id} = {expected_state} ({expected_unit})",
        )

    # 4. Poll interval from the setup form is used by the coordinator
    coordinator = hass.data["radiacodeplus"][entry.entry_id]
    check(
        coordinator.update_interval == timedelta(seconds=15),
        f"poll interval applied ({coordinator.update_interval})",
    )

    # 5. Options flow: switch the dose unit and check the sensor follows
    result = await hass.config_entries.options.async_init(entry.entry_id)
    check(result["type"] == "form" and result["step_id"] == "init", "options flow shows form")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"poll_interval": 2, "dose_unit": "µR/h"},
    )
    check(result["type"] == "create_entry", f"options saved ({result['type']})")
    print(f"     entry options now: {dict(entry.options)}")
    await coordinator.async_request_refresh()
    await asyncio.sleep(2)
    print(
        f"     coordinator: interval={coordinator.update_interval} "
        f"last_success={coordinator.last_update_success} dose_unit={coordinator.dose_unit}"
    )
    if not live and not partial:
        dose_state = hass.states.get(f"sensor.{slug}_dose_rate")
        check(
            dose_state is not None
            and unicodedata.normalize("NFKC", dose_state.attributes.get("unit_of_measurement") or "")
            == unicodedata.normalize("NFKC", "µR/h")
            and dose_state.state == "30.0",
            f"dose unit option applied (state={dose_state and dose_state.state})",
        )

    # 6. Device registry
    devices = [
        device
        for device in hass.data[dr.DATA_REGISTRY].async_get_devices(
            connections={("bluetooth", address)}
        )
    ]
    check(len(devices) == 1, "one device in the device registry")
    if devices:
        device = devices[0]
        print(f"     device: {device.name} model={device.model} sw={device.sw_version}")

    # 7. Spectrum details
    spectrum_state = hass.states.get(f"sensor.{slug}_spectrum_total_counts")
    check(
        spectrum_state is not None and "channels" in spectrum_state.attributes,
        "spectrum attributes expose the channel counts",
    )
    check(
        "device_online" in spectrum_state.attributes,
        "entities expose the connection status (device_online)",
    )
    print(f"     spectrum attributes: {spectrum_state.attributes if spectrum_state else None}")

    # 8. The example dashboards render as real Home Assistant templates
    dashboard = yaml.safe_load(
        (BASE / "examples" / "led_display.yaml").read_text(encoding="utf-8")
    )
    markdown_cards = [
        card
        for section in dashboard["sections"]
        for card in section["cards"]
        if card.get("type") == "markdown"
    ]
    check(bool(markdown_cards), "LCD dashboard has markdown cards")
    for card in markdown_cards:
        content = card["content"].replace("treppe_radiacode_103_rc_103_008574", slug)
        try:
            rendered = Template(content, hass).async_render()
        except Exception as exc:  # noqa: BLE001
            check(False, f"markdown card failed to render: {exc}")
            continue
        if "range(7, -1, -1)" in content or "range(8)" in content:
            rows = [
                line for line in rendered.splitlines()
                if line and set(line) <= set("🟩🟨🟧🟥🟦")
            ]
            check(
                len(rows) == 8 and all(len(line) == 16 for line in rows),
                f"spectrum matrix renders 8 x 16 pixels ({len(rows)} rows)",
            )
        elif "device_name" in content:
            check("Name:" in rendered, "identity card shows the device name")
            if not live:
                check("12345678-ABCDEF00" in rendered, "identity card shows the serial number")
                check("4.15" in rendered, "identity card shows the firmware version")
        elif "format(cps)" in content:
            check("CPS" in rendered, "LCD panel shows the CPS label")
            check("🔋" in rendered, "LCD panel shows the battery indicator")
            check("⬛" in rendered or "🟩" in rendered, "LCD panel draws a pixel battery bar")
            check("±" in rendered, "LCD panel shows the ± uncertainty")
            check("°C" in rendered, "LCD panel shows the temperature")

    # 9. Buttons can be pressed
    for entity_id in (
        f"button.{slug}_reset_accumulated_dose",
        f"button.{slug}_reset_spectrum",
    ):
        try:
            await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)
            check(True, f"{entity_id} pressed")
        except Exception as exc:  # noqa: BLE001
            check(False, f"{entity_id} press failed: {exc}")

    if not live and not partial:
        # 9. Indicator LED switch: service calls drive the coordinator
        switch_entity_id = f"switch.{slug}_indicator_led"
        check(
            f"switch.{slug}_indicator_led" in states,
            "indicator LED switch exists (firmware exposes DEVICE_CTRL)",
        )
        switch_state = hass.states.get(switch_entity_id)
        check(
            switch_state is not None and switch_state.state == "off",
            f"indicator LED initially off ({switch_state and switch_state.state})",
        )
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": switch_entity_id}, blocking=True
        )
        switch_state = hass.states.get(switch_entity_id)
        check(
            switch_state is not None and switch_state.state == "on",
            f"indicator LED turned on ({switch_state and switch_state.state})",
        )
        check(
            coordinator.data is not None
            and (coordinator.data.device_ctrl or 0) & 8 == 8,
            f"coordinator cache holds the LIGHT bit ({coordinator.data and coordinator.data.device_ctrl:#b})",
        )
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": switch_entity_id}, blocking=True
        )
        switch_state = hass.states.get(switch_entity_id)
        check(
            switch_state is not None and switch_state.state == "off",
            f"indicator LED turned off ({switch_state and switch_state.state})",
        )

    if not live:
        # 10. The poll interval backs off after repeated communication
        # failures: 2 s * 2^3 = 16 s (the doubling is capped at 2^3 and the
        # result at MAX_BACKOFF_INTERVAL).  Drive one refresh directly through
        # the coordinator against a device that just dropped out of range
        # (async_request_refresh is debounced and would race periodic polls).
        coordinator._consecutive_failures = 5
        coordinator._client._client.simulate_disconnect()
        await coordinator._async_refresh(log_failures=False)
        check(
            coordinator.update_interval == timedelta(seconds=16),
            f"poll interval backed off after repeated failures ({coordinator.update_interval})",
        )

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
