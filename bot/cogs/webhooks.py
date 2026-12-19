"""cogs/webhooks.py - Browser registration webhook setup and division override view

Merged from:
  - webhook_commands.py   (setup_browser_webhook, view_browser_webhook, delete_browser_webhook)
  - webhook_listener.py   (DivisionOverrideView - stateless, persistent)
"""

from __future__ import annotations

import re

import discord
from discord import app_commands
from discord.ext import commands

import database as db

class WebhookSetupCog(commands.Cog):
    """Setup and manage browser registration webhooks"""
    
    def __init__(self, bot):
        self.bot = bot
    
    @app_commands.command(name="setup_browser_webhook", description="Setup webhook for browser registrations")
    @app_commands.checks.has_permissions(administrator=True)
    async def setup_browser_webhook(self, interaction: discord.Interaction, channel: discord.TextChannel):
        """
        Create a webhook for browser registrations in a specific channel
        
        Args:
            channel: The channel where browser registrations will be posted
        """
        await interaction.response.defer(ephemeral=True)
        
        try:
            # Check if webhook already exists
            webhooks = await channel.webhooks()
            existing_webhook = None
            
            for webhook in webhooks:
                if webhook.name == "Browser Registrations":
                    existing_webhook = webhook
                    break
            
            # Create new webhook if doesn't exist
            if not existing_webhook:
                webhook = await channel.create_webhook(
                    name="Browser Registrations",
                    avatar=None,  # You can set a custom avatar here
                    reason=f"Browser registration webhook setup by {interaction.user}"
                )
            else:
                webhook = existing_webhook
            
            # Store webhook URL in database
            db.set_browser_webhook(interaction.guild.id, webhook.url)
            
            # Create embed with setup info
            embed = discord.Embed(
                title="✅ Browser Registration Webhook Configured",
                description=f"Browser registrations will now appear in {channel.mention}",
                color=discord.Color.green()
            )
            
            embed.add_field(
                name="📋 Next Steps",
                value=(
                    "1. Users click **'Browser Registration'** button in Discord\n"
                    "2. They fill out the form on the website\n"
                    "3. Registration automatically posts here!\n"
                    "4. Staff can approve/deny as normal"
                ),
                inline=False
            )
            
            embed.add_field(
                name="🔗 Webhook URL (Keep Secret!)",
                value=f"||{webhook.url}||",
                inline=False
            )
            
            embed.add_field(
                name="⚙️ Configuration",
                value=(
                    f"**Channel:** {channel.mention}\n"
                    f"**Webhook ID:** `{webhook.id}`\n"
                    f"**Server ID:** `{interaction.guild.id}`"
                ),
                inline=False
            )
            
            embed.set_footer(text="Webhook URLs are sensitive - don't share them!")
            
            await interaction.followup.send(embed=embed, ephemeral=True)
            
            # Send test message to channel
            await webhook.send(
                content="✅ **Browser Registration Webhook Active!**\n"
                        "Browser registrations will now appear here automatically.",
                embed=discord.Embed(
                    title="🌐 Test Registration",
                    description="This is what browser registrations will look like!",
                    color=discord.Color.blue()
                )
            )
            
        except discord.Forbidden:
            await interaction.followup.send(
                "❌ I don't have permission to create webhooks in that channel!",
                ephemeral=True
            )
        except Exception as e:
            await interaction.followup.send(
                f"❌ Error setting up webhook: {str(e)}",
                ephemeral=True
            )
            import traceback
            traceback.print_exc()
    
    @app_commands.command(name="view_browser_webhook", description="View current browser registration webhook")
    @app_commands.checks.has_permissions(administrator=True)
    async def view_browser_webhook(self, interaction: discord.Interaction):
        """View the current browser registration webhook configuration"""
        await interaction.response.defer(ephemeral=True)
        
        webhook_url = db.get_browser_webhook(interaction.guild.id)
        
        if not webhook_url:
            await interaction.followup.send(
                "❌ No browser registration webhook configured!\n\n"
                "Use `/setup_browser_webhook` to set one up.",
                ephemeral=True
            )
            return
        
        # Extract webhook ID from URL
        # URL format: https://discord.com/api/webhooks/{id}/{token}
        parts = webhook_url.split('/')
        webhook_id = parts[-2] if len(parts) >= 2 else "Unknown"
        
        embed = discord.Embed(
            title="🌐 Browser Registration Webhook",
            description="Current webhook configuration for browser registrations",
            color=discord.Color.blue()
        )
        
        embed.add_field(
            name="Webhook ID",
            value=f"`{webhook_id}`",
            inline=True
        )
        
        embed.add_field(
            name="Status",
            value="✅ Active",
            inline=True
        )
        
        embed.add_field(
            name="🔗 Webhook URL",
            value=f"||{webhook_url}||",
            inline=False
        )
        
        embed.set_footer(text="Keep this URL secret!")
        
        await interaction.followup.send(embed=embed, ephemeral=True)
    
    @app_commands.command(name="delete_browser_webhook", description="Remove browser registration webhook")
    @app_commands.checks.has_permissions(administrator=True)
    async def delete_browser_webhook(self, interaction: discord.Interaction):
        """Delete the browser registration webhook"""
        await interaction.response.defer(ephemeral=True)
        
        webhook_url = db.get_browser_webhook(interaction.guild.id)
        
        if not webhook_url:
            await interaction.followup.send(
                "❌ No webhook configured to delete!",
                ephemeral=True
            )
            return
        
        # Remove from database
        db.delete_browser_webhook(interaction.guild.id)
        
        # Try to delete the actual webhook from Discord
        try:
            # Extract webhook ID and token from URL
            parts = webhook_url.split('/')
            webhook_id = parts[-2]
            webhook_token = parts[-1]
            
            webhook = discord.Webhook.partial(
                int(webhook_id),
                webhook_token,
                session=self.bot.http._HTTPClient__session
            )
            
            await webhook.delete(reason=f"Deleted by {interaction.user}")
            
            await interaction.followup.send(
                "✅ Browser registration webhook deleted successfully!",
                ephemeral=True
            )
            
        except Exception as e:
            await interaction.followup.send(
                "✅ Webhook removed from database.\n"
                f"⚠️ Could not delete from Discord: {str(e)}\n"
                "You may need to manually delete it from channel settings.",
                ephemeral=True
            )

# ============================================================================
# Division Override View (from webhook_listener.py - FIXED stateless version)
# ============================================================================

class WebhookListener(commands.Cog):
    """Formerly listened for webhook messages - now only hosts DivisionOverrideView."""

    def __init__(self, bot):
        self.bot = bot


class DivisionOverrideView(discord.ui.View):
    """
    Allows moderators to override the auto-calculated division on a browser ticket.

    PERSISTENT — stateless by design. discord_id is read from the registration
    embed's footer at click time so this view can be reconstructed after a reboot
    with no constructor arguments.
    """

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.select(
        custom_id="division_override_webhook_persistent",
        placeholder="🔧 Override Division (Moderators Only)",
        options=[
            discord.SelectOption(label="Keep Current Division", value="none", default=True),
            discord.SelectOption(label="Lightweight",       value="Lightweight",       emoji="🪶"),
            discord.SelectOption(label="Cruiserweight",     value="Cruiserweight",     emoji="⚖️"),
            discord.SelectOption(label="Middleweight",      value="Middleweight",      emoji="🥊"),
            discord.SelectOption(label="Heavyweight",       value="Heavyweight",       emoji="💪"),
            discord.SelectOption(label="Super Heavyweight", value="Super Heavyweight", emoji="🏋️"),
            discord.SelectOption(label="Champion",          value="Champion",          emoji="👑"),
        ]
    )
    async def division_select(self, interaction: discord.Interaction, select: discord.ui.Select):
        if not any(role.name in ("Moderator", "Administrator") for role in interaction.user.roles):
            if not interaction.user.guild_permissions.administrator:
                await interaction.response.send_message(
                    "❌ Only moderators and administrators can override divisions!",
                    ephemeral=True
                )
                return

        chosen = select.values[0]
        if chosen == "none":
            await interaction.response.send_message("✅ Division kept as-is.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        # ── Read discord_id from the registration embed footer ────────────────
        # This is the stateless pattern — no instance variable needed.
        discord_id = None
        registration_message = None

        async for msg in interaction.channel.history(limit=20):
            if msg.author.bot and msg.embeds:
                footer = msg.embeds[0].footer.text or "" if msg.embeds[0].footer else ""
                if "User ID:" in footer:
                    registration_message = msg
                    m = re.search(r'User ID[:\s]+(\d{17,20})', footer)
                    if m:
                        discord_id = int(m.group(1))
                    break

        # ── Update the division line in the registration embed ────────────────
        if registration_message:
            old_embed = registration_message.embeds[0]
            new_embed = old_embed.copy()

            for i, field in enumerate(new_embed.fields):
                field_lower = field.name.lower()
                if "calculated strength" in field_lower or "strength" in field_lower:
                    lines = field.value.split('\n')
                    updated = False
                    for j, line in enumerate(lines):
                        if "Division:" in line:
                            lines[j] = (
                                f"Division: **{chosen}** "
                                f"⚠️ (Overridden by {interaction.user.name})"
                            )
                            updated = True
                            break
                    if updated:
                        new_embed.set_field_at(
                            i, name=field.name, value='\n'.join(lines), inline=field.inline
                        )
                    break

            await registration_message.edit(embed=new_embed)

        user_mention = f"<@{discord_id}>" if discord_id else "the user"
        await interaction.followup.send(
            f"✅ Division overridden to **{chosen}** for {user_mention}!\n"
            f"This will be applied when the registration is approved.",
            ephemeral=True
        )

        # Collapse the override message to a simple label — no more dropdown needed
        await interaction.message.edit(
            content=f"🔧 **Division Override Applied:** {chosen} (by {interaction.user.mention})",
            view=None
        )

        print(f"✅ Division overridden to {chosen} by {interaction.user.name}")


async def setup(bot: commands.Bot):
    await bot.add_cog(WebhookSetupCog(bot))
    await bot.add_cog(WebhookListener(bot))
