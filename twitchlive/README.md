# TwitchLive

TwitchLive keeps a single message updated in a Discord text channel with the Twitch streamers your server follows who are currently live. Each entry includes a link to the stream, its title and category, the current viewer count, and when it started.

## Set up Twitch access

The bot owner sets up Twitch access once for the whole bot. If Red's Streams cog already has working Twitch credentials, TwitchLive uses those same settings.

1. Register a confidential Twitch app. If Twitch asks for an OAuth redirect URL, use `http://localhost:3000`. Twitch requires two-factor authentication on your developer account. [Twitch app registration guide](https://dev.twitch.tv/docs/authentication/register-app/)
2. Open the app's settings, copy its Client ID, and generate a client secret.
3. DM the bot this command, replacing `[p]` with its prefix and both placeholders with your app's credentials.

   ```text
   [p]set api twitch client_id YOUR_CLIENT_ID client_secret YOUR_CLIENT_SECRET
   ```

## Install and choose a channel

```text
[p]cog install Craigbot-cogs twitchlive
[p]load twitchlive
[p]twitchlive channel #live-streams
[p]twitchlive add twitchdev
```

Use your bot's prefix and replace `twitchdev` with the Twitch username you want to follow. The bot needs **View Channel**, **Send Messages**, and **Embed Links** in the selected text channel. Each Discord server can watch up to 25 Twitch accounts. The watchlist and dashboard settings are kept across restarts.

## Commands

| Command | Purpose |
| --- | --- |
| `[p]twitchlive` | See who's currently live in this server's watchlist |
| `[p]twitchlive list` | See all Twitch accounts on the watchlist |
| `[p]twitchlive channel #channel` | Choose the text channel for the live list |
| `[p]twitchlive add USERNAME` | Add a Twitch username to the watchlist |
| `[p]twitchlive remove USERNAME` | Remove a Twitch username from the watchlist |
| `[p]twitchlive refresh` | Check Twitch and update the live list now |

Changing the channel or watchlist and refreshing the dashboard require **Manage Server** or Red admin access. The cog tracks accounts by Twitch ID, so they stay on the watchlist if they change usernames. Use the saved username shown in `twitchlive list` to remove an account.

The bot checks Twitch every two minutes and edits the same message without pinging the channel. The dashboard shows when Twitch was last checked successfully. If nobody is live, it says so. If a Twitch check fails, the dashboard retains its last successful results until a check succeeds.
