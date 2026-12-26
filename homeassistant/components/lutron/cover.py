"""Support for Lutron covers: shades, motors, and venetian blinds."""

from collections.abc import Mapping
import logging
from typing import Any, override

from pylutron import Blind, Motor, Output, Shade

from homeassistant.components.cover import (
    CoverDeviceClass,
    CoverEntity,
    CoverEntityFeature,
    CoverServiceArgument,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import LutronConfigEntry
from .entity import LutronDevice

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: LutronConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Lutron cover platform.

    Adds shades, motors and venetian blinds from the Main Repeater associated
    with the config_entry as cover entities.
    """
    entry_data = config_entry.runtime_data
    async_add_entities(
        [
            *(
                LutronShadeCover(
                    hass, area_name, device, entry_data.client, config_entry.entry_id
                )
                for area_name, device in entry_data.covers
            ),
            *(
                LutronMotorCover(
                    hass, area_name, device, entry_data.client, config_entry.entry_id
                )
                for area_name, device in entry_data.motors
            ),
            *(
                LutronBlindCover(
                    hass, area_name, device, entry_data.client, config_entry.entry_id
                )
                for area_name, device in entry_data.blinds
            ),
        ],
        True,
    )


class _LutronPositionCover(LutronDevice, CoverEntity):
    """Base for covers whose position is driven by the OUTPUT zone level.

    Handles the shared position plumbing (open/close/stop/position and the
    level-derived state); subclasses only declare their feature flags.
    """

    _attr_name = None
    _lutron_device: Output

    @override
    def open_cover(self, **kwargs: Any) -> None:
        """Open the cover."""
        self._lutron_device.level = 100

    @override
    def close_cover(self, **kwargs: Any) -> None:
        """Close the cover."""
        self._lutron_device.level = 0

    @override
    def stop_cover(self, **kwargs: Any) -> None:
        """Stop the cover."""
        if isinstance(self._lutron_device, (Blind, Motor, Shade)):
            self._lutron_device.stop()

    @override
    def set_cover_position(self, **kwargs: Any) -> None:
        """Move the cover to a specific position."""
        if CoverServiceArgument.POSITION in kwargs:
            self._lutron_device.level = kwargs[CoverServiceArgument.POSITION]

    @override
    def _request_state(self) -> None:
        """Request the state from the device."""
        _ = self._lutron_device.level

    @override
    def _update_attrs(self) -> None:
        """Update the state attributes."""
        level = self._lutron_device.last_level()
        self._attr_is_closed = level < 1
        self._attr_current_cover_position = int(level)
        _LOGGER.debug("Lutron ID: %d updated to %f", self._lutron_device.id, level)

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return the state attributes."""
        return {"lutron_integration_id": self._lutron_device.id}


class LutronShadeCover(_LutronPositionCover):
    """Representation of a Lutron shade (SYSTEM_SHADE / SIVOIA_QED)."""

    _attr_device_class = CoverDeviceClass.SHADE
    _attr_supported_features = (
        CoverEntityFeature.OPEN
        | CoverEntityFeature.CLOSE
        | CoverEntityFeature.STOP
        | CoverEntityFeature.SET_POSITION
    )
    _lutron_device: Shade


class LutronMotorCover(LutronDevice, CoverEntity):
    """Representation of a Lutron MOTOR output (drapery / screen motor).

    MOTOR outputs honor only the raise / lower / stop actions of the OUTPUT
    command; the repeater ignores "set level" for them, so no position control
    is offered. The repeater still reports the position while the motor
    travels, which drives is_closed.
    """

    _attr_name = None
    # Motion is fire-and-forget: keep both open and close buttons usable even
    # while the last reported level says the cover is already there.
    _attr_assumed_state = True
    _attr_device_class = CoverDeviceClass.CURTAIN
    _attr_supported_features = (
        CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
    )
    _lutron_device: Motor

    @override
    def open_cover(self, **kwargs: Any) -> None:
        """Raise the motor until it reaches its limit."""
        self._lutron_device.start_raise()

    @override
    def close_cover(self, **kwargs: Any) -> None:
        """Lower the motor until it reaches its limit."""
        self._lutron_device.start_lower()

    @override
    def stop_cover(self, **kwargs: Any) -> None:
        """Stop the motor."""
        self._lutron_device.stop()

    @override
    def _request_state(self) -> None:
        """Request the state from the device."""
        _ = self._lutron_device.level

    @override
    def _update_attrs(self) -> None:
        """Update the state attributes."""
        level = self._lutron_device.last_level()
        self._attr_is_closed = level < 1
        self._attr_current_cover_position = int(level)
        _LOGGER.debug("Lutron ID: %d updated to %f", self._lutron_device.id, level)

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return the state attributes."""
        return {"lutron_integration_id": self._lutron_device.id}


class LutronBlindCover(_LutronPositionCover):
    """Representation of a Lutron venetian blind (VENETIAN_BLIND).

    Blinds add slat tilt control on top of the position plumbing: the tilt
    position is set with action 9, and the tilt can be raised, lowered or
    stopped with actions 11, 12 and 13.
    """

    _attr_device_class = CoverDeviceClass.BLIND
    _attr_supported_features = (
        CoverEntityFeature.OPEN
        | CoverEntityFeature.CLOSE
        | CoverEntityFeature.STOP
        | CoverEntityFeature.SET_POSITION
        | CoverEntityFeature.OPEN_TILT
        | CoverEntityFeature.CLOSE_TILT
        | CoverEntityFeature.STOP_TILT
        | CoverEntityFeature.SET_TILT_POSITION
    )
    _lutron_device: Blind

    @override
    def open_cover_tilt(self, **kwargs: Any) -> None:
        """Raise the tilt until stopped."""
        self._lutron_device.start_raise_tilt()

    @override
    def close_cover_tilt(self, **kwargs: Any) -> None:
        """Lower the tilt until stopped."""
        self._lutron_device.start_lower_tilt()

    @override
    def stop_cover_tilt(self, **kwargs: Any) -> None:
        """Stop the tilt."""
        self._lutron_device.stop_tilt()

    @override
    def set_cover_tilt_position(self, **kwargs: Any) -> None:
        """Move the tilt to a specific position."""
        if CoverServiceArgument.TILT_POSITION in kwargs:
            self._lutron_device.set_tilt(kwargs[CoverServiceArgument.TILT_POSITION])

    @override
    def _request_state(self) -> None:
        """Request the state from the device."""
        _ = self._lutron_device.level
        _ = self._lutron_device.tilt

    @override
    def _update_attrs(self) -> None:
        """Update the state attributes."""
        super()._update_attrs()
        self._attr_current_cover_tilt_position = int(self._lutron_device.last_tilt())
