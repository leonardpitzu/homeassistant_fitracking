"""Binary sensors for the Fi collar."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FiConfigEntry
from .entity import FiPetEntity, collared_pets


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: FiConfigEntry,
    async_add_devices: AddConfigEntryEntitiesCallback,
) -> None:
    """Add binary sensors for passed config_entry in HA."""
    coordinator = config_entry.runtime_data

    async_add_devices(FiBatteryChargingBinarySensor(coordinator, pet) for pet in collared_pets(coordinator))


class FiBatteryChargingBinarySensor(FiPetEntity, BinarySensorEntity):
    """Whether the collar is sitting on its base."""

    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING

    @property
    def name(self):
        return f"{self.pet.name} Collar Battery Charging"

    @property
    def unique_id(self):
        return f"{self.pet.pet_id}-battery-charging"

    @property
    def is_on(self) -> bool | None:
        # No collar in this refresh: unknown, not "not charging".
        if self.device is None:
            return None
        return self.device.is_charging

    @property
    def icon(self):
        return "mdi:power-plug" if self.is_on else "mdi:power-plug-off"
