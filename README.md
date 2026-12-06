# Craigbot-Cogs

Craigbot-Cogs is an independent collection of Red-DiscordBot cogs owned and maintained by 90sCraig. It contains original and commissioned cogs developed specifically for Craigbot rather than mirrors of cogs maintained in other repositories.

## Installation

To add these cogs to your Discord bot instance, follow the steps below. Make sure you replace `[p]` with your bot's prefix.

1. **Add the Craigbot-Cogs repository to your bot:**

    ```bash
    [p]repo add Craigbot-cogs https://github.com/90sCraig/Craigbot-Cogs
    ```

2. **Install the cog(s) of your choice:**

    ```bash
    [p]cog install Craigbot-cogs <cog_name>
    ```

3. **Load the installed cog(s) to start using them:**

    ```bash
    [p]load <cog_name>
    ```

## Available Cogs

- **DefaultRole**: Assign a default role to human members after screening, with an Unverified exclusion and preview/backfill commands. [Setup guide](./defaultrole/README.md).

Here are some of the cogs available in this repository:

- **Tierlists**: A cog for users to vote on items in a list, which are then ranked by tiers divided by percentiles based on up/down votes.
- **Quote**: Create an image from a replied message showing the text and the author's avatar.
- **PuttTracker**: Automatically tracks putt.day scores posted in your server and maintains daily, weekly, and all-time leaderboards, with optional daily reminders and weekly winner announcements.
- **Community**: Quiet, peer-driven recognition — members star great messages and thank each other, and the bot celebrates it all in a single warm monthly recap. A subtle alternative to grindy leveling systems.
- **CaseFiles**: Crowdsource the gaps in your tape archive. Serves unidentified tapes to a channel one at a time, collects the community's leads, credits whoever cracks each one, and exports solved cases as an Obsidian-ready file to merge back into your vault.
- **Spotlight**: Keep time-limited announcements visible with an active list, scheduled reminders, automatic expiry, and quiet-channel duplicate suppression.
- **AudioStream**: Select local media, schedule it for a voice or stage channel, and disconnect automatically when playback ends.
- **TwitchLive**: Follow Twitch streamers and keep an up-to-date list of who is live in a Discord channel.

## Documentation

Learn more about each cog in their respective guides:

- [Tierlists](./tierlists/README.md)
- [Quote](./quote/README.md)
- [PuttTracker](./putttracker/README.md)
- [Community](./community/README.md)
- [CaseFiles](./casefiles/README.md)
- [Spotlight](./spotlight/README.md)
- [AudioStream](./audiostream/README.md)
- [TwitchLive](./twitchlive/README.md)

## Contact

If you encounter any issues, bugs, or have suggestions for improvements, feel free to reach out:

- **GitHub Issues**: [Open an issue](https://github.com/90sCraig/Craigbot-Cogs/issues)
- **Discord**: Join our community on Discord at [Craigbot Support](https://discord.gg/7ympDwSEqA)

## Ownership and contributions

The cogs in this repository are owned by 90sCraig. Individual contributors are credited in the relevant cog metadata and documentation. Tierlists was commissioned by 90sCraig and developed by i-am-zaidali.

## License

This repository is licensed under the MIT License. See the [LICENSE](./LICENSE) file for more information.
