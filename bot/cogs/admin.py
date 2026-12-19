"""cogs/admin.py - Admin configuration, bracket management, and pantheon

Merged from:
  - admin_commands.py  (tb_mmweights, recalculate_all_strength, check_player_strength,
                        tb_reincarnation, check_missing_channels, remove_orphaned_participants,
                        sync_divisions, set_bye)
  - bracket_commands.py (generate_bracket, clear_schedule, advance_winner)
  - pantheon_commands.py (pantheon_list, pantheon_add, pantheon_remove,
                          pantheon_set_boost)
"""

from __future__ import annotations

import asyncio
import math
import random
from datetime import datetime, timedelta
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

import database as db
from config import (
    PANTHEON_BONUSES,
    REINCARNATION_MULTIPLIERS,
    get_division_from_strength,
)
from utils import (
    add_role_to_member,
    calculate_participant_strength,
    get_community_emoji,
    update_division_channel_count,
)

DIVISIONS = ["Lightweight", "Cruiserweight", "Middleweight",
             "Heavyweight", "Super Heavyweight", "Champion"]


# ============================================================================
# AdminCommands Cog
# ============================================================================

class AdminCommands(commands.Cog):
    """Admin commands for tournament configuration"""

    def __init__(self, bot):
        self.bot = bot

    # ── /tb_mmweights ────────────────────────────────────────────────────────

    @app_commands.command(name="tb_mmweights", description="View or set matchmaking formula weights (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def tb_mmweights(
        self, interaction: discord.Interaction,
        crit_weight:       app_commands.Range[float, 0.0, 1.0] = None,
        legendarity_weight:app_commands.Range[float, 0.0, 1.0] = None,
        perks_weight:      app_commands.Range[float, 0.0, 1.0] = None,
    ):
        await interaction.response.defer(ephemeral=True)

        if crit_weight is None and legendarity_weight is None and perks_weight is None:
            w = db.get_mm_weights(interaction.guild.id)
            embed = discord.Embed(title="⚖️ Current Matchmaking Weights", color=discord.Color.blue())
            embed.add_field(name="Formula", value="```total_strength = (adjusted_crit × crit_weight) + (legendarity × leg_weight) + (perks × perks_weight)```", inline=False)
            embed.add_field(name="Current Weights", value=f"• **Crit:** {w['crit']:.0%}\n• **Legendarity:** {w['legendarity']:.0%}\n• **Perks:** {w['perks']:.0%}", inline=False)
            embed.add_field(name="How to Change", value="Use: `/tb_mmweights <crit> <legendarity> <perks>`\nExample: `/tb_mmweights 0.40 0.40 0.20`\n\nWeights should add up to 1.0 (100%)", inline=False)
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        if None in (crit_weight, legendarity_weight, perks_weight):
            await interaction.followup.send("❌ You must provide all three weights!\nExample: `/tb_mmweights 0.40 0.40 0.20`", ephemeral=True)
            return

        total = crit_weight + legendarity_weight + perks_weight
        if abs(total - 1.0) > 0.01:
            await interaction.followup.send(f"❌ Weights must add up to 1.0 (100%)!\nYour weights add up to: {total:.2f}", ephemeral=True)
            return

        db.set_mm_weights(interaction.guild.id, crit_weight, legendarity_weight, perks_weight)
        embed = discord.Embed(title="✅ Matchmaking Weights Updated", color=discord.Color.green())
        embed.add_field(name="New Weights", value=f"• **Crit:** {crit_weight:.0%}\n• **Legendarity:** {legendarity_weight:.0%}\n• **Perks:** {perks_weight:.0%}", inline=False)
        embed.add_field(name="⚠️ Important", value="All participants will need their strength recalculated.\nUse `/recalculate_all_strength` to update everyone.", inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /recalculate_all_strength ────────────────────────────────────────────

    @app_commands.command(name="recalculate_all_strength", description="Recalculate strength for all participants (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def recalculate_all_strength(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        participants = db.get_all_participants(interaction.guild.id)
        if not participants:
            await interaction.followup.send("❌ No participants found!", ephemeral=True)
            return
        updated_count = 0; division_changes = []
        thresholds = db.get_division_thresholds(interaction.guild.id)
        for participant in participants:
            user_id = participant[0]; old_division = participant[7]
            if db.recalculate_participant_strength(user_id, interaction.guild.id):
                updated_count += 1
                new_p = db.get_participant(user_id, interaction.guild.id)
                new_strength = new_p[36] if new_p and len(new_p) > 36 else 0
                new_division = get_division_from_strength(new_strength, thresholds)
                if new_division and new_division != old_division:
                    member = interaction.guild.get_member(user_id)
                    if member:
                        division_changes.append(f"• {member.display_name}: {old_division} → {new_division}")
                        db.update_participant_division(user_id, interaction.guild.id, new_division)
        embed = discord.Embed(title="✅ Strength Recalculation Complete", color=discord.Color.green())
        embed.add_field(name="Summary", value=f"Updated {updated_count}/{len(participants)} participants", inline=False)
        if division_changes:
            text = "\n".join(division_changes[:15])
            if len(division_changes) > 15: text += f"\n... and {len(division_changes) - 15} more"
            embed.add_field(name=f"🔄 Division Changes ({len(division_changes)})", value=text, inline=False)
        else:
            embed.add_field(name="ℹ️ No Division Changes", value="All participants remain in their current divisions", inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /check_player_strength ───────────────────────────────────────────────

    @app_commands.command(name="check_player_strength", description="View a player's detailed strength breakdown (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def check_player_strength(self, interaction: discord.Interaction, user: discord.Member):
        await interaction.response.defer(ephemeral=True)
        participant = db.get_participant(user.id, interaction.guild.id)
        if not participant:
            await interaction.followup.send(f"❌ {user.mention} is not registered!", ephemeral=True)
            return
        base_crit      = participant[6]
        adjusted_crit  = participant[35] if len(participant) > 35 else base_crit
        legendarity    = participant[33] if len(participant) > 33 else 0
        perks          = participant[34] if len(participant) > 34 else 0
        total_strength = participant[36] if len(participant) > 36 else 0
        division       = participant[7]
        cards = [{'name': participant[11 + i*2], 'level': participant[12 + i*2]} for i in range(5) if participant[11 + i*2]]
        pantheon_cards = [{'name': c['name'], 'bonus': PANTHEON_BONUSES[c['name']]} for c in cards if c['name'] in PANTHEON_BONUSES]
        weights = db.get_mm_weights(interaction.guild.id)
        embed = discord.Embed(title=f"📊 Strength Analysis: {user.display_name}", color=discord.Color.blue())
        embed.add_field(name="Base Stats", value=f"• Base Crit: **{base_crit}%**\n• Legendarity: **{legendarity}**\n• Perks Level: **{perks}**", inline=True)
        if pantheon_cards:
            embed.add_field(name="Pantheon Bonuses", value="\n".join(f"  - {c['name']}: +{int(c['bonus']*100)}%" for c in pantheon_cards), inline=True)
            embed.add_field(name="Adjusted Crit", value=f"**{adjusted_crit}%**", inline=True)
        else:
            embed.add_field(name="\u200b", value="\u200b", inline=True)
            embed.add_field(name="\u200b", value="\u200b", inline=True)
        crit_c  = adjusted_crit * weights['crit']
        leg_c   = legendarity   * weights['legendarity']
        perks_c = perks         * weights['perks']
        embed.add_field(name="Strength Calculation", value=f"```Adjusted Crit × {weights['crit']:.0%} = {crit_c:.1f}\nLegendarity × {weights['legendarity']:.0%} = {leg_c:.1f}\nPerks × {weights['perks']:.0%} = {perks_c:.1f}\n{'─'*35}\nTotal Strength = {total_strength}```", inline=False)
        embed.add_field(name="Division", value=f"**{division}**", inline=True)
        thresholds = db.get_division_thresholds(interaction.guild.id)
        if division in thresholds:
            min_v, max_v = thresholds[division]
            embed.add_field(name="Division Range", value=f"{min_v} - {max_v}", inline=True)
        embed.set_footer(text=f"User ID: {user.id}")
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /tb_reincarnation ────────────────────────────────────────────────────

    @app_commands.command(name="tb_reincarnation", description="Configure reincarnation boost settings")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.describe(action="Action to perform", bonus="Bonus percentage per reincarnation level (e.g., 2 for 2%)")
    @app_commands.choices(action=[
        app_commands.Choice(name="View Current Settings",      value="view"),
        app_commands.Choice(name="Enable Reincarnation Boost", value="enable"),
        app_commands.Choice(name="Disable Reincarnation Boost",value="disable"),
        app_commands.Choice(name="Set Bonus Percentage",       value="set_bonus"),
    ])
    async def tb_reincarnation(self, interaction: discord.Interaction, action: app_commands.Choice[str], bonus: float = None):
        await interaction.response.defer(ephemeral=True)
        try:
            settings = db.get_reincarnation_settings(interaction.guild.id)
            if action.value == "view":
                bonus_pct = settings['bonus'] * 100
                embed = discord.Embed(title="🔄 Reincarnation Boost Settings", color=discord.Color.blue())
                embed.add_field(name="Status",     value="✅ Enabled" if settings['enabled'] else "❌ Disabled", inline=True)
                embed.add_field(name="Base Bonus", value=f"{bonus_pct}% per level", inline=True)
                mults = "\n".join(f"R{mult-15} (Lv {lvl}): {mult}x = **{bonus_pct * mult}%**" for lvl, mult in sorted(REINCARNATION_MULTIPLIERS.items()))
                embed.add_field(name="Reincarnation Levels", value=mults, inline=False)
                await interaction.followup.send(embed=embed, ephemeral=True)
            elif action.value == "enable":
                if settings['enabled']:
                    await interaction.followup.send("⚠️ Reincarnation boost is already enabled!", ephemeral=True); return
                db.set_reincarnation_settings(interaction.guild.id, True, settings['bonus'])
                await interaction.followup.send("✅ Reincarnation boost enabled.", ephemeral=True)
            elif action.value == "disable":
                if not settings['enabled']:
                    await interaction.followup.send("⚠️ Reincarnation boost is already disabled!", ephemeral=True); return
                db.set_reincarnation_settings(interaction.guild.id, False, settings['bonus'])
                await interaction.followup.send("✅ Reincarnation boost disabled.", ephemeral=True)
            elif action.value == "set_bonus":
                if bonus is None:
                    await interaction.followup.send("❌ Please provide a bonus percentage!", ephemeral=True); return
                if not (0 <= bonus <= 10):
                    await interaction.followup.send("❌ Bonus must be between 0% and 10%!", ephemeral=True); return
                db.set_reincarnation_settings(interaction.guild.id, settings['enabled'], bonus / 100.0)
                await interaction.followup.send(f"✅ Reincarnation bonus set to **{bonus}%**.", ephemeral=True)
        except Exception as e:
            import traceback; traceback.print_exc()
            await interaction.followup.send(f"❌ Error: {e}", ephemeral=True)

    # ── /check_missing_channels ──────────────────────────────────────────────

    @app_commands.command(name="check_missing_channels", description="Find participants whose ticket channels were deleted (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def check_missing_channels(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        participants = db.get_all_participants(interaction.guild.id)
        if not participants:
            await interaction.followup.send("❌ No participants found!", ephemeral=True); return
        missing = []
        for p in participants:
            user_id = p[0]; username = p[2]; game_username = p[4]; division = p[7]
            found = False
            u_clean = username.lower().replace(' ','').replace('-','').replace('_','')
            g_clean = (game_username or '').lower().replace(' ','').replace('-','').replace('_','')
            for ch in interaction.guild.channels:
                c_clean = ch.name.lower().replace('-','').replace('_','')
                if u_clean in c_clean or (g_clean and g_clean in c_clean):
                    found = True; break
            if not found:
                member = interaction.guild.get_member(user_id)
                missing.append({'user_id': user_id, 'display_name': member.display_name if member else username, 'division': division})
        if not missing:
            await interaction.followup.send(embed=discord.Embed(title="✅ All Channels Exist", description="Every participant has their corresponding ticket channel.", color=discord.Color.green()), ephemeral=True)
            return
        embed = discord.Embed(title="⚠️ Missing Ticket Channels", description=f"Found **{len(missing)}** participants without channels.", color=discord.Color.orange())
        for i, page in enumerate([missing[j:j+10] for j in range(0, len(missing), 10)]):
            if i >= 2: break
            embed.add_field(name=f"Page {i+1}", value="".join(f"• **{e['display_name']}** (ID: `{e['user_id']}`)\n  Division: {e['division']}\n\n" for e in page), inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /remove_orphaned_participants ────────────────────────────────────────

    @app_commands.command(name="remove_orphaned_participants", description="Remove participants whose ticket channels were deleted (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.describe(confirm="Type 'CONFIRM' to proceed with deletion")
    async def remove_orphaned_participants(self, interaction: discord.Interaction, confirm: str = None):
        await interaction.response.defer(ephemeral=True)
        participants = db.get_all_participants(interaction.guild.id)
        if not participants:
            await interaction.followup.send("❌ No participants found!", ephemeral=True); return
        orphaned = []
        for p in participants:
            user_id = p[0]; username = p[2]; game_username = p[4]; division = p[7]
            found = False
            u_clean = username.lower().replace(' ','').replace('-','').replace('_','')
            g_clean = (game_username or '').lower().replace(' ','').replace('-','').replace('_','')
            for ch in interaction.guild.channels:
                c_clean = ch.name.lower().replace('-','').replace('_','')
                if u_clean in c_clean or (g_clean and g_clean in c_clean):
                    found = True; break
            if not found:
                member = interaction.guild.get_member(user_id)
                orphaned.append({'user_id': user_id, 'display_name': member.display_name if member else username, 'division': division})
        if not orphaned:
            await interaction.followup.send(embed=discord.Embed(title="✅ No Orphaned Participants", color=discord.Color.green()), ephemeral=True); return
        if not confirm or confirm.upper() != "CONFIRM":
            embed = discord.Embed(title="⚠️ Preview: Participants to Remove", description=f"Found **{len(orphaned)}** orphaned participants.\n\nRun again with `confirm:CONFIRM` to proceed.", color=discord.Color.orange())
            preview = "".join(f"• {e['display_name']} ({e['division']})\n" for e in orphaned[:15])
            if len(orphaned) > 15: preview += f"\n... and {len(orphaned) - 15} more"
            embed.add_field(name="Participants", value=preview, inline=False)
            await interaction.followup.send(embed=embed, ephemeral=True); return
        removed_count = 0; errors = []
        for entry in orphaned:
            try:
                if db.remove_participant(entry['user_id'], interaction.guild.id):
                    removed_count += 1
                    member = interaction.guild.get_member(entry['user_id'])
                    if member:
                        div_role = discord.utils.get(interaction.guild.roles, name=entry['division'])
                        if div_role and div_role in member.roles:
                            await member.remove_roles(div_role)
                else:
                    errors.append(f"{entry['display_name']}: DB removal failed")
            except Exception as e:
                errors.append(f"{entry['display_name']}: {e}")
        for division in DIVISIONS:
            await update_division_channel_count(interaction.guild, division)
        embed = discord.Embed(title="✅ Orphaned Participants Removed", description=f"Removed **{removed_count}/{len(orphaned)}** orphaned participants.", color=discord.Color.green())
        if errors:
            embed.add_field(name="⚠️ Errors", value="\n".join(errors[:10]), inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /sync_divisions ──────────────────────────────────────────────────────

    @app_commands.command(name="sync_divisions", description="Sync division roles based on current strength calculations (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def sync_divisions(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        participants = db.get_approved_participants(interaction.guild.id)
        if not participants:
            await interaction.followup.send("❌ No approved participants!", ephemeral=True); return
        synced = []; errors = []
        for participant in participants:
            user_id = participant[0]; db_division = participant[7]
            member = interaction.guild.get_member(user_id)
            if not member: continue
            try:
                for div in DIVISIONS:
                    div_role = discord.utils.get(interaction.guild.roles, name=div)
                    if div_role and div_role in member.roles:
                        await member.remove_roles(div_role)
                await add_role_to_member(member, db_division)
                synced.append(f"{member.display_name} → {db_division}")
            except Exception as e:
                errors.append(f"{member.display_name}: {e}")
        for division in DIVISIONS:
            await update_division_channel_count(interaction.guild, division)
        embed = discord.Embed(title="✅ Division Roles Synced", description=f"Synced roles for **{len(synced)}** participants.", color=discord.Color.green())
        if synced[:10]:
            embed.add_field(name="Updated", value="\n".join(synced[:10]) + (f"\n... and {len(synced)-10} more" if len(synced) > 10 else ""), inline=False)
        if errors:
            embed.add_field(name="⚠️ Errors", value="\n".join(errors[:5]), inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /set_bye ─────────────────────────────────────────────────────────────

    @app_commands.command(name="set_bye", description="Manually assign a bye to a player (Admin/Mod only)")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(player="The Discord member who has the bye", division="Their division", round_number="Which round (usually 1)")
    @app_commands.choices(division=[app_commands.Choice(name=d, value=d) for d in DIVISIONS])
    async def set_bye(self, interaction: discord.Interaction, player: discord.Member, division: str, round_number: int = 1):
        await interaction.response.defer(ephemeral=True)
        participant = await asyncio.to_thread(db.get_participant, player.id, interaction.guild.id)
        if not participant:
            await interaction.followup.send(f"❌ {player.mention} is not registered in the database.", ephemeral=True); return
        try:
            await asyncio.to_thread(db.set_bye, interaction.guild.id, division, round_number, player.id)
        except Exception as e:
            await interaction.followup.send(f"❌ Failed to save bye: `{e}`\n\nMake sure the `byes` table exists in database.py and the bot has restarted.", ephemeral=True); return
        game_name = participant[4] or player.display_name
        embed = discord.Embed(title="🎫 Bye Assigned", color=discord.Color.green())
        embed.add_field(name="Player",    value=player.mention,   inline=True)
        embed.add_field(name="Game Name", value=game_name,         inline=True)
        embed.add_field(name="Division",  value=division,          inline=True)
        embed.add_field(name="Round",     value=str(round_number), inline=True)
        embed.add_field(name="Next Step", value="Re-run `/post_round` for this division to update the schedule embed.", inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /reset_tournament ────────────────────────────────────────────────────
    #
    # What this command does when confirmed:
    #   1. Removes the "Participant" role + every division role from all members
    #   2. Deletes all participant rows from the DB for this guild
    #   3. Deletes all ticket/participant channels from every division category
    #   4. Resets division category counts back to  <DivisionName>-0-24
    #   5. Clears all matches, schedule_posts, and byes from the DB
    #
    # Does NOT touch tournament_state, settings, Pantheon, communities, etc.
    #
    # Usage:
    #   /reset_tournament              → preview (shows what will be wiped)
    #   /reset_tournament confirm:RESET → executes the full wipe
    # ────────────────────────────────────────────────────────────────────────

    @app_commands.command(
        name="reset_tournament",
        description="Full participant reset: removes roles, DB rows, ticket channels, and schedule. (Admin only)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.describe(
        confirm="Type RESET to confirm. Omit to see a preview first."
    )
    async def reset_tournament(
        self,
        interaction: discord.Interaction,
        confirm: str = None,
    ):
        await interaction.response.defer(ephemeral=True)

        guild    = interaction.guild
        guild_id = guild.id

        # ── Gather current state ──────────────────────────────────────────────
        all_participants = await asyncio.to_thread(db.get_all_participants, guild_id)
        participant_count = len(all_participants)

        # Identify division categories and their ticket channels
        ticket_channels: list[discord.TextChannel] = []
        division_categories: list[discord.CategoryChannel] = []

        for category in guild.categories:
            cat_norm = category.name.upper().replace(" ", "").replace("-", "")
            for div in DIVISIONS:
                div_norm = div.upper().replace(" ", "")
                if cat_norm.startswith(div_norm):
                    division_categories.append(category)
                    for ch in category.channels:
                        ch_name_lower = ch.name.lower()
                        div_lower = div.lower().replace(" ", "-")
                        # Keep general / voice channels; delete ticket channels only
                        if (
                            isinstance(ch, discord.TextChannel)
                            and f"{div_lower}-general" not in ch_name_lower
                            and "general" not in ch_name_lower
                            and "voice" not in ch_name_lower
                        ):
                            ticket_channels.append(ch)
                    break

        all_matches = await asyncio.to_thread(db.get_all_matches, guild_id)
        match_count = len(all_matches)

        # ── Preview (no confirmation given) ───────────────────────────────────
        if not confirm or confirm.upper() != "RESET":
            embed = discord.Embed(
                title="⚠️ Tournament Reset — Preview",
                description=(
                    "This will **permanently wipe** all participant data for this server.\n\n"
                    "Run again with `confirm:RESET` to execute.\n"
                    "**This cannot be undone.**"
                ),
                color=discord.Color.orange(),
            )
            embed.add_field(
                name="📋 What will be removed",
                value=(
                    f"• **{participant_count}** participant DB records\n"
                    f"• **Participant** role stripped from all members\n"
                    f"• All **division roles** (Lightweight → Champion) stripped\n"
                    f"• **{len(ticket_channels)}** ticket channel(s) deleted\n"
                    f"• Division category counts reset to `0`\n"
                    f"• **{match_count}** match record(s) cleared\n"
                    f"• Schedule posts and byes cleared"
                ),
                inline=False,
            )
            embed.add_field(
                name="🔒 What is preserved",
                value=(
                    "• Tournament name / date / mode / settings\n"
                    "• Pantheon, communities, MM weights, division thresholds\n"
                    "• General & voice channels\n"
                    "• All other server roles and settings"
                ),
                inline=False,
            )
            embed.set_footer(text=f"Requested by {interaction.user}")
            await interaction.followup.send(embed=embed, ephemeral=True)
            return

        # ── CONFIRMED — execute ───────────────────────────────────────────────
        progress_msg = None  # ensures except-handler below can check this safely
        try:

            import re as _re

            print(f"[RESET] ▶ Started by {interaction.user} in guild {guild_id}")
            print(f"[RESET]   Participants: {participant_count} | Ticket channels: {len(ticket_channels)} | Matches: {match_count}")

            async def _update_progress(msg, step: str, detail: str = ""):
                try:
                    e = discord.Embed(
                        title="🔄 Tournament Reset In Progress…",
                        description=f"**{step}**\n{detail}".strip(),
                        color=discord.Color.blue(),
                    )
                    await asyncio.wait_for(msg.edit(embed=e), timeout=5.0)
                except Exception as pe:
                    print(f"[RESET]   (progress update failed — non-fatal): {pe}")

            async def _safe_api(coro_factory, label: str, errors: list, timeout: float = 10.0) -> bool:
                """
                coro_factory: a zero-arg callable that RETURNS a fresh coroutine each time
                it's called, e.g. `lambda: category.edit(name=new_name)`.

                IMPORTANT: a coroutine object can only be awaited once. Passing an
                already-created coroutine here (instead of a factory) means any retry
                after a 429 will raise "cannot reuse already awaited coroutine" and
                silently fail every single time — which is why renames/removals were
                appearing to fail even when Discord's rate limit was the only issue.
                """
                try:
                    await asyncio.wait_for(coro_factory(), timeout=timeout)
                    return True
                except asyncio.TimeoutError:
                    print(f"[RESET]   ⏱ TIMEOUT: {label}")
                    hint = (
                        " — likely Discord's 2-renames-per-10-min limit for this "
                        "category; safe to retry with /fix_category_counts later"
                        if label.startswith("category:") else ""
                    )
                    errors.append(f"{label}: timed out after {timeout}s{hint}")
                    return False
                except discord.Forbidden:
                    print(f"[RESET]   🚫 FORBIDDEN: {label}")
                    errors.append(f"{label}: missing permissions")
                    return False
                except discord.NotFound:
                    print(f"[RESET]   👻 NOT FOUND (already gone): {label}")
                    return True
                except discord.HTTPException as e:
                    if e.status == 429:
                        retry_after = getattr(e, 'retry_after', 2.0)
                        print(f"[RESET]   ⏳ RATE LIMITED on {label} — waiting {retry_after:.1f}s then retrying")
                        await asyncio.sleep(min(retry_after, 15.0))
                        try:
                            await asyncio.wait_for(coro_factory(), timeout=timeout)
                            print(f"[RESET]   ✅ Retry succeeded: {label}")
                            return True
                        except Exception as e2:
                            print(f"[RESET]   ❌ Retry failed: {label} — {e2}")
                            errors.append(f"{label}: rate-limit retry failed ({e2})")
                            return False
                    print(f"[RESET]   ❌ HTTP {e.status} on {label}: {e.text}")
                    errors.append(f"{label}: HTTP {e.status}")
                    return False
                except Exception as e:
                    print(f"[RESET]   ❌ ERROR on {label}: {type(e).__name__}: {e}")
                    errors.append(f"{label}: {e}")
                    return False

            progress_embed = discord.Embed(
                title="🔄 Tournament Reset In Progress…",
                description="Starting…",
                color=discord.Color.blue(),
            )
            progress_msg = await interaction.followup.send(embed=progress_embed, ephemeral=True)

            results = {
                "roles_stripped":   0,
                "role_errors":      [],
                "channels_deleted": 0,
                "channel_errors":   [],
                "db_deleted":       0,
            }

            # ── Step 1: Strip roles ───────────────────────────────────────────────

            registered_ids = {p[0] for p in all_participants}
            print(f"[RESET] DEBUG: computed registered_ids ({len(registered_ids)}): {list(registered_ids)[:10]}{'...' if len(registered_ids) > 10 else ''}")

            print(f"[RESET] ── Step 1: Stripping roles from {len(registered_ids)} registered member(s)…")
            await _update_progress(progress_msg,
                "Step 1/4 — Stripping roles…",
                f"0 / {len(registered_ids)} members done")

            participant_role = discord.utils.get(guild.roles, name="Participant")
            print(f"[RESET] DEBUG: participant_role found = {participant_role is not None}")
            division_roles = [
                discord.utils.get(guild.roles, name=div)
                for div in DIVISIONS
                if discord.utils.get(guild.roles, name=div)
            ]
            print(f"[RESET] DEBUG: division_roles found = {[r.name for r in division_roles]}")

            for i, member_id in enumerate(registered_ids, 1):
                member = guild.get_member(member_id)
                if not member:
                    print(f"[RESET]   Member {member_id} not in guild cache — skipping")
                    continue

                roles_to_remove = [
                    r for r in ([participant_role] + division_roles)
                    if r and r in member.roles
                ]

                if roles_to_remove:
                    role_names = [r.name for r in roles_to_remove]
                    print(f"[RESET]   [{i}/{len(registered_ids)}] {member.display_name} — removing: {role_names}")
                    ok = await _safe_api(
                        lambda m=member, r=roles_to_remove: m.remove_roles(*r, reason="Tournament reset"),
                        member.display_name,
                        results["role_errors"],
                    )
                    if ok:
                        results["roles_stripped"] += 1
                else:
                    print(f"[RESET]   [{i}/{len(registered_ids)}] {member.display_name} — no relevant roles to remove")

                if i % 5 == 0:
                    await _update_progress(progress_msg,
                        "Step 1/4 — Stripping roles…",
                        f"{i} / {len(registered_ids)} members done")

            print(f"[RESET] ✅ Step 1 done — stripped roles from {results['roles_stripped']} member(s), {len(results['role_errors'])} error(s)")

            # ── Step 2: Delete ticket channels ────────────────────────────────────

            print(f"[RESET] ── Step 2: Deleting {len(ticket_channels)} ticket channel(s)…")
            await _update_progress(progress_msg,
                "Step 2/4 — Deleting ticket channels…",
                f"0 / {len(ticket_channels)} deleted")

            for i, ch in enumerate(ticket_channels, 1):
                print(f"[RESET]   [{i}/{len(ticket_channels)}] Deleting #{ch.name} (id={ch.id})")
                ok = await _safe_api(
                    lambda c=ch: c.delete(reason="Tournament reset — participant ticket purge"),
                    f"#{ch.name}",
                    results["channel_errors"],
                )
                if ok:
                    results["channels_deleted"] += 1
                    print(f"[RESET]   ✅ Deleted #{ch.name}")

                if i % 3 == 0:
                    await _update_progress(progress_msg,
                        "Step 2/4 — Deleting ticket channels…",
                        f"{results['channels_deleted']} / {len(ticket_channels)} deleted")

                await asyncio.sleep(0)

            print(f"[RESET] ✅ Step 2 done — deleted {results['channels_deleted']} channel(s), {len(results['channel_errors'])} error(s)")

            # ── Step 3: Reset division category counts ────────────────────────────

            print(f"[RESET] ── Step 3: Resetting {len(division_categories)} division category name(s)…")
            await _update_progress(progress_msg, "Step 3/4 — Resetting division categories…")

            results["category_errors"] = []

            for category in division_categories:
                parts = category.name.split("-")
                if len(parts) >= 3:
                    parts[1] = "0"
                    new_name = "-".join(parts)
                else:
                    new_name = _re.sub(r'-\d+-', '-0-', category.name, count=1)

                if new_name == category.name:
                    print(f"[RESET]   Category '{category.name}' already at 0 — skipping")
                    continue

                print(f"[RESET]   Renaming '{category.name}' → '{new_name}'")
                ok = await _safe_api(
                    lambda cat=category, nm=new_name: cat.edit(name=nm, reason="Tournament reset"),
                    f"category:{category.name}",
                    results["category_errors"],
                    timeout=90.0,  # category renames can legitimately take a while if
                                   # Discord's per-channel rename limit (2 per 10 min) is
                                   # still cooling down — a short timeout just cancels
                                   # discord.py's own internal rate-limit wait prematurely.
                )
                if ok:
                    print(f"[RESET]   ✅ Renamed to '{new_name}'")
                # Discord allows ~2 renames per 10 min per category — space these out
                # a bit more than the other steps so back-to-back resets don't trip it.
                await asyncio.sleep(2.0)

            if results["category_errors"]:
                print(f"[RESET]   Category rename errors: {results['category_errors']}")

            print(f"[RESET] ✅ Step 3 done")

            # ── Step 4: Wipe DB ───────────────────────────────────────────────────

            print(f"[RESET] ── Step 4: Wiping database tables…")
            await _update_progress(progress_msg, "Step 4/4 — Clearing database…")

            results["db_deleted"] = await asyncio.to_thread(db.clear_all_participants, guild_id)
            print(f"[RESET]   Participants deleted: {results['db_deleted']}")

            await asyncio.to_thread(db.clear_matches, guild_id)
            print(f"[RESET]   Matches cleared")

            await asyncio.to_thread(db.clear_schedule_posts, guild_id)
            print(f"[RESET]   Schedule posts cleared")

            await asyncio.to_thread(db.clear_byes, guild_id)
            print(f"[RESET]   Byes cleared")

            print(f"[RESET] ✅ Step 4 done")

            # ── Final result embed ────────────────────────────────────────────────

            print(f"[RESET] ▶ All steps complete — building result embed")

            final_embed = discord.Embed(
                title="✅ Tournament Reset Complete",
                color=discord.Color.green(),
            )
            final_embed.add_field(
                name="Summary",
                value=(
                    f"• **{results['roles_stripped']}** member(s) had roles removed\n"
                    f"• **{results['channels_deleted']}** ticket channel(s) deleted\n"
                    f"• **{results['db_deleted']}** participant record(s) wiped\n"
                    f"• Matches, schedule posts, and byes cleared\n"
                    f"• Division category counts reset to **0**"
                ),
                inline=False,
            )

            if results["role_errors"]:
                error_text = "\n".join(results["role_errors"][:8])
                if len(results["role_errors"]) > 8:
                    error_text += f"\n… and {len(results['role_errors']) - 8} more"
                final_embed.add_field(name="⚠️ Role Errors", value=error_text, inline=False)
                print(f"[RESET]   Role errors ({len(results['role_errors'])}): {results['role_errors']}")

            if results["channel_errors"]:
                error_text = "\n".join(results["channel_errors"][:8])
                if len(results["channel_errors"]) > 8:
                    error_text += f"\n… and {len(results['channel_errors']) - 8} more"
                final_embed.add_field(name="⚠️ Channel Errors", value=error_text, inline=False)
                print(f"[RESET]   Channel errors ({len(results['channel_errors'])}): {results['channel_errors']}")

            if results.get("category_errors"):
                error_text = "\n".join(results["category_errors"][:8])
                if len(results["category_errors"]) > 8:
                    error_text += f"\n… and {len(results['category_errors']) - 8} more"
                final_embed.add_field(
                    name="⚠️ Category Rename Errors",
                    value=error_text + "\n\nRun `/fix_category_counts` to retry these.",
                    inline=False,
                )
                print(f"[RESET]   Category errors ({len(results['category_errors'])}): {results['category_errors']}")

            final_embed.add_field(
                name="Next Steps",
                value=(
                    "Ready for the next tournament!\n"
                    "• Use `/tournament_new` to set up the next event\n"
                    "• Use `/setup_registration` to post a fresh registration panel"
                ),
                inline=False,
            )
            final_embed.set_footer(text=f"Reset performed by {interaction.user}")

            print(f"[RESET] ▶ Editing progress message to final result embed…")
            try:
                await asyncio.wait_for(progress_msg.edit(embed=final_embed), timeout=8.0)
                print(f"[RESET] ✅ Final embed posted successfully")
            except asyncio.TimeoutError:
                print(f"[RESET] ⏱ Timed out editing final embed — interaction token may have expired")
            except discord.NotFound:
                print(f"[RESET] 👻 Progress message not found — sending a fresh followup instead")
                try:
                    await interaction.followup.send(embed=final_embed, ephemeral=True)
                except Exception as fe:
                    print(f"[RESET] ❌ Could not send followup either: {fe}")
            except Exception as ee:
                print(f"[RESET] ❌ Failed to edit final embed: {type(ee).__name__}: {ee}")
                try:
                    await interaction.followup.send(embed=final_embed, ephemeral=True)
                except Exception as fe:
                    print(f"[RESET] ❌ Could not send followup either: {fe}")

            print(
                f"[RESET] 🏁 DONE — guild={guild_id} | "
                f"roles={results['roles_stripped']} | "
                f"channels={results['channels_deleted']} | "
                f"db_rows={results['db_deleted']} | "
                f"role_errors={len(results['role_errors'])} | "
                f"channel_errors={len(results['channel_errors'])}"
            )
        except Exception as e:
            import traceback
            print(f"[RESET] 💥 CRASHED: {type(e).__name__}: {e}")
            traceback.print_exc()
            error_embed = discord.Embed(
                title="❌ Tournament Reset Crashed",
                description=(
                    f"An unexpected error stopped the reset partway through:\n"
                    f"```{type(e).__name__}: {e}```\n"
                    f"Some steps may have completed and some may not have. "
                    f"Check the console/log for `[RESET]` lines to see how far it got, "
                    f"then re-run `/reset_tournament confirm:RESET` — steps are safe to repeat."
                ),
                color=discord.Color.red(),
            )
            try:
                if progress_msg is not None:
                    await asyncio.wait_for(progress_msg.edit(embed=error_embed), timeout=8.0)
                else:
                    await interaction.followup.send(embed=error_embed, ephemeral=True)
            except Exception:
                try:
                    await interaction.followup.send(embed=error_embed, ephemeral=True)
                except Exception as fe:
                    print(f"[RESET] ❌ Could not report crash to user either: {fe}")
            return


    @app_commands.command(
        name="fix_category_counts",
        description="Manually reset division category counts to match current role membership. (Admin only)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def fix_category_counts(self, interaction: discord.Interaction):
        """
        Scans every division category, counts members with that division role,
        and renames the category to <Division>-<count>-24.
        Useful after a reset or if category counts get out of sync.
        """
        await interaction.response.defer(ephemeral=True)

        guild    = interaction.guild
        guild_id = guild.id
        import re as _re

        print(f"[FIX_CATS] Starting category count fix for guild {guild_id}")

        results = []
        errors  = []

        for div in DIVISIONS:
            div_norm = div.upper().replace(" ", "")

            # Find matching category (strip spaces and dashes for comparison)
            target_cat = None
            for category in guild.categories:
                cat_norm = category.name.upper().replace(" ", "").replace("-", "")
                if cat_norm.startswith(div_norm):
                    target_cat = category
                    break

            if not target_cat:
                print(f"[FIX_CATS]   {div}: no category found — skipping")
                results.append(f"⚠️ **{div}**: category not found")
                continue

            # Count members with this division role
            div_role = discord.utils.get(guild.roles, name=div)
            member_count = len(div_role.members) if div_role else 0

            # Parse max from current name (e.g. HEAVYWEIGHT-1-24 → max=24)
            parts = target_cat.name.split("-")
            try:
                max_count = int(parts[-1]) if len(parts) >= 3 else 24
            except ValueError:
                max_count = 24

            # Build new name preserving original casing of the base part
            base = parts[0] if parts else div_norm
            new_name = f"{base}-{member_count}-{max_count}"

            if new_name == target_cat.name:
                print(f"[FIX_CATS]   {div}: already correct ({target_cat.name}) — skipping")
                results.append(f"✅ **{div}**: already correct (`{target_cat.name}`)")
                continue

            print(f"[FIX_CATS]   {div}: renaming '{target_cat.name}' → '{new_name}'")

            # IMPORTANT: Discord allows only 2 renames per 10 minutes PER CHANNEL/CATEGORY.
            # discord.py's HTTP client handles a 429 by sleeping internally and retrying
            # BEFORE the coroutine returns — so a short asyncio.wait_for timeout doesn't
            # protect us from a slow API, it just cancels that internal wait partway
            # through and guarantees failure. Give it real room to finish (up to the
            # actual rate-limit window), and only report failure once, with an
            # explanation, rather than hammering it with repeated short-timeout retries.
            renamed = False
            rename_error = None
            try:
                await asyncio.wait_for(
                    target_cat.edit(name=new_name, reason="fix_category_counts"),
                    timeout=90.0
                )
                renamed = True
                print(f"[FIX_CATS]   ✅ Renamed to '{new_name}'")
            except asyncio.TimeoutError:
                print(f"[FIX_CATS]   ⏱ {div}: still not done after 90s — almost certainly "
                      f"Discord's 2-renames-per-10-min limit for this category")
                rename_error = (
                    f"**{div}**: timed out — Discord limits renames to 2 per 10 min per "
                    f"category. This category was likely renamed recently (e.g. by "
                    f"`/reset_tournament`). Wait ~10 minutes and run `/fix_category_counts` again."
                )
            except discord.HTTPException as e:
                if e.status == 429:
                    retry_after = getattr(e, 'retry_after', 0)
                    print(f"[FIX_CATS]   ⏳ {div}: rate limited, retry_after={retry_after:.1f}s")
                    rename_error = (
                        f"**{div}**: rate limited by Discord (retry after {retry_after:.0f}s). "
                        f"Wait a bit and run `/fix_category_counts` again."
                    )
                else:
                    print(f"[FIX_CATS]   ❌ HTTP {e.status}: {e.text}")
                    rename_error = f"**{div}**: HTTP {e.status}"
            except Exception as e:
                print(f"[FIX_CATS]   ❌ {type(e).__name__}: {e}")
                rename_error = f"**{div}**: {e}"

            if renamed:
                results.append(f"✅ **{div}**: `{target_cat.name}` → `{new_name}` ({member_count} members)")
            else:
                errors.append(rename_error)
                results.append(f"❌ **{div}**: rename failed (see errors)")

            # Small gap between each rename to be polite to the API
            await asyncio.sleep(1.5)

        renamed_count = len([r for r in results if r.startswith('✅') and 'already correct' not in r])
        already_ok_count = len([r for r in results if 'already correct' in r])
        print(f"[FIX_CATS] Done — {renamed_count} renamed, {already_ok_count} already correct, {len(errors)} errors")

        embed = discord.Embed(
            title="📊 Category Count Fix",
            color=discord.Color.green() if not errors else discord.Color.orange(),
        )
        embed.add_field(
            name="Results",
            value="\n".join(results) if results else "No division categories found.",
            inline=False,
        )
        if errors:
            embed.add_field(
                name="⚠️ Errors",
                value="\n".join(errors),
                inline=False,
            )
        embed.set_footer(text=f"Run by {interaction.user}")
        await interaction.followup.send(embed=embed, ephemeral=True)


# ============================================================================
# BracketCommands Cog
# ============================================================================

class BracketCommands(commands.Cog):
    """Tournament bracket generation and management"""

    def __init__(self, bot):
        self.bot = bot

    def _get_community_emoji(self, community: str) -> str:
        return get_community_emoji(community)

    def _generate_ffa_bracket(self, guild_id, division, players, base_time):
        """
        Standard single-elimination bracket.
        All round-1 matches are created at once (everyone plays simultaneously).
        Seeding: strongest vs weakest, 2nd vs 2nd-weakest, etc.
        Odd player out gets a bye (strongest unpaired player advances free).
        Lose once = eliminated. Winners are paired up for round 2 via /advance_winner.
        """
        players_sorted = sorted(players, key=lambda p: p[36] if len(p) > 36 else 0, reverse=True)
        matches_created = 0; round_1_matches = []; bye_player = None
        current_time = base_time

        # If odd number, the weakest player (lowest seed) gets a bye.
        # This keeps the top seeds paired against each other in Round 1.
        if len(players_sorted) % 2 != 0:
            bye = players_sorted.pop(-1)
            bye_player = {
                'id': bye[0], 'name': bye[4],
                'strength': bye[36] if len(bye) > 36 else 0,
                'community': bye[3],
                'emoji': self._get_community_emoji(bye[3])
            }

        # Pair seed 1 vs last, seed 2 vs 2nd-last, etc.
        half = len(players_sorted) // 2
        conn = db.get_connection(); c = conn.cursor()
        try:
            for i in range(half):
                p1 = players_sorted[i]; p2 = players_sorted[-(i + 1)]
                c.execute(
                    "INSERT INTO matches (guild_id,division,player1_id,player2_id,scheduled_time,round_number,completed) VALUES (?,?,?,?,?,?,0)",
                    (guild_id, division, p1[0], p2[0], current_time.isoformat(), 1)
                )
                match_id = c.lastrowid
                round_1_matches.append({
                    'id': match_id,
                    'p1_name': p1[4], 'p2_name': p2[4],
                    'p1_strength': p1[36] if len(p1) > 36 else 0,
                    'p2_strength': p2[36] if len(p2) > 36 else 0,
                    'p1_community': p1[3], 'p2_community': p2[3],
                    'p1_emoji': self._get_community_emoji(p1[3]),
                    'p2_emoji': self._get_community_emoji(p2[3]),
                    'time': current_time
                })
                current_time += timedelta(hours=1); matches_created += 1
            conn.commit()
        except Exception as e:
            conn.rollback(); raise e
        finally:
            conn.close()

        return matches_created, round_1_matches, bye_player

    def _generate_cvc_bracket(self, guild_id, division, players, community1, community2, base_time):
        c1 = sorted([p for p in players if p[3] == community1], key=lambda p: p[36] if len(p) > 36 else 0, reverse=True)
        c2 = sorted([p for p in players if p[3] == community2], key=lambda p: p[36] if len(p) > 36 else 0, reverse=True)
        matches_created = 0; round_1_matches = []; bye_player = None; current_time = base_time
        while len(c1) > len(c2):
            bye = c1.pop(0); bye_player = {'id': bye[0], 'name': bye[4], 'strength': bye[36] if len(bye) > 36 else 0, 'community': bye[3], 'emoji': self._get_community_emoji(bye[3])}
        while len(c2) > len(c1):
            bye = c2.pop(0); bye_player = {'id': bye[0], 'name': bye[4], 'strength': bye[36] if len(bye) > 36 else 0, 'community': bye[3], 'emoji': self._get_community_emoji(bye[3])}
        conn = db.get_connection(); c = conn.cursor()
        try:
            for i in range(len(c1)):
                p1 = c1[i]; p2 = c2[i]
                c.execute("INSERT INTO matches (guild_id,division,player1_id,player2_id,scheduled_time,round_number,completed) VALUES (?,?,?,?,?,?,0)",
                          (guild_id, division, p1[0], p2[0], current_time.isoformat(), 1))
                match_id = c.lastrowid
                round_1_matches.append({'id': match_id, 'p1_name': p1[4], 'p2_name': p2[4],
                    'p1_strength': p1[36] if len(p1) > 36 else 0, 'p2_strength': p2[36] if len(p2) > 36 else 0,
                    'p1_community': p1[3], 'p2_community': p2[3],
                    'p1_emoji': self._get_community_emoji(p1[3]), 'p2_emoji': self._get_community_emoji(p2[3]),
                    'time': current_time})
                current_time += timedelta(hours=1); matches_created += 1
            conn.commit()
        except Exception as e:
            conn.rollback(); raise e
        finally:
            conn.close()
        return matches_created, round_1_matches, bye_player

    def _division_from_category_name(self, category_name: str) -> str | None:
        """
        Detect which division a Discord category belongs to.
        Handles both spaced ("SUPER HEAVYWEIGHT") and compact ("SUPERHEAVYWEIGHT") forms.
        e.g. "LIGHTWEIGHT-3-24"      → "Lightweight"
             "SUPERHEAVYWEIGHT-2-24" → "Super Heavyweight"
             "SUPER HEAVYWEIGHT-2-24"→ "Super Heavyweight"
        """
        # Normalise: uppercase, strip leading/trailing dashes/spaces,
        # remove spaces so "SUPER HEAVYWEIGHT" == "SUPERHEAVYWEIGHT"
        cat_norm = category_name.upper().replace(" ", "").replace("-", "")

        # Build a normalised → canonical map for every division
        for div in DIVISIONS:
            div_norm = div.upper().replace(" ", "")
            if cat_norm.startswith(div_norm):
                return div
        return None

    def _resolve_member_from_channel_name(
        self, channel_name: str, guild: discord.Guild
    ) -> discord.Member | None:
        """
        Channel names follow the pattern:
            {emoji}-{emoji}-{community}-{username}   (emojis are optional, variable count)
        e.g. "🥈-🟠-lg-lord-gunko"   → community="lg",  user="lord-gunko"
             "🥈-🌊-gam-aer242"      → community="gam", user="aer242"
             "🌊-gam-sleephunter"    → community="gam", user="sleephunter"
             "🎯-sg-soulconqueror"   → community="sg",  user="soulconqueror"

        Strategy: split on '-', skip tokens that are purely non-ASCII (emoji),
        then treat the first ASCII token as the community abbreviation and
        everything after as the username.
        """
        parts = channel_name.split("-")

        # Find the first token that is purely ASCII letters/digits (= community abbr)
        community_idx = None
        for i, token in enumerate(parts):
            if token and token.isascii() and token.replace("_", "").isalnum():
                community_idx = i
                break

        # Fallback: some communities use non-ASCII abbreviations (e.g. ㄥ尺丅).
        # In that case take the first non-empty, non-emoji token instead.
        if community_idx is None:
            for i, token in enumerate(parts):
                if token and not all(ord(c) > 0x2000 for c in token):
                    community_idx = i
                    break

        if community_idx is None or community_idx + 1 >= len(parts):
            return None

        # Username = everything after the community abbreviation token
        username_raw = "-".join(parts[community_idx + 1:])
        username_spaced = username_raw.replace("-", " ")

        # Exact match on display name or username
        for member in guild.members:
            dn = member.display_name.lower()
            un = member.name.lower()
            if dn in (username_raw, username_spaced) or un in (username_raw, username_spaced):
                return member

        # Loose fallback: member name contains the username fragment
        for member in guild.members:
            dn = member.display_name.lower()
            un = member.name.lower()
            if username_raw and (username_raw in dn or username_raw in un):
                return member

        return None

    @app_commands.command(name="generate_bracket", description="Generate tournament bracket from division channels (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def generate_bracket(
        self, interaction: discord.Interaction,
        division: Literal["All Divisions", "Lightweight", "Cruiserweight", "Middleweight", "Heavyweight", "Super Heavyweight", "Champion"],
        start_time: str = None
    ):
        await interaction.response.defer(ephemeral=True)
        if start_time:
            try:
                base_time = datetime.strptime(start_time, "%Y-%m-%d %H:%M")
            except ValueError:
                await interaction.followup.send("❌ Invalid time format! Use: YYYY-MM-DD HH:MM", ephemeral=True); return
        else:
            base_time = datetime.now()
            days_ahead = 5 - base_time.weekday()
            if days_ahead <= 0: days_ahead += 7
            base_time = (base_time + timedelta(days=days_ahead)).replace(hour=14, minute=0, second=0, microsecond=0)

        try:
            tournament_state = await asyncio.wait_for(
                asyncio.to_thread(db.get_tournament_state, interaction.guild.id), timeout=15.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("❌ Timed out reading tournament state.", ephemeral=True); return

        tournament_mode = tournament_state[4] if tournament_state and len(tournament_state) > 4 else "free_for_all"
        community1 = tournament_state[5] if tournament_state and len(tournament_state) > 5 else None
        community2 = tournament_state[6] if tournament_state and len(tournament_state) > 6 else None

        # ── Build a full participant lookup keyed by discord_id ───────────────
        try:
            all_participants = await asyncio.wait_for(
                asyncio.to_thread(db.get_approved_participants, interaction.guild.id), timeout=15.0)
        except asyncio.TimeoutError:
            await interaction.followup.send("❌ Timed out reading participants.", ephemeral=True); return

        participant_by_id = {p[0]: p for p in (all_participants or [])}

        # ── Scan guild categories to group players by division ────────────────
        # Each category like "LIGHTWEIGHT-3-24" contains ticket channels.
        # Each ticket channel has a bot approval embed that mentions the player
        # via @mention (e.g. "@LORD GUNKO has been approved for Lightweight!").
        # We read the channel history to find that mention and resolve the member.
        division_channel_map: dict[str, list] = {d: [] for d in DIVISIONS}

        guild = interaction.guild

        import re as _re

        async def _get_member_from_ticket(channel: discord.TextChannel) -> discord.Member | None:
            """
            Read the ticket channel's message history and find the first bot
            message that mentions a user (via <@id> in content or embed description).
            Also checks embed descriptions like '@LORD GUNKO has been approved'.
            Returns the resolved guild member, or None.
            """
            try:
                async for msg in channel.history(limit=50, oldest_first=True):
                    # Check for <@id> mentions in the message itself
                    if msg.mentions:
                        for m in msg.mentions:
                            if not m.bot:
                                return m

                    # Check embed descriptions/fields for <@id> pattern
                    for embed in msg.embeds:
                        text_to_search = " ".join(filter(None, [
                            embed.description or "",
                            embed.title or "",
                            *[f.value for f in embed.fields],
                            embed.footer.text if embed.footer else "",
                        ]))
                        ids_found = _re.findall(r'<@!?(\d{17,20})>', text_to_search)
                        for uid in ids_found:
                            member = guild.get_member(int(uid))
                            if member and not member.bot:
                                return member

                        # Also check "User ID: 123456" pattern in footer
                        m = _re.search(r'User ID[:\s]+(\d{17,20})', text_to_search)
                        if m:
                            member = guild.get_member(int(m.group(1)))
                            if member and not member.bot:
                                return member
            except discord.Forbidden:
                pass
            except Exception as e:
                print(f"[bracket] Error reading ticket {channel.name}: {e}")
            return None

        debug_lines = ["🔍 **Debug: Reading ticket channels...**"]

        for category in guild.categories:
            cat_div = self._division_from_category_name(category.name)
            if cat_div is None:
                continue

            debug_lines.append(f"\n**{category.name}** → `{cat_div}`")

            for channel in category.text_channels:
                member = await _get_member_from_ticket(channel)
                debug_lines.append(
                    f"  `{channel.name}` → {member.display_name if member else '❌ no member found'}")

                if member is None:
                    continue

                # Look up their participant record for strength / community data
                db_record = participant_by_id.get(member.id)
                if db_record is None:
                    db_record = await asyncio.to_thread(
                        db.get_participant, member.id, interaction.guild.id)

                existing_ids = [p[0] for p in division_channel_map[cat_div]]
                if member.id in existing_ids:
                    continue

                if db_record:
                    division_channel_map[cat_div].append(db_record)
                else:
                    # Minimal stub if no DB record
                    stub = (
                        member.id,
                        interaction.guild.id,
                        member.name,
                        "Unknown",
                        member.display_name,
                        *([None] * 31),
                        0,
                    )
                    division_channel_map[cat_div].append(stub)

        debug_msg = "\n".join(debug_lines)
        for i in range(0, len(debug_msg), 1900):
            await interaction.followup.send(debug_msg[i:i+1900], ephemeral=True)

        divisions_to_process = DIVISIONS if division == "All Divisions" else [division]
        total_matches = 0
        bracket_summary = []

        for div in divisions_to_process:
            try:
                # Clear old matches for this division
                async def _clear(gid=interaction.guild.id, d=div):
                    conn = db.get_connection(); cur = conn.cursor()
                    cur.execute(
                        "DELETE FROM matches WHERE guild_id = ? AND division = ?", (gid, d))
                    conn.commit(); conn.close()
                await asyncio.wait_for(asyncio.to_thread(_clear), timeout=15.0)

                division_players = division_channel_map[div]

                if len(division_players) < 2:
                    found = len(division_players)
                    bracket_summary.append(
                        f"⚠️ {div}: Skipped — only {found} player(s) found in channels "
                        f"(need at least 2)")
                    continue

                if tournament_mode == "community_vs_community" and community1 and community2:
                    matches_created, round_1_matches, bye_player = await asyncio.wait_for(
                        asyncio.to_thread(
                            self._generate_cvc_bracket,
                            interaction.guild.id, div, division_players,
                            community1, community2, base_time),
                        timeout=30.0)
                else:
                    matches_created, round_1_matches, bye_player = await asyncio.wait_for(
                        asyncio.to_thread(
                            self._generate_ffa_bracket,
                            interaction.guild.id, div, division_players, base_time),
                        timeout=30.0)

                if bye_player:
                    await asyncio.to_thread(
                        db.set_bye, interaction.guild.id, div, 1, bye_player['id'])

                total_matches += matches_created
                summary_lines = [
                    f"✅ **{div}**: {len(division_players)} players found in channels, "
                    f"{matches_created} R1 matches"]
                for match in round_1_matches[:10]:
                    time_str = match['time'].strftime("%b %d, %I:%M %p UTC")
                    diff = abs(match['p1_strength'] - match['p2_strength'])
                    indicator = "⚖️" if diff < 200 else ("⚡" if diff < 500 else "💥")
                    summary_lines.append(
                        f"   {indicator} Match #{match['id']}: "
                        f"{match['p1_emoji']} {match['p1_name']} ({match['p1_strength']}) vs "
                        f"{match['p2_emoji']} {match['p2_name']} ({match['p2_strength']}) "
                        f"- {time_str}")
                if len(round_1_matches) > 10:
                    summary_lines.append(
                        f"   ... and {len(round_1_matches) - 10} more matches")
                if bye_player:
                    bye_member = guild.get_member(bye_player['id'])
                    bye_name = bye_member.display_name if bye_member else bye_player['name']
                    summary_lines.append(
                        f"   🎫 {bye_player['emoji']} {bye_name} ({bye_player['strength']}) "
                        f"gets Round 1 bye")
                bracket_summary.append("\n".join(summary_lines))

            except Exception as e:
                import traceback; traceback.print_exc()
                bracket_summary.append(f"❌ {div}: Error generating bracket — {e}")

        mode_text = (
            f"\n\n**Mode:** Community vs Community ({community1} vs {community2})"
            if tournament_mode == "community_vs_community"
            else "\n\n**Mode:** Free For All (strength-based matchmaking)")
        header = (
            f"🏆 **Tournament Brackets Generated!**\n\n**Total Matches:** {total_matches}\n"
            f"**Start Time:** {base_time.strftime('%Y-%m-%d %H:%M')}{mode_text}\n\n"
            f"💡 **Players sourced from division channel categories**\n"
            f"⚖️ = Balanced (<200) · ⚡ = Moderate (200-500) · 💥 = High (>500)")
        await interaction.followup.send(header, ephemeral=True)

        for chunk in bracket_summary:
            if len(chunk) <= 2000:
                await interaction.followup.send(chunk, ephemeral=True)
            else:
                lines = chunk.splitlines(keepends=True); current = ""
                for line in lines:
                    if len(current) + len(line) > 1900:
                        await interaction.followup.send(current, ephemeral=True); current = line
                    else:
                        current += line
                if current:
                    await interaction.followup.send(current, ephemeral=True)

    @app_commands.command(name="clear_schedule", description="Clear all scheduled matches (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def clear_schedule(
        self, interaction: discord.Interaction,
        division: Literal["All Divisions", "Lightweight", "Cruiserweight", "Middleweight", "Heavyweight", "Super Heavyweight", "Champion"]
    ):
        await interaction.response.defer(ephemeral=True)
        if division == "All Divisions":
            await asyncio.to_thread(db.clear_matches, interaction.guild.id)
            await interaction.followup.send("✅ Cleared ALL match schedules for all divisions!", ephemeral=True)
        else:
            def _clear_div():
                conn = db.get_connection(); c = conn.cursor()
                c.execute("DELETE FROM matches WHERE guild_id = ? AND division = ?", (interaction.guild.id, division))
                count = c.rowcount; conn.commit(); conn.close(); return count
            deleted = await asyncio.to_thread(_clear_div)
            await interaction.followup.send(f"✅ Cleared {deleted} matches from {division} division!", ephemeral=True)

    @app_commands.command(name="advance_winner", description="Report winner and create next round match (Mod only)")
    @app_commands.checks.has_any_role("Moderator", "Administrator")
    async def advance_winner(self, interaction: discord.Interaction, match_id: int, winner: discord.Member):
        """
        Standard single-elimination: record the winner, and once ALL matches
        in the current round are complete, automatically create the next round
        by pairing up the winners. Last player standing = champion.
        """
        await interaction.response.defer(ephemeral=True)

        def _get_match():
            conn = db.get_connection(); c = conn.cursor()
            c.execute("SELECT * FROM matches WHERE match_id = ?", (match_id,))
            row = c.fetchone(); conn.close(); return row

        match = await asyncio.to_thread(_get_match)
        if not match:
            await interaction.followup.send("❌ Match not found!", ephemeral=True); return

        match_id_db, guild_id, division, p1_id, p2_id, sched, old_winner, round_num, completed = match

        if completed:
            await interaction.followup.send("⚠️ This match is already completed!", ephemeral=True); return
        if winner.id not in [p1_id, p2_id]:
            await interaction.followup.send("❌ Winner must be one of the players in this match!", ephemeral=True); return

        def _record_winner():
            conn = db.get_connection(); c = conn.cursor()
            c.execute("UPDATE matches SET winner_id = ?, completed = 1 WHERE match_id = ?", (winner.id, match_id_db))
            c.execute(
                "SELECT match_id, winner_id FROM matches WHERE guild_id = ? AND division = ? AND round_number = ? AND completed = 1 ORDER BY match_id",
                (guild_id, division, round_num))
            completed_in_round = c.fetchall()
            c.execute(
                "SELECT COUNT(*) FROM matches WHERE guild_id = ? AND division = ? AND round_number = ?",
                (guild_id, division, round_num))
            total_in_round = c.fetchone()[0]
            conn.commit(); conn.close()
            return completed_in_round, total_in_round

        completed_in_round, total_in_round = await asyncio.to_thread(_record_winner)

        if len(completed_in_round) < total_in_round:
            # Still waiting on other matches this round
            remaining = total_in_round - len(completed_in_round)
            msg = f"✅ {winner.mention} advances!\n⏳ Waiting for {remaining} more Round {round_num} match(es) to complete before creating Round {round_num + 1}."
            await interaction.followup.send(msg, ephemeral=True)
            return

        # All round matches done — collect winners
        round_winners = [w[1] for w in completed_in_round]

        # Champion: only 1 winner left overall
        if len(round_winners) == 1:
            p = await asyncio.to_thread(db.get_participant, round_winners[0], guild_id)
            champ = interaction.guild.get_member(round_winners[0])
            embed = discord.Embed(
                title=f"🏆 {division} CHAMPION! 🏆",
                description=f"**{champ.mention if champ else round_winners[0]} has won the {division} division!**",
                color=discord.Color.gold()
            )
            embed.add_field(name="Champion",  value=champ.display_name if champ else str(round_winners[0]), inline=True)
            embed.add_field(name="Community", value=p[3] if p else "Unknown", inline=True)
            await interaction.followup.send(embed=embed)
            return

        # Create next round: pair winners by strength (strongest vs weakest seeding).
        # If odd number of winners, the weakest winner gets a bye.
        try:
            next_time = datetime.fromisoformat(sched) + timedelta(days=1)
        except Exception:
            next_time = datetime.now() + timedelta(days=1)

        def _get_winners_sorted():
            """Return round_winners sorted by strength descending."""
            conn = db.get_connection(); c = conn.cursor()
            strengths = {}
            for wid in round_winners:
                c.execute(
                    "SELECT strength FROM participants WHERE discord_id = ? AND guild_id = ?",
                    (wid, guild_id))
                row = c.fetchone()
                strengths[wid] = row[0] if row else 0
            conn.close()
            return sorted(round_winners, key=lambda wid: strengths.get(wid, 0), reverse=True)

        winners_sorted = await asyncio.to_thread(_get_winners_sorted)

        bye_winner_id = None
        if len(winners_sorted) % 2 != 0:
            # Weakest winner (last seed) gets the bye into the next round
            bye_winner_id = winners_sorted.pop(-1)

        def _create_next_round():
            results = []; t = next_time
            conn = db.get_connection(); c = conn.cursor()
            half = len(winners_sorted) // 2
            for i in range(half):
                w1, w2 = winners_sorted[i], winners_sorted[-(i + 1)]
                c.execute(
                    "INSERT INTO matches (guild_id,division,player1_id,player2_id,scheduled_time,round_number,completed) VALUES (?,?,?,?,?,?,0)",
                    (guild_id, division, w1, w2, t.isoformat(), round_num + 1))
                results.append((c.lastrowid, w1, w2, t)); t += timedelta(hours=1)
            conn.commit(); conn.close(); return results

        next_matches = await asyncio.to_thread(_create_next_round)

        response = f"🎉 **Round {round_num} Complete — all matches done!**\n\n**🎮 Round {round_num + 1} Matches:**\n"
        for new_id, w1, w2, mt in next_matches:
            pp1 = await asyncio.to_thread(db.get_participant, w1, guild_id)
            pp2 = await asyncio.to_thread(db.get_participant, w2, guild_id)
            n1 = pp1[4] if pp1 else f"Player {w1}"
            n2 = pp2[4] if pp2 else f"Player {w2}"
            response += f"• Match #{new_id}: **{n1}** vs **{n2}** — {mt.strftime('%b %d, %I:%M %p UTC')}\n"

        if bye_winner_id:
            bp = await asyncio.to_thread(db.get_participant, bye_winner_id, guild_id)
            bp_name = bp[4] if bp else f"Player {bye_winner_id}"
            response += f"\n🎫 **{bp_name}** gets a bye into Round {round_num + 2}!"

        await interaction.followup.send(response, ephemeral=True)

# ============================================================================
# PantheonCommands Cog (from pantheon_commands.py)
# ============================================================================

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

        units = db.get_pantheon_units(interaction.guild.id)  # [(name, boost, order, disabled), ...]

        embed = discord.Embed(
            title="🔮 Pantheon Units",
            description=(
                "Units that provide critical damage bonuses.\n"
                "**Newest unit = +30% crit | All others = +15% crit**\n"
                "When a new unit is added the oldest is automatically removed.\n"
                "🚫 = not currently playable — gives no crit bonus."
            ),
            color=discord.Color.purple()
        )

        if not units:
            embed.add_field(name="No units configured", value="Use `/pantheon_add` to add units.", inline=False)
        else:
            lines = []
            for i, (name, boost, _order, disabled) in enumerate(units):
                is_newest = (i == len(units) - 1)
                if disabled:
                    tag = "🚫 **Disabled**"
                else:
                    tag = "⭐ **Newest**" if is_newest else f"`#{i+1}`"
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
        for name, _boost, _order, _disabled in units:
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
        for i, (name, boost, _order, disabled) in enumerate(updated):
            if disabled:
                tag = "🚫"
            else:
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
            for i, (name, _boost, _order, _disabled) in enumerate(remaining):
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
            for i, (name, boost, _order, disabled) in enumerate(updated):
                if disabled:
                    tag = "🚫"
                else:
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

    # ── /pantheon_toggle ─────────────────────────────────────────────────────

    @app_commands.command(
        name="pantheon_toggle",
        description="Mark a Pantheon unit playable/not-playable this tournament. (Admin/Mod only)"
    )
    @app_commands.describe(unit_name="Exact name of the unit to toggle")
    @app_commands.checks.has_any_role("Administrator", "Moderator")
    async def pantheon_toggle(self, interaction: discord.Interaction, unit_name: str):
        await interaction.response.defer(ephemeral=True)

        guild_id = interaction.guild.id
        units = db.get_pantheon_units(guild_id)

        match = next((u for u in units if u[0].lower() == unit_name.lower()), None)
        if not match:
            await interaction.followup.send(
                f"❌ **{unit_name}** is not in the current roster. Use `/pantheon_add` first.",
                ephemeral=True
            )
            return

        name, boost, _order, currently_disabled = match
        new_state = not currently_disabled
        db.set_pantheon_unit_disabled(guild_id, name, new_state)

        if new_state:
            await interaction.followup.send(
                f"🚫 **{name}** marked **not playable** — it stays in the roster but gives no crit bonus "
                f"until toggled back.",
                ephemeral=True
            )
        else:
            await interaction.followup.send(
                f"✅ **{name}** marked **playable** again — it now gives its +{int(boost*100)}% crit bonus.",
                ephemeral=True
            )
        print(f"✅ Pantheon: {name} disabled={new_state}")

    # ── Error handlers ──────────────────────────────────────────────────────

    @pantheon_add.error
    @pantheon_remove.error
    @pantheon_set_boost.error
    @pantheon_toggle.error
    async def role_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingAnyRole):
            await interaction.response.send_message(
                "❌ You need the **Administrator** or **Moderator** role to use this command.",
                ephemeral=True
            )
        else:
            await interaction.response.send_message(f"❌ Error: {error}", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(AdminCommands(bot))
    await bot.add_cog(BracketCommands(bot))
    await bot.add_cog(PantheonCommands(bot))