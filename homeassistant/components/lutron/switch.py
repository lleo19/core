"""Support for Lutron switches."""

from collections.abc import Mapping
from typing import Any, override

from pylutron import Button, HVAC, Keypad, Led, Lutron, Output

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import LutronConfigEntry
from .entity import LutronDevice, LutronKeypad


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LutronConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Lutron switch platform.

    Adds switches from the Main Repeater associated with the config_entry as
    switch entities.
    """
    entry_data = config_entry.runtime_data
    entities: list[SwitchEntity] = []

    # Add Lutron Switches
    for area_name, device in entry_data.switches:
        entities.append(
            LutronSwitch(
                hass, area_name, device, entry_data.client, config_entry.entry_id
            )
        )

    # Add the eco (setback) mode switches for HVAC controllers
    for area_name, hvac in entry_data.climates:
        entities.append(
            LutronEcoSwitch(
                hass, area_name, hvac, entry_data.client, config_entry.entry_id
            )
        )

    # Add the indicator LEDs for scenes (keypad buttons)
    for area_name, keypad, scene, led in entry_data.scenes:
        if led is not None:
            entities.append(
                LutronLed(
                    hass,
                    area_name,
                    keypad,
                    scene,
                    led,
                    entry_data.client,
                    config_entry.entry_id,
                )
            )
    async_add_entities(entities, True)


class LutronSwitch(LutronDevice, SwitchEntity):
    """Representation of a Lutron Switch."""

    _lutron_device: Output
    _attr_name = None

    @override
    def turn_on(self, **kwargs: Any) -> None:
        """Turn the switch on."""
        self._lutron_device.level = 100

    @override
    def turn_off(self, **kwargs: Any) -> None:
        """Turn the switch off."""
        self._lutron_device.level = 0

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return the state attributes."""
        return {"lutron_integration_id": self._lutron_device.id}

    @override
    def _request_state(self) -> None:
        """Request the state from the device."""
        _ = self._lutron_device.level

    @override
    def _update_attrs(self) -> None:
        """Update the state attributes."""
        self._attr_is_on = self._lutron_device.last_level() > 0


class LutronEcoSwitch(LutronDevice, SwitchEntity):
    """Representation of a Lutron HVAC eco (setback) mode switch."""

    _lutron_device: HVAC
    _attr_name = "Eco"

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

    @override
    def turn_on(self, **kwargs: Any) -> None:
        """Turn eco mode on."""
        self._lutron_device.eco_mode = True
        self._update_attrs()
        self.schedule_update_ha_state()

    @override
    def turn_off(self, **kwargs: Any) -> None:
        """Turn eco mode off."""
        self._lutron_device.eco_mode = False
        self._update_attrs()
        self.schedule_update_ha_state()

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return the state attributes."""
        return {"lutron_integration_id": self._lutron_device.id}

    @override
    def _request_state(self) -> None:
        """Request the state from the device."""
        _ = self._lutron_device.eco_mode

    @override
    def _update_attrs(self) -> None:
        """Update the state attributes."""
        self._attr_is_on = self._lutron_device.last_eco_mode()


class LutronLed(LutronKeypad, SwitchEntity):
    """Representation of a Lutron Keypad LED."""

    _lutron_device: Led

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
        """Initialize the switch."""
        super().__init__(
            hass, area_name, led_device, controller, keypad, config_entry_id
        )
        self._keypad_name = keypad.name
        self._attr_name = scene_device.name

    @override
    def turn_on(self, **kwargs: Any) -> None:
        """Turn the LED on."""
        self._lutron_device.state = Led.LED_ON

    @override
    def turn_off(self, **kwargs: Any) -> None:
        """Turn the LED off."""
        self._lutron_device.state = Led.LED_OFF

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return the state attributes."""
        return {
            "keypad": self._keypad_name,
            "scene": self._attr_name,
            "led": self._lutron_device.name,
        }

    @override
    def _request_state(self) -> None:
        """Request the state from the device."""
        _ = self._lutron_device.state

    @override
    def _update_attrs(self) -> None:
        """Update the state attributes."""
        self._attr_is_on = self._lutron_device.last_state != Led.LED_OFF
