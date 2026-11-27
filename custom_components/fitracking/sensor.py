"""Sensors for the Fi collar."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfLength, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.icon import icon_for_battery_level

from . import FiConfigEntry
from .api import DAY_MINUTES, PHASE_NO_DATA, PHASES
from .const import (
    BEHAVIOR_META,
    CONNECTION_ICONS,
    CONNECTION_OFFLINE,
    CONNECTION_STATES,
    SENSOR_STATS_BY_TIME,
    SENSOR_STATS_BY_TYPE,
)
from .entity import FiBaseEntity, FiPetEntity, collared_pets

# "field" names the attribute on api.Stats holding this metric.
# The period totals are `total` with `last_reset` at Fi's own start of the
# period, so Home Assistant sees the reset for what it is and a day's `change`
# is that day's figure. Not total_increasing: Fi revises these downward after
# first reporting them, and HA's 10% reset tolerance is relative, so a small
# absolute revision early in a period would read as a counter reset. The goal
# is a target, not a total.
STAT_META = {
    "STEPS": {
        "field": "steps",
        "icon": "mdi:shoe-print",
        "unit": "steps",
        "divisor": 1,
        "precision": 0,
        "device_class": None,
        "state_class": SensorStateClass.TOTAL,
    },
    "DISTANCE": {
        "field": "distance_m",
        "icon": "mdi:map-marker-distance",
        "unit": UnitOfLength.KILOMETERS,
        "divisor": 1000,
        "precision": 2,
        "device_class": SensorDeviceClass.DISTANCE,
        "state_class": SensorStateClass.TOTAL,
    },
    "SLEEP": {
        "field": "sleep_s",
        "icon": "mdi:sleep",
        "unit": UnitOfTime.MINUTES,
        "divisor": 60,
        "precision": 0,
        # While the pet sleeps Fi counts the seconds up with the clock between
        # uploads, so fractions of a minute were a new recorder row every poll
        # carrying nothing that is ever shown: the display is whole minutes.
        "whole": True,
        "device_class": SensorDeviceClass.DURATION,
        # Fi also reclassifies rest between nap and sleep, moving minutes
        # between these two after they were first reported.
        "state_class": SensorStateClass.TOTAL,
    },
    "NAP": {
        "field": "nap_s",
        "icon": "mdi:power-sleep",
        "unit": UnitOfTime.MINUTES,
        "divisor": 60,
        "precision": 0,
        "whole": True,
        "device_class": SensorDeviceClass.DURATION,
        "state_class": SensorStateClass.TOTAL,
    },
    "GOAL": {
        "field": "goal",
        "icon": "mdi:target",
        "unit": "steps",
        "divisor": 1,
        "precision": 0,
        "device_class": None,
        "state_class": SensorStateClass.MEASUREMENT,
    },
    # Fi's own "Active Time", the green bar on the app's health page. It counts
    # only the minutes it judged active, so it is far below "not resting".
    "ACTIVE": {
        "field": "active_s",
        "icon": "mdi:run-fast",
        "unit": UnitOfTime.MINUTES,
        "divisor": 60,
        "precision": 0,
        "device_class": SensorDeviceClass.DURATION,
        "state_class": SensorStateClass.TOTAL,
    },
}

GENERIC_SENSORS = {
    "Activity Type": "mdi:run",
    "Current Place Name": "mdi:map-marker-radius",
    "Current Place Address": "mdi:map-marker",
}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: FiConfigEntry,
    async_add_devices: AddConfigEntryEntitiesCallback,
) -> None:
    """Add sensors for passed config_entry in HA."""
    coordinator = config_entry.runtime_data

    new_devices = []
    for pet in collared_pets(coordinator):
        new_devices.append(FiBatterySensor(coordinator, pet))
        new_devices.append(PetLastNightSleepSensor(coordinator, pet))
        new_devices.append(PetRestingSinceSensor(coordinator, pet))
        new_devices.append(PetDayPhaseSensor(coordinator, pet))
        new_devices.append(PetConnectionSensor(coordinator, pet))
        for stat_type in SENSOR_STATS_BY_TYPE:
            for stat_time in SENSOR_STATS_BY_TIME:
                new_devices.append(PetStatsSensor(coordinator, pet, stat_type, stat_time))
        for generic in GENERIC_SENSORS:
            new_devices.append(PetGenericSensor(coordinator, pet, generic))
        for behavior in BEHAVIOR_META:
            new_devices.append(PetBehaviorSensor(coordinator, pet, behavior))

    for base in coordinator.data.bases:
        new_devices.append(FiBaseSensor(coordinator, base))

    async_add_devices(new_devices)


class FiBaseSensor(FiBaseEntity, SensorEntity):
    """Online state of a Fi base."""

    _attr_icon = "mdi:wifi"

    @property
    def name(self):
        return f"{self.base.name} Base"

    @property
    def unique_id(self):
        return f"{self.base.base_id}-base"

    @property
    def native_value(self):
        return "Online" if self.base.online else "Offline"


class PetGenericSensor(FiPetEntity, SensorEntity):
    """Textual state: activity, place and connection source."""

    def __init__(self, coordinator, pet, stat_type):
        super().__init__(coordinator, pet)
        self._stat_type = stat_type

    @property
    def name(self):
        return f"{self.pet.name} {self._stat_type.title()}"

    @property
    def unique_id(self):
        formatted = self._stat_type.lower().replace(" ", "-")
        return f"{self.pet.pet_id}-{formatted}"

    @property
    def icon(self):
        return GENERIC_SENSORS[self._stat_type]

    @property
    def native_value(self):
        if self._stat_type == "Activity Type":
            return self.pet.activity_type
        if self._stat_type == "Current Place Name":
            return self.pet.place_name
        return self.pet.place_address


class PetConnectionSensor(FiPetEntity, SensorEntity):
    """Which transport the collar was last reachable on."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(CONNECTION_ICONS)
    _attr_translation_key = "connection"

    @property
    def name(self):
        return f"{self.pet.name} Connected To"

    @property
    def unique_id(self):
        return f"{self.pet.pet_id}-connected-to"

    @property
    def native_value(self):
        raw = self.device.connection_state_type if self.device else None
        if not raw:
            return None
        # Fi's union can grow; a member we do not know is not a transport we
        # can name, and the collar is out of reach either way.
        return CONNECTION_STATES.get(raw, CONNECTION_OFFLINE)

    @property
    def icon(self):
        return CONNECTION_ICONS.get(self.native_value, "mdi:help-circle-outline")


class PetBehaviorSensor(FiPetEntity, SensorEntity):
    """Count of Fi-detected behaviour events today, with their times attached."""

    # A daily total like the stats: it resets at Fi's start of the day, and Fi
    # revises its counts, so this is not total_increasing either.
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = "events"

    def __init__(self, coordinator, pet, behavior):
        super().__init__(coordinator, pet)
        self._behavior = behavior

    @property
    def _events(self):
        return self.pet.behavior_events.get(self._behavior, [])

    @property
    def name(self):
        return f"{self.pet.name} {BEHAVIOR_META[self._behavior]['name']}"

    @property
    def unique_id(self):
        return f"{self.pet.pet_id}-behavior-{self._behavior}"

    @property
    def icon(self):
        return BEHAVIOR_META[self._behavior]["icon"]

    @property
    def native_value(self):
        return len(self._events)

    @property
    def last_reset(self):
        return self.pet.period_starts.get("DAILY")

    @property
    def extra_state_attributes(self):
        events = self._events
        return {
            "events": [event.isoformat() for event in events],
            "last_event": events[-1].isoformat() if events else None,
        }


def scale_stat(meta: dict, raw: int | float) -> int | float:
    """Fi's raw figure in the sensor's unit."""
    divisor = meta["divisor"]
    if divisor == 1:
        return raw
    if meta.get("whole"):
        # Halves round up, as the display has always rounded them.
        return int(raw / divisor + 0.5)
    return round(raw / divisor, 2)


class PetStatsSensor(FiPetEntity, SensorEntity):
    """One activity or rest metric for one period."""

    def __init__(self, coordinator, pet, stat_type, stat_time):
        super().__init__(coordinator, pet)
        self._stat_type = stat_type
        self._stat_time = stat_time

    @property
    def _meta(self):
        return STAT_META[self._stat_type]

    @property
    def name(self):
        return f"{self.pet.name} {self._stat_time.title()} {self._stat_type.title()}"

    @property
    def unique_id(self):
        return f"{self.pet.pet_id}-{self._stat_time.lower()}-{self._stat_type.lower()}"

    @property
    def device_class(self):
        return self._meta["device_class"]

    @property
    def state_class(self):
        return self._meta["state_class"]

    @property
    def last_reset(self):
        if self.state_class is not SensorStateClass.TOTAL:
            return None
        return self.pet.period_starts.get(self._stat_time)

    @property
    def suggested_display_precision(self):
        return self._meta["precision"]

    @property
    def icon(self):
        return self._meta["icon"]

    @property
    def native_unit_of_measurement(self):
        return self._meta["unit"]

    @property
    def native_value(self):
        stats = self.pet.stats.get(self._stat_time)
        if stats is None:
            return None
        raw = getattr(stats, self._meta["field"])
        if raw is None:
            return None
        return scale_stat(self._meta, raw)


class PetLastNightSleepSensor(FiPetEntity, SensorEntity):
    """Fi's settled overnight sleep total, as one uninterrupted night.

    `Daily Sleep` counts only the portion of a night that fell inside today, so
    a night spanning midnight is split across two days. This reports it whole.
    """

    _attr_icon = "mdi:weather-night"
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    @property
    def name(self):
        return f"{self.pet.name} Last Night Sleep"

    @property
    def unique_id(self):
        return f"{self.pet.pet_id}-last-night-sleep"

    @property
    def native_value(self):
        seconds = self.pet.last_night_sleep_s
        return None if seconds is None else round(seconds / 60, 2)

    @property
    def extra_state_attributes(self):
        return {
            "sleep_start": self.pet.last_night_start.isoformat() if self.pet.last_night_start else None,
            "sleep_end": self.pet.last_night_end.isoformat() if self.pet.last_night_end else None,
        }


class PetDayPhaseSensor(FiPetEntity, SensorEntity):
    """Today split into phases, each one placed where it actually happened.

    The state is the phase Fi last reported; the bar itself rides on the
    attributes, where `segments` covers all 1440 minutes of the local day in
    order, so a card can draw it without any arithmetic of its own.
    """

    _attr_icon = "mdi:chart-timeline-variant"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(PHASES)
    _attr_translation_key = "day_phase"
    # Fi draws its bars up to the present, so the bar grows every minute and
    # each minute was a fresh copy of it in the recorder. Cards draw the live
    # state, which keeps these; the recorded history keeps the phase.
    _unrecorded_attributes = frozenset({"reported_minutes", "totals", "segments"})
    _last_phase: str | None = None

    @property
    def name(self):
        return f"{self.pet.name} Day Phase"

    @property
    def unique_id(self):
        return f"{self.pet.pet_id}-day-phase"

    @property
    def native_value(self):
        # For the first minute after midnight today's bar has nothing reported
        # yet -- the minute in progress never counts -- and the phase Fi last
        # reported is the end of yesterday's. Holding it keeps the night from
        # blinking to unknown at midnight.
        reported = [item for item in self.pet.day_segments if item.phase != PHASE_NO_DATA]
        if reported:
            self._last_phase = reported[-1].phase
        return self._last_phase

    @property
    def extra_state_attributes(self):
        segments = self.pet.day_segments
        if not segments:
            return {"day_minutes": DAY_MINUTES, "reported_minutes": 0, "totals": {}, "segments": []}
        totals = dict.fromkeys(PHASES, 0)
        for segment in segments:
            totals[segment.phase] += segment.minutes
        return {
            "day_minutes": DAY_MINUTES,
            "reported_minutes": DAY_MINUTES - totals[PHASE_NO_DATA],
            "totals": totals,
            "segments": [
                {"phase": segment.phase, "start": segment.start_min, "minutes": segment.minutes} for segment in segments
            ],
        }


class PetRestingSinceSensor(FiPetEntity, SensorEntity):
    """When the in-progress rest session began, if the pet is resting now."""

    _attr_icon = "mdi:bed-clock"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def name(self):
        return f"{self.pet.name} Resting Since"

    @property
    def unique_id(self):
        return f"{self.pet.pet_id}-resting-since"

    @property
    def native_value(self):
        return self.pet.resting_since


class FiBatterySensor(FiPetEntity, SensorEntity):
    """Collar battery level."""

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def name(self):
        return f"{self.pet.name} Collar Battery Level"

    @property
    def unique_id(self):
        return f"{self.pet.pet_id}-battery"

    @property
    def native_value(self):
        return self.device.battery_percent if self.device else None

    @property
    def icon(self):
        if (device := self.device) is None or device.battery_percent is None:
            return "mdi:battery-unknown"
        return icon_for_battery_level(battery_level=device.battery_percent, charging=device.is_charging)
