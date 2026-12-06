"""Twitch Helix lookups using an app access token."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

import aiohttp

if TYPE_CHECKING:
    from redbot.core.bot import Red


TOKEN_URL = "https://id.twitch.tv/oauth2/token"
VALIDATE_URL = "https://id.twitch.tv/oauth2/validate"
HELIX_URL = "https://api.twitch.tv/helix"
BATCH_SIZE = 100
VALIDATE_SECONDS = 3600


class TwitchAPIError(Exception):
    """Twitch did not return usable data."""


class TwitchCredentialsError(TwitchAPIError):
    """The Twitch app credentials are missing or rejected."""


@dataclass(frozen=True)
class TwitchUser:
    user_id: str
    login: str
    display_name: str


@dataclass(frozen=True)
class TwitchStream:
    user_id: str
    login: str
    display_name: str
    title: str
    game_name: str
    viewer_count: int
    started_at: datetime


@dataclass(repr=False)
class _AppToken:
    credentials: tuple[str, str]
    access_token: str
    refresh_at: float
    validate_at: float = 0


class TwitchAPI:
    def __init__(self, bot: Red):
        self.bot = bot
        self._session: aiohttp.ClientSession | None = None
        self._token: _AppToken | None = None
        self._closed = False
        self._token_lock = asyncio.Lock()

    async def close(self) -> None:
        self._closed = True
        if self._session is not None:
            await self._session.close()
            self._session = None
        self._token = None

    async def get_users(self, logins: list[str]) -> dict[str, TwitchUser]:
        logins = list(dict.fromkeys(login.lower() for login in logins))
        users = {}
        for start in range(0, len(logins), BATCH_SIZE):
            params = [("login", login) for login in logins[start : start + BATCH_SIZE]]
            for row in await self._helix("users", params):
                try:
                    user = TwitchUser(row["id"], row["login"].lower(), row["display_name"])
                    if not all(isinstance(value, str) for value in (user.user_id, user.display_name)):
                        raise ValueError
                except (AttributeError, KeyError, ValueError):
                    raise TwitchAPIError("Twitch returned an invalid user record.") from None
                users[user.login] = user
        return users

    async def get_streams(self, user_ids: list[str]) -> dict[str, TwitchStream]:
        user_ids = list(dict.fromkeys(user_ids))
        streams = {}
        for start in range(0, len(user_ids), BATCH_SIZE):
            params = [("user_id", user_id) for user_id in user_ids[start : start + BATCH_SIZE]]
            params.extend([("first", str(BATCH_SIZE)), ("type", "live")])
            for row in await self._helix("streams", params):
                try:
                    stream = TwitchStream(
                        user_id=row["user_id"],
                        login=row["user_login"].lower(),
                        display_name=row["user_name"],
                        title=row["title"],
                        game_name=row["game_name"],
                        viewer_count=row["viewer_count"],
                        started_at=datetime.fromisoformat(row["started_at"].replace("Z", "+00:00")),
                    )
                    text_fields = (stream.user_id, stream.display_name, stream.title, stream.game_name)
                    if not all(isinstance(value, str) for value in text_fields):
                        raise ValueError
                    if type(stream.viewer_count) is not int or stream.started_at.tzinfo is None:
                        raise ValueError
                except (AttributeError, KeyError, TypeError, ValueError):
                    raise TwitchAPIError("Twitch returned an invalid stream record.") from None
                streams[stream.user_id] = stream
        return streams

    async def _helix(self, path: str, params: list[tuple[str, str]]) -> list[dict]:
        rejected_token = None
        while True:
            token = await self._get_token(rejected_token)
            status, payload = await self._request_json(
                "GET",
                f"{HELIX_URL}/{path}",
                params=params,
                headers={
                    "Client-Id": token.credentials[0],
                    "Authorization": f"Bearer {token.access_token}",
                },
            )
            if status != 401:
                break
            if rejected_token is not None:
                raise TwitchCredentialsError("Twitch rejected the app access token.")
            rejected_token = token

        if status != 200:
            raise TwitchAPIError(f"Twitch could not look up {path} (HTTP {status}).")
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise TwitchAPIError(f"Twitch returned an invalid {path} response.")
        return rows

    async def _get_token(self, rejected_token: _AppToken | None) -> _AppToken:
        async with self._token_lock:
            shared_tokens = await self.bot.get_shared_api_tokens("twitch")
            client_id = shared_tokens.get("client_id", "").strip()
            client_secret = shared_tokens.get("client_secret", "").strip()
            if not client_id or not client_secret:
                self._token = None
                raise TwitchCredentialsError("Set the Twitch app client_id and client_secret first.")

            credentials = (client_id, client_secret)
            token = self._token
            if (
                token is not None
                and token is not rejected_token
                and token.credentials == credentials
                and time.monotonic() < token.refresh_at
            ):
                if time.monotonic() < token.validate_at or await self._validate_token(token):
                    return token

            self._token = None
            status, payload = await self._request_json(
                "POST",
                TOKEN_URL,
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "grant_type": "client_credentials",
                },
            )
            if status in (400, 401, 403):
                raise TwitchCredentialsError("Twitch rejected the app client ID or secret.")
            if status != 200:
                raise TwitchAPIError(f"Twitch could not issue an app token (HTTP {status}).")
            if not isinstance(payload, dict):
                raise TwitchAPIError("Twitch returned an invalid app token response.")

            access_token = payload.get("access_token")
            expires_in = payload.get("expires_in")
            if not isinstance(access_token, str) or not access_token or type(expires_in) is not int:
                raise TwitchAPIError("Twitch returned an invalid app token response.")
            if expires_in <= 0:
                raise TwitchAPIError("Twitch returned an expired app token.")

            refresh_at = time.monotonic() + expires_in - min(60, expires_in / 2)
            token = _AppToken(credentials, access_token, refresh_at)
            if not await self._validate_token(token):
                raise TwitchCredentialsError("Twitch rejected the new app access token.")
            self._token = token
            return token

    async def _validate_token(self, token: _AppToken) -> bool:
        status, payload = await self._request_json(
            "GET", VALIDATE_URL, headers={"Authorization": f"OAuth {token.access_token}"}
        )
        if status == 401:
            return False
        if status != 200:
            raise TwitchAPIError(f"Twitch could not validate the app token (HTTP {status}).")
        if not isinstance(payload, dict) or payload.get("client_id") != token.credentials[0]:
            raise TwitchAPIError("Twitch returned an invalid app token validation response.")
        token.validate_at = time.monotonic() + VALIDATE_SECONDS
        return True

    async def _request_json(
        self,
        method: str,
        url: str,
        *,
        params: list[tuple[str, str]] | None = None,
        data: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, object]:
        if self._closed:
            raise TwitchAPIError("Twitch Live is shutting down.")
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))

        try:
            async with self._session.request(
                method, url, params=params, data=data, headers=headers, allow_redirects=False
            ) as response:
                if response.status == 429:
                    raise TwitchAPIError("Twitch is rate limiting requests. Try again shortly.")
                payload = await response.json() if response.status == 200 else None
                return response.status, payload
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            raise TwitchAPIError("Could not get a valid response from Twitch.") from None
