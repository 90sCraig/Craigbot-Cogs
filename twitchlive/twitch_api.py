"""Look up public Twitch stream information through DecAPI."""

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import aiohttp

DECAPI_URL = "https://decapi.me/twitch"
OFFLINE = "craigbot-twitch-offline"
CACHE_SECONDS = 20
MAX_CONCURRENT_STREAMS = 8
USER_ID = re.compile(r"[1-9][0-9]{0,19}")
UPTIME_PART = re.compile(r"([0-9]{1,4}) (year|month|week|day|hour|minute|second)s?")
SECONDS_PER_UNIT = {
    "year": 365 * 86400,
    "month": 30 * 86400,
    "week": 7 * 86400,
    "day": 86400,
    "hour": 3600,
    "minute": 60,
    "second": 1,
}
ERROR_PREFIXES = (
    "[Error from Twitch API]",
    "Unable to get stream information for ",
    "An error occurred loading the requested data.",
    "An error occurred retrieving data from the API.",
)

log = logging.getLogger("red.craigbot.twitchlive")


class DecAPIError(Exception):
    """DecAPI did not return usable data."""


@dataclass(frozen=True)
class TwitchStream:
    title: str
    game_name: str
    viewer_count: int
    started_at: datetime


def _uptime_delta(value: str) -> timedelta:
    # DecAPI returns an empty duration in the first second of a live stream.
    if not value:
        return timedelta(0)
    seconds = 0
    remaining_units = list(SECONDS_PER_UNIT)
    for part in value.split(", "):
        match = UPTIME_PART.fullmatch(part)
        if match is None or match[2] not in remaining_units:
            raise DecAPIError("DecAPI returned an invalid Twitch stream duration.")
        amount, unit = match.groups()
        seconds += int(amount) * SECONDS_PER_UNIT[unit]
        remaining_units = remaining_units[remaining_units.index(unit) + 1 :]
    return timedelta(seconds=seconds)


def _retry_delay(header: str) -> float:
    if header.isascii() and header.isdigit() and len(header) <= 9:
        return max(1, int(header))
    try:
        retry_at = parsedate_to_datetime(header)
        return max(1, (retry_at - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 60


class DecAPI:
    def __init__(self):
        self._session: aiohttp.ClientSession | None = None
        self._closed = False
        self._stream_checks = asyncio.Semaphore(MAX_CONCURRENT_STREAMS)
        self._retry_at = 0.0
        self._stream_cache: dict[str, tuple[float, TwitchStream | None]] = {}

    async def close(self) -> None:
        self._closed = True
        if self._session is not None:
            await self._session.close()
            self._session = None
        self._stream_cache.clear()

    async def get_user_id(self, login: str) -> str | None:
        """Resolve a Twitch username, returning None for a confirmed missing account."""
        if not re.fullmatch(r"[a-z0-9_]{1,25}", login):
            raise DecAPIError("Enter a valid Twitch username.")
        status, value = await self._request("id", login, allow_bad_request=True)
        if status == 200 and USER_ID.fullmatch(value):
            return value
        not_found = f"User not found: {login}"
        if status == 200 and value == not_found:
            return None
        if status == 400 and value == f"Invalid Twitch username specified: {login}":
            # This endpoint reports upstream failures as a 400 too. Confirm a miss
            # with the account creation endpoint before telling a user it is invalid.
            _, account = await self._request("creation", login)
            if account == not_found:
                return None
        raise DecAPIError("DecAPI could not verify that Twitch username. Try again shortly.")

    async def get_streams(self, user_ids: list[str]) -> dict[str, TwitchStream | None]:
        """Return successful checks, with None representing a confirmed offline stream."""
        if self._closed:
            raise DecAPIError("TwitchLive is shutting down.")
        now = time.monotonic()
        self._stream_cache = {
            user_id: entry for user_id, entry in self._stream_cache.items() if entry[0] > now
        }
        user_ids = list(dict.fromkeys(user_ids))
        checks = {
            user_id: self._stream_cache[user_id][1]
            for user_id in user_ids
            if user_id in self._stream_cache
        }
        pending = [user_id for user_id in user_ids if user_id not in checks]
        if self._retry_at > now:
            return checks
        results = await asyncio.gather(
            *(self._get_stream(user_id) for user_id in pending), return_exceptions=True
        )
        expires_at = time.monotonic() + CACHE_SECONDS
        for user_id, result in zip(pending, results):
            if isinstance(result, DecAPIError):
                log.debug("DecAPI stream check failed for Twitch account %s: %s", user_id, result)
                continue
            if isinstance(result, BaseException):
                raise result
            checks[user_id] = result
            self._stream_cache[user_id] = (expires_at, result)
        return checks

    async def _get_stream(self, user_id: str) -> TwitchStream | None:
        if not isinstance(user_id, str) or USER_ID.fullmatch(user_id) is None:
            raise DecAPIError("Invalid Twitch account ID.")
        async with self._stream_checks:
            id_params = {"id": "true"}
            _, uptime = await self._request(
                "uptime", user_id, params={**id_params, "offline_msg": OFFLINE, "precision": "7"}
            )
            if uptime == OFFLINE:
                return None
            try:
                started_at = datetime.now(timezone.utc) - _uptime_delta(uptime)
            except OverflowError:
                raise DecAPIError("DecAPI returned an invalid Twitch stream duration.") from None
            _, viewers = await self._request("viewercount", user_id, params=id_params)
            if viewers == f"{user_id} is offline":
                return None
            if not re.fullmatch(r"[0-9]{1,12}", viewers):
                raise DecAPIError("DecAPI returned an invalid Twitch viewer count.")
            _, title = await self._request("title", user_id, params=id_params)
            _, category = await self._request("game", user_id, params=id_params)
        return TwitchStream(title, category, int(viewers), started_at)

    async def _request(
        self,
        endpoint: str,
        account: str,
        *,
        params: dict[str, str] | None = None,
        allow_bad_request: bool = False,
    ) -> tuple[int, str]:
        if self._closed:
            raise DecAPIError("TwitchLive is shutting down.")
        if self._retry_at > time.monotonic():
            raise DecAPIError("DecAPI is rate limiting Twitch requests. Try again shortly.")
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=8),
                headers={"Accept": "text/plain", "User-Agent": "Craigbot-TwitchLive/1.0"},
            )
        query = {"lang": "en", **(params or {})}
        try:
            async with self._session.get(
                f"{DECAPI_URL}/{endpoint}/{account}", params=query, allow_redirects=False
            ) as response:
                status = response.status
                if status == 429:
                    self._retry_at = max(
                        self._retry_at,
                        time.monotonic() + _retry_delay(response.headers.get("Retry-After", "")),
                    )
                    raise DecAPIError("DecAPI is rate limiting Twitch requests. Try again shortly.")
                if status != 200 and not (allow_bad_request and status == 400):
                    raise DecAPIError(f"DecAPI could not complete the Twitch request (HTTP {status}).")
                if response.content_type != "text/plain":
                    raise DecAPIError("DecAPI returned an unexpected Twitch response.")
                value = (await response.text()).strip()
                if value.startswith(ERROR_PREFIXES):
                    raise DecAPIError("DecAPI could not retrieve data from Twitch. Try again shortly.")
                return status, value
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            raise DecAPIError("Could not get a valid response from DecAPI. Try again shortly.") from None
