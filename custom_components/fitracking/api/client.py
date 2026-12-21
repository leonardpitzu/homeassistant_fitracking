"""Async client for Fi's GraphQL API.

Replaces pytryfi, which initialised a process-wide Sentry client pointed at a
third-party DSN, swallowed every failure into it, and never re-authenticated
once Fi expired the session.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from aiohttp import ClientError, ClientResponse, ClientResponseError, ClientSession, ClientTimeout

from . import queries
from .exceptions import FiAuthError, FiConnectionError, FiTransientError
from .models import BOUNDARY_NIGHTS, Base, FiData, Pet

LOGGER = logging.getLogger(__name__)

API_BASE = "https://api.tryfi.com"
LOGIN_URL = f"{API_BASE}/auth/login"
GRAPHQL_URL = f"{API_BASE}/graphql"
TIMEOUT = ClientTimeout(total=30)

# Fi's gateway answers 502 in short bursts. Those come back instantly, so a
# couple of quick retries cost far less than every entity going unavailable.
# A timeout is not retried -- it has already spent its 30 seconds.
TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})
RETRY_DELAYS = (0.5, 2.0)


class FiClient:
    """Talks to Fi. Owns its own cookie jar via the session handed in."""

    def __init__(self, session: ClientSession, email: str, password: str) -> None:
        self._session = session
        self._email = email
        self._password = password
        self._login_lock = asyncio.Lock()

    async def async_login(self) -> None:
        """Authenticate and keep the session cookie."""
        async with self._login_lock:
            try:
                async with self._session.post(
                    LOGIN_URL,
                    data={"email": self._email, "password": self._password},
                    timeout=TIMEOUT,
                ) as response:
                    # A gateway failure answers with an HTML page; the status
                    # says more than parsing it would.
                    if response.status >= 500:
                        raise FiConnectionError(f"Fi login failed: HTTP {response.status}")
                    payload = await _async_json(response)
                    if response.status in (400, 401, 403):
                        raise FiAuthError(_login_error(payload) or "Fi rejected the credentials")
                    response.raise_for_status()
            except ClientResponseError as err:
                raise FiConnectionError(f"Fi login failed: HTTP {err.status}") from err
            except (ClientError, TimeoutError) as err:
                raise FiConnectionError(f"Could not reach Fi: {err}") from err

            if not isinstance(payload, dict):
                raise FiConnectionError("Fi returned a malformed response")
            if error := _login_error(payload):
                raise FiAuthError(error)
            # Fi answers 200 with no userId when it has not actually signed in.
            if not payload.get("userId"):
                raise FiAuthError("Fi login returned no user id")

    async def _async_graphql(self, document: str, variables: dict | None = None, *, retry_auth: bool = True) -> dict:
        """POST a document, riding out Fi's brief gateway failures."""
        for delay in RETRY_DELAYS:
            try:
                return await self._async_attempt(document, variables, retry_auth=retry_auth)
            except FiTransientError as err:
                LOGGER.debug("Retrying Fi request in %ss: %s", delay, err)
                await asyncio.sleep(delay)
        # Whatever the last attempt raises is the one the caller sees.
        return await self._async_attempt(document, variables, retry_auth=retry_auth)

    async def _async_attempt(self, document: str, variables: dict | None = None, *, retry_auth: bool = True) -> dict:
        """One POST. Re-authenticates once if Fi expired the session."""
        body: dict = {"query": document}
        if variables is not None:
            body["variables"] = variables
        try:
            async with self._session.post(GRAPHQL_URL, json=body, timeout=TIMEOUT) as response:
                if response.status in (401, 403):
                    if not retry_auth:
                        raise FiAuthError("Fi rejected the session")
                    LOGGER.debug("Fi session expired, re-authenticating")
                    await self.async_login()
                    return await self._async_attempt(document, variables, retry_auth=False)
                if response.status in TRANSIENT_STATUSES:
                    raise FiTransientError(f"Fi returned HTTP {response.status}")
                if response.status >= 500:
                    raise FiConnectionError(f"Fi returned HTTP {response.status}")
                # Apollo reports validation errors as HTTP 400 with a usable body.
                payload = await _async_json(response)
        except (ClientError, TimeoutError) as err:
            raise FiConnectionError(f"Could not reach Fi: {err}") from err

        if not isinstance(payload, dict):
            raise FiConnectionError("Fi returned a malformed response")
        # Errors can accompany partial data, so they are logged, not raised,
        # unless nothing usable came back at all.
        if errors := payload.get("errors"):
            messages = "; ".join(str(item.get("message", item))[:200] for item in errors)
            if payload.get("data") is None:
                raise FiConnectionError(f"Fi query failed: {messages}")
            LOGGER.debug("Fi returned partial data: %s", messages)
        return payload.get("data") or {}

    async def async_get_data(self, midnight: datetime, previous: FiData | None = None) -> FiData:
        """Fetch every pet and base. One request for the household, one per pet.

        Pets already known are updated in place rather than rebuilt, so a
        detail request that fails leaves the last good statistics standing
        instead of blanking them to `unknown`.
        """
        data = await self._async_graphql(queries.HOUSEHOLDS)
        known = {pet.pet_id: pet for pet in (previous.pets if previous else ())}
        pets: list[Pet] = []
        bases: list[Base] = []
        for entry in (data.get("currentUser") or {}).get("userHouseholds") or []:
            household = entry.get("household") or {}
            for raw in household.get("pets") or []:
                if (pet := known.get(raw.get("id"))) is not None:
                    pet.apply_profile(raw)
                else:
                    pet = Pet.parse_profile(raw)
                if pet is not None:
                    pets.append(pet)
            for raw in household.get("bases") or []:
                if (base := Base.parse(raw)) is not None:
                    bases.append(base)

        nights = {
            "tonight": _fi_date(midnight),
            "lastNight": _fi_date(midnight - timedelta(days=1)),
            "priorNight": _fi_date(midnight - timedelta(days=2)),
        }
        results = await asyncio.gather(
            *(self._async_pet_detail(pet, midnight, nights) for pet in pets),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, Exception):
                # The pet keeps whatever the last good refresh gave it.
                # No pet name: logs end up attached to bug reports.
                LOGGER.warning("Could not refresh a pet: %s", result)
        return FiData(pets=pets, bases=bases)

    async def _async_pet_detail(self, pet: Pet, midnight: datetime, nights: dict[str, str]) -> None:
        # The nights across the week's and month's start are keyed by Fi's own
        # period starts, which only a response carries. The first request goes
        # out on the calendar's; if Fi's differ, it is asked once more.
        for _ in range(2):
            eves = _boundary_eves(pet, midnight)
            data = await self._async_graphql(queries.PET_DETAIL, {"petId": pet.pet_id} | nights | eves)
            # Fi can answer with errors alongside a null pet. That is a failed
            # refresh, not a pet with nothing to report.
            if not data.get("pet"):
                raise FiConnectionError("Fi returned no detail for this pet")
            pet.apply_detail(data, midnight, datetime.now(UTC))
            if _boundary_eves(pet, midnight) == eves:
                return

    async def async_set_led(self, module_id: str, enabled: bool) -> None:
        await self._async_graphql(
            queries.SET_DEVICE_OPS,
            {"input": {"moduleId": module_id, "ledEnabled": enabled}},
        )

    async def async_set_led_color(self, module_id: str, color_code: int) -> None:
        await self._async_graphql(queries.SET_LED_COLOR, {"moduleId": module_id, "ledColorCode": int(color_code)})

    async def async_set_lost_mode(self, module_id: str, lost: bool) -> None:
        mode = queries.PET_MODE_LOST if lost else queries.PET_MODE_NORMAL
        await self._async_graphql(queries.SET_DEVICE_OPS, {"input": {"moduleId": module_id, "mode": mode}})


def _boundary_eves(pet: Pet, midnight: datetime) -> dict[str, str]:
    """The evening before each of the pet's periods began, as Fi keys a night."""
    calendar = {
        "WEEKLY": midnight - timedelta(days=midnight.weekday()),
        "MONTHLY": midnight.replace(day=1),
    }
    eves = {}
    for period, alias in BOUNDARY_NIGHTS.items():
        start = pet.period_starts.get(period, calendar[period]).astimezone(midnight.tzinfo)
        eve = (start - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        eves[alias] = _fi_date(eve)
    return eves


def _fi_date(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


async def _async_json(response: ClientResponse) -> object:
    """The body as JSON. An HTML page in its place (a gateway or CDN error) is
    a failed request, so setup retries and the stale grace covers it, rather
    than a JSONDecodeError nothing upstream expects."""
    try:
        return await response.json(content_type=None)
    except ValueError as err:
        raise FiConnectionError("Fi returned a malformed response") from err


def _login_error(payload: object) -> str | None:
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error)
    return str(error) if error else None
