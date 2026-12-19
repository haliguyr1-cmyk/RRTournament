"""cogs/maintenance.py - /bot-reboot: restart the bot with the latest code from GitHub.

Works together with launcher.py. The command closes the bot with exit code 42;
the launcher sees that, downloads the latest code, and starts the bot again
straight away. After it comes back, the bot posts in the channel where the
reboot was requested.
"""

import json
import os

import discord
from discord import app_commands
from discord.ext import commands

REBOOT_EXIT_CODE = 42
NOTICE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".reboot_notice.json")


class Maintenance(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._notice_sent = False

    @app_commands.command(name="bot-reboot", description="Admin only: update the bot from GitHub and restart it")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.guild_only()
    async def reboot_command(self, interaction: discord.Interaction):
        if os.getenv("BOT_LAUNCHER") != "1":
            await interaction.response.send_message(
                "❌ The bot wasn't started with `start_bot.bat`, so it can't restart itself. "
                "Close it and start it with `start_bot.bat` instead.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            "🔄 Getting the latest update from GitHub and restarting. Back in about 30 seconds."
        )
        try:
            with open(NOTICE_FILE, "w") as f:
                json.dump({"channel_id": interaction.channel_id, "user_id": interaction.user.id}, f)
        except OSError as e:
            print(f"⚠️ Could not save reboot notice: {e}")

        print(f"🔄 /bot-reboot used by {interaction.user} ({interaction.user.id})")
        self.bot.exit_code = REBOOT_EXIT_CODE
        await self.bot.close()

    @reboot_command.error
    async def reboot_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.MissingPermissions):
            msg = "❌ Only server admins can use this command."
        else:
            msg = f"❌ Reboot failed: `{error}`"
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)

    @commands.Cog.listener()
    async def on_ready(self):
        """After a /bot-reboot, say we're back in the channel it was used in."""
        if self._notice_sent or not os.path.exists(NOTICE_FILE):
            return
        self._notice_sent = True
        try:
            with open(NOTICE_FILE) as f:
                notice = json.load(f)
            os.remove(NOTICE_FILE)
            channel = self.bot.get_channel(notice["channel_id"]) or await self.bot.fetch_channel(notice["channel_id"])
            updated = os.getenv("BOT_UPDATED_FILES", "").strip()
            if updated:
                files = updated.split(";")
                shown = "\n".join(f"• `{f}`" for f in files[:15])
                more = f"\n…and {len(files) - 15} more" if len(files) > 15 else ""
                text = f"✅ Back online with the latest update. Changed files:\n{shown}{more}"
            else:
                text = "✅ Back online. There were no new updates on GitHub."
            await channel.send(text)
        except Exception as e:
            print(f"⚠️ Could not send reboot notice: {e}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Maintenance(bot))
