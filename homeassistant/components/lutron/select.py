"""Support for Lutron selects."""

from typing import override

from pylutron import Button, HVAC, Keypad, Led, Lutron

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import LutronConfigEntry
from .entity import LutronDevice, LutronKeypad

_LED_STATE_TO_OPTION = {
    Led.LED_OFF: "off",
    Led.LED_ON: "on",
    Led.LED_SLOW_FLASH: "slow_flash",
    Led.LED_FAST_FLASH: "fast_flash",
}

_LED_OPTION_TO_STATE = {v: k for k, v in _LED_STATE_TO_OPTION.items()}

# Maps the settable Lutron schedule statuses (see the integration protocol:
# Temporary Hold and Schedule Unavailable are get-only) onto select options.
_SCHEDULE_OPTION_TO_LUTRON = {
    "following_schedule": "FOLLOWING_SCHEDULE",
    "permanent_hold": "PERMANENT_HOLD",
}

_LUTRON_TO_SCHEDULE_OPTION = {v: k for k, v in _SCHEDULE_OPTION_TO_LUTRON.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LutronConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Lutron select platform."""
    entry_data = config_entry.runtime_data
    entities: list[SelectEntity] = []

    # Add the indicator LEDs for scenes (keypad buttons)
    entities.extend(
        LutronLedSelect(
            hass,
            area_name,
            keypad,
            scene,
            led,
            entry_data.client,
            config_entry.entry_id,
        )
        for area_name, keypad, scene, led in entry_data.scenes
        if led is not None
    )

    # Add the schedule hold selects for HVAC controllers
    entities.extend(
        LutronScheduleSelect(
            hass, area_name, hvac, entry_data.client, config_entry.entry_id
        )
        for area_name, hvac in entry_data.climates
    )

    async_add_entities(entities, True)


class LutronLedSelect(LutronKeypad, SelectEntity):
    """Representation of a Lutron Keypad LED."""

    _lutron_device: Led
    _attr_options = list(_LED_STATE_TO_OPTION.values())
    _attr_translation_key = "led_state"

    def __init__(
        self,
        hass: HomeAssistant,
        area_name: str,
        keypad: Keypad,
        scene_device: Button,
        led_device: Led,
        controller: Lutron,
        config_entry_id: str,
    ) -> None:
        """Initialize the select entity."""
        super().__init__(
            hass, area_name, led_device, controller, keypad, config_entry_id
        )
        self._attr_name = f"{scene_device.name} LED"

    @property
    @override
    def current_option(self) -> str | None:
        """Return the selected entity option to represent the entity state."""
        return _LED_STATE_TO_OPTION.get(self._lutron_device.last_state)

    @override
    def select_option(self, option: str) -> None:
        """Change the selected option."""
        self._lutron_device.state = _LED_OPTION_TO_STATE[option]

    @override
    def _request_state(self) -> None:
        """Request the state from the device."""
        _ = self._lutron_device.state


class LutronScheduleSelect(LutronDevice, SelectEntity):
    """Representation of a Lutron HVAC schedule hold select.

    Only the statuses that the integration protocol marks as settable
    (Following Schedule and Permanent Hold) are offered as options; when the
    controller reports Temporary Hold or Schedule Unavailable the entity state
    is unknown.
    """

    _lutron_device: HVAC
    _attr_name = "Schedule hold"
    _attr_translation_key = "schedule_hold"
    _attr_options = list(_SCHEDULE_OPTION_TO_LUTRON)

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

    @override
    async def async_added_to_hass(self) -> None:
        """Register callbacks and request the initial state."""
        await super().async_added_to_hass()
        await self.hass.async_add_executor_job(self._request_state)
        self.schedule_update_ha_state()

    @property
    @override
    def current_option(self) -> str | None:
        """Return the selected entity option to represent the entity state."""
        return _LUTRON_TO_SCHEDULE_OPTION.get(self._lutron_device.last_sch_stat())

    @override
    def select_option(self, option: str) -> None:
        """Change the selected option."""
        self._lutron_device.schedule_status = _SCHEDULE_OPTION_TO_LUTRON[option]
        self.schedule_update_ha_state()

    @override
    def _request_state(self) -> None:
        """Request the state from the device."""
        _ = self._lutron_device.schedule_status
