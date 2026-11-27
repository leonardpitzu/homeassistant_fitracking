"""Shared entity plumbing for Fi Tracking."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import Base, Device, Pet
from .const import DOMAIN, MANUFACTURER

if TYPE_CHECKING:
    from . import FiDataUpdateCoordinator


def collared_pets(coordinator: FiDataUpdateCoordinator) -> list[Pet]:
    """The pets a platform builds entities for: those with a collar paired."""
    return [pet for pet in coordinator.data.pets if pet.device is not None]


class FiPetEntity(CoordinatorEntity["FiDataUpdateCoordinator"]):
    """Base for anything hanging off a pet's collar."""

    def __init__(self, coordinator: FiDataUpdateCoordinator, pet: Pet) -> None:
        super().__init__(coordinator)
        self._pet_id = pet.pet_id
        # Kept so naming survives a refresh that briefly drops the pet.
        self._fallback = pet

    @property
    def pet(self) -> Pet:
        return self.coordinator.data.get_pet(self._pet_id) or self._fallback

    @property
    def device(self) -> Device | None:
        return self.pet.device

    @property
    def device_info(self) -> DeviceInfo:
        # Built in one call: DeviceInfo is a dataclass since Home Assistant 2026.12.
        return DeviceInfo(
            identifiers={(DOMAIN, self.pet.pet_id)},
            name=self.pet.name,
            manufacturer=MANUFACTURER,
            model=self.pet.breed,
            sw_version=self.device.build_id if self.device else None,
        )


class FiBaseEntity(CoordinatorEntity["FiDataUpdateCoordinator"]):
    """Base for a Fi charging base."""

    def __init__(self, coordinator: FiDataUpdateCoordinator, base: Base) -> None:
        super().__init__(coordinator)
        self._base_id = base.base_id
        self._fallback = base

    @property
    def base(self) -> Base:
        return self.coordinator.data.get_base(self._base_id) or self._fallback

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self.base.base_id)},
            name=self.base.name,
            manufacturer=MANUFACTURER,
            model="Fi Base",
        )
