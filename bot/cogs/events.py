"""cogs/events.py - End-of-event and recalculation commands

Merged from:
  - end_event_commands.py  (end_event, force_reset + export helpers)
  - recalculate_command.py (recalculate_all, recalculate_update_tickets, recalculate_preview)
"""

from __future__ import annotations

import asyncio
import csv
import io
import re
from datetime import datetime
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import database as db

TOURNAMENT_ROLES_TO_REMOVE = [
    "Participant",
    "Spectator",
    "Judge",
    "Lightweight",
    "Cruiserweight",
    "Middleweight",
    "Heavyweight",
    "Super Heavyweight",
    "Champion",
]

def build_players_csv(participants: list) -> bytes:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Discord Username", "Game Username", "Game ID", "Community",
        "Division", "Crit", "Adjusted Crit", "Legendarity", "Perks",
        "Total Strength", "Hero", "Hero Level",
        "Card1", "Level1", "Card2", "Level2", "Card3", "Level3",
        "Card4", "Level4", "Card5", "Level5",
        "Heroic Item", "Heroic Item Level",
        "Weapon", "Weapon Rarity", "Weapon Level",
        "Armor", "Armor Rarity", "Armor Level",
        "Amulet", "Amulet Rarity", "Amulet Level",
        "Timezone", "Approved"
    ])
    for p in participants:
        writer.writerow([
            p[2], p[5], p[4], p[3],        # username, game_username, game_id, community
            p[7], p[6],                     # division, crit_level
            p[35] if len(p) > 35 else "",   # adjusted_crit
            p[33] if len(p) > 33 else "",   # legendarity
            p[34] if len(p) > 34 else "",   # perks_level
            p[36] if len(p) > 36 else "",   # total_strength
            p[9], p[10],                    # hero, hero_level
            p[11], p[12],                   # card1, card1_level
            p[13], p[14],                   # card2, card2_level
            p[15], p[16],                   # card3, card3_level
            p[17], p[18],                   # card4, card4_level
            p[19], p[20],                   # card5, card5_level
            p[21], p[22],                   # heroic_item, heroic_item_level
            p[23], p[24], p[25],            # weapon, weapon_rarity, weapon_level
            p[26], p[27], p[28],            # armor, armor_rarity, armor_level
            p[29], p[30], p[31],            # amulet, amulet_rarity, amulet_level
            p[8],                           # timezone
            "Yes" if p[32] else "No"        # approved
        ])
    return output.getvalue().encode("utf-8")


# ============================================================================
# HELPER: Export matches as CSV bytes
# ============================================================================
def build_matches_csv(matches: list, guild: discord.Guild) -> bytes:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Match ID", "Division", "Player 1 ID", "Player 1 Name",
        "Player 2 ID", "Player 2 Name",
        "Scheduled Time", "Winner ID", "Winner Name",
        "Round Number", "Completed"
    ])
    for m in matches:
        p1 = guild.get_member(m[3])
        p2 = guild.get_member(m[4])
        winner = guild.get_member(m[6]) if m[6] else None
        writer.writerow([
            m[0], m[2],                                     # match_id, division
            m[3], p1.display_name if p1 else f"ID:{m[3]}",  # player1
            m[4], p2.display_name if p2 else f"ID:{m[4]}",  # player2
            m[5],                                            # scheduled_time
            m[6] if m[6] else "",                            # winner_id
            winner.display_name if winner else ("" if not m[6] else f"ID:{m[6]}"),
            m[7], "Yes" if m[8] else "No"                    # round, completed
        ])
    return output.getvalue().encode("utf-8")


# ============================================================================
# HELPER: Export results (completed matches only) as CSV bytes
# ============================================================================
def build_results_csv(matches: list, guild: discord.Guild) -> bytes:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Match ID", "Division", "Round",
        "Player 1 ID", "Player 1 Name",
        "Player 2 ID", "Player 2 Name",
        "Winner ID", "Winner Name", "Scheduled Time"
    ])
    completed = [m for m in matches if m[8]]  # completed == 1
    for m in completed:
        p1 = guild.get_member(m[3])
        p2 = guild.get_member(m[4])
        winner = guild.get_member(m[6]) if m[6] else None
        writer.writerow([
            m[0], m[2], m[7],
            m[3], p1.display_name if p1 else f"ID:{m[3]}",
            m[4], p2.display_name if p2 else f"ID:{m[4]}",
            m[6] if m[6] else "",
            winner.display_name if winner else ("TBD" if not m[6] else f"ID:{m[6]}"),
            m[5]
        ])
    return output.getvalue().encode("utf-8")


# ============================================================================
# HELPER: Perform the actual server wipe
# ============================================================================
async def perform_server_wipe(guild: discord.Guild, guild_id: int) -> dict:
    """
    Wipes tournament data from the server:
    - Clears all messages in division channels
    - Removes tournament-specific roles from all members
    - Deletes the tournament roles themselves
    - Resets the database tournament state and participant records
    Returns a summary dict.
    """
    summary = {
        "channels_cleared": 0,
        "roles_removed_from_members": 0,
        "roles_deleted": 0,
        "errors": []
    }

    # --- 1. Clear division/tournament channels ---
    settings = db.get_server_settings(guild_id)
    channel_ids_to_clear = []
    if settings:
        # Collect all configured channel IDs (indices 1 through 13 cover all configured channels)
        for idx in range(1, 14):
            try:
                ch_id = settings[idx]
                if ch_id:
                    channel_ids_to_clear.append(ch_id)
            except IndexError:
                break

    for ch_id in channel_ids_to_clear:
        channel = guild.get_channel(ch_id)
        if channel and isinstance(channel, discord.TextChannel):
            try:
                # Bulk-purge all messages (Discord allows purging messages < 14 days old)
                deleted = await channel.purge(limit=None)
                summary["channels_cleared"] += 1
            except discord.Forbidden:
                summary["errors"].append(f"No permission to purge #{channel.name}")
            except Exception as e:
                summary["errors"].append(f"Error purging #{channel.name}: {e}")

    # --- 2. Remove tournament roles from all members ---
    try:
        for member in guild.members:
            roles_to_strip = [
                r for r in member.roles
                if r.name in TOURNAMENT_ROLES_TO_REMOVE
            ]
            if roles_to_strip:
                try:
                    await member.remove_roles(*roles_to_strip, reason="Tournament ended – server reset")
                    summary["roles_removed_from_members"] += len(roles_to_strip)
                except discord.Forbidden:
                    summary["errors"].append(f"No permission to remove roles from {member.display_name}")
                except Exception as e:
                    summary["errors"].append(f"Error removing roles from {member.display_name}: {e}")
    except Exception as e:
        # Safety net: a crash here must NEVER prevent the database wipe below.
        summary["errors"].append(f"Step 2 (role stripping) crashed: {e}")

    # --- 3. Delete the tournament roles themselves ---
    try:
        for role_name in TOURNAMENT_ROLES_TO_REMOVE:
            role = discord.utils.get(guild.roles, name=role_name)
            if role:
                try:
                    await role.delete(reason="Tournament ended – server reset")
                    summary["roles_deleted"] += 1
                except discord.Forbidden:
                    summary["errors"].append(f"No permission to delete role '{role_name}'")
                except Exception as e:
                    summary["errors"].append(f"Error deleting role '{role_name}': {e}")
    except Exception as e:
        summary["errors"].append(f"Step 3 (role deletion) crashed: {e}")

    # --- 4. Reset database ---
    # This step always runs, regardless of what happened above — clearing the
    # DB is the part that matters most for being able to register again.
    try:
        conn = db.get_connection()
        c = conn.cursor()
        # Clear all participants for this guild
        c.execute("DELETE FROM participants WHERE guild_id = ?", (guild_id,))
        # Clear all matches for this guild
        c.execute("DELETE FROM matches WHERE guild_id = ?", (guild_id,))
        # Reset tournament state
        c.execute("""
            UPDATE tournament_state
            SET tournament_active = 0,
                tournament_name = NULL,
                tournament_weekend = NULL,
                tournament_mode = 'free_for_all',
                community1 = NULL,
                community2 = NULL
            WHERE guild_id = ?
        """, (guild_id,))
        conn.commit()
        conn.close()
    except Exception as e:
        summary["errors"].append(f"Database reset error: {e}")

    return summary


# ============================================================================
# VIEW: Export selection before wipe
# ============================================================================
class ExportSelectionView(discord.ui.View):
    def __init__(self, guild_id: int, participants: list, matches: list):
        super().__init__(timeout=120)
        self.guild_id = guild_id
        self.participants = participants
        self.matches = matches
        self.export_players = False
        self.export_matches = False
        self.export_results = False

    @discord.ui.button(label="📋 Players List", style=discord.ButtonStyle.secondary)
    async def toggle_players(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.export_players = not self.export_players
        button.style = discord.ButtonStyle.success if self.export_players else discord.ButtonStyle.secondary
        await interaction.response.edit_message(
            content=self._status_text(),
            view=self
        )

    @discord.ui.button(label="🥊 Matches", style=discord.ButtonStyle.secondary)
    async def toggle_matches(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.export_matches = not self.export_matches
        button.style = discord.ButtonStyle.success if self.export_matches else discord.ButtonStyle.secondary
        await interaction.response.edit_message(
            content=self._status_text(),
            view=self
        )

    @discord.ui.button(label="🏆 Results", style=discord.ButtonStyle.secondary)
    async def toggle_results(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.export_results = not self.export_results
        button.style = discord.ButtonStyle.success if self.export_results else discord.ButtonStyle.secondary
        await interaction.response.edit_message(
            content=self._status_text(),
            view=self
        )

    @discord.ui.button(label="⬇️ Export Selected & End Event", style=discord.ButtonStyle.danger, row=1)
    async def export_and_end(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)

        files = []
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        if self.export_players and self.participants:
            csv_bytes = build_players_csv(self.participants)
            files.append(discord.File(io.BytesIO(csv_bytes), filename=f"players_{timestamp}.csv"))

        if self.export_matches and self.matches:
            csv_bytes = build_matches_csv(self.matches, interaction.guild)
            files.append(discord.File(io.BytesIO(csv_bytes), filename=f"matches_{timestamp}.csv"))

        if self.export_results and self.matches:
            csv_bytes = build_results_csv(self.matches, interaction.guild)
            files.append(discord.File(io.BytesIO(csv_bytes), filename=f"results_{timestamp}.csv"))

        # Send export files if any were selected
        if files:
            await interaction.followup.send(
                content="✅ **Exports ready!** Proceeding with server reset...",
                files=files,
                ephemeral=True
            )
        elif self.export_players or self.export_matches or self.export_results:
            await interaction.followup.send(
                content="⚠️ No data found for selected exports. Proceeding with reset anyway...",
                ephemeral=True
            )

        # Disable all buttons
        for item in self.children:
            item.disabled = True
        await interaction.edit_original_response(
            content="⏳ **Server wipe in progress...** Please wait.",
            view=self
        )

        # Perform the wipe
        try:
            summary = await perform_server_wipe(interaction.guild, self.guild_id)
        except Exception as e:
            import traceback; traceback.print_exc()
            await interaction.followup.send(
                f"❌ Server wipe crashed unexpectedly: `{e}`\n"
                f"The database may be only partially cleared — run `/reset_tournament confirm:RESET` "
                f"to finish clearing participant data.",
                ephemeral=True
            )
            return

        # Build result embed
        embed = discord.Embed(
            title="✅ Event Ended — Server Reset Complete",
            color=discord.Color.green(),
            timestamp=datetime.now()
        )
        embed.add_field(
            name="📊 Summary",
            value=(
                f"• Channels cleared: **{summary['channels_cleared']}**\n"
                f"• Role assignments removed: **{summary['roles_removed_from_members']}**\n"
                f"• Roles deleted: **{summary['roles_deleted']}**"
            ),
            inline=False
        )
        if summary["errors"]:
            embed.add_field(
                name="⚠️ Warnings / Errors",
                value="\n".join(f"• {e}" for e in summary["errors"][:10]),
                inline=False
            )
            embed.color = discord.Color.orange()

        embed.set_footer(text=f"Reset performed by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed, ephemeral=False)

    @discord.ui.button(label="❌ Cancel", style=discord.ButtonStyle.secondary, row=1)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(
            content="❌ **End Event cancelled.** No changes were made.",
            view=self
        )
        self.stop()

    def _status_text(self) -> str:
        lines = ["**Select which data you'd like to export before resetting the server:**\n"]
        lines.append(f"📋 Players List — {'✅ selected' if self.export_players else '⬜ not selected'}")
        lines.append(f"🥊 Matches — {'✅ selected' if self.export_matches else '⬜ not selected'}")
        lines.append(f"🏆 Results — {'✅ selected' if self.export_results else '⬜ not selected'}")
        lines.append("\n*You can select any combination, or none. Click **Export Selected & End Event** when ready.*")
        return "\n".join(lines)


# ============================================================================
# VIEW: Initial confirmation
# ============================================================================
class EndEventConfirmView(discord.ui.View):
    def __init__(self, guild_id: int, participants: list, matches: list):
        super().__init__(timeout=60)
        self.guild_id = guild_id
        self.participants = participants
        self.matches = matches

    @discord.ui.button(label="✅ Yes, end the event", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(
            content="⚙️ Opening export options...",
            view=self
        )

        # Show export selection
        export_view = ExportSelectionView(self.guild_id, self.participants, self.matches)
        await interaction.followup.send(
            content=export_view._status_text(),
            view=export_view,
            ephemeral=True
        )
        self.stop()

    @discord.ui.button(label="❌ Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(
            content="❌ **End Event cancelled.** Nothing has changed.",
            view=self
        )
        self.stop()


# ============================================================================
# VIEW: Force reset confirmation (no export)
# ============================================================================
class ForceResetConfirmView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=60)
        self.guild_id = guild_id

    @discord.ui.button(label="⚠️ CONFIRM FORCE RESET", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=False)

        for item in self.children:
            item.disabled = True
        await interaction.edit_original_response(
            content="⏳ **Force reset in progress...** Please wait.",
            view=self
        )

        try:
            summary = await perform_server_wipe(interaction.guild, self.guild_id)
        except Exception as e:
            import traceback; traceback.print_exc()
            await interaction.followup.send(
                f"❌ Force reset crashed unexpectedly: `{e}`\n"
                f"The database may be only partially cleared — run `/reset_tournament confirm:RESET` "
                f"to finish clearing participant data.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="⚠️ Force Reset Complete",
            description="All tournament data has been wiped. **No exports were made.**",
            color=discord.Color.red(),
            timestamp=datetime.now()
        )
        embed.add_field(
            name="📊 Summary",
            value=(
                f"• Channels cleared: **{summary['channels_cleared']}**\n"
                f"• Role assignments removed: **{summary['roles_removed_from_members']}**\n"
                f"• Roles deleted: **{summary['roles_deleted']}**"
            ),
            inline=False
        )
        if summary["errors"]:
            embed.add_field(
                name="⚠️ Warnings / Errors",
                value="\n".join(f"• {e}" for e in summary["errors"][:10]),
                inline=False
            )

        embed.set_footer(text=f"Force reset by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed)
        self.stop()

    @discord.ui.button(label="❌ Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(
            content="❌ **Force Reset cancelled.** Nothing has changed.",
            view=self
        )
        self.stop()


# ============================================================================
# COG
# ============================================================================
class EndEventCommands(commands.Cog):
    """Commands to end/reset a tournament event"""

    def __init__(self, bot):
        self.bot = bot

    # -----------------------------------------------------------------------
    # /end_event
    # -----------------------------------------------------------------------
    @app_commands.command(
        name="end_event",
        description="End the current tournament event, export data, and reset the server (Admin only)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def end_event(self, interaction: discord.Interaction):
        """
        Step 1: Confirm intent.
        Step 2: Choose which data to export (players, matches, results).
        Step 3: Download CSVs, then wipe server.
        """
        await interaction.response.defer(ephemeral=True)

        guild_id = interaction.guild.id
        participants = db.get_all_participants(guild_id)   # all, not just approved
        matches = db.get_all_matches(guild_id)
        completed_count = len([m for m in matches if m[8]]) if matches else 0

        # Build summary for the confirmation message
        embed = discord.Embed(
            title="⚠️ End Event — Are You Sure?",
            description=(
                "This will **permanently wipe** the following from your server:\n\n"
                "• All messages in tournament channels\n"
                "• All **Participant**, **Spectator**, **Judge**, and division roles\n"
                "• All participant and match records from the database\n\n"
                "**Community roles, Admin, and Moderator roles will NOT be touched.**\n\n"
                "You will have the option to export data first."
            ),
            color=discord.Color.red()
        )
        embed.add_field(
            name="📊 Current Data",
            value=(
                f"• Registered participants: **{len(participants) if participants else 0}**\n"
                f"• Total matches: **{len(matches) if matches else 0}**\n"
                f"• Completed matches (results): **{completed_count}**"
            ),
            inline=False
        )
        embed.set_footer(text="This action cannot be undone.")

        view = EndEventConfirmView(guild_id, participants or [], matches or [])
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)

    # -----------------------------------------------------------------------
    # /force_reset
    # -----------------------------------------------------------------------
    @app_commands.command(
        name="force_reset",
        description="Force-reset the server immediately with NO export (Admin only — use if end_event fails)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def force_reset(self, interaction: discord.Interaction):
        """
        Skips the export step entirely and immediately wipes tournament data.
        Intended as an emergency fallback when /end_event has issues.
        """
        embed = discord.Embed(
            title="🚨 Force Reset — Final Warning",
            description=(
                "**All tournament data will be deleted immediately with NO export.**\n\n"
                "• All messages in tournament channels will be purged\n"
                "• Participant, Spectator, Judge, and division roles will be deleted\n"
                "• All participant and match records will be erased from the database\n\n"
                "⚠️ **There is no undo. No exports will be made.**\n\n"
                "Are you absolutely sure?"
            ),
            color=discord.Color.dark_red()
        )
        embed.set_footer(text="Use /end_event instead if you want to export data first.")

        view = ForceResetConfirmView(interaction.guild.id)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    # -----------------------------------------------------------------------
    # Error handlers
    # -----------------------------------------------------------------------
    @end_event.error
    async def end_event_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message(
                "❌ You need **Administrator** permission to end the event.",
                ephemeral=True
            )

    @force_reset.error
    async def force_reset_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message(
                "❌ You need **Administrator** permission to use force reset.",
                ephemeral=True
            )




# ============================================================================
# Recalculate Commands (from recalculate_command.py)
# ============================================================================

async def _recalculate_embed(embed, fields, guild_id, weights, reinc_settings, thresholds):
    """
    Recalculate strength fields inside a pending registration embed.
    Returns (updated_embed, list_of_changes).
    """
    import re
    from config import (
        calculate_pantheon_bonus, calculate_legendarity_score,
        calculate_total_strength, get_division_from_strength
    )

    changes = []

    # ── Parse crit ───────────────────────────────────────────────────────────
    crit_raw = _field(fields, "Critical Damage", "💥 Critical Damage")
    base_crit = 0
    if crit_raw:
        m = re.search(r'(\d+)', crit_raw)
        if m: base_crit = int(m.group(1))

    # ── Parse legendarity & perks ────────────────────────────────────────────
    perks_raw = _field(fields, "Perks Level", "🎯 Perks Level")
    perks     = int(re.search(r'(\d+)', perks_raw).group(1)) if perks_raw and re.search(r'\d+', perks_raw) else 0

    # ── Parse deck ───────────────────────────────────────────────────────────
    deck_raw = _field(fields, "Deck (5 Cards)", "🃏 Deck (5 Cards)")
    cards = []
    if deck_raw:
        for line in deck_raw.splitlines():
            line = re.sub(r'^\d+\.\s*', '', line.strip())
            m = re.match(r'^(.+?)\s*[-–]\s*(?:Lv\.?|Level)\s*(\d+)$', line, re.IGNORECASE)
            if m:
                cards.append({'name': m.group(1).strip(), 'level': int(m.group(2))})

    if not base_crit or not cards:
        return embed, []

    # ── Recalculate ──────────────────────────────────────────────────────────
    legendarity    = calculate_legendarity_score(cards)
    adjusted_crit  = calculate_pantheon_bonus(cards, base_crit, guild_id=guild_id)
    total_strength = calculate_total_strength(
        base_crit, legendarity, perks, cards,
        weights, reinc_settings['enabled'], reinc_settings['bonus'],
        guild_id=guild_id
    )
    new_division = get_division_from_strength(total_strength, thresholds)

    # ── Build updated pantheon text ──────────────────────────────────────────
    pantheon_map = {}
    try:
        import database as _db
        pantheon_map = _db.get_pantheon_dict(guild_id)
    except Exception:
        from config import PANTHEON_BONUSES
        pantheon_map = PANTHEON_BONUSES

    pantheon_cards = [c for c in cards if c['name'] in pantheon_map]
    pantheon_text  = ''
    if pantheon_cards:
        bonuses = ', '.join(f"{c['name']}: +{int(pantheon_map[c['name']] * 100)}%" for c in pantheon_cards)
        pantheon_text = f' Pantheon Bonuses: {bonuses}'

    new_strength_text = (
        f"Base Crit: {base_crit}% "
        f"Adjusted Crit: {adjusted_crit}%{pantheon_text} "
        f"Legendarity: {legendarity} "
        f"Perks: {perks} "
        f"Total Strength: {total_strength} "
        f"Division: {new_division or 'Unknown'}"
    )

    # ── Compare with existing and build new embed ────────────────────────────
    existing_strength = _field(fields, "Calculated Strength", "📊 Calculated Strength") or ''

    if new_strength_text.strip() == existing_strength.strip():
        return embed, []  # nothing changed

    changes.append(f"strength recalculated → {total_strength} ({new_division})")

    # Rebuild embed with updated Calculated Strength field
    new_embed = embed.copy()
    for i, field in enumerate(new_embed.fields):
        if 'Calculated Strength' in field.name:
            new_embed.set_field_at(i, name=field.name, value=new_strength_text, inline=field.inline)
            break

    # Update footer to note recalculation
    old_footer = embed.footer.text if embed.footer else ''
    new_embed.set_footer(text=f"⚙️ Stats recalculated with current pantheon | {old_footer}")

    return new_embed, changes


def _field(fields: dict, *keys: str):
    """Find a field value by any of the given key names (case-insensitive partial match)."""
    for key in keys:
        if key in fields:
            return fields[key].strip()
        for fname, fval in fields.items():
            if key.lower() in fname.lower():
                return fval.strip()
    return None


def _div_rank(division: str) -> int:
    order = ["Lightweight", "Cruiserweight", "Middleweight", "Heavyweight", "Super Heavyweight", "Champion"]
    try:
        return order.index(division)
    except ValueError:
        return -1


def _short(division: str) -> str:
    """Abbreviate division name for button labels."""
    mapping = {
        "Lightweight":       "LW",
        "Cruiserweight":     "CW",
        "Middleweight":      "MW",
        "Heavyweight":       "HW",
        "Super Heavyweight": "SHW",
        "Champion":          "CHAMP",
    }
    return mapping.get(division, division[:4])


# ── Module-level helpers ─────────────────────────────────────────────────────

async def _update_member_division(guild: discord.Guild, user_id: int, old_div: str, new_div: str):
    """Remove old division role, assign new one."""
    try:
        member = guild.get_member(user_id)
        if not member:
            return

        # Remove old role
        if old_div:
            old_role = discord.utils.get(guild.roles, name=old_div)
            if old_role and old_role in member.roles:
                await member.remove_roles(old_role)
                print(f"  Removed role '{old_div}' from {member.name}")

        # Add new role
        if new_div:
            new_role = discord.utils.get(guild.roles, name=new_div)
            if new_role:
                await member.add_roles(new_role)
                print(f"  Added role '{new_div}' to {member.name}")

    except discord.Forbidden:
        print(f"  ⚠️ Missing permissions to update roles for user {user_id}")
    except Exception as e:
        print(f"  ⚠️ Role update error for user {user_id}: {e}")


async def _apply_single_move(guild, guild_id, user_id, game_username, old_div, new_div):
    """Update DB division, swap roles, and recalculate strength for one player."""
    from config import (
        calculate_pantheon_bonus, calculate_legendarity_score,
        calculate_total_strength, get_division_from_strength
    )

    weights        = db.get_mm_weights(guild_id)
    reinc_settings = db.get_reincarnation_settings(guild_id)

    # Pull latest participant row to recalculate fully
    row = db.get_participant(user_id, guild_id)
    if row:
        base_crit = row[6] or 0
        perks     = row[34] or 0
        cards = []
        for i in range(5):
            name  = row[11 + i*2]
            level = row[12 + i*2]
            if name:
                try: level_int = int(level) if level else 0
                except: level_int = 0
                cards.append({'name': name, 'level': level_int})

        legendarity    = calculate_legendarity_score(cards)
        adjusted_crit  = calculate_pantheon_bonus(cards, base_crit, guild_id=guild_id)
        total_strength = calculate_total_strength(
            base_crit, legendarity, perks, cards,
            weights, reinc_settings['enabled'], reinc_settings['bonus'],
            guild_id=guild_id
        )

        conn = db.get_connection()
        c    = conn.cursor()
        c.execute(
            "UPDATE participants SET division=?, adjusted_crit=?, total_strength=?, legendarity=? WHERE user_id=? AND guild_id=?",
            (new_div, adjusted_crit, total_strength, legendarity, user_id, guild_id)
        )
        conn.commit()
        conn.close()

    # Swap roles
    await _update_member_division(guild, user_id, old_div, new_div)
    print(f"✅ Moved {game_username}: {old_div} → {new_div}")


# ── UI Components ────────────────────────────────────────────────────────────

class MovePlayerButton(discord.ui.Button):
    """A button to move a single player to their new division."""

    def __init__(self, user_id: int, game_username: str, old_div: str, new_div: str, guild_id: int):
        super().__init__(
            label=f"{game_username}: {_short(old_div)} → {_short(new_div)}",
            style=discord.ButtonStyle.primary,
            custom_id=f"move_{user_id}_{guild_id}"
        )
        self.user_id       = user_id
        self.game_username = game_username
        self.old_div       = old_div
        self.new_div       = new_div
        self.guild_id      = guild_id

    async def callback(self, interaction: discord.Interaction):
        # Mod/Admin only
        allowed_roles = {"Admin", "Moderator"}
        user_roles    = {r.name for r in interaction.user.roles}
        if not allowed_roles & user_roles:
            await interaction.response.send_message(
                "❌ Only **Moderators** and **Administrators** can move players.",
                ephemeral=True
            )
            return

        await interaction.response.defer()

        mod_tag = f"{interaction.user.mention} ({interaction.user.name})"

        await _apply_single_move(
            interaction.guild, self.guild_id,
            self.user_id, self.game_username,
            self.old_div, self.new_div
        )

        # Disable this button and mark done
        self.disabled = True
        self.style    = discord.ButtonStyle.success
        self.label    = f"✅ {self.game_username} moved"
        await interaction.message.edit(view=self.view)
        await interaction.followup.send(
            f"✅ {mod_tag} moved **{self.game_username}** from **{self.old_div}** → **{self.new_div}**",
            ephemeral=False
        )


class MoveAllButton(discord.ui.Button):
    """Moves all pending shifts at once."""

    def __init__(self, shifts: list, guild_id: int):
        super().__init__(
            label=f"⚡ Move All ({len(shifts)})",
            style=discord.ButtonStyle.danger,
            custom_id=f"move_all_{guild_id}"
        )
        self.shifts   = shifts   # [(user_id, game_username, old_div, new_div), ...]
        self.guild_id = guild_id

    async def callback(self, interaction: discord.Interaction):
        # Mod/Admin only
        allowed_roles = {"Admin", "Moderator"}
        user_roles    = {r.name for r in interaction.user.roles}
        if not allowed_roles & user_roles:
            await interaction.response.send_message(
                "❌ Only **Moderators** and **Administrators** can move players.",
                ephemeral=True
            )
            return

        await interaction.response.defer()

        mod_tag = f"{interaction.user.mention} ({interaction.user.name})"
        moved   = 0
        names   = []

        for user_id, game_username, old_div, new_div in self.shifts:
            try:
                await _apply_single_move(
                    interaction.guild, self.guild_id,
                    user_id, game_username, old_div, new_div
                )
                moved += 1
                names.append(f"**{game_username}**: {old_div} → **{new_div}**")
            except Exception as e:
                print(f"❌ move_all error for {game_username}: {e}")

        # Disable all buttons
        for child in self.view.children:
            child.disabled = True
        await interaction.message.edit(view=self.view)

        summary = "\n".join(names[:20])
        if len(names) > 20:
            summary += "\n... and " + str(len(names) - 20) + " more"

        await interaction.followup.send(
            f"✅ {mod_tag} moved **{moved}** player(s) to new divisions:\n{summary}",
            ephemeral=False
        )


class PreviewShiftsView(discord.ui.View):
    def __init__(self, shifts: list, guild_id: int):
        super().__init__(timeout=600)  # 10 min timeout

        # Add individual move buttons (max 20 due to Discord limits)
        for user_id, game_username, old_div, new_div, _, _ in shifts[:20]:
            self.add_item(MovePlayerButton(user_id, game_username, old_div, new_div, guild_id))

        # Move All button only if more than 1 player
        if len(shifts) > 1:
            self.add_item(MoveAllButton(
                [(u, g, o, n) for u, g, o, n, _, _ in shifts],
                guild_id
            ))


# ── Cog ──────────────────────────────────────────────────────────────────────

class RecalculateCommands(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

    # ── /recalculate_all ─────────────────────────────────────────────────────

    @app_commands.command(
        name="recalculate_all",
        description="Recalculate all participant strengths and divisions. (Admin only)"
    )
    @app_commands.checks.has_any_role("Admin")
    async def recalculate_all(self, interaction: discord.Interaction):
        await interaction.response.defer()

        guild_id     = interaction.guild.id
        guild        = interaction.guild
        participants = db.get_approved_participants(guild_id)

        if not participants:
            await interaction.followup.send("No approved participants found.", ephemeral=True)
            return

        await interaction.followup.send(
            f"⏳ Recalculating **{len(participants)}** participants with current pantheon & weights...",
            ephemeral=True
        )

        weights        = db.get_mm_weights(guild_id)
        reinc_settings = db.get_reincarnation_settings(guild_id)
        thresholds     = db.get_division_thresholds(guild_id)

        moved   = []   # (username, old_div, new_div, user_id)
        updated = 0
        errors  = 0

        # Column indices in participants table
        # 0:user_id 1:guild_id 2:username 3:community 4:game_username 5:game_id
        # 6:crit_level 7:division 8:timezone 9:hero 10:hero_level
        # 11:card1 12:card1_level 13:card2 14:card2_level 15:card3 16:card3_level
        # 17:card4 18:card4_level 19:card5 20:card5_level
        # 21:heroic_item 22:heroic_item_level
        # 32:approved 33:legendarity 34:perks_level 35:adjusted_crit 36:total_strength

        for row in participants:
            try:
                user_id       = row[0]
                game_username = row[4]
                base_crit     = row[6]  or 0
                old_division  = row[7]
                perks_level   = row[34] or 0

                # Rebuild cards list
                cards = []
                for i in range(5):
                    name  = row[11 + i*2]
                    level = row[12 + i*2]
                    if name:
                        try:
                            level_int = int(level) if level else 0
                        except (ValueError, TypeError):
                            level_int = 0
                        cards.append({'name': name, 'level': level_int})

                legendarity    = calculate_legendarity_score(cards)
                adjusted_crit  = calculate_pantheon_bonus(cards, base_crit, guild_id=guild_id)
                total_strength = calculate_total_strength(
                    base_crit, legendarity, perks_level, cards,
                    weights,
                    reinc_settings['enabled'],
                    reinc_settings['bonus'],
                    guild_id=guild_id
                )

                new_division = get_division_from_strength(total_strength, thresholds)
                if not new_division:
                    new_division = old_division  # keep existing if out of range

                conn = db.get_connection()
                c    = conn.cursor()
                c.execute(
                    '''UPDATE participants
                       SET adjusted_crit=?, total_strength=?, legendarity=?, division=?
                       WHERE user_id=? AND guild_id=?''',
                    (adjusted_crit, total_strength, legendarity, new_division, user_id, guild_id)
                )
                conn.commit()
                conn.close()
                updated += 1

                if new_division and new_division != old_division:
                    moved.append((game_username, old_division, new_division, user_id))
                    await _update_member_division(guild, user_id, old_division, new_division)

            except Exception as e:
                print(f"❌ recalculate_all error for user {row[0]}: {e}")
                import traceback; traceback.print_exc()
                errors += 1

        embed = discord.Embed(
            title="🔄 Recalculation Complete",
            color=discord.Color.green() if errors == 0 else discord.Color.orange()
        )
        embed.add_field(name="✅ Updated", value=str(updated),    inline=True)
        embed.add_field(name="🔀 Moved",   value=str(len(moved)), inline=True)
        embed.add_field(name="❌ Errors",  value=str(errors),     inline=True)

        if moved:
            move_lines = [f"**{name}**: {old} → **{new}**" for name, old, new, _ in moved[:15]]
            if len(moved) > 15:
                move_lines.append(f"... and {len(moved)-15} more")
            embed.add_field(name="Division Changes", value="\n".join(move_lines), inline=False)

        embed.set_footer(text=f"Used current pantheon roster and weights for guild {guild_id}")
        await interaction.followup.send(embed=embed)
        print(f"✅ recalculate_all: {updated} updated, {len(moved)} division changes, {errors} errors")

    @recalculate_all.error
    async def recalculate_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingAnyRole):
            await interaction.response.send_message(
                "❌ You need the **Admin** role to use this command.", ephemeral=True
            )
        else:
            await interaction.response.send_message(f"❌ Error: {error}", ephemeral=True)

    # ── /recalculate_update_tickets ──────────────────────────────────────────

    @app_commands.command(
        name="recalculate_update_tickets",
        description="Update pending ticket embeds with recalculated stats. (Admin only)"
    )
    @app_commands.checks.has_any_role("Admin")
    async def recalculate_update_tickets(self, interaction: discord.Interaction):
        await interaction.response.defer()

        guild_id = interaction.guild.id
        guild    = interaction.guild

        weights        = db.get_mm_weights(guild_id)
        reinc_settings = db.get_reincarnation_settings(guild_id)
        thresholds     = db.get_division_thresholds(guild_id)

        scanned = 0
        updated = 0
        skipped = 0
        errors  = 0

        await interaction.followup.send("⏳ Scanning ticket channels for pending registrations...", ephemeral=True)

        for category in guild.categories:
            cat_lower = category.name.lower()
            if not any(kw in cat_lower for kw in ('registration', 'pending', 'lightweight',
                       'cruiserweight', 'middleweight', 'heavyweight', 'champion')):
                continue

            for channel in category.text_channels:
                if not any(channel.name.startswith(p) for p in ('web-', 'reg-', 'participant-',
                           'spectator-', 'judge-', '🌟', '🦁', '🥷', '⭐', '🔷', '🔶',
                           '🟢', '🟣', '🟡', '🟠', '⚡', '🌊', '🔥', '💎')):
                    continue

                try:
                    async for message in channel.history(limit=20):
                        if not message.embeds:
                            continue

                        embed = message.embeds[0]
                        title = embed.title or ''

                        if 'PENDING APPROVAL' not in title and 'Browser Registration' not in title:
                            continue
                        if 'APPROVED' in title or 'REJECTED' in title:
                            skipped += 1
                            continue

                        scanned += 1

                        fields = {f.name: f.value for f in embed.fields}
                        updated_embed, changes = await _recalculate_embed(
                            embed, fields, guild_id, weights, reinc_settings, thresholds
                        )

                        if changes:
                            await message.edit(embed=updated_embed)
                            updated += 1
                            print(f"✅ Updated ticket #{channel.name}: {', '.join(changes)}")
                        else:
                            skipped += 1

                        break  # Only update the first registration embed per channel

                except discord.Forbidden:
                    print(f"⚠️ No access to #{channel.name}")
                except Exception as e:
                    print(f"❌ Error scanning #{channel.name}: {e}")
                    import traceback; traceback.print_exc()
                    errors += 1

        embed_result = discord.Embed(
            title="🔄 Ticket Embeds Updated",
            color=discord.Color.green() if errors == 0 else discord.Color.orange()
        )
        embed_result.add_field(name="🔍 Scanned",  value=str(scanned),  inline=True)
        embed_result.add_field(name="✅ Updated",  value=str(updated),  inline=True)
        embed_result.add_field(name="⏭️ Skipped",  value=str(skipped),  inline=True)
        embed_result.add_field(name="❌ Errors",   value=str(errors),   inline=True)
        embed_result.set_footer(text="Only PENDING tickets were updated. Approved/Rejected tickets were left untouched.")

        await interaction.followup.send(embed=embed_result)
        print(f"✅ recalculate_update_tickets: scanned={scanned} updated={updated} skipped={skipped} errors={errors}")

    @recalculate_update_tickets.error
    async def recalculate_tickets_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingAnyRole):
            await interaction.response.send_message(
                "❌ You need the **Admin** role to use this command.", ephemeral=True
            )
        else:
            await interaction.response.send_message(f"❌ Error: {error}", ephemeral=True)

    # ── /recalculate_preview ─────────────────────────────────────────────────

    @app_commands.command(
        name="recalculate_preview",
        description="Preview division shifts with current pantheon values. (Admin only)"
    )
    @app_commands.checks.has_any_role("Admin")
    async def recalculate_preview(self, interaction: discord.Interaction):
        await interaction.response.defer()

        guild_id       = interaction.guild.id
        weights        = db.get_mm_weights(guild_id)
        reinc_settings = db.get_reincarnation_settings(guild_id)
        thresholds     = db.get_division_thresholds(guild_id)
        participants   = db.get_approved_participants(guild_id)

        if not participants:
            await interaction.followup.send("No approved participants found.", ephemeral=True)
            return

        shifts    = []   # (user_id, game_username, old_div, new_div, old_strength, new_strength)
        no_change = 0

        for row in participants:
            try:
                user_id       = row[0]
                game_username = row[4]
                base_crit     = row[6]  or 0
                old_division  = row[7]
                perks_level   = row[34] or 0
                old_strength  = row[36] or 0

                cards = []
                for i in range(5):
                    name  = row[11 + i*2]
                    level = row[12 + i*2]
                    if name:
                        try: level_int = int(level) if level else 0
                        except: level_int = 0
                        cards.append({'name': name, 'level': level_int})

                legendarity    = calculate_legendarity_score(cards)
                adjusted_crit  = calculate_pantheon_bonus(cards, base_crit, guild_id=guild_id)
                total_strength = calculate_total_strength(
                    base_crit, legendarity, perks_level, cards,
                    weights, reinc_settings['enabled'], reinc_settings['bonus'],
                    guild_id=guild_id
                )
                new_division = get_division_from_strength(total_strength, thresholds) or old_division

                if new_division != old_division:
                    shifts.append((user_id, game_username, old_division, new_division, old_strength, total_strength))
                else:
                    no_change += 1

            except Exception as e:
                print(f"❌ preview error for {row[0]}: {e}")

        # ── Build preview embed ──────────────────────────────────────────────
        if shifts:
            desc = (
                f"**{len(shifts)}** player(s) would move divisions with current pantheon values.\n"
                f"**{no_change}** player(s) stay in their current division.\n\n"
                "_Click a player button to move them individually, or use_ **⚡ Move All** _to move everyone._"
            )
        else:
            desc = f"✅ All **{no_change}** players are already in the correct division — no changes needed."

        embed = discord.Embed(
            title="📊 Division Shift Preview",
            description=desc,
            color=discord.Color.orange() if shifts else discord.Color.green()
        )

        if shifts:
            going_up   = [(u,g,o,n,os,ns) for u,g,o,n,os,ns in shifts if _div_rank(n) > _div_rank(o)]
            going_down = [(u,g,o,n,os,ns) for u,g,o,n,os,ns in shifts if _div_rank(n) < _div_rank(o)]

            if going_up:
                up_text = "\n".join(
                    f"⬆️ **{g}** · {o} → **{n}** _(strength: {os} → {ns})_"
                    for _, g, o, n, os, ns in going_up
                )
                embed.add_field(name=f"Moving Up ({len(going_up)})", value=up_text, inline=False)

            if going_down:
                down_text = "\n".join(
                    f"⬇️ **{g}** · {o} → **{n}** _(strength: {os} → {ns})_"
                    for _, g, o, n, os, ns in going_down
                )
                embed.add_field(name=f"Moving Down ({len(going_down)})", value=down_text, inline=False)

            if len(shifts) > 20:
                embed.set_footer(text="⚠️ Showing buttons for first 20 players. Use ⚡ Move All to move everyone.")

        view = PreviewShiftsView(shifts, guild_id) if shifts else None
        await interaction.followup.send(embed=embed, view=view)

    @recalculate_preview.error
    async def preview_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingAnyRole):
            await interaction.response.send_message(
                "❌ You need the **Admin** role to use this command.", ephemeral=True
            )
        else:
            await interaction.response.send_message(f"❌ Error: {error}", ephemeral=True)




async def setup(bot: commands.Bot):
    await bot.add_cog(EndEventCommands(bot))
    await bot.add_cog(RecalculateCommands(bot))
