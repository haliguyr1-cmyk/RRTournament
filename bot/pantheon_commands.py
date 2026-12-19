"""pantheon_commands.py - Admin/Mod commands to manage the Pantheon unit roster"""

import discord
from discord.ext import commands
from discord import app_commands
import database as db

PANTHEON_MAX       = 5
BOOST_NEWEST       = 0.30   # newest unit always gets 30%
BOOST_DEFAULT      = 0.15   # all other units get 15%


class PantheonCommands(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

    # ── /pantheon_list ──────────────────────────────────────────────────────

    @app_commands.command(
        name="pantheon_list",
        description="Show the current Pantheon unit roster and their crit bonuses"
    )
    async def pantheon_list(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        units = db.get_pantheon_units(interaction.guild.id)  # [(name, boost, order), ...]

        embed = discord.Embed(
            title="🔮 Pantheon Units",
            description=(
                "Units that provide critical damage bonuses.\n"
                "**Newest unit = +30% crit | All others = +15% crit**\n"
                "When a new unit is added the oldest is automatically removed."
            ),
            color=discord.Color.purple()
        )

        if not units:
            embed.add_field(name="No units configured", value="Use `/pantheon_add` to add units.", inline=False)
        else:
            lines = []
            for i, (name, boost, _) in enumerate(units):
                is_newest = (i == len(units) - 1)
                tag   = "⭐ **Newest**" if is_newest else f"`#{i+1}`"
                pct   = int(boost * 100)
                lines.append(f"{tag} — **{name}** → +{pct}%")
            embed.add_field(
                name=f"Roster ({len(units)}/{PANTHEON_MAX})  ·  oldest → newest",
                value="\n".join(lines),
                inline=False
            )
            embed.set_footer(text="Oldest unit is removed automatically when a new one is added.")

        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /pantheon_add ───────────────────────────────────────────────────────

    @app_commands.command(
        name="pantheon_add",
        description="Add a new Pantheon unit (gets 30%). Oldest unit removed if roster is full. (Admin/Mod only)"
    )
    @app_commands.describe(unit_name="Exact card name to add (e.g. Wukong)")
    @app_commands.checks.has_any_role("Administrator", "Moderator")
    async def pantheon_add(self, interaction: discord.Interaction, unit_name: str):
        await interaction.response.defer()

        guild_id = interaction.guild.id
        units    = db.get_pantheon_units(guild_id)   # ordered oldest → newest

        # Duplicate check
        if unit_name.lower() in [u[0].lower() for u in units]:
            await interaction.followup.send(
                f"❌ **{unit_name}** is already in the Pantheon roster.",
                ephemeral=True
            )
            return

        dropped = None

        # Drop oldest if full
        if len(units) >= PANTHEON_MAX:
            dropped = units[0][0]
            db.remove_pantheon_unit(guild_id, dropped)
            units = units[1:]

        # Downgrade all remaining to 15%
        for name, _, order in units:
            db.update_pantheon_unit_boost(guild_id, name, BOOST_DEFAULT)

        # Add new unit as newest with 30%
        new_order = (units[-1][2] + 1) if units else 1
        db.add_pantheon_unit(guild_id, unit_name, BOOST_NEWEST, new_order)

        # Build announcement embed (visible to channel)
        embed = discord.Embed(
            title="🔮 Pantheon Roster Updated",
            color=discord.Color.green()
        )
        embed.add_field(name="✅ Added",   value=f"**{unit_name}** — +30% (newest)",  inline=True)
        if dropped:
            embed.add_field(name="🗑️ Removed", value=f"**{dropped}** (oldest)",      inline=True)

        # Show updated roster
        updated = db.get_pantheon_units(guild_id)
        lines = []
        for i, (name, boost, _) in enumerate(updated):
            tag = "⭐ Newest" if i == len(updated) - 1 else f"#{i+1}"
            lines.append(f"`{tag}` — **{name}** → +{int(boost * 100)}%")
        embed.add_field(name="📋 Current Roster (oldest → newest)", value="\n".join(lines), inline=False)
        embed.set_footer(text=f"Updated by {interaction.user.name}")

        await interaction.followup.send(embed=embed)
        print(f"✅ Pantheon: added {unit_name}, removed {dropped or 'nothing'}")

    # ── /pantheon_remove ────────────────────────────────────────────────────

    @app_commands.command(
        name="pantheon_remove",
        description="Manually remove a unit from the Pantheon roster. (Admin/Mod only)"
    )
    @app_commands.describe(unit_name="Exact name of the unit to remove")
    @app_commands.checks.has_any_role("Administrator", "Moderator")
    async def pantheon_remove(self, interaction: discord.Interaction, unit_name: str):
        await interaction.response.defer()

        guild_id = interaction.guild.id
        units    = db.get_pantheon_units(guild_id)

        if unit_name.lower() not in [u[0].lower() for u in units]:
            await interaction.followup.send(
                f"❌ **{unit_name}** is not in the current roster.",
                ephemeral=True
            )
            return

        db.remove_pantheon_unit(guild_id, unit_name)

        # After removal, make sure the newest remaining gets 30%
        remaining = db.get_pantheon_units(guild_id)
        if remaining:
            # Ensure all are 15% except the newest
            for i, (name, _, order) in enumerate(remaining):
                boost = BOOST_NEWEST if i == len(remaining) - 1 else BOOST_DEFAULT
                db.update_pantheon_unit_boost(guild_id, name, boost)

        embed = discord.Embed(
            title="🔮 Pantheon Roster Updated",
            color=discord.Color.orange()
        )
        embed.add_field(name="🗑️ Removed", value=f"**{unit_name}**", inline=False)

        updated = db.get_pantheon_units(guild_id)
        if updated:
            lines = []
            for i, (name, boost, _) in enumerate(updated):
                tag = "⭐ Newest" if i == len(updated) - 1 else f"#{i+1}"
                lines.append(f"`{tag}` — **{name}** → +{int(boost * 100)}%")
            embed.add_field(name="📋 Current Roster", value="\n".join(lines), inline=False)
        else:
            embed.add_field(name="Roster", value="Empty — use `/pantheon_add` to add units.", inline=False)

        embed.set_footer(text=f"Updated by {interaction.user.name}")
        await interaction.followup.send(embed=embed)
        print(f"✅ Pantheon: removed {unit_name}")

    # ── /pantheon_set_boost ─────────────────────────────────────────────────

    @app_commands.command(
        name="pantheon_set_boost",
        description="Manually override the crit boost % for a specific Pantheon unit. (Admin only)"
    )
    @app_commands.describe(
        unit_name="Name of the unit to update",
        boost_percent="New boost percentage (e.g. 25 for 25%)"
    )
    @app_commands.checks.has_any_role("Administrator")
    async def pantheon_set_boost(
        self,
        interaction: discord.Interaction,
        unit_name: str,
        boost_percent: int
    ):
        await interaction.response.defer(ephemeral=True)

        guild_id = interaction.guild.id
        units    = db.get_pantheon_units(guild_id)

        if unit_name.lower() not in [u[0].lower() for u in units]:
            await interaction.followup.send(
                f"❌ **{unit_name}** is not in the current roster. Use `/pantheon_add` first.",
                ephemeral=True
            )
            return

        if not (1 <= boost_percent <= 100):
            await interaction.followup.send("❌ Boost must be between 1 and 100.", ephemeral=True)
            return

        boost = boost_percent / 100.0
        db.update_pantheon_unit_boost(guild_id, unit_name, boost)

        await interaction.followup.send(
            f"✅ **{unit_name}** boost updated to **+{boost_percent}%**.",
            ephemeral=True
        )
        print(f"✅ Pantheon: {unit_name} boost set to {boost_percent}%")

    # ── Error handlers ──────────────────────────────────────────────────────

    @pantheon_add.error
    @pantheon_remove.error
    @pantheon_set_boost.error
    async def role_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingAnyRole):
            await interaction.response.send_message(
                "❌ You need the **Administrator** or **Moderator** role to use this command.",
                ephemeral=True
            )
        else:
            await interaction.response.send_message(f"❌ Error: {error}", ephemeral=True)


async def setup(bot):
    await bot.add_cog(PantheonCommands(bot))
