Home Assistant |Chat Status|
=================================================================================

Open source home automation that puts local control and privacy first. Powered by a worldwide community of tinkerers and DIY enthusiasts. Perfect to run on a Raspberry Pi or a local server.

Check out `home-assistant.io <https://home-assistant.io>`__ for `a
demo <https://demo.home-assistant.io>`__, `installation instructions <https://home-assistant.io/getting-started/>`__,
`tutorials <https://home-assistant.io/getting-started/automation/>`__ and `documentation <https://home-assistant.io/docs/>`__.

Custom fork: extended Lutron integration
----------------------------------------

This fork carries a ``custom`` branch (based on the ``2026.12.3`` release)
with an extended ``homeassistant/components/lutron`` integration. It merges
three lines of development into a single component: HVAC thermostat support,
venetian blind and drapery motor support, and main repeater timeclock event
services. The component depends on the ``custom`` branch of the
`pylutron <https://github.com/lleo19/pylutron>`__ library, pinned in the
integration's ``manifest.json``.

Features of the modified Lutron integration
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

* **climate** — one entity per Lutron HVAC controller: current temperature,
  heat/cool (or single) setpoints, HVAC mode, fan mode, eco (setback) mode,
  and schedule status.
* **select** — a "Schedule hold" select for HVAC controllers (Following
  schedule / Permanent hold).
* **switch** — an "Eco" switch for HVAC controllers, in addition to the
  standard output switches.
* **cover** — drapery motors (raise/lower/stop) and venetian blinds
  (open/close/stop/position) alongside the core shade support.
* **services** — three services on the ``lutron`` domain:

  - ``lutron.run_timeclock_event`` — fire a programmed timeclock event by
    ``timeclock_id`` and ``event_index``.
  - ``lutron.set_timeclock_event_enabled`` — enable or disable a programmed
    timeclock event.
  - ``lutron.set_occupancy_sensor`` — set an occupancy sensor (group) state
    (``on``/``off``/``vacancy``) by firing its programmed timeclock event;
    the event is resolved by name, ``<prefix> <state>``.

* All Lutron entities expose a ``lutron_integration_id`` state attribute for
  troubleshooting and automations.

pylutron library modifications (``custom`` branch)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

* ``HVAC`` entity type: operating modes, fan modes, schedule status, eco
  mode/offset, temperature setpoints (°F and °C), single setpoint and drift
  (integration actions 18/19), and sensor status.
* ``Blind``, ``Motor`` and ``Shade`` output types with level and stop
  support; ``VENETIAN_BLIND`` outputs are treated as non-dimmable motorized
  covers.
* ``Timeclock`` and ``OccupancyGroup`` parsing from the repeater XML
  database, exposed via the ``Lutron.timeclocks`` and ``Lutron.hvacs``
  accessors.
* ``Lutron.timeclock_execute_event()``,
  ``Lutron.timeclock_set_event_enabled()`` and
  ``Timeclock.set_occupancy_sensor()`` helpers.
* Robustness fixes: deadlocks on flaky initial connections, HVAC query stalls
  from leaked request waiters, out-of-range paired setpoints, and event
  dispatch over a subscriber snapshot.

Planning notes: programming timeclock events in the Lutron software
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The Lutron occupancy sensors can be programmed to turn on, off or vacancy_only mode
(depending on sensor model) in the timeclock programming, but the schedule is fixed, 
and not easily modifiable based on conditions or other logic. This modified Lutron 
component introduces the timeclock function to be able to run pre-programmed timeclock 
events at will. The pre-programmed timeclock events do not expose any identifier to
match with existing areas and/or occupancy sensors, hence this information needs
to be hardcoded by the user into the name of the timeclock event. 
**Without this programming the occupancy on/off/vacancy functionality will not work**
— the service raises "Occupancy sensor event ... not found" and lists the occupancy events the
repeater actually has.

The naming conventions the library expects:

1. Create a timeclock **mode** named ``Occupancy Sensor Events``. The mode
   name is matched case-insensitively but is otherwise hardcoded; it is how
   the library identifies the events that toggle occupancy sensors, keeping
   time-bound homeowner events (programmed for modes like Away/Normal) out
   of scope.
2. Create one timeclock **event per state**, assigned to that mode, named
   ``<prefix> <suffix>``, where ``<suffix>`` is one of (matched
   case-insensitively):

   - ``On`` — sets the sensor state to ``on``
   - ``Off`` — sets the sensor state to ``off``
   - ``Vac`` — sets the sensor state to ``vacancy``

   ``<prefix>`` is free-form: it is whatever you pass as the service's
   ``prefix`` field. For example, with prefix ``Kitchen``, program the
   events ``Kitchen On``, ``Kitchen Off`` and ``Kitchen Vac``(this is model dependent).
3. Program each event's actions to do whatever is needed to control the
   occupancy group (for example, enable or disable the group's sensing).
   The library only fires the event; the programmed actions are yours to
   define.
Multiple OCC sensors can be added to an area, and they all should be programmed into one event.
E.g. using the conventions above, if kitchen area has 3 OCC sensors, the ``Kitchen On``
event would include ``OCC sensor1``,``OCC sensor2`` and ``OCC sensor3`` programmed to
be on. The time that these events are programmed are not relevant, it is recommended
that a time be chosen when the main repeater is not 'busy', either middle of day or night.

Mode handling is automatic: if the repeater's current timeclock mode does
not run the event, the library switches to the occupancy mode, executes the
event, and restores the previous mode. The state of the device is maintained across
timeclock modes. For example: if the Normal timeclock mode has 2 events which turn on
the OCC sensors in the kitchen at 8:00AM, and turn off the OCC sensor at 9:00PM.
There are also 2 separate events programmed to the ``Occupancy Sensor Events`` mode,
``Kitchen On`` event for 1:01PM, ``Kitchen Off`` event for 1:02PM. The home-owner
has guests over and would like to turn off the motion sensor in the kitchen to
avoid that the lights may go out after the occupancy times out. In homeassistant a
button could be programmed to fire the activity 'Kitchen sensors Off' The timeclock events
programmed to normal mode will continue as scheduled, i.e. kitchen sensors will turn on
at 8:00AM next morning. 

Note: that the ``lutron.run_timeclock_event`` and
``lutron.set_timeclock_event_enabled`` services address events by numeric
``timeclock_id`` / ``event_index`` instead. Event numbers are project
dependent and can shift when events are added, removed or reordered in the
repeater program; the occupancy sensor lookup is by name and is therefore
the more robust option.

Manual installation
~~~~~~~~~~~~~~~~~~~

The modified integration installs into any Home Assistant installation as a
custom component; a custom component with the same domain overrides the
built-in one:

1. Copy ``homeassistant/components/lutron`` from the ``custom`` branch to
   ``<config>/custom_components/lutron`` so that it contains::

       custom_components/lutron/
       ├── __init__.py
       ├── binary_sensor.py
       ├── climate.py
       ├── config_flow.py
       ├── const.py
       ├── cover.py
       ├── entity.py
       ├── event.py
       ├── fan.py
       ├── light.py
       ├── manifest.json
       ├── scene.py
       ├── select.py
       ├── services.yaml
       ├── strings.json
       └── switch.py

2. Restart Home Assistant. The ``pylutron`` dependency
   (``git+https://github.com/lleo19/pylutron@custom``) from
   ``manifest.json`` is installed automatically on first start, so the
   ``custom`` branch of the pylutron repository must be pushed to GitHub.
3. Add the integration from the UI: *Settings → Devices & Services → Add
   Integration → Lutron RadioRA2*.




|screenshot-states|

Featured integrations
---------------------

|screenshot-integrations|

The system is built using a modular approach so support for other devices or actions can be implemented easily. See also the `section on architecture <https://contributors.home-assistant.io/architecture/big-picture/>`__ and the `section on creating your own
components <https://contributors.home-assistant.io/core/integrations/create/>`__.

If you run into issues while using Home Assistant or during development
of a component, check the `Home Assistant help section <https://home-assistant.io/help/>`__ of our website for further help and information.

|ohf-logo|

.. |Chat Status| image:: https://img.shields.io/discord/330944238910963714.svg
   :target: https://www.home-assistant.io/join-chat/
.. |screenshot-states| image:: https://raw.githubusercontent.com/home-assistant/core/dev/.github/assets/screenshot-states.png
   :target: https://demo.home-assistant.io
.. |screenshot-integrations| image:: https://raw.githubusercontent.com/home-assistant/core/dev/.github/assets/screenshot-integrations.png
   :target: https://home-assistant.io/integrations/
.. |ohf-logo| image:: https://www.openhomefoundation.org/badges/home-assistant.png
   :alt: Home Assistant - A project from the Open Home Foundation
   :target: https://www.openhomefoundation.org/
