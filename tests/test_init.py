"""End-to-end setup of the config entry against a mocked Fi client."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import EVENT_STATE_CHANGED
from pytest_homeassistant.common import MockConfigEntry, async_capture_events

from custom_components.fitracking import STALE_GRACE
from custom_components.fitracking.api.exceptions import FiConnectionError
from custom_components.fitracking.api.models import Base, Device, FiData, LedColor, Pet, Stats
from custom_components.fitracking.const import DOMAIN, ENTRY_TITLE

ENTRY_DATA = {"username": "me@example.com", "password": "secret", "polling": "10"}


def _fi_data() -> FiData:
    pet = Pet(
        pet_id="p1",
        name="Rex",
        breed="Mixed",
        photo_url="https://example.invalid/rex.jpg",
        device=Device(
            device_id="d1",
            module_id="m1",
            build_id="b1",
            battery_percent=77,
            is_charging=False,
            led_enabled=False,
            led_color_hex="#ff0000",
            available_led_colors=(LedColor(code=8, hex_code="#ffffff"),),
            connection_state_type="ConnectedToBase",
            mode="NORMAL",
        ),
        activity_type="OngoingRest",
        latitude=10.5,
        longitude=20.5,
        place_name="Home",
        place_address="Somewhere",
        resting_since=datetime(2026, 9, 19, 17, 15, tzinfo=UTC),
        last_night_sleep_s=39823,
        stats={
            "DAILY": Stats(steps=435, goal=16000, distance_m=0.0, sleep_s=None, nap_s=None),
            "WEEKLY": Stats(steps=26742, goal=112000, distance_m=2546.0, sleep_s=98805, nap_s=35943),
            "MONTHLY": Stats(steps=26742, goal=480000, distance_m=2546.0, sleep_s=98805, nap_s=35943),
        },
        behavior_events={"barking": [datetime(2026, 9, 20, 1, 27, 28)]},
    )
    return FiData(pets=[pet], bases=[Base(base_id="b1", name="Kitchen", online=True)])


@pytest.fixture
def mock_client():
    with patch("custom_components.fitracking.FiClient", autospec=True) as client_cls:
        client = client_cls.return_value
        client.async_login = AsyncMock(return_value="u1")
        client.async_get_data = AsyncMock(return_value=_fi_data())
        yield client


async def _setup(hass) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_entry_sets_up(hass, mock_client):
    entry = await _setup(hass)
    assert entry.state is entry.state.LOADED
    assert mock_client.async_login.await_count == 1


async def test_an_unreachable_fi_at_setup_retries(hass, mock_client):
    mock_client.async_login.side_effect = FiConnectionError("Fi returned a malformed response")
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is entry.state.SETUP_RETRY


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        (" Me@Example.com ", ENTRY_TITLE),  # titled with its email before 2.13.1
        ("Dog collar", "Dog collar"),  # chosen by the user
    ],
)
async def test_an_email_title_is_replaced_before_signing_in(hass, mock_client, title, expected):
    seen_at_login = []
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, title=title)
    mock_client.async_login.side_effect = lambda: seen_at_login.append(entry.title)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.title == expected
    assert seen_at_login == [expected]


async def test_entry_unloads_cleanly(hass, mock_client):
    entry = await _setup(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is entry.state.NOT_LOADED


async def test_a_dropped_collar_reads_unknown_not_off(hass, mock_client):
    """A refresh without the collar must not report it as not charging or dark."""
    entry = await _setup(hass)
    assert hass.states.get("binary_sensor.rex_collar_battery_charging").state == "off"
    assert hass.states.get("light.rex_collar_light").state == "off"

    dropped = _fi_data()
    dropped.pets[0].device = None
    mock_client.async_get_data.return_value = dropped
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get("binary_sensor.rex_collar_battery_charging").state == "unknown"
    assert hass.states.get("light.rex_collar_light").state == "unknown"


@pytest.mark.parametrize(
    ("entity_id", "expected"),
    [
        ("sensor.rex_collar_battery_level", "77"),
        ("sensor.rex_weekly_sleep", "1647"),  # 98805s -> whole minutes
        ("sensor.rex_weekly_nap", "599"),  # 35943s
        ("sensor.rex_weekly_distance", "2.55"),  # unchanged: 2546 m -> km
        ("sensor.rex_last_night_sleep", "663.72"),
        ("sensor.rex_connected_to", "base"),
        ("sensor.rex_current_place_name", "Home"),
        ("sensor.kitchen_base", "Online"),
        ("binary_sensor.rex_collar_battery_charging", "off"),
        ("select.rex_lost_mode", "Safe"),
    ],
)
async def test_entity_states(hass, mock_client, entity_id, expected):
    await _setup(hass)
    state = hass.states.get(entity_id)
    assert state is not None, f"{entity_id} was never created"
    assert state.state == expected


async def test_the_day_bar_stays_live_but_out_of_the_recorder(hass, mock_client):
    """The Day card draws the live attributes; history only needs the phase."""
    await _setup(hass)
    state = hass.states.get("sensor.rex_day_phase")
    assert {"day_minutes", "reported_minutes", "totals", "segments"} <= set(state.attributes)
    assert state.state_info["unrecorded_attributes"] >= {"reported_minutes", "totals", "segments"}
    assert "day_minutes" not in state.state_info["unrecorded_attributes"]


async def test_absent_rest_reads_unknown_not_zero(hass, mock_client):
    """The whole point of the rewrite: no fabricated zeros."""
    await _setup(hass)
    assert hass.states.get("sensor.rex_daily_sleep").state == "unknown"


async def test_tracker_reports_position(hass, mock_client):
    await _setup(hass)
    state = hass.states.get("device_tracker.rex_tracker")
    assert state.attributes["latitude"] == 10.5
    assert state.attributes["longitude"] == 20.5


async def test_an_unchanged_fix_is_not_written_again(hass, mock_client):
    """TrackerEntity forces every write; a repeated fix must not become a row."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    before = hass.states.get("device_tracker.rex_tracker")
    # A repeat mutates last_reported on the very same State object.
    reported_before = before.last_reported
    events = async_capture_events(hass, EVENT_STATE_CHANGED)

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    after = hass.states.get("device_tracker.rex_tracker")
    assert not [event for event in events if event.data["entity_id"] == after.entity_id]
    assert after.last_changed == before.last_changed
    assert after.last_reported > reported_before


async def test_a_new_fix_is_written_without_resetting_last_changed(hass, mock_client):
    """Same zone, new position: a row for the move, but not a fresh last_changed."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    before = hass.states.get("device_tracker.rex_tracker")
    events = async_capture_events(hass, EVENT_STATE_CHANGED)

    moved = _fi_data()
    moved.pets[0].latitude = 10.6
    mock_client.async_get_data.return_value = moved
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    after = hass.states.get("device_tracker.rex_tracker")
    assert [event for event in events if event.data["entity_id"] == after.entity_id]
    assert after.attributes["latitude"] == 10.6
    assert after.state == before.state
    assert after.last_changed == before.last_changed


async def test_a_brief_outage_keeps_the_last_good_state(hass, mock_client):
    """Fi's gateway 502s for tens of seconds; entities should ride that out."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data

    mock_client.async_get_data.side_effect = FiConnectionError("Fi returned HTTP 502")
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.last_update_success
    assert hass.states.get("sensor.rex_collar_battery_level").state == "77"


async def test_a_sustained_outage_still_goes_unavailable(hass, mock_client):
    """The grace is a window, not a mute button."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    coordinator._last_success -= STALE_GRACE

    mock_client.async_get_data.side_effect = FiConnectionError("Fi returned HTTP 502")
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert not coordinator.last_update_success
    assert hass.states.get("sensor.rex_collar_battery_level").state == "unavailable"


async def test_behavior_sensor_counts_events(hass, mock_client):
    await _setup(hass)
    state = hass.states.get("sensor.rex_barking")
    assert state.state == "1"
    assert state.attributes["last_event"] == "2026-09-20T01:27:28"
