"""The Fi Tracking integration."""

import logging
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import FiAuthError, FiClient, FiConnectionError, FiData
from .const import (
    CONF_PASSWORD,
    CONF_POLLING_RATE,
    CONF_USERNAME,
    DEFAULT_POLLING_RATE,
    DOMAIN,
    ENTRY_TITLE,
    PLATFORMS,
)

LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type FiConfigEntry = ConfigEntry[FiDataUpdateCoordinator]

# Fi's gateway 502s in bursts of 10-40 seconds. Blanking every entity for that
# long is worse than holding values the collar itself only revises once a
# minute, so a brief outage keeps the last good data instead.
STALE_GRACE = timedelta(minutes=2)


async def async_setup_entry(hass: HomeAssistant, entry: FiConfigEntry) -> bool:
    _retitle_email_entry(hass, entry)

    # Fi authenticates with a cookie, so this entry gets its own jar rather
    # than sharing Home Assistant's pooled session.
    session = async_create_clientsession(hass)
    client = FiClient(session, entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD])

    try:
        await client.async_login()
    except FiAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except FiConnectionError as err:
        raise ConfigEntryNotReady(str(err)) from err

    # Options take precedence over the value captured at setup, so the options
    # flow actually takes effect (upstream only ever read entry.data).
    polling_rate = entry.options.get(CONF_POLLING_RATE, entry.data.get(CONF_POLLING_RATE, DEFAULT_POLLING_RATE))

    coordinator = FiDataUpdateCoordinator(hass, entry, client, int(polling_rate))
    await coordinator.async_config_entry_first_refresh()

    for pet in coordinator.data.pets:
        if pet.device is None:
            LOGGER.warning("Skipping a pet with no collar paired")

    entry.runtime_data = coordinator

    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


def _retitle_email_entry(hass: HomeAssistant, entry: FiConfigEntry) -> None:
    """Rename an entry still titled with its login email, as entries were
    before 2.13.1. Done before signing in, so the first not-ready or rejected
    sign-in warning already quotes the new title. A title the user chose stays."""
    if entry.title.strip().lower() == entry.data[CONF_USERNAME].strip().lower():
        hass.config_entries.async_update_entry(entry, title=ENTRY_TITLE)


async def async_reload_entry(hass: HomeAssistant, entry: FiConfigEntry) -> None:
    """Reload the entry so a changed polling rate takes effect immediately."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: FiConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


class FiDataUpdateCoordinator(DataUpdateCoordinator[FiData]):
    """Refreshes every pet and base on the configured interval."""

    config_entry: FiConfigEntry

    def __init__(self, hass: HomeAssistant, entry: FiConfigEntry, client: FiClient, polling_rate: int) -> None:
        self.client = client
        self._last_success: datetime | None = None
        super().__init__(
            hass,
            LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(seconds=polling_rate),
        )

    async def _async_update_data(self) -> FiData:
        try:
            data = await self.client.async_get_data(dt_util.start_of_local_day(), self.data)
        except FiAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except FiConnectionError as err:
            if self._within_grace():
                LOGGER.debug("Fi unreachable, keeping the last good data: %s", err)
                return self.data
            raise UpdateFailed(str(err)) from err
        self._last_success = dt_util.utcnow()
        return data

    def _within_grace(self) -> bool:
        """Whether a fresh-enough refresh exists to stand in for a failed one.

        Measured in time rather than in failed attempts so the polling rate
        cannot change how stale the data is allowed to get.
        """
        if self.data is None or self._last_success is None:
            return False
        return dt_util.utcnow() - self._last_success < STALE_GRACE
