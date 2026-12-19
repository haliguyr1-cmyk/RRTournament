"""cogs/schedule.py - Schedule posting and round reporting"""

import asyncio
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

import database as db


# ============================================================================
# CONSTANTS
# ============================================================================

DIVISION_EMOJIS = {
    "Lightweight":       "🪶",
    "Cruiserweight":     "⚖️",
    "Middleweight":      "🥊",
    "Heavyweight":       "💪",
    "Super Heavyweight": "🏋️",
    "Champion":          "👑",
}

ALL_DIVISIONS = [
    "Lightweight", "Cruiserweight", "Middleweight",
    "Heavyweight", "Super Heavyweight", "Champion",
]

# Colour shifts per round so embeds are visually distinct
ROUND_COLORS = [
    discord.Color.blue(),
    discord.Color.purple(),
    discord.Color.orange(),
    discord.Color.red(),
    discord.Color.gold(),
]


# ============================================================================
# HELPERS
# ============================================================================

def _round_label(round_num: int, match_count: int) -> str:
    """Return a human-readable round name."""
    if match_count == 1:
        return "Grand Final"
    if match_count == 2:
        return "Semi-Finals"
    if match_count <= 4:
        return "Quarter-Finals"
    return f"Round {round_num}"


def _get_display_name(guild: discord.Guild, user_id: int,
                       participant_row: Optional[tuple]) -> str:
    """Best display name: member nickname > game_username > user_id string."""
    member = guild.get_member(user_id)
    if member:
        return member.display_name
    if participant_row:
        return participant_row[4] or str(user_id)
    return str(user_id)


def _community_emoji(guild_id: int, community: str) -> str:
    try:
        return db.get_community_emoji(guild_id, community) or "⭐"
    except Exception:
        return "⭐"


async def _build_round_embed(
    guild: discord.Guild,
    division: str,
    round_num: int,
    matches: list,          # list of (match_id, p1_id, p2_id, winner_id, completed)
    round_complete: bool,
    bye_player_id: int = None,
) -> discord.Embed:
    """
    Build the embed for one division's round.

    Pending  →  ⚔️  PlayerA `strength`  vs  PlayerB `strength`
    Complete →  ✅  **Winner**  def.  Loser
    """
    div_emoji  = DIVISION_EMOJIS.get(division, "🏆")
    color      = ROUND_COLORS[(round_num - 1) % len(ROUND_COLORS)]
    round_name = _round_label(round_num, len(matches))

    status_line = "✅ **ROUND COMPLETE — next round posted below**" if round_complete else "🔄 **In Progress**"

    embed = discord.Embed(
        title=f"{div_emoji}  {division}  —  {round_name}",
        description=status_line,
        color=color,
    )

    for match_id, p1_id, p2_id, winner_id, completed in matches:
        p1_row = await asyncio.to_thread(db.get_participant, p1_id, guild.id)
        p2_row = await asyncio.to_thread(db.get_participant, p2_id, guild.id)

        p1_name  = _get_display_name(guild, p1_id, p1_row)
        p2_name  = _get_display_name(guild, p2_id, p2_row)
        p1_comm  = p1_row[3] if p1_row else ""
        p2_comm  = p2_row[3] if p2_row else ""
        p1_emoji = _community_emoji(guild.id, p1_comm)
        p2_emoji = _community_emoji(guild.id, p2_comm)

        if completed and winner_id:
            loser_id    = p2_id if winner_id == p1_id else p1_id
            winner_row  = p1_row if winner_id == p1_id else p2_row
            loser_row   = p2_row if winner_id == p1_id else p1_row
            w_name      = _get_display_name(guild, winner_id, winner_row)
            l_name      = _get_display_name(guild, loser_id,  loser_row)
            w_comm      = winner_row[3] if winner_row else ""
            l_comm      = loser_row[3]  if loser_row  else ""
            w_emoji     = _community_emoji(guild.id, w_comm)
            l_emoji     = _community_emoji(guild.id, l_comm)
            field_value = f"✅  {w_emoji} **{w_name}**  def.  {l_emoji} ~~{l_name}~~"
        else:
            p1_strength = p1_row[36] if p1_row and len(p1_row) > 36 else 0
            p2_strength = p2_row[36] if p2_row and len(p2_row) > 36 else 0
            field_value = (
                f"⚔️  {p1_emoji} {p1_name} `{p1_strength}`"
                f"  **vs**  "
                f"{p2_emoji} {p2_name} `{p2_strength}`"
            )

        embed.add_field(
            name=f"Match #{match_id}",
            value=field_value,
            inline=False,
        )

    # Show bye player if any
    if bye_player_id:
        bye_row    = db.get_participant(bye_player_id, guild.id)
        bye_name   = _get_display_name(guild, bye_player_id, bye_row)
        bye_comm   = bye_row[3] if bye_row else ""
        bye_emoji  = _community_emoji(guild.id, bye_comm)
        bye_str    = bye_row[36] if bye_row and len(bye_row) > 36 else 0
        bye_value = "{} **{}** (Strength: {})\n*Advances automatically to the next round.*".format(
            bye_emoji, bye_name, bye_str
        )
        embed.add_field(
            name="\U0001f3ab Bye This Round",
            value=bye_value,
            inline=False,
        )

    embed.set_footer(text="Rush Royale Tournament  •  /report_winner <match_id> <winner>")
    embed.timestamp = discord.utils.utcnow()
    return embed



async def _find_bye_from_category(
    guild: discord.Guild,
    division: str,
    round_num: int,
    matches: list,
) -> Optional[int]:
    """
    Scan the Discord division category to find a player whose ticket channel
    is present but who has no match in this round — they have a bye.
    Only triggers when the match count is odd (1 leftover player).
    Returns the Discord user ID of the bye player, or None.
    """
    import re

    # If match count * 2 already accounts for an even bracket, no bye exists
    # A bye means one player has no opponent — total players in round is odd
    players_in_matches = set()
    for m in matches:
        players_in_matches.add(m[1])
        players_in_matches.add(m[2])

    def _norm(s):
        return re.sub(r"[^a-z]", "", s.lower())

    DIVISION_KEYWORDS = {
        "lightweight":      "Lightweight",
        "cruiserweight":    "Cruiserweight",
        "middleweight":     "Middleweight",
        "heavyweight":      "Heavyweight",
        "superheavyweight": "Super Heavyweight",
        "champion":         "Champion",
    }

    # Find the matching category
    div_key = _norm(division.replace(" ", ""))
    target_cat = None
    for cat in guild.categories:
        base = _norm(cat.name.split("-")[0])
        if base == div_key:
            target_cat = cat
            break

    if target_cat is None:
        return None

    uid_re       = re.compile(r"User\s*ID[:\s]+(\d{17,20})", re.IGNORECASE)
    mention_re   = re.compile(r"<@!?(\d{17,20})>")
    snowflake_re = re.compile(r"\b(\d{17,20})\b")

    # Collect all user IDs from ticket channels in the category
    category_user_ids = []
    for channel in target_cat.text_channels:
        discord_id = None

        if channel.topic:
            m = uid_re.search(channel.topic)
            if m:
                discord_id = int(m.group(1))

        if discord_id is None:
            try:
                async for message in channel.history(limit=20, oldest_first=True):
                    if message.author.id != guild.me.id or not message.embeds:
                        continue
                    embed = message.embeds[0]
                    if embed.footer and embed.footer.text:
                        m = uid_re.search(embed.footer.text)
                        if m:
                            discord_id = int(m.group(1))
                            break
                    if discord_id is None:
                        for field in embed.fields:
                            fname = (field.name or "").lower()
                            if any(k in fname for k in ("discord user", "player", "discord")):
                                fval = field.value or ""
                                m2 = mention_re.search(fval)
                                if m2:
                                    discord_id = int(m2.group(1))
                                else:
                                    m3 = snowflake_re.search(fval)
                                    if m3:
                                        discord_id = int(m3.group(1))
                                if discord_id:
                                    break
                    if discord_id:
                        break
            except Exception:
                continue

        if discord_id:
            category_user_ids.append(discord_id)

    # The bye player is anyone in the category who is NOT in any match
    for uid in category_user_ids:
        if uid not in players_in_matches:
            # Verify they are actually an approved participant (not a mod/admin
            # whose ticket channel might be there for another reason)
            participant = await asyncio.to_thread(db.get_participant, uid, guild.id)
            if participant and participant[32]:  # approved flag
                return uid

    return None


async def _post_or_edit_division_embed(
    bot: commands.Bot,
    guild: discord.Guild,
    schedule_channel: discord.TextChannel,
    division: str,
    round_num: int,
    matches: list,
    round_complete: bool,
) -> discord.Message:
    """
    Edit the existing message for this division+round if it exists,
    otherwise post a new one and save its ID to the DB.
    """
    # Resolve bye player: read from DB first, then fall back to channel scan.
    # Always verify the bye player is NOT already in a match this round —
    # a stale DB record (e.g. Round 1 bye) must not bleed into later rounds.
    players_in_round = set()
    for m in matches:
        players_in_round.add(m[1])  # player1_id
        players_in_round.add(m[2])  # player2_id

    bye_player_id = None
    try:
        bye_row = await asyncio.to_thread(db.get_bye, guild.id, division, round_num)
        if bye_row:
            candidate = bye_row if isinstance(bye_row, int) else bye_row[0]
            if candidate not in players_in_round:
                bye_player_id = candidate
    except Exception:
        pass

    if not bye_player_id:
        bye_player_id = await _find_bye_from_category(guild, division, round_num, matches)

    embed = await _build_round_embed(guild, division, round_num, matches, round_complete, bye_player_id)

    existing = await asyncio.to_thread(
        db.get_schedule_post, guild.id, division, round_num
    )

    if existing:
        channel_id, message_id = existing
        # Only edit in-place if it's the same channel being targeted.
        # If a different channel is requested, fall through and post fresh there.
        if channel_id == schedule_channel.id:
            try:
                msg = await schedule_channel.fetch_message(message_id)
                await msg.edit(embed=embed)
                return msg
            except (discord.NotFound, discord.HTTPException):
                pass  # message was deleted — fall through to re-post

    msg = await schedule_channel.send(embed=embed)
    await asyncio.to_thread(
        db.upsert_schedule_post,
        guild.id, schedule_channel.id, msg.id, division, round_num
    )
    return msg


# ============================================================================
# COG
# ============================================================================

class ScheduleCog(commands.Cog):
    """Commands for tournament schedules, match reporting, and bracket progression."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ── /post_schedule ────────────────────────────────────────────────────────

    @app_commands.command(
        name="post_schedule",
        description="Post the tournament match time schedule.",
    )
    @app_commands.describe(
        channel="Channel to post in (defaults to current channel)",
    )
    @app_commands.default_permissions(manage_guild=True)
    async def post_schedule(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        target = channel or interaction.channel

        embed = discord.Embed(
            title="🏆 Tournament Match Schedule",
            description=(
                "All matches are played on **Saturday and Sunday**.\n"
                "Times are in **GMT**.\n\n"
                "⚠️ *If we have large turnouts, times may extend across the full 16:00–07:00 GMT window.*"
            ),
            color=discord.Color.gold(),
        )
        divisions_sched = [
            ("🪶 Lightweight",       "16:00–19:00 GMT", "04:00–07:00 GMT"),
            ("⚖️ Cruiserweight",     "16:00–19:00 GMT", "04:00–07:00 GMT"),
            ("🥊 Middleweight",      "16:00–19:00 GMT", "04:00–07:00 GMT"),
            ("💪 Heavyweight",       "16:00–20:00 GMT", "05:00–08:00 GMT"),
            ("🏋️ Super Heavyweight", "16:00–20:00 GMT", "05:00–08:00 GMT"),
            ("👑 Champion",          "16:00–20:00 GMT", "05:00–08:00 GMT"),
        ]
        for name, w1, w2 in divisions_sched:
            embed.add_field(
                name=name,
                value=f"🌅 **Evening:** {w1}  ·  🌙 **Night:** {w2}",
                inline=False,
            )
        embed.add_field(name="\u200b", value="\u200b", inline=False)
        embed.add_field(
            name="🌍 Quick Timezone Reference",
            value=(
                "🇺🇸 Eastern (EST/EDT): GMT−5/−4\n"
                "🇺🇸 Central (CST/CDT): GMT−6/−5\n"
                "🇺🇸 Pacific (PST/PDT): GMT−8/−7\n"
                "🇬🇧 UK (GMT/BST): GMT+0/+1\n"
                "🇪🇺 Central Europe: GMT+1/+2\n"
                "🇮🇳 India (IST): GMT+5:30\n"
                "🇦🇺 Sydney (AEST): GMT+10/+11"
            ),
            inline=False,
        )
        embed.set_footer(
            text="Rush Royale Tournament Bot • Times subject to change with large turnouts"
        )
        embed.timestamp = discord.utils.utcnow()

        await target.send(embed=embed)
        await interaction.followup.send(
            f"✅ Schedule posted to {target.mention}!", ephemeral=True
        )

    # ── /post_round ───────────────────────────────────────────────────────────

    @app_commands.command(
        name="post_round",
        description="Post the current (or specified) round match-ups to the schedule channel.",
    )
    @app_commands.describe(
        channel="The schedule channel to post into",
        division="Post one division or all divisions",
        round_number="Which round to post — leave blank to use the current round automatically",
    )
    @app_commands.default_permissions(manage_guild=True)
    async def post_round(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        division: Literal[
            "All Divisions", "Lightweight", "Cruiserweight",
            "Middleweight", "Heavyweight", "Super Heavyweight", "Champion"
        ] = "All Divisions",
        round_number: Optional[int] = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild

        divs = ALL_DIVISIONS if division == "All Divisions" else [division]
        posted  = []
        skipped = []

        for div in divs:
            rn = round_number
            if rn is None:
                rn = await asyncio.to_thread(db.get_current_round, guild.id, div)

            matches = await asyncio.to_thread(
                db.get_matches_for_round, guild.id, div, rn
            )

            if not matches:
                skipped.append(f"{div} (no matches in Round {rn})")
                continue

            round_complete = all(m[4] for m in matches)

            await _post_or_edit_division_embed(
                self.bot, guild, channel, div, rn, matches, round_complete
            )
            label = _round_label(rn, len(matches))
            posted.append(
                f"{DIVISION_EMOJIS.get(div, '🏆')} **{div}** — {label} ({len(matches)} matches)"
            )

        lines = []
        if posted:
            lines.append("✅ **Posted to " + channel.mention + ":**\n" +
                         "\n".join(f"  • {p}" for p in posted))
        if skipped:
            lines.append("⚠️ **Skipped (no matches):**\n" +
                         "\n".join(f"  • {s}" for s in skipped))

        await interaction.followup.send(
            "\n\n".join(lines) or "Nothing to post — run `/generate_bracket` first.",
            ephemeral=True,
        )

    # ── /report_winner ────────────────────────────────────────────────────────

    @app_commands.command(
        name="report_winner",
        description="Record the winner of a match and advance the bracket.",
    )
    @app_commands.describe(
        match_id="The Match # shown in the schedule embed",
        winner="The Discord member who won the match",
        schedule_channel="The schedule channel where the bracket embeds live",
    )
    @app_commands.default_permissions(manage_guild=True)
    async def report_winner(
        self,
        interaction: discord.Interaction,
        match_id: int,
        winner: discord.Member,
        schedule_channel: discord.TextChannel,
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        guild    = interaction.guild
        guild_id = guild.id

        # ── 1. Load the match ─────────────────────────────────────────────────
        def _get_match():
            conn = db.get_connection()
            try:
                c = conn.cursor()
                c.execute(
                    "SELECT match_id, guild_id, division, player1_id, player2_id, "
                    "scheduled_time, winner_id, round_number, completed "
                    "FROM matches WHERE match_id=? AND guild_id=?",
                    (match_id, guild_id)
                )
                return c.fetchone()
            finally:
                conn.close()

        match = await asyncio.to_thread(_get_match)
        if not match:
            await interaction.followup.send(
                f"❌ Match #{match_id} not found for this server.", ephemeral=True
            )
            return

        _, _, division, p1_id, p2_id, sched_time, _, round_num, completed = match

        if completed:
            await interaction.followup.send(
                f"⚠️ Match #{match_id} is already completed!", ephemeral=True
            )
            return

        if winner.id not in (p1_id, p2_id):
            p1_row  = await asyncio.to_thread(db.get_participant, p1_id, guild_id)
            p2_row  = await asyncio.to_thread(db.get_participant, p2_id, guild_id)
            p1_name = _get_display_name(guild, p1_id, p1_row)
            p2_name = _get_display_name(guild, p2_id, p2_row)
            await interaction.followup.send(
                f"❌ {winner.mention} is not in Match #{match_id}.\n"
                f"Players: **{p1_name}** vs **{p2_name}**.",
                ephemeral=True,
            )
            return

        # ── 2. Write result to DB ─────────────────────────────────────────────
        def _record_winner():
            conn = db.get_connection()
            try:
                c = conn.cursor()
                c.execute(
                    "UPDATE matches SET winner_id=?, completed=1 WHERE match_id=?",
                    (winner.id, match_id)
                )
                c.execute(
                    "SELECT COUNT(*) FROM matches "
                    "WHERE guild_id=? AND division=? AND round_number=?",
                    (guild_id, division, round_num)
                )
                total = c.fetchone()[0]
                c.execute(
                    "SELECT match_id, winner_id FROM matches "
                    "WHERE guild_id=? AND division=? AND round_number=? AND completed=1",
                    (guild_id, division, round_num)
                )
                done_rows = c.fetchall()
                conn.commit()
                return total, done_rows
            finally:
                conn.close()

        total_in_round, done_rows = await asyncio.to_thread(_record_winner)
        round_complete = len(done_rows) == total_in_round

        # ── 3. Edit the current round embed to show result ────────────────────
        current_matches = await asyncio.to_thread(
            db.get_matches_for_round, guild_id, division, round_num
        )
        await _post_or_edit_division_embed(
            self.bot, guild, schedule_channel,
            division, round_num, current_matches, round_complete
        )

        winner_row  = await asyncio.to_thread(db.get_participant, winner.id, guild_id)
        winner_name = _get_display_name(guild, winner.id, winner_row)

        if not round_complete:
            remaining = total_in_round - len(done_rows)
            await interaction.followup.send(
                f"✅ **{winner_name}** wins Match #{match_id}!\n"
                f"⏳ {remaining} more match(es) left in Round {round_num} for **{division}**.\n"
                f"Schedule embed updated in {schedule_channel.mention}.",
                ephemeral=True,
            )
            return

        # ── 4. Round is complete ──────────────────────────────────────────────
        winners = [row[1] for row in done_rows]

        # Single winner remaining = division champion
        if len(winners) == 1:
            champ_row       = await asyncio.to_thread(db.get_participant, winners[0], guild_id)
            champ_name      = _get_display_name(guild, winners[0], champ_row)
            champ_community = champ_row[3] if champ_row else "Unknown"
            champ_emoji     = _community_emoji(guild_id, champ_community)
            div_emoji       = DIVISION_EMOJIS.get(division, "🏆")

            champ_embed = discord.Embed(
                title=f"🏆  {div_emoji} {division} CHAMPION!  🏆",
                description=(
                    f"## {champ_emoji} {champ_name}\n"
                    f"**Community:** {champ_community}\n\n"
                    f"🎉 Congratulations on winning the **{division}** division!"
                ),
                color=discord.Color.gold(),
            )
            champ_embed.timestamp = discord.utils.utcnow()
            await schedule_channel.send(embed=champ_embed)

            await interaction.followup.send(
                f"🏆 **{division} Champion: {champ_name}!**\n"
                f"Champion announcement posted to {schedule_channel.mention}.",
                ephemeral=True,
            )
            return

        # ── 5. Build next round ───────────────────────────────────────────────
        next_round   = round_num + 1
        bye_player_id = None

        # Odd winners — weakest gets the bye, strongest seeds play each other
        if len(winners) % 2 != 0:
            strength_map: dict = {}
            for wid in winners:
                row = await asyncio.to_thread(db.get_participant, wid, guild_id)
                strength_map[wid] = row[36] if row and len(row) > 36 else 0
            sorted_winners = sorted(winners, key=lambda i: strength_map[i], reverse=True)
            bye_player_id  = sorted_winners[-1]   # weakest gets the bye
            winners        = sorted_winners[:-1]

        def _insert_next_round():
            conn = db.get_connection()
            try:
                c = conn.cursor()
                new_matches = []
                half = len(winners) // 2
                for i in range(half):
                    w1, w2 = winners[i], winners[-(i + 1)]  # seed 1 vs last, etc.
                    c.execute(
                        "INSERT INTO matches "
                        "(guild_id, division, player1_id, player2_id, "
                        " scheduled_time, round_number, completed) "
                        "VALUES (?,?,?,?,?,?,0)",
                        (guild_id, division, w1, w2, sched_time, next_round)
                    )
                    new_matches.append((c.lastrowid, w1, w2, None, 0))
                conn.commit()
                return new_matches
            finally:
                conn.close()

        next_matches = await asyncio.to_thread(_insert_next_round)

        # Save bye to DB for next round so embed and /my_matches show it
        if bye_player_id:
            await asyncio.to_thread(db.set_bye, guild_id, division, next_round, bye_player_id)

        # Post new round embed
        await _post_or_edit_division_embed(
            self.bot, guild, schedule_channel,
            division, next_round, next_matches, False
        )

        next_label = _round_label(next_round, len(next_matches))
        response_lines = [
            f"✅ Round {round_num} complete for **{division}**!",
            f"📋 **{next_label}** posted to {schedule_channel.mention} ({len(next_matches)} match(es)).",
        ]
        if bye_player_id:
            bye_row  = await asyncio.to_thread(db.get_participant, bye_player_id, guild_id)
            bye_name = _get_display_name(guild, bye_player_id, bye_row)
            response_lines.append(
                f"🎫 **{bye_name}** has an odd-player bye into Round {next_round + 1}."
            )

        await interaction.followup.send("\n".join(response_lines), ephemeral=True)


# ============================================================================
# SETUP
# ============================================================================

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ScheduleCog(bot))