"""Lutron climate platform."""

from collections.abc import Mapping
from typing import Any, override

from pylutron import HVAC, Lutron

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    ClimateServiceArgument,
    HVACAction,
    HVACMode,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import LutronConfigEntry
from .entity import LutronDevice

# Maps Lutron operating mode names (as parsed by pylutron) onto HA HVAC modes.
# Lutron "AUTO" is an auto changeover mode with separate heat/cool setpoints,
# which matches HA's HEAT_COOL semantics.
_LUTRON_TO_HA_HVAC_MODE = {
    "OFF": HVACMode.OFF,
    "HEAT": HVACMode.HEAT,
    "COOL": HVACMode.COOL,
    "AUTO": HVACMode.HEAT_COOL,
    "EMERGENCY_HEAT": HVACMode.HEAT,
    "FAN": HVACMode.FAN_ONLY,
    "DRY": HVACMode.DRY,
}

# Maps Lutron call status names onto HA HVAC actions.
_LUTRON_TO_HA_ACTION = {
    "HEATS1": HVACAction.HEATING,
    "HEATS1S2": HVACAction.HEATING,
    "HEATS1S2S3": HVACAction.HEATING,
    "HEATS3": HVACAction.HEATING,
    "EMGHEAT": HVACAction.HEATING,
    "COOLS1": HVACAction.COOLING,
    "COOLS1S2": HVACAction.COOLING,
    "DRY": HVACAction.DRYING,
    "OFF": HVACAction.OFF,
    "OFFLASTHEAT": HVACAction.IDLE,
    "OFFLASTCOOL": HVACAction.IDLE,
}

_LUTRON_TO_UNIT = {
    "F": UnitOfTemperature.FAHRENHEIT,
    "C": UnitOfTemperature.CELSIUS,
}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LutronConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Lutron climate platform.

    Adds HVAC controllers (thermostats) from the Main Repeater associated with
    the config_entry as climate entities.
    """
    entry_data = config_entry.runtime_data
    async_add_entities(
        [
            LutronClimate(
                hass, area_name, device, entry_data.client, config_entry.entry_id
            )
            for area_name, device in entry_data.climates
        ],
        True,
    )


class LutronClimate(LutronDevice, ClimateEntity):
    """Representation of a Lutron HVAC controller (thermostat)."""

    _attr_name = None
    _attr_should_poll = False
    _lutron_device: HVAC
    # Reverse mapping of the advertised HA modes back to Lutron mode names
    _hva_mode_to_lutron: dict[HVACMode, str]
    # Whether the single-temperature target follows the current mode (device
    # supports separate HEAT and COOL modes) or is fixed to one setpoint.
    _dynamic_target_temperature: bool
    _heat_setpoint_only: bool

    def __init__(
        self,
        hass: HomeAssistant,
        area_name: str,
        lutron_device: HVAC,
        controller: Lutron,
        config_entry_id: str,
    ) -> None:
        """Initialize the climate entity."""
        super().__init__(
            hass, area_name, lutron_device, controller, config_entry_id
        )

        # Initialize state attributes so the first state write never reads
        # unset values before the controller has pushed anything.
        self._attr_hvac_mode: HVACMode | None = None
        self._attr_hvac_action: HVACAction | None = None
        self._attr_fan_mode: str | None = None
        self._attr_native_current_temperature: float | None = None
        self._attr_native_target_temperature: float | None = None
        self._attr_native_target_temperature_high: float | None = None
        self._attr_native_target_temperature_low: float | None = None

        self._attr_native_temperature_unit = _LUTRON_TO_UNIT.get(
            lutron_device.temp_units, UnitOfTemperature.FAHRENHEIT
        )

        modes: list[HVACMode] = []
        reverse: dict[HVACMode, str] = {}
        for lutron_mode in lutron_device.avail_operating_modes:
            ha_mode = _LUTRON_TO_HA_HVAC_MODE.get(lutron_mode)
            if ha_mode is None or ha_mode in reverse:
                continue
            modes.append(ha_mode)
            reverse[ha_mode] = lutron_mode
        self._attr_hvac_modes = modes
        self._hva_mode_to_lutron = reverse

        fan_modes = [
            mode.lower() for mode in lutron_device.avail_fan_modes if mode
        ]
        self._attr_fan_modes = fan_modes or None

        supported = ClimateEntityFeature(0)
        ha_modes = set(modes)
        temperature_modes = ha_modes & {
            HVACMode.HEAT,
            HVACMode.COOL,
            HVACMode.HEAT_COOL,
        }
        if temperature_modes:
            if (
                HVACMode.HEAT_COOL in ha_modes
                or {HVACMode.HEAT, HVACMode.COOL} <= ha_modes
            ):
                supported |= ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
            else:
                supported |= ClimateEntityFeature.TARGET_TEMPERATURE
        if fan_modes:
            supported |= ClimateEntityFeature.FAN_MODE
        self._attr_supported_features = supported

        if HVACMode.HEAT in ha_modes and HVACMode.COOL in ha_modes:
            self._dynamic_target_temperature = True
            self._heat_setpoint_only = False
        elif HVACMode.HEAT in ha_modes:
            self._dynamic_target_temperature = False
            self._heat_setpoint_only = True
        else:
            self._dynamic_target_temperature = False
            self._heat_setpoint_only = False

        min_temp, max_temp = self._parse_temp_limits(lutron_device)
        if min_temp is not None and max_temp is not None:
            self._attr_min_temp = min_temp
            self._attr_max_temp = max_temp

    @property
    @override
    def unique_id(self) -> str:
        """Return a unique ID.

        Falls back to the Lutron integration ID when the controller database
        does not provide a UUID for the HVAC device.
        """
        device_uuid = (
            self._lutron_device.uuid
            or self._lutron_device.legacy_uuid
            or str(self._lutron_device.id)
        )
        return f"{self._controller.guid}_{device_uuid}"

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return the state attributes."""
        return {
            "lutron_integration_id": self._lutron_device.id,
            "eco_mode": self._lutron_device.last_eco_mode(),
            "eco_offset": self._lutron_device.last_eco_offset(),
            "emergency_heat_available": (
                self._lutron_device.last_emergency_heat_available()
            ),
            "schedule_status": self._lutron_device.last_sch_stat(),
            "sensor_status": self._lutron_device.last_sensor_status(),
            "system_mode": self._lutron_device.last_system_mode(),
            "fan_status": self._lutron_device.last_fan_status(),
            "single_setpoint": self._last_single_setpoint(),
            "negative_drift": self._last_negative_drift(),
            "positive_drift": self._last_positive_drift(),
        }

    @override
    async def async_added_to_hass(self) -> None:
        """Register callbacks and request the initial state."""
        await super().async_added_to_hass()
        await self.hass.async_add_executor_job(self._request_state)
        self.schedule_update_ha_state()

    @staticmethod
    def _parse_temp_limits(lutron_device: HVAC) -> tuple[float | None, float | None]:
        """Return the (min, max) setpoint range reported by the device.

        The values are returned in the device's native temperature units. When
        the device does not report limits, (None, None) is returned so the base
        class defaults apply.
        """
        limits: list[float] = []
        for value in (
            lutron_device.min_temp_heat,
            lutron_device.max_temp_heat,
            lutron_device.min_temp_cool,
            lutron_device.max_temp_cool,
        ):
            try:
                limits.append(float(value))
            except (TypeError, ValueError):
                continue
        if not limits:
            return None, None
        return min(limits), max(limits)

    def _request_state(self) -> None:
        """Request the current state from the device.

        Runs in the executor thread; the pylutron blocking queries wait for the
        controller's responses, which are dispatched to the event loop via
        schedule_update_ha_state.
        """
        _ = self._lutron_device.current_mode
        _ = self._lutron_device.current_fan
        _ = self._lutron_device.call_status
        # Queries both the F and C current-temperature events
        _ = self._lutron_device.current_temp_f
        if self._attr_native_temperature_unit == UnitOfTemperature.CELSIUS:
            _ = self._lutron_device.setpoint_heat_c
        else:
            _ = self._lutron_device.setpoint_heat_f
        # Get-only HVAC actions: queried once so the extra state attributes
        # reflect the device rather than pylutron's defaults.
        _ = self._lutron_device.eco_mode
        _ = self._lutron_device.eco_offset
        _ = self._lutron_device.sensor_status
        _ = self._lutron_device.system_mode
        _ = self._lutron_device.emergency_heat_available
        _ = self._lutron_device.schedule_status
        _ = self._lutron_device.fan_status
        if self._attr_native_temperature_unit == UnitOfTemperature.CELSIUS:
            _ = self._lutron_device.single_setpoint_c
        else:
            _ = self._lutron_device.single_setpoint_f

    def _set_heat_setpoint(self, temperature: float) -> None:
        """Set the heating setpoint in native units."""
        if self._attr_native_temperature_unit == UnitOfTemperature.CELSIUS:
            self._lutron_device.setpoint_heat_c = temperature
        else:
            self._lutron_device.setpoint_heat_f = temperature

    def _set_cool_setpoint(self, temperature: float) -> None:
        """Set the cooling setpoint in native units."""
        if self._attr_native_temperature_unit == UnitOfTemperature.CELSIUS:
            self._lutron_device.setpoint_cool_c = temperature
        else:
            self._lutron_device.setpoint_cool_f = temperature

    @override
    def set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature(s).

        The service layer has already converted the values to the entity's
        native temperature unit.
        """
        low = kwargs.get(ClimateServiceArgument.TARGET_TEMP_LOW)
        high = kwargs.get(ClimateServiceArgument.TARGET_TEMP_HIGH)
        temperature = kwargs.get(ClimateServiceArgument.TEMPERATURE)

        if high is not None:
            self._set_cool_setpoint(high)
        if low is not None:
            self._set_heat_setpoint(low)
        if temperature is not None and low is None and high is None:
            hvac_mode = self.hvac_mode
            if hvac_mode == HVACMode.HEAT:
                self._set_heat_setpoint(temperature)
            else:
                self._set_cool_setpoint(temperature)
        # The pylutron setters update their caches synchronously, so refresh
        # the entity state optimistically instead of waiting for the echo.
        self._update_attrs()
        self.schedule_update_ha_state()

    @override
    def set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set new target hvac mode."""
        lutron_mode = self._hva_mode_to_lutron.get(hvac_mode)
        if lutron_mode is None:
            return
        self._lutron_device.current_mode = lutron_mode
        self._update_attrs()
        self.schedule_update_ha_state()

    @override
    def set_fan_mode(self, fan_mode: str) -> None:
        """Set new target fan mode."""
        self._lutron_device.current_fan = fan_mode.upper()
        self._update_attrs()
        self.schedule_update_ha_state()

    def _last_setpoint_heat(self) -> float:
        """Return the cached heat setpoint in native units."""
        if self._attr_native_temperature_unit == UnitOfTemperature.CELSIUS:
            return self._lutron_device.last_setpoint_heat_c()
        return self._lutron_device.last_setpoint_heat_f()

    def _last_setpoint_cool(self) -> float:
        """Return the cached cool setpoint in native units."""
        if self._attr_native_temperature_unit == UnitOfTemperature.CELSIUS:
            return self._lutron_device.last_setpoint_cool_c()
        return self._lutron_device.last_setpoint_cool_f()

    def _last_single_setpoint(self) -> float:
        """Return the cached single setpoint in native units."""
        if self._attr_native_temperature_unit == UnitOfTemperature.CELSIUS:
            return self._lutron_device.last_single_setpoint_c()
        return self._lutron_device.last_single_setpoint_f()

    def _last_negative_drift(self) -> float:
        """Return the cached negative drift in native units."""
        if self._attr_native_temperature_unit == UnitOfTemperature.CELSIUS:
            return self._lutron_device.last_negative_drift_c()
        return self._lutron_device.last_negative_drift_f()

    def _last_positive_drift(self) -> float:
        """Return the cached positive drift in native units."""
        if self._attr_native_temperature_unit == UnitOfTemperature.CELSIUS:
            return self._lutron_device.last_positive_drift_c()
        return self._lutron_device.last_positive_drift_f()

    @override
    def _update_attrs(self) -> None:
        """Update the entity's state from the cached pylutron values."""
        lutron_mode = self._lutron_device.last_mode()
        self._attr_hvac_mode = _LUTRON_TO_HA_HVAC_MODE.get(lutron_mode)

        lutron_fan = self._lutron_device.last_fan_mode()
        self._attr_fan_mode = lutron_fan.lower() if lutron_fan else None

        self._attr_hvac_action = _LUTRON_TO_HA_ACTION.get(
            self._lutron_device.last_status()
        )

        if self._attr_native_temperature_unit == UnitOfTemperature.CELSIUS:
            self._attr_native_current_temperature = (
                self._lutron_device.last_temp_c()
            )
        else:
            self._attr_native_current_temperature = (
                self._lutron_device.last_temp_f()
            )

        heat_setpoint = self._last_setpoint_heat()
        cool_setpoint = self._last_setpoint_cool()
        self._attr_native_target_temperature_high = cool_setpoint
        self._attr_native_target_temperature_low = heat_setpoint

        if self._dynamic_target_temperature:
            target = (
                heat_setpoint
                if self._attr_hvac_mode == HVACMode.HEAT
                else cool_setpoint
            )
        elif self._heat_setpoint_only:
            target = heat_setpoint
        else:
            target = cool_setpoint
        self._attr_native_target_temperature = target
