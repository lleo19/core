"""Component for interacting with a Lutron RadioRA 2 system."""

from dataclasses import dataclass
import logging
from typing import Any, cast

import voluptuous as vol

from pylutron import (
    Blind,
    Button,
    HVAC,
    Keypad,
    Led,
    Lutron,
    LutronException,
    Motor,
    OccupancyGroup,
    Output,
    Shade,
)

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import DOMAIN

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.CLIMATE,
    Platform.COVER,
    Platform.EVENT,
    Platform.FAN,
    Platform.LIGHT,
    Platform.SCENE,
    Platform.SELECT,
    Platform.SWITCH,
]

_LOGGER = logging.getLogger(__name__)

# Attribute on events that indicates what action was taken with the button.
ATTR_ACTION = "action"
ATTR_FULL_ID = "full_id"
ATTR_UUID = "uuid"

# Services for firing the main repeater's programmed timeclock events.
SERVICE_RUN_TIMECLOCK_EVENT = "run_timeclock_event"
SERVICE_SET_TIMECLOCK_EVENT_ENABLED = "set_timeclock_event_enabled"
SERVICE_SET_OCCUPANCY_SENSOR = "set_occupancy_sensor"

RUN_TIMECLOCK_EVENT_SCHEMA = vol.Schema(
    {
        vol.Required("timeclock_id"): vol.Coerce(int),
        vol.Required("event_index"): vol.Coerce(int),
    }
)

SET_TIMECLOCK_EVENT_ENABLED_SCHEMA = vol.Schema(
    {
        vol.Required("timeclock_id"): vol.Coerce(int),
        vol.Required("event_index"): vol.Coerce(int),
        vol.Required("enabled"): bool,
    }
)

OCCUPANCY_SENSOR_STATES = ("on", "off", "vacancy")

SET_OCCUPANCY_SENSOR_SCHEMA = vol.Schema(
    {
        vol.Required("prefix"): str,
        vol.Required("state"): vol.In(OCCUPANCY_SENSOR_STATES),
    }
)

type LutronConfigEntry = ConfigEntry[LutronData]


@dataclass(slots=True, kw_only=True)
class LutronData:
    """Storage class for platform global data."""

    client: Lutron
    binary_sensors: list[tuple[str, OccupancyGroup]]
    blinds: list[tuple[str, Output]]
    buttons: list[tuple[str, Keypad, Button]]
    climates: list[tuple[str, HVAC]]
    covers: list[tuple[str, Output]]
    motors: list[tuple[str, Output]]
    fans: list[tuple[str, Output]]
    lights: list[tuple[str, Output]]
    scenes: list[tuple[str, Keypad, Button, Led | None]]
    switches: list[tuple[str, Output]]


async def async_setup_entry(
    hass: HomeAssistant, config_entry: LutronConfigEntry
) -> None:
    """Set up the Lutron integration."""

    host = config_entry.data[CONF_HOST]
    uid = config_entry.data[CONF_USERNAME]
    pwd = config_entry.data[CONF_PASSWORD]

    lutron_client = Lutron(host, uid, pwd)
    try:
        await hass.async_add_executor_job(lutron_client.load_xml_db)
        lutron_client.connect()
    except (LutronException, OSError) as ex:
        # load_xml_db() fetches the XML database with urllib, and connect() re-raises
        # whatever the reader thread caught, so an unreachable repeater surfaces as
        # OSError rather than LutronException.
        raise ConfigEntryNotReady(f"Failed to connect to Lutron repeater: {ex}") from ex

    _LOGGER.debug("Connected to main repeater at %s", host)

    entity_registry = er.async_get(hass)
    device_registry = dr.async_get(hass)

    entry_data = LutronData(
        client=lutron_client,
        binary_sensors=[],
        blinds=[],
        buttons=[],
        climates=[],
        covers=[],
        motors=[],
        fans=[],
        lights=[],
        scenes=[],
        switches=[],
    )
    # Sort our devices into types
    _LOGGER.debug("Start adding devices")
    for area in lutron_client.areas:
        _LOGGER.debug("Working on area %s", area.name)
        for output in area.outputs:
            _setup_output(
                hass,
                entry_data,
                output,
                area.name,
                entity_registry,
                device_registry,
                config_entry.entry_id,
            )

        for keypad in area.keypads:
            _setup_keypad(
                hass,
                entry_data,
                keypad,
                area.name,
                entity_registry,
                device_registry,
                config_entry.entry_id,
            )

        if area.occupancy_group is not None:
            entry_data.binary_sensors.append((area.name, area.occupancy_group))
            platform = Platform.BINARY_SENSOR
            _async_check_entity_unique_id(
                hass,
                entity_registry,
                platform,
                area.occupancy_group.uuid,
                area.occupancy_group.legacy_uuid,
                entry_data.client.guid,
            )
            _async_check_device_identifiers(
                hass,
                device_registry,
                area.occupancy_group.uuid,
                area.occupancy_group.legacy_uuid,
                entry_data.client.guid,
                config_entry.entry_id,
            )

    # HVAC controllers (thermostats) live in their own top-level node, not
    # under an area, so they are parsed in a separate loop.
    for hvac in lutron_client.hvacs:
        _LOGGER.debug("Working on HVAC %s", hvac.name)
        entry_data.climates.append(("", hvac))
        _async_check_entity_unique_id(
            hass,
            entity_registry,
            Platform.CLIMATE,
            hvac.uuid,
            hvac.legacy_uuid,
            entry_data.client.guid,
        )
        _async_check_device_identifiers(
            hass,
            device_registry,
            hvac.uuid,
            hvac.legacy_uuid,
            entry_data.client.guid,
            config_entry.entry_id,
        )

    device_registry.async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={(DOMAIN, lutron_client.guid)},
        manufacturer="Lutron",
        name="Main repeater",
    )

    config_entry.runtime_data = entry_data

    _register_timeclock_services(hass, config_entry)

    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)


def _setup_output(
    hass: HomeAssistant,
    entry_data: LutronData,
    output: Output,
    area_name: str,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
    config_entry_id: str,
) -> None:
    """Set up a Lutron output."""
    _LOGGER.debug("Working on output %s", output.type)
    if isinstance(output, Blind):
        # Venetian blinds, motors and shades all map onto the cover platform.
        entry_data.blinds.append((area_name, output))
        platform = Platform.COVER
    elif isinstance(output, Motor):
        entry_data.motors.append((area_name, output))
        platform = Platform.COVER
    elif isinstance(output, Shade):
        entry_data.covers.append((area_name, output))
        platform = Platform.COVER
    elif output.type == "CEILING_FAN_TYPE":
        entry_data.fans.append((area_name, output))
        platform = Platform.FAN
    elif output.is_dimmable:
        entry_data.lights.append((area_name, output))
        platform = Platform.LIGHT
    else:
        entry_data.switches.append((area_name, output))
        platform = Platform.SWITCH

    _async_check_entity_unique_id(
        hass,
        entity_registry,
        platform,
        output.uuid,
        output.legacy_uuid,
        entry_data.client.guid,
    )
    _async_check_device_identifiers(
        hass,
        device_registry,
        output.uuid,
        output.legacy_uuid,
        entry_data.client.guid,
        config_entry_id,
    )


def _setup_keypad(
    hass: HomeAssistant,
    entry_data: LutronData,
    keypad: Keypad,
    area_name: str,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
    config_entry_id: str,
) -> None:
    """Set up a Lutron keypad."""

    _async_check_keypad_identifiers(
        hass,
        device_registry,
        keypad.id,
        keypad.uuid,
        keypad.legacy_uuid,
        entry_data.client.guid,
        config_entry_id,
    )
    leds_by_number = {led.number: led for led in keypad.leds}
    for button in keypad.buttons:
        # If the button has a function assigned to it, add it as a scene
        if button.name != "Unknown Button" and button.button_type in (
            "SingleAction",
            "Toggle",
            "SingleSceneRaiseLower",
            "MasterRaiseLower",
            "AdvancedToggle",
        ):
            # Associate an LED with a button if there is one
            led = leds_by_number.get(button.number)
            entry_data.scenes.append((area_name, keypad, button, led))

            _async_check_entity_unique_id(
                hass,
                entity_registry,
                Platform.SCENE,
                button.uuid,
                button.legacy_uuid,
                entry_data.client.guid,
            )
            if led is not None:
                for platform in (Platform.SWITCH, Platform.SELECT):
                    _async_check_entity_unique_id(
                        hass,
                        entity_registry,
                        platform,
                        led.uuid,
                        led.legacy_uuid,
                        entry_data.client.guid,
                    )
        if button.button_type:
            entry_data.buttons.append((area_name, keypad, button))


def _async_check_entity_unique_id(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    platform: str,
    uuid: str,
    legacy_uuid: str,
    controller_guid: str,
) -> None:
    """If uuid becomes available update to use it."""

    if not uuid:
        return

    unique_id = f"{controller_guid}_{legacy_uuid}"
    entity_id = entity_registry.async_get_entity_id(
        domain=platform, platform=DOMAIN, unique_id=unique_id
    )

    if entity_id:
        new_unique_id = f"{controller_guid}_{uuid}"
        _LOGGER.debug("Updating entity id from %s to %s", unique_id, new_unique_id)
        entity_registry.async_update_entity(entity_id, new_unique_id=new_unique_id)


def _async_check_device_identifiers(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    uuid: str,
    legacy_uuid: str,
    controller_guid: str,
    config_entry_id: str,
) -> None:
    """If uuid becomes available update to use it."""

    if not uuid:
        return

    unique_id = f"{controller_guid}_{legacy_uuid}"
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, unique_id), config_entry_id
    )
    if device:
        new_unique_id = f"{controller_guid}_{uuid}"
        _LOGGER.debug("Updating device id from %s to %s", unique_id, new_unique_id)
        device_registry.async_update_device(
            device.id, new_identifiers={(DOMAIN, new_unique_id)}
        )


def _async_check_keypad_identifiers(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    keypad_id: int,
    uuid: str,
    legacy_uuid: str,
    controller_guid: str,
    config_entry_id: str,
) -> None:
    """Migrate from integer based keypad.ids to proper uuids."""

    # First check for the very old integer-based ID
    # We use cast(Any, ...) here because legacy devices may have integer identifiers
    # in the registry, but modern Home Assistant expects strings.
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, cast(Any, keypad_id)), config_entry_id
    )
    if device:
        new_unique_id = f"{controller_guid}_{uuid or legacy_uuid}"
        _LOGGER.debug("Updating keypad id from %d to %s", keypad_id, new_unique_id)
        device_registry.async_update_device(
            device.id, new_identifiers={(DOMAIN, new_unique_id)}
        )
        return

    # Now handle legacy_uuid to uuid migration if needed
    _async_check_device_identifiers(
        hass, device_registry, uuid, legacy_uuid, controller_guid, config_entry_id
    )


def _register_timeclock_services(
    hass: HomeAssistant, config_entry: LutronConfigEntry
) -> None:
    """Register the timeclock services if they are not already registered."""
    entry_id = config_entry.entry_id

    def _client() -> Lutron:
        """Return the client of the config entry these services target."""
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.runtime_data is None:
            raise HomeAssistantError(
                "The Lutron config entry is no longer available"
            )
        return entry.runtime_data.client

    if not hass.services.has_service(DOMAIN, SERVICE_RUN_TIMECLOCK_EVENT):

        async def async_run_timeclock_event(call: ServiceCall) -> None:
            """Execute a programmed timeclock event by index."""
            client = _client()
            client.timeclock_execute_event(
                call.data["timeclock_id"], call.data["event_index"]
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_RUN_TIMECLOCK_EVENT,
            async_run_timeclock_event,
            schema=RUN_TIMECLOCK_EVENT_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SET_TIMECLOCK_EVENT_ENABLED):

        async def async_set_timeclock_event_enabled(call: ServiceCall) -> None:
            """Enable or disable a programmed timeclock event."""
            client = _client()
            client.timeclock_set_event_enabled(
                call.data["timeclock_id"],
                call.data["event_index"],
                call.data["enabled"],
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_TIMECLOCK_EVENT_ENABLED,
            async_set_timeclock_event_enabled,
            schema=SET_TIMECLOCK_EVENT_ENABLED_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SET_OCCUPANCY_SENSOR):

        async def async_set_occupancy_sensor(call: ServiceCall) -> None:
            """Set an occupancy sensor (group) state via its timeclock event.

            The target event is resolved by name: '<prefix> <state>', where
            the state suffix ('On'/'Off'/'Vac') is derived from the requested
            state. Only events programmed for the repeater's hardcoded
            occupancy mode are considered; the library handles any required
            timeclock mode round-trip internally.
            """
            client = _client()
            prefix = call.data["prefix"]
            state = call.data["state"]
            errors = []
            for timeclock in client.timeclocks:
                try:
                    timeclock.set_occupancy_sensor(prefix, state)
                    return
                except LutronException as ex:
                    errors.append(str(ex))
            raise HomeAssistantError(
                "No occupancy sensor event %r found in any timeclock: %s"
                % (prefix, "; ".join(errors) if errors else "no timeclocks")
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_OCCUPANCY_SENSOR,
            async_set_occupancy_sensor,
            schema=SET_OCCUPANCY_SENSOR_SCHEMA,
        )


def _remove_timeclock_services(hass: HomeAssistant) -> None:
    """Remove the timeclock services registered by this integration."""
    for service in (
        SERVICE_RUN_TIMECLOCK_EVENT,
        SERVICE_SET_TIMECLOCK_EVENT_ENABLED,
        SERVICE_SET_OCCUPANCY_SENSOR,
    ):
        if hass.services.has_service(DOMAIN, service):
            hass.services.async_remove(DOMAIN, service)


async def async_unload_entry(hass: HomeAssistant, entry: LutronConfigEntry) -> None:
    """Clean up resources and entities associated with the integration."""
    _remove_timeclock_services(hass)
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
