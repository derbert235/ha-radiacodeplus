"""Sensor entities for the RadiaCodePlus integration."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .base import RadiaCodeEntity
from .coordinator import RadiaCodeCoordinator, RadiaCodeData
from .const import (
    DOMAIN,
    DOSE_UNIT_UR,
    DOSE_UNIT_UR_TOTAL,
    DOSE_UNIT_USV,
    DOSE_UNIT_USV_TOTAL,
)
from .protocol import SpectrumData

# 1 µR/h = 0.01 µSv/h (the device uses the fixed 100 µR = 1 µSv conversion)
_UFH_TO_USVH = 0.01


@dataclass
class RadiaCodeSensorDescription(SensorEntityDescription):
    """Describe one RadiaCode sensor."""

    key: str = ""


SENSORS: tuple[RadiaCodeSensorDescription, ...] = (
    # Home Assistant has no device class for counts or dose rate, so the unit
    # and the state class carry the semantics here.
    RadiaCodeSensorDescription(
        key="count_rate",
        translation_key="count_rate",
        native_unit_of_measurement="cps",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    RadiaCodeSensorDescription(
        key="dose_rate",
        translation_key="dose_rate",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    RadiaCodeSensorDescription(
        key="accumulated_dose",
        translation_key="accumulated_dose",
        state_class=SensorStateClass.TOTAL,
    ),
    RadiaCodeSensorDescription(
        key="battery",
        translation_key="battery",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    RadiaCodeSensorDescription(
        key="temperature",
        translation_key="temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    RadiaCodeSensorDescription(
        key="spectrum",
        translation_key="spectrum",
        native_unit_of_measurement="counts",
        state_class=SensorStateClass.MEASUREMENT,
    ),
)


class RadiaCodeSensor(RadiaCodeEntity, SensorEntity):
    """One measurement read from the RadiaCode device."""

    def __init__(
        self,
        coordinator: RadiaCodeCoordinator,
        entry: ConfigEntry,
        description: RadiaCodeSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    def _apply_data(self, data: RadiaCodeData) -> None:
        key = self._key

        if key == "count_rate":
            self._attr_native_value = data.count_rate
        elif key == "dose_rate":
            value = data.dose_rate_urh
            if value is not None:
                if self.coordinator.dose_unit == DOSE_UNIT_USV:
                    value *= _UFH_TO_USVH
                self._attr_native_value = round(value, 4)
            else:
                self._attr_native_value = None
            self._attr_native_unit_of_measurement = (
                DOSE_UNIT_USV if self.coordinator.dose_unit == DOSE_UNIT_USV else DOSE_UNIT_UR
            )
        elif key == "accumulated_dose":
            value = data.accumulated_dose_ur
            if value is not None:
                if self.coordinator.dose_unit == DOSE_UNIT_USV:
                    value *= _UFH_TO_USVH
                self._attr_native_value = round(value, 4)
            else:
                self._attr_native_value = None
            self._attr_native_unit_of_measurement = (
                DOSE_UNIT_USV_TOTAL if self.coordinator.dose_unit == DOSE_UNIT_USV else DOSE_UNIT_UR_TOTAL
            )
        elif key == "battery":
            self._attr_native_value = round(data.battery) if data.battery is not None else None
        elif key == "temperature":
            self._attr_native_value = (
                round(data.temperature, 2) if data.temperature is not None else None
            )
        elif key == "spectrum":
            spectrum: SpectrumData | None = data.spectrum
            if spectrum is None:
                self._attr_native_value = None
                self._attr_extra_state_attributes = {}
                return
            self._attr_native_value = spectrum.total_counts
            self._attr_extra_state_attributes = {
                "live_time_seconds": spectrum.live_time,
                "channels": len(spectrum.counts),
                "counts": spectrum.counts,
                "peak_channel": spectrum.peak_channel,
                "peak_energy_keV": round(spectrum.peak_energy_kev, 2),
                "energy_calibration": [spectrum.a0, spectrum.a1, spectrum.a2],
            }


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the RadiaCode sensors."""
    coordinator: RadiaCodeCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        RadiaCodeSensor(coordinator, entry, description) for description in SENSORS
    )
