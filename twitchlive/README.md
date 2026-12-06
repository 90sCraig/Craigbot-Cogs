# TwitchLive

TwitchLive keeps a single message updated in a Discord text channel with the Twitch streamers your server follows who are currently live. Click a streamer's name to open their Twitch channel. The title, category, viewer count, and start time appear underneath.

The cog uses DecAPI's public Twitch endpoints. Installation only requires choosing a channel and adding streamers. [DecAPI Twitch endpoints](https://docs.decapi.me/twitch)

## Install and choose a channel

```text
[p]cog install Craigbot-cogs twitchlive
[p]load twitchlive
[p]twitchlive channel #live-streams
```

Use your bot's prefix. The bot needs **View Channel**, **Send Messages**, and **Embed Links** in the selected text channel. Each Discord server can watch up to 25 Twitch accounts. The watchlist and dashboard settings are kept across restarts.

For an existing installation, run `[p]cog update True twitchlive` to update and reload the cog. Your saved watchlist and dashboard carry over. The buttons appear at the next successful check, or you can run `[p]twitchlive refresh` to refresh the dashboard immediately.

## Manage the watchlist from the dashboard

Select **Add Streamer**, enter one Twitch username, and submit the form. Craigbot shows the result privately to you.

Select **Manage Watchlist** to open a private panel with all saved usernames, including accounts that are offline. Select an account and press **Remove** to confirm. Craigbot refreshes the panel after removal.

Both buttons require **Manage Server** or Red admin access.

## Commands

| Command | Purpose |
| --- | --- |
| `[p]twitchlive` | See who's currently live in this server's watchlist |
| `[p]twitchlive list` | See all Twitch accounts on the watchlist |
| `[p]twitchlive channel #channel` | Choose the text channel for the live list |
| `[p]twitchlive add USERNAME` | Add a Twitch account or update its saved username after a rename |
| `[p]twitchlive remove USERNAME` | Remove a Twitch username from the watchlist |
| `[p]twitchlive refresh` | Check Twitch and update the live list now |

Changing the channel or watchlist and refreshing the dashboard require **Manage Server** or Red admin access. The cog tracks accounts by Twitch ID. After an account changes usernames, run `twitchlive add NEW_USERNAME` to update its dashboard link. Use the saved username shown in `twitchlive list` to remove an account.

The bot checks DecAPI every two minutes and edits the same message without pinging the channel. DecAPI caches live status and viewer counts for up to five minutes and titles and categories for up to three minutes. If a check fails, the dashboard keeps its last successful results until a check succeeds. [DecAPI caching](https://documentation.decapi.dev/cached-endpoints/#twitch)
