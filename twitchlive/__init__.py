from .twitchlive import TwitchLive

__red_end_user_data_statement__ = (
    "This cog stores Twitch account IDs and usernames supplied for each server's watchlist, "
    "as well as the Discord channel and message IDs for its dashboard. It does not store "
    "Discord user IDs or link Twitch accounts to Discord members."
)


async def setup(bot):
    await bot.add_cog(TwitchLive(bot))
