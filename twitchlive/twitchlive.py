"""Maintain a live Twitch dashboard in each configured Discord server."""

import asyncio
import logging
import re
from contextlib import suppress
from datetime import datetime
from urllib.parse import quote

import discord
from discord.ext import tasks
from redbot.core import Config, commands

from .twitch_api import DecAPI, DecAPIError, TwitchStream

log = logging.getLogger("red.craigbot.twitchlive")
POLL_MINUTES = 2
MAX_STREAMERS = 25
TWITCH_PURPLE = 0x9146FF
UNKNOWN_MESSAGE = 10008


class TwitchLiveError(Exception):
    """A watchlist command or dashboard update could not be completed."""


def _username(value: str) -> str | None:
    name = value.strip().removeprefix("@").lower()
    return name if re.fullmatch(r"[a-z0-9_]{1,25}", name) else None


def _embed_text(value: str, limit: int) -> str:
    value = " ".join(value.split())
    value = discord.utils.escape_markdown(discord.utils.escape_mentions(value), ignore_links=False)
    encoded = value.encode("utf-16-le")
    if len(encoded) <= 2 * limit:
        return value
    shortened = encoded[: 2 * (limit - 1)].decode("utf-16-le", errors="ignore")
    return shortened.rstrip(" \\") + "…"


def _live_embed(
    streamers: dict[str, str],
    live: dict[str, TwitchStream | None],
    checked_at: datetime,
) -> discord.Embed:
    streams = [
        (login, stream)
        for login, user_id in streamers.items()
        if (stream := live.get(user_id)) is not None
    ]
    streams.sort(key=lambda entry: (-entry[1].viewer_count, entry[0]))
    embed = discord.Embed(title="Live on Twitch", color=TWITCH_PURPLE)
    if not streamers:
        embed.description = "This server's Twitch watchlist is empty."
        return embed

    embed.timestamp = checked_at
    embed.set_footer(text="Last checked")
    if not streams:
        embed.description = "None of the watched streamers are live right now."
        return embed

    embed.description = f"**{len(streams)} of {len(streamers)} live**"
    # Budget for Discord's total embed limit, including multi-unit emoji.
    field_budget = min(500, (5900 - len(embed)) // len(streams))
    for login, stream in streams:
        name = discord.utils.escape_markdown(login)
        link = f"**[{name}](https://www.twitch.tv/{quote(login, safe='')})**"
        viewers = "viewer" if stream.viewer_count == 1 else "viewers"
        started = discord.utils.format_dt(stream.started_at, "R")
        timing = f"{stream.viewer_count:,} {viewers} · Started {started}"
        category = _embed_text(stream.game_name, 50) or "No category"
        category_length = len(category.encode("utf-16-le")) // 2
        title_budget = field_budget - len(link) - len(timing) - category_length - 6
        title = _embed_text(stream.title, title_budget) or "Untitled stream"
        # Discord renders links in field values. The placeholder keeps the heading blank.
        embed.add_field(
            name="\u200b",
            value=f"{link}\n{title}\n{category} · {timing}",
            inline=False,
        )
    return embed


def _dashboard_channel(guild: discord.Guild, dashboard: dict) -> discord.TextChannel | None:
    channel_id = dashboard.get("channel_id")
    channel = guild.get_channel(channel_id) if channel_id is not None else None
    return channel if isinstance(channel, discord.TextChannel) else None


def _check_dashboard_permissions(channel: discord.TextChannel) -> None:
    if channel.guild.me is None:
        raise TwitchLiveError("I couldn't check my permissions in the dashboard channel.")
    permissions = channel.permissions_for(channel.guild.me)
    if not (permissions.view_channel and permissions.send_messages and permissions.embed_links):
        raise TwitchLiveError("I need View Channel, Send Messages, and Embed Links in that channel.")


class AddStreamerModal(discord.ui.Modal, title="Add Twitch streamer"):
    username = discord.ui.TextInput(label="Twitch username", max_length=26)

    def __init__(self, cog: "TwitchLive", message_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.message_id = message_id

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            async with self.cog._lock:
                await self.cog._check_dashboard_access(interaction, self.message_id)
                reply = await self.cog._add_to_watchlist(interaction.guild, self.username.value)
        except (TwitchLiveError, DecAPIError) as exc:
            reply = str(exc)
        except Exception:
            log.exception("TwitchLive dashboard add failed")
            reply = "I couldn't complete the request. Check the watchlist before trying again."
        await interaction.edit_original_response(content=reply)


class WatchlistManageView(discord.ui.View):
    def __init__(
        self,
        cog: "TwitchLive",
        message_id: int,
        manager_id: int,
        streamers: dict[str, str],
        *,
        selected: str | None = None,
    ):
        super().__init__(timeout=300)
        self.cog = cog
        self.message_id = message_id
        self.manager_id = manager_id
        self.streamers = streamers
        self.selected = selected
        self._updates = asyncio.Lock()
        self.choose.options = [
            discord.SelectOption(label=login, value=login, default=login == selected)
            for login in sorted(streamers)
        ]
        if selected is not None:
            self.remove.label = f"Remove {selected}"
            self.remove.disabled = False

    @property
    def heading(self) -> str:
        return f"**Twitch watchlist ({len(self.streamers)}/{MAX_STREAMERS})**"

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.manager_id:
            return True
        await interaction.response.send_message(
            "Open your own Manage Watchlist panel from the dashboard.", ephemeral=True
        )
        return False

    async def _replace(
        self,
        interaction: discord.Interaction,
        content: str,
        view: "WatchlistManageView | None" = None,
    ):
        # Each replacement binds its Remove button to one selection.
        self.stop()
        await interaction.edit_original_response(content=content, view=view)

    @discord.ui.select(placeholder="Select a streamer to remove", row=0)
    async def choose(self, interaction: discord.Interaction, select: discord.ui.Select):
        login = select.values[0]
        await interaction.response.defer()
        async with self._updates:
            if self.is_finished():
                return
            try:
                await self.cog._check_dashboard_access(interaction, self.message_id)
            except TwitchLiveError as exc:
                await self._replace(interaction, str(exc))
                return
            if login not in self.streamers:
                await self._replace(interaction, "Open Manage Watchlist to see the current list.")
                return
            view = WatchlistManageView(
                self.cog, self.message_id, self.manager_id, self.streamers, selected=login
            )
            await self._replace(interaction, view.heading, view)

    @discord.ui.button(label="Remove", style=discord.ButtonStyle.danger, disabled=True, row=1)
    async def remove(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        async with self._updates:
            if self.is_finished() or self.selected is None:
                return
            try:
                async with self.cog._lock:
                    await self.cog._check_dashboard_access(interaction, self.message_id)
                    reply, streamers = await self.cog._remove_from_watchlist(
                        interaction.guild, self.selected, expected_user_id=self.streamers[self.selected]
                    )
            except TwitchLiveError as exc:
                await self._replace(interaction, str(exc))
                return
            except Exception:
                log.exception("TwitchLive dashboard removal failed")
                await self._replace(
                    interaction, "I couldn't complete the request. Open Manage Watchlist to check the list."
                )
                return

            if streamers:
                view = WatchlistManageView(self.cog, self.message_id, self.manager_id, streamers)
                await self._replace(interaction, f"{view.heading}\n{reply}", view)
            else:
                await self._replace(interaction, f"{reply}\nThe Twitch watchlist is empty.")


class TwitchDashboardView(discord.ui.View):
    def __init__(self, cog: "TwitchLive"):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(
        label="Add Streamer",
        style=discord.ButtonStyle.secondary,
        custom_id="craigbot:twitchlive:add",
    )
    async def add_streamer(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            if interaction.message is None:
                raise TwitchLiveError("Open the current Twitch dashboard to add a streamer.")
            await self.cog._check_dashboard_access(interaction, interaction.message.id)
        except TwitchLiveError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_modal(AddStreamerModal(self.cog, interaction.message.id))

    @discord.ui.button(
        label="Manage Watchlist",
        style=discord.ButtonStyle.secondary,
        custom_id="craigbot:twitchlive:manage",
    )
    async def manage_watchlist(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if interaction.message is None:
                raise TwitchLiveError("Open the current Twitch dashboard to manage the watchlist.")
            await self.cog._check_dashboard_access(interaction, interaction.message.id)
        except TwitchLiveError as exc:
            await interaction.edit_original_response(content=str(exc))
            return
        streamers = await self.cog.config.guild(interaction.guild).streamers()
        if not streamers:
            await interaction.edit_original_response(
                content="The Twitch watchlist is empty. Use **Add Streamer** to add an account."
            )
            return
        view = WatchlistManageView(self.cog, interaction.message.id, interaction.user.id, streamers)
        await interaction.edit_original_response(content=view.heading, view=view)


class TwitchLive(commands.Cog):
    """Keep a Discord channel updated with live Twitch streams."""

    def __init__(self, bot):
        self.bot = bot
        self.config = Config.get_conf(self, identifier=2026120501, force_registration=True)
        self.config.register_guild(streamers={}, dashboard={})
        self._api = DecAPI()
        self._lock = asyncio.Lock()
        self._next_dashboard = 0
        self._dashboard_view = TwitchDashboardView(self)
        self._dashboard_components = TwitchDashboardView(self)
        # Serialize these buttons without registering a second handler on each message.
        self._dashboard_components.stop()

    async def cog_load(self):
        self.bot.add_view(self._dashboard_view)
        self._scheduler.start()

    async def cog_unload(self):
        self._dashboard_view.stop()
        # Let a dashboard write finish before stopping the loop and closing Twitch access.
        async with self._lock:
            task = self._scheduler.get_task()
            self._scheduler.cancel()
            await self._api.close()
        if task is not None:
            with suppress(asyncio.CancelledError):
                await task

    async def red_delete_data_for_user(self, *, requester, user_id: int):
        """No Discord user data is stored."""

    async def _check_dashboard_access(self, interaction: discord.Interaction, message_id: int):
        if self._dashboard_view.is_finished():
            raise TwitchLiveError("TwitchLive has reloaded. Reopen the controls from the dashboard.")
        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            raise TwitchLiveError("Open the Twitch dashboard in your server.")
        if await self.bot.cog_disabled_in_guild(self, guild):
            raise TwitchLiveError("TwitchLive is disabled in this server.")
        permissions = interaction.permissions
        can_manage = (
            permissions.manage_guild
            or permissions.administrator
            or await self.bot.is_owner(member)
            or await self.bot.is_admin(member)
        )
        if not can_manage:
            raise TwitchLiveError("You need Manage Server or Red admin access to change the watchlist.")
        if not await self.bot.allowed_by_whitelist_blacklist(member):
            raise TwitchLiveError("You don't have access to manage the watchlist here.")
        dashboard = await self.config.guild(guild).dashboard()
        if dashboard.get("message_id") != message_id or dashboard.get("channel_id") != interaction.channel_id:
            raise TwitchLiveError("Open the current Twitch dashboard to manage the watchlist.")

    @tasks.loop(minutes=POLL_MINUTES)
    async def _scheduler(self):
        try:
            async with self._lock:
                await self._poll()
        except DecAPIError as exc:
            log.warning("DecAPI live check failed: %s", exc)
        except Exception:
            log.exception("TwitchLive polling failed")

    @_scheduler.before_loop
    async def _before_scheduler(self):
        await self.bot.wait_until_red_ready()

    async def _poll(self):
        dashboards = []
        for guild_id, settings in (await self.config.all_guilds()).items():
            if not settings["dashboard"]:
                continue
            guild = self.bot.get_guild(guild_id)
            if guild is None or guild.unavailable or await self.bot.cog_disabled_in_guild(self, guild):
                continue
            channel = _dashboard_channel(guild, settings["dashboard"])
            if channel is not None:
                dashboards.append((channel, settings))
        if not dashboards:
            return

        # Give each server a turn at the front when DecAPI limits a busy poll.
        start = self._next_dashboard % len(dashboards)
        self._next_dashboard = start + 1
        checked = set()
        live = {}
        for channel, settings in dashboards[start:] + dashboards[:start]:
            user_ids = set(settings["streamers"].values())
            pending = user_ids.difference(checked)
            if pending:
                live.update(await self._api.get_streams(sorted(pending)))
                checked.update(pending)
            if not user_ids.issubset(live):
                continue
            try:
                embed = _live_embed(settings["streamers"], live, discord.utils.utcnow())
                await self._write_dashboard(channel, settings["dashboard"]["message_id"], embed)
            except (TwitchLiveError, discord.HTTPException) as exc:
                log.warning("Couldn't update Twitch dashboard in channel %s: %s", channel.id, exc)
        if missing := checked.difference(live):
            log.warning("DecAPI could not check %s watched accounts; retaining affected dashboards", len(missing))

    async def _write_dashboard(
        self, channel: discord.TextChannel, message_id: int | None, embed: discord.Embed
    ) -> int:
        _check_dashboard_permissions(channel)
        allowed_mentions = discord.AllowedMentions.none()
        if message_id is not None:
            message = channel.get_partial_message(message_id)
            try:
                await message.edit(
                    embed=embed, view=self._dashboard_components, allowed_mentions=allowed_mentions
                )
                return message_id
            except discord.NotFound as exc:
                if exc.code != UNKNOWN_MESSAGE:
                    raise

        message = await channel.send(
            embed=embed, view=self._dashboard_components, allowed_mentions=allowed_mentions, silent=True
        )
        try:
            await self.config.guild(channel.guild).dashboard.set(
                {"channel_id": channel.id, "message_id": message.id}
            )
        except Exception:
            with suppress(discord.HTTPException):
                await message.delete()
            raise
        return message.id

    async def _current_embed(self, streamers: dict[str, str]) -> discord.Embed:
        user_ids = set(streamers.values())
        live = await self._api.get_streams(sorted(user_ids)) if user_ids else {}
        if not user_ids.issubset(live):
            raise DecAPIError("DecAPI couldn't check every account on the watchlist. Try again shortly.")
        return _live_embed(streamers, live, discord.utils.utcnow())

    async def _refresh(self, guild: discord.Guild, settings: dict) -> None:
        channel = _dashboard_channel(guild, settings["dashboard"])
        if channel is None:
            raise TwitchLiveError("Choose a dashboard channel with `twitchlive channel #channel`.")
        _check_dashboard_permissions(channel)
        embed = await self._current_embed(settings["streamers"])
        await self._write_dashboard(channel, settings["dashboard"]["message_id"], embed)

    async def _refresh_after_change(self, guild: discord.Guild, settings: dict) -> str:
        if not settings["dashboard"]:
            return ""
        try:
            await self._refresh(guild, settings)
        except (TwitchLiveError, DecAPIError) as exc:
            return f" Dashboard update failed. {exc}"
        except discord.HTTPException:
            return " Discord couldn't update the dashboard. Try `twitchlive refresh` again later."
        return ""

    async def _add_to_watchlist(self, guild: discord.Guild, username: str) -> str:
        """Add or rename an account with the cog lock held."""
        login = _username(username)
        if login is None:
            raise TwitchLiveError("Enter a Twitch username, such as `twitchdev`.")
        config = self.config.guild(guild)
        settings = await config.all()
        streamers = settings["streamers"]
        if login in streamers:
            raise TwitchLiveError(f"`{login}` is already on the watchlist.")
        user_id = await self._api.get_user_id(login)
        if user_id is None:
            raise TwitchLiveError(f"I couldn't find the Twitch account `{login}`.")
        previous_login = next((name for name, saved_id in streamers.items() if saved_id == user_id), None)
        if previous_login is not None:
            del streamers[previous_login]
            reply = f"Updated Twitch username `{previous_login}` to `{login}`."
        else:
            if len(streamers) >= MAX_STREAMERS:
                raise TwitchLiveError(f"This server can watch up to {MAX_STREAMERS} Twitch accounts.")
            reply = f"Added `{login}` to the Twitch watchlist."
        streamers[login] = user_id
        await config.streamers.set(streamers)
        note = await self._refresh_after_change(guild, settings)
        return f"{reply}{note}"

    async def _remove_from_watchlist(
        self, guild: discord.Guild, login: str, *, expected_user_id: str | None = None
    ) -> tuple[str, dict[str, str]]:
        """Remove an account with the cog lock held."""
        config = self.config.guild(guild)
        settings = await config.all()
        streamers = settings["streamers"]
        if expected_user_id is not None and streamers.get(login) != expected_user_id:
            raise TwitchLiveError("That watchlist entry changed. Reopen Manage Watchlist and select it again.")
        if login not in streamers:
            raise TwitchLiveError(f"No watchlist entry for `{login}`.")
        del streamers[login]
        await config.streamers.set(streamers)
        note = await self._refresh_after_change(guild, settings)
        return f"Removed `{login}` from the Twitch watchlist.{note}", streamers

    @commands.group(invoke_without_command=True)
    @commands.guild_only()
    @commands.cooldown(1, 15, commands.BucketType.guild)
    async def twitchlive(self, ctx: commands.Context):
        """See which of this server's watched Twitch streamers are live."""
        if not ctx.channel.permissions_for(ctx.me).embed_links:
            await ctx.send("I need Embed Links to show live streams in this channel.")
            return
        try:
            async with self._lock:
                embed = await self._current_embed(await self.config.guild(ctx.guild).streamers())
        except DecAPIError as exc:
            await ctx.send(str(exc))
            return
        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @twitchlive.command(name="list")
    async def watchlist(self, ctx: commands.Context):
        """List the Twitch usernames watched in this server."""
        streamers = await self.config.guild(ctx.guild).streamers()
        if not streamers:
            await ctx.send("This server's Twitch watchlist is empty.")
            return
        names = ", ".join(f"`{name}`" for name in sorted(streamers))
        await ctx.send(f"**Twitch watchlist ({len(streamers)}/{MAX_STREAMERS})**\n{names}")

    @twitchlive.command(name="add")
    @commands.admin_or_permissions(manage_guild=True)
    async def add_streamer(self, ctx: commands.Context, username: str):
        """Add a Twitch username to the watchlist."""
        try:
            async with self._lock:
                reply = await self._add_to_watchlist(ctx.guild, username)
        except (TwitchLiveError, DecAPIError) as exc:
            reply = str(exc)
        await ctx.send(reply)

    @twitchlive.command(name="remove")
    @commands.admin_or_permissions(manage_guild=True)
    async def remove_streamer(self, ctx: commands.Context, username: str):
        """Remove a Twitch username shown in the watchlist."""
        login = _username(username)
        if login is None:
            await ctx.send("Enter a Twitch username from the watchlist.")
            return

        try:
            async with self._lock:
                reply, _ = await self._remove_from_watchlist(ctx.guild, login)
        except TwitchLiveError as exc:
            reply = f"{exc} See `{ctx.clean_prefix}twitchlive list`."
        await ctx.send(reply)

    @twitchlive.command(name="channel")
    @commands.admin_or_permissions(manage_guild=True)
    async def set_channel(self, ctx: commands.Context, channel: discord.TextChannel):
        """Post the dashboard in the selected Discord text channel."""
        old_link = None
        try:
            _check_dashboard_permissions(channel)
            async with self._lock:
                settings = await self.config.guild(ctx.guild).all()
                previous = settings["dashboard"]
                old_channel = _dashboard_channel(ctx.guild, previous)
                old_message_id = previous.get("message_id")
                message_id = old_message_id if channel == old_channel else None
                embed = await self._current_embed(settings["streamers"])
                message_id = await self._write_dashboard(channel, message_id, embed)
                if old_channel is not None and old_channel != channel and old_message_id is not None:
                    old_message = old_channel.get_partial_message(old_message_id)
                    try:
                        await old_message.delete()
                    except discord.NotFound:
                        pass
                    except discord.HTTPException:
                        old_link = old_message.jump_url
        except (TwitchLiveError, DecAPIError) as exc:
            await ctx.send(str(exc))
            return
        except discord.HTTPException:
            await ctx.send("Discord couldn't post or update the dashboard in that channel.")
            return
        dashboard_link = channel.get_partial_message(message_id).jump_url
        reply = f"Twitch dashboard set to {channel.mention}. [Open dashboard]({dashboard_link})"
        if old_link:
            reply += f" I couldn't remove the [old dashboard]({old_link})."
        await ctx.send(reply, allowed_mentions=discord.AllowedMentions.none())

    @twitchlive.command(name="refresh")
    @commands.admin_or_permissions(manage_guild=True)
    async def refresh(self, ctx: commands.Context):
        """Check Twitch now and update the live dashboard."""
        try:
            async with self._lock:
                settings = await self.config.guild(ctx.guild).all()
                await self._refresh(ctx.guild, settings)
        except (TwitchLiveError, DecAPIError) as exc:
            await ctx.send(str(exc))
            return
        except discord.HTTPException:
            await ctx.send("Discord couldn't update the Twitch dashboard.")
            return
        await ctx.send("Twitch dashboard updated.")
