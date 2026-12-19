"""cogs/view_commands.py - Bracket and match viewing commands"""

import asyncio
import discord
from discord.ext import commands
from discord import app_commands
from typing import Literal, Optional
from datetime import datetime, timedelta
import database as db



import re as _re

async def _find_bye_in_division(guild: discord.Guild, division: str, user_id: int) -> Optional[int]:
    """
    Returns the current round number where user_id has a bye in this division,
    or None if they don't have a bye.
    Scans the Discord division category to find players with no match.
    """
    # Get current round matches for this division
    matches = await asyncio.to_thread(db.get_matches_by_division, guild.id, division)
    if not matches:
        return None

    # Group by round, find the latest incomplete round
    from collections import defaultdict
    rounds = defaultdict(list)
    for m in matches:
        rounds[m[5]].append(m)  # m[5] = round_number

    # Check each round for a bye
    for round_num in sorted(rounds.keys()):
        round_matches = rounds[round_num]
        # Skip completed rounds
        if all(m[6] for m in round_matches):
            continue
        players_in_round = set()
        for m in round_matches:
            players_in_round.add(m[1])
            players_in_round.add(m[2])
        if user_id not in players_in_round:
            return round_num

    return None


DIVISIONS = ["Lightweight", "Cruiserweight", "Middleweight",
             "Heavyweight", "Super Heavyweight", "Champion"]


def _tz_offset_hours(tz_string: str) -> int:
    """Parse a UTC±HH:MM timezone string into an integer hour offset."""
    try:
        clean = tz_string.replace("UTC", "").strip()
        negative = clean.startswith("-")
        clean = clean.lstrip("+-")
        parts = clean.split(":")
        hours = int(parts[0])
        minutes = int(parts[1]) if len(parts) > 1 else 0
        total = hours + minutes / 60
        return -total if negative else total
    except Exception:
        return 0


def _format_countdown(dt: datetime) -> str:
    """Return a human-readable countdown or 'Match time has passed!'."""
    delta = dt - datetime.now()
    if delta.total_seconds() <= 0:
        return "Match time has passed!"
    days = delta.days
    hours, remainder = divmod(delta.seconds, 3600)
    minutes = remainder // 60
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes and not days:
        parts.append(f"{minutes}m")
    return " ".join(parts) or "< 1 minute"


class ViewCommands(commands.Cog):
    """Commands for viewing brackets, schedules, and player matches"""

    def __init__(self, bot):
        self.bot = bot

    # ========================================================================
    # /view_bracket — full bracket for a division, grouped by round
    # ========================================================================

    @app_commands.command(
        name="view_bracket",
        description="View the full tournament bracket for a division (Admin/Mod only)"
    )
    @app_commands.checks.has_any_role("Moderator", "Administrator")
    async def view_bracket(
        self,
        interaction: discord.Interaction,
        division: Literal["Lightweight", "Cruiserweight", "Middleweight",
                          "Heavyweight", "Super Heavyweight", "Champion"]
    ):
        await interaction.response.defer(ephemeral=True)

        matches = await asyncio.to_thread(db.get_matches_by_division, interaction.guild.id, division)

        if not matches:
            await interaction.followup.send(
                f"❌ No matches found for **{division}**. Has the bracket been generated?",
                ephemeral=True
            )
            return

        # Group by round
        rounds: dict[int, list] = {}
        for m in matches:
            match_id, p1_id, p2_id, sched, winner_id, round_num, completed, p1_name, p2_name = m
            rounds.setdefault(round_num, []).append(m)

        participants = await asyncio.to_thread(db.get_approved_participants, interaction.guild.id, division)
        strength_map = {p[0]: p[36] if len(p) > 36 else 0 for p in participants}

        messages = [f"🏆 **{division} Bracket**\n"]

        for round_num in sorted(rounds):
            round_matches = rounds[round_num]
            completed_count = sum(1 for m in round_matches if m[6])
            total_count = len(round_matches)

            lines = [f"**── Round {round_num}  ({completed_count}/{total_count} complete) ──**"]

            for m in round_matches:
                match_id, p1_id, p2_id, sched, winner_id, rn, completed, p1_game, p2_game = m

                p1_member = interaction.guild.get_member(p1_id)
                p2_member = interaction.guild.get_member(p2_id)
                p1_display = p1_member.display_name if p1_member else (p1_game or f"Player {p1_id}")
                p2_display = p2_member.display_name if p2_member else (p2_game or f"Player {p2_id}")

                p1_str = strength_map.get(p1_id, 0)
                p2_str = strength_map.get(p2_id, 0)
                diff = abs(p1_str - p2_str)
                balance = "⚖️" if diff < 200 else ("⚡" if diff < 500 else "💥")

                try:
                    dt = datetime.fromisoformat(sched)
                    time_str = dt.strftime("%b %d, %I:%M %p UTC")
                except Exception:
                    time_str = "TBD"

                if completed and winner_id:
                    winner_member = interaction.guild.get_member(winner_id)
                    winner_name = winner_member.display_name if winner_member else f"Player {winner_id}"
                    loser_display = p2_display if winner_id == p1_id else p1_display
                    lines.append(
                        f"   ✅ Match #{match_id}: **{winner_name}** def. {loser_display} — {time_str}"
                    )
                else:
                    lines.append(
                        f"   {balance} Match #{match_id}: {p1_display} ({p1_str}) vs {p2_display} ({p2_str}) — {time_str}"
                    )

            messages.append("\n".join(lines))

        # Send header + one message per round, chunking if needed
        for block in messages:
            if len(block) <= 2000:
                await interaction.followup.send(block, ephemeral=True)
            else:
                lines = block.splitlines(keepends=True)
                current = ""
                for line in lines:
                    if len(current) + len(line) > 1900:
                        await interaction.followup.send(current, ephemeral=True)
                        current = line
                    else:
                        current += line
                if current:
                    await interaction.followup.send(current, ephemeral=True)

    # ========================================================================
    # /schedule — all upcoming matches, optionally filtered by division
    # ========================================================================

    @app_commands.command(
        name="schedule",
        description="View upcoming matches across all divisions (Admin/Mod only)"
    )
    @app_commands.checks.has_any_role("Moderator", "Administrator")
    async def schedule(
        self,
        interaction: discord.Interaction,
        division: Literal["All Divisions", "Lightweight", "Cruiserweight", "Middleweight",
                          "Heavyweight", "Super Heavyweight", "Champion"] = "All Divisions"
    ):
        await interaction.response.defer(ephemeral=True)

        divs_to_check = DIVISIONS if division == "All Divisions" else [division]

        all_upcoming = []
        for div in divs_to_check:
            matches = await asyncio.to_thread(db.get_matches_by_division, interaction.guild.id, div)
            for m in matches:
                match_id, p1_id, p2_id, sched, winner_id, round_num, completed, p1_game, p2_game = m
                if not completed:
                    all_upcoming.append((div, m))

        if not all_upcoming:
            label = division if division != "All Divisions" else "any division"
            await interaction.followup.send(
                f"📭 No upcoming matches found for **{label}**.", ephemeral=True
            )
            return

        # Sort by scheduled time
        def _sort_key(entry):
            try:
                return datetime.fromisoformat(entry[1][3])
            except Exception:
                return datetime.max

        all_upcoming.sort(key=_sort_key)

        header = f"📅 **Upcoming Schedule** — {len(all_upcoming)} match(es)\n"
        lines = [header]

        current_div = None
        for div, m in all_upcoming:
            match_id, p1_id, p2_id, sched, winner_id, round_num, completed, p1_game, p2_game = m

            if div != current_div:
                lines.append(f"\n**── {div} ──**")
                current_div = div

            p1_member = interaction.guild.get_member(p1_id)
            p2_member = interaction.guild.get_member(p2_id)
            p1_display = p1_member.display_name if p1_member else (p1_game or f"Player {p1_id}")
            p2_display = p2_member.display_name if p2_member else (p2_game or f"Player {p2_id}")

            try:
                dt = datetime.fromisoformat(sched)
                time_str = dt.strftime("%b %d, %I:%M %p UTC")
                countdown = _format_countdown(dt)
            except Exception:
                time_str = "TBD"
                countdown = "—"

            lines.append(
                f"   ⚔️ Match #{match_id} (R{round_num}): "
                f"**{p1_display}** vs **{p2_display}** — {time_str} *(in {countdown})*"
            )

        # Chunk and send
        current = ""
        for line in lines:
            if len(current) + len(line) + 1 > 1900:
                await interaction.followup.send(current, ephemeral=True)
                current = line + "\n"
            else:
                current += line + "\n"
        if current.strip():
            await interaction.followup.send(current, ephemeral=True)

    # ========================================================================
    # /my_matches — full match history + upcoming for the calling player
    # ========================================================================

    @app_commands.command(
        name="my_matches",
        description="View all your tournament matches — past results and upcoming"
    )
    async def my_matches(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        participant = await asyncio.to_thread(
            db.get_participant, interaction.user.id, interaction.guild.id
        )

        if not participant or participant[32] != 1:
            await interaction.followup.send(
                "❌ You are not registered as an approved participant!", ephemeral=True
            )
            return

        division = participant[7]
        user_tz  = participant[8] or "UTC+00:00"
        tz_hours = _tz_offset_hours(user_tz)

        matches = await asyncio.to_thread(
            db.get_matches_by_division, interaction.guild.id, division
        )

        my_matches = [
            m for m in matches
            if m[1] == interaction.user.id or m[2] == interaction.user.id
        ]

        # Check if the player has a bye this tournament
        bye_round = await _find_bye_in_division(interaction.guild, division, interaction.user.id)

        if not my_matches and bye_round is None:
            await interaction.followup.send(
                f"📭 You have no matches scheduled in **{division}** yet.", ephemeral=True
            )
            return

        completed_matches = [m for m in my_matches if m[6]]
        upcoming_matches  = [m for m in my_matches if not m[6]]

        wins   = sum(1 for m in completed_matches if m[4] == interaction.user.id)
        losses = len(completed_matches) - wins

        # ── Header embed ─────────────────────────────────────────────────────
        embed = discord.Embed(
            title=f"🎮 {interaction.user.display_name}'s Matches",
            description=f"**{division} Division**",
            color=discord.Color.blue()
        )
        embed.add_field(name="📊 Record",    value=f"**{wins}W — {losses}L**",       inline=True)
        embed.add_field(name="✅ Completed", value=str(len(completed_matches)),       inline=True)
        embed.add_field(name="⏳ Upcoming",  value=str(len(upcoming_matches)),        inline=True)

        await interaction.followup.send(embed=embed, ephemeral=True)

        # ── Bye notification ──────────────────────────────────────────────
        if bye_round is not None:
            bye_embed = discord.Embed(
                title="\U0001f3ab You Have a Bye This Round!",
                description=(
                    f"You are in **{division}** but have no opponent this round.\n\n"
                    f"You automatically advance to the next round \u2014 no match needed!"
                ),
                color=discord.Color.gold()
            )
            bye_embed.add_field(name="Division", value=division,       inline=True)
            bye_embed.add_field(name="Round",    value=str(bye_round), inline=True)
            bye_embed.add_field(
                name="What this means",
                value=(
                    "\u2022 You don't need to play this round\n"
                    "\u2022 You are already through to the next round\n"
                    "\u2022 Watch the schedule channel for your next match"
                ),
                inline=False
            )
            bye_embed.set_footer(text="Rush Royale Tournament Bot")
            await interaction.followup.send(embed=bye_embed, ephemeral=True)

                # ── Upcoming matches ──────────────────────────────────────────────────
        if upcoming_matches:
            lines = ["**⏳ Upcoming Matches**\n"]
            for m in upcoming_matches:
                match_id, p1_id, p2_id, sched, winner_id, round_num, completed, p1_game, p2_game = m

                opponent_id = p2_id if p1_id == interaction.user.id else p1_id
                opp_participant = await asyncio.to_thread(
                    db.get_participant, opponent_id, interaction.guild.id
                )
                opp_member  = interaction.guild.get_member(opponent_id)
                opp_display = opp_member.display_name if opp_member else (
                    p2_game if p1_id == interaction.user.id else p1_game
                ) or f"Player {opponent_id}"
                opp_game_username = opp_participant[4] if opp_participant and len(opp_participant) > 4 else "Unknown"
                opp_game_id       = opp_participant[5] if opp_participant and len(opp_participant) > 5 else "Unknown"
                opp_community     = opp_participant[3] if opp_participant and len(opp_participant) > 3 else "Unknown"
                community_emoji   = db.get_community_emoji(interaction.guild.id, opp_community)

                try:
                    dt      = datetime.fromisoformat(sched)
                    dt_user = dt + timedelta(hours=tz_hours)
                    time_str     = dt_user.strftime("%A, %B %d at %I:%M %p")
                    countdown    = _format_countdown(dt)
                except Exception:
                    time_str  = "TBD"
                    countdown = "—"

                lines.append(
                    f"**Round {round_num} — Match #{match_id}**\n"
                    f"   {community_emoji} Opponent: **{opp_display}**\n"
                    f"   🎮 In-game: {opp_game_username} | ID: `{opp_game_id}`\n"
                    f"   🕐 {time_str} ({user_tz})\n"
                    f"   ⏱️ In {countdown}\n"
                )

            block = "\n".join(lines)
            if len(block) <= 2000:
                await interaction.followup.send(block, ephemeral=True)
            else:
                current = ""
                for line in lines:
                    if len(current) + len(line) + 1 > 1900:
                        await interaction.followup.send(current, ephemeral=True)
                        current = line + "\n"
                    else:
                        current += line + "\n"
                if current.strip():
                    await interaction.followup.send(current, ephemeral=True)

        # ── Completed matches ─────────────────────────────────────────────────
        if completed_matches:
            lines = ["**✅ Completed Matches**\n"]
            for m in completed_matches:
                match_id, p1_id, p2_id, sched, winner_id, round_num, completed, p1_game, p2_game = m

                opponent_id = p2_id if p1_id == interaction.user.id else p1_id
                opp_member  = interaction.guild.get_member(opponent_id)
                opp_game    = p2_game if p1_id == interaction.user.id else p1_game
                opp_display = opp_member.display_name if opp_member else (opp_game or f"Player {opponent_id}")

                result = "🏆 **Win**" if winner_id == interaction.user.id else "❌ **Loss**"

                try:
                    dt       = datetime.fromisoformat(sched)
                    dt_user  = dt + timedelta(hours=tz_hours)
                    time_str = dt_user.strftime("%b %d at %I:%M %p")
                except Exception:
                    time_str = "TBD"

                lines.append(
                    f"Round {round_num} — Match #{match_id}: {result} vs {opp_display} ({time_str})"
                )

            block = "\n".join(lines)
            if len(block) <= 2000:
                await interaction.followup.send(block, ephemeral=True)
            else:
                current = ""
                for line in lines:
                    if len(current) + len(line) + 1 > 1900:
                        await interaction.followup.send(current, ephemeral=True)
                        current = line + "\n"
                    else:
                        current += line + "\n"
                if current.strip():
                    await interaction.followup.send(current, ephemeral=True)

        # ── Next match quick-tip (preserves /my_next_match feel) ─────────────
        next_match = next((m for m in upcoming_matches), None)
        if next_match:
            await interaction.followup.send(
                f"💡 Tip: Use `/my_next_match` for a quick focused view of just your next match.",
                ephemeral=True
            )


async def setup(bot):
    await bot.add_cog(ViewCommands(bot))