"""cogs/moderation.py - Moderation and admin utility commands

Merged from:
  - division_roster_commands.py  (/division_roster)
  - fix_legendarity_command.py   (/fix_legendarity, /set_legendarity)
  - manual_approve.py            (/manual_approve)
  - role_events.py               (on_member_update division count listener)
"""

from __future__ import annotations

import asyncio
import re
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import database as db
from utils import (
    add_role_to_member,
    get_community_abbreviation,
    get_community_emoji,
    update_division_channel_count,
    grant_judge_access,
)

DIVISION_ORDER = [
    "Lightweight",
    "Cruiserweight",
    "Middleweight",
    "Heavyweight",
    "Super Heavyweight",
    "Champion",
]

DIVISION_EMOJI = {
    "Lightweight":       "🥊",
    "Cruiserweight":     "⚔️",
    "Middleweight":      "🛡️",
    "Heavyweight":       "💪",
    "Super Heavyweight": "🔥",
    "Champion":          "🏆",
}

COL_NAME = 4   # "#" column:       cols 0–3    (4 wide)
COL_COMM = 25  # Player column:   cols 4–24   (21 wide)
COL_CRIT = 60  # Community col:   cols 25–59  (35 wide — fits longest community names)
COL_PERK = 68  # Crit column:     cols 60–67  (8 wide — fits 4-digit crit + 3 spaces)
COL_LEG  = 78  # Perks column:    cols 68–77  (10 wide — fits 4-digit perks + 5 spaces)
SEP_LEN  = 92  # Legendarity starts at 78 — 3-4 digit values fit cleanly with no truncation

_CHAR_MAP = {
    # CJK used in LRT clan tag
    'ㄥ':'L','尺':'R','丅':'T',
    # Greek
    'Α':'A','α':'a','Β':'B','β':'B','Γ':'G','γ':'g','Δ':'D','δ':'d',
    'Ε':'E','ε':'e','Ζ':'Z','ζ':'z','Η':'H','η':'n','Θ':'O','θ':'o',
    'Ι':'I','ι':'i','Κ':'K','κ':'k','Λ':'L','λ':'l','Μ':'M','μ':'u',
    'Ν':'N','ν':'v','Ξ':'E','ξ':'e','Ο':'O','ο':'o','Π':'P','π':'p',
    'Ρ':'R','ρ':'r','Σ':'S','σ':'s','Τ':'T','τ':'t','Υ':'Y','υ':'u',
    'Φ':'P','φ':'p','Χ':'X','χ':'x','Ψ':'Y','ψ':'y','Ω':'O','ω':'w',
    # Cyrillic
    'А':'A','В':'B','Е':'E','К':'K','М':'M','Н':'H','О':'O','Р':'P',
    'С':'C','Т':'T','Х':'X','а':'a','е':'e','о':'o','р':'p','с':'c',
    'у':'y','х':'x','ѕ':'s','і':'i','ї':'i','ј':'j','н':'h','к':'k',
    # IPA / small caps used in gaming names
    'ɪ':'I','ʜ':'H','ᴋ':'K','ᴀ':'A','ˢ':'s','〲':'S','ϻ':'M',
    # Latin Extended used in gaming names
    'Ɲ':'N','Є':'E','Ƨ':'S','Ƭ':'T','Ɩ':'I','Ƈ':'C','Լ':'L',
    # Symbols
    'ℕ':'N','€':'E','°':'o','ᶜ':'c','Ð':'D','ð':'d','µ':'u',
    # Fullwidth digits
    '０':'0','１':'1','２':'2','３':'3','４':'4',
    '５':'5','６':'6','７':'7','８':'8','９':'9',
    # Fullwidth Latin lowercase
    'ａ':'a','ｂ':'b','ｃ':'c','ｄ':'d','ｅ':'e','ｆ':'f','ｇ':'g',
    'ｈ':'h','ｉ':'i','ｊ':'j','ｋ':'k','ｌ':'l','ｍ':'m','ｎ':'n',
    'ｏ':'o','ｐ':'p','ｑ':'q','ｒ':'r','ｓ':'s','ｔ':'t','ｕ':'u',
    'ｖ':'v','ｗ':'w','ｘ':'x','ｙ':'y','ｚ':'z',
    # Fullwidth Latin uppercase
    'Ａ':'A','Ｂ':'B','Ｃ':'C','Ｄ':'D','Ｅ':'E','Ｆ':'F','Ｇ':'G',
    'Ｈ':'H','Ｉ':'I','Ｊ':'J','Ｋ':'K','Ｌ':'L','Ｍ':'M','Ｎ':'N',
    'Ｏ':'O','Ｐ':'P','Ｑ':'Q','Ｒ':'R','Ｓ':'S','Ｔ':'T','Ｕ':'U',
    'Ｖ':'V','Ｗ':'W','Ｘ':'X','Ｙ':'Y','Ｚ':'Z',
}


def _safe(s) -> str:
    """Translate unicode to ASCII lookalikes, then silently strip anything
    still non-ASCII. Result is pure ASCII: 1 char = 1 display width."""
    s = ''.join(_CHAR_MAP.get(ch, ch) for ch in str(s))
    return re.sub(r'[^\x00-\x7F]', '', s)


def _make_row(num, name, comm, crit, perk, leg) -> str:
    row = (_safe(num)  + " " * COL_NAME)[:COL_NAME]
    row = (row + _safe(name) + " " * COL_COMM)[:COL_COMM]
    row = (row + _safe(comm) + " " * COL_CRIT)[:COL_CRIT]
    row = (row + _safe(crit) + " " * COL_PERK)[:COL_PERK]
    row = (row + _safe(perk) + " " * COL_LEG)[:COL_LEG]
    row = row + _safe(leg)
    return row


def _build_division_messages(division: str, participants: list, tournament_name) -> list:
    emoji      = DIVISION_EMOJI.get(division, "🏅")
    title_line = f"{emoji} **{division} Division**"
    if tournament_name:
        title_line += f"\nEvent: {tournament_name}"

    header = _make_row("#", "Player", "Community", "Crit", "Perks", "Legendarity")
    sep    = "─" * SEP_LEN
    footer = f"Total: {len(participants)} participant{'s' if len(participants) != 1 else ''}"

    if not participants:
        block = f"```\n{header}\n{sep}\nNo approved participants yet.\n```"
        return [f"{title_line}\n{block}\n{footer}"]

    # participants tuple indices (database.py SELECT * FROM participants):
    # 0=user_id, 1=guild_id, 2=username, 3=community, 4=game_username,
    # 5=game_id, 6=crit_level, 7=division, 8=timezone, 9=hero, 10=hero_level,
    # 11-20=cards, 21-31=legacy equipment,
    # 32=approved, 33=legendarity, 34=perks_level, 35=adjusted_crit, 36=total_strength
    data_rows = []
    for i, p in enumerate(participants, 1):
        game_username = p[4] or p[2] or "Unknown"
        community     = p[3] or "—"
        crit          = p[35] if len(p) > 35 and p[35] else (p[6] or 0)
        perks         = p[34] if len(p) > 34 else 0
        legendarity   = p[33] if len(p) > 33 else 0
        data_rows.append(_make_row(i, game_username, community, crit, perks, legendarity))

    messages = []
    chunk    = [header, sep]
    is_first = True

    for row in data_rows:
        chunk.append(row)
        block = "```\n" + "\n".join(chunk) + "\n```"
        msg   = (f"{title_line}\n" if is_first else "") + block
        if len(msg) > 1900:
            chunk.pop()
            block = "```\n" + "\n".join(chunk) + "\n```"
            messages.append((f"{title_line}\n" if is_first else "") + block)
            is_first = False
            chunk    = [header, sep, row]

    block = "```\n" + "\n".join(chunk) + "\n```"
    messages.append((f"{title_line}\n" if is_first else "") + block)
    messages[-1] += f"\n{footer}"

    return messages


class DivisionRosterCommands(commands.Cog):

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="division_roster",
        description="Post the participant roster for every division."
    )
    @app_commands.describe(
        channel="Channel to post rosters in (defaults to current channel)",
        division="Post only a specific division (leave blank for all)",
    )
    @app_commands.choices(division=[
        app_commands.Choice(name=d, value=d) for d in DIVISION_ORDER
    ])
    @app_commands.default_permissions(manage_guild=True)
    async def division_roster(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel = None,
        division: str = None,
    ):
        await interaction.response.defer(ephemeral=True)

        target          = channel or interaction.channel
        guild_id        = interaction.guild.id
        state           = db.get_tournament_state(guild_id)
        tournament_name = state[2] if state and len(state) > 2 else None

        for div in ([division] if division else DIVISION_ORDER):
            participants = db.get_approved_participants(guild_id, division=div)
            participants = sorted(
                participants,
                key=lambda p: (
                    -(p[36] if len(p) > 36 and p[36] else 0),
                    (p[4] or p[2] or "").lower()
                )
            )
            for msg in _build_division_messages(div, participants, tournament_name):
                await target.send(msg)

        div_label = division or "all divisions"
        await interaction.followup.send(
            f"✅ Posted roster{'s' if not division else ''} for **{div_label}** → {target.mention}",
            ephemeral=True
        )

# ============================================================================
# Fix Legendarity (from fix_legendarity_command.py)
# ============================================================================

def _extract_legendarity(embed: discord.Embed) -> int | None:
    """Pull legendarity from either embed format."""
    for field in embed.fields:
        name = field.name.lower()
        val  = str(field.value)
        # Format 1: dedicated Legendarity field
        if "legendarity" in name and "crit" not in name and "strength" not in name:
            digits = re.sub(r'[^\d]', '', val)
            if digits:
                return int(digits)
        # Format 2: "Calculated Strength" field with inline text
        # e.g. "Base Crit: 1579% Adjusted Crit: 1579% Legendarity: 61 Perks: 279 ..."
        if "strength" in name or "calculated" in name:
            m = re.search(r'legendarity[:\s]+(\d+)', val, re.IGNORECASE)
            if m:
                return int(m.group(1))
    return None


def _extract_user_id(embed: discord.Embed) -> int | None:
    # Footer: "User ID: 123... | Source: Browser | ..."  OR  "User ID: 123... | Approved by: ..."
    if embed.footer and embed.footer.text:
        m = re.search(r'User ID[:\s]+(\d{17,20})', embed.footer.text)
        if m:
            return int(m.group(1))
    # Inline field mention <@USERID>
    for field in embed.fields:
        m = re.search(r'<@!?(\d{17,20})>', field.value or '')
        if m:
            return int(m.group(1))
    if embed.description:
        m = re.search(r'<@!?(\d{17,20})>', embed.description)
        if m:
            return int(m.group(1))
    return None


class FixLegendarityCommand(commands.Cog):

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="fix_legendarity",
        description="Re-scan all ticket channels and fix legendarity values from approved embeds.",
    )
    @app_commands.default_permissions(administrator=True)
    async def fix_legendarity(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        guild     = interaction.guild
        guild_id  = guild.id
        updated   = []
        skipped   = []
        not_found = []

        for channel in guild.text_channels:
            try:
                async for message in channel.history(limit=50):
                    if message.author.id != self.bot.user.id:
                        continue
                    for embed in message.embeds:
                        if not embed.title:
                            continue
                        title = embed.title.upper()
                        if "APPROVED" not in title and "BROWSER REGISTRATION" not in title:
                            continue
                        if len(embed.fields) < 4:
                            continue

                        user_id     = _extract_user_id(embed)
                        legendarity = _extract_legendarity(embed)

                        if not user_id or legendarity is None:
                            reason = "no user ID" if not user_id else "could not parse legendarity"
                            if user_id and legendarity is None:
                                field_names = [f.name for f in embed.fields]
                                print(f"❌ Could not parse legendarity in {channel.name}. Fields: {field_names}")
                            skipped.append(f"{channel.name} ({reason})")
                            continue

                        participant = db.get_participant(user_id, guild_id)
                        if not participant:
                            not_found.append(f"{channel.name} (ID: {user_id})")
                            continue

                        current_leg = participant[33] if len(participant) > 33 else 0
                        if current_leg == legendarity:
                            continue

                        conn = db.get_connection()
                        c    = conn.cursor()
                        c.execute(
                            "UPDATE participants SET legendarity=? WHERE user_id=? AND guild_id=?",
                            (legendarity, user_id, guild_id)
                        )
                        conn.commit()
                        conn.close()

                        game_username = participant[4] or participant[2] or str(user_id)
                        updated.append(f"**{game_username}**: {current_leg} → {legendarity}")

            except discord.Forbidden:
                continue
            except Exception as e:
                print(f"❌ Error scanning {channel.name}: {e}")
                continue

        lines = ["✅ **Legendarity fix complete** — scanned all channels\n"]

        if updated:
            lines.append(f"**Updated ({len(updated)}):**")
            lines.extend(f"• {u}" for u in updated)
        else:
            lines.append("• No values needed updating.")

        if not_found:
            lines.append(f"\n**⚠️ Embed found but no DB record ({len(not_found)}):**")
            lines.extend(f"• {n}" for n in not_found)

        if skipped:
            lines.append(f"\n**⚠️ Skipped ({len(skipped)}):**")
            lines.extend(f"• {s}" for s in skipped[:10])

        msg = "\n".join(lines)
        if len(msg) > 1900:
            msg = msg[:1900] + "\n... (truncated)"

        await interaction.followup.send(msg, ephemeral=True)

    @app_commands.command(
        name="set_legendarity",
        description="Manually set a participant's legendarity value.",
    )
    @app_commands.describe(
        member="The Discord member to update",
        legendarity="The correct legendarity value",
    )
    @app_commands.default_permissions(administrator=True)
    async def set_legendarity(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        legendarity: int,
    ):
        await interaction.response.defer(ephemeral=True)
        participant = db.get_participant(member.id, interaction.guild.id)
        if not participant:
            await interaction.followup.send(f"❌ No participant record found for {member.mention}.", ephemeral=True)
            return

        old = participant[33] if len(participant) > 33 else 0
        conn = db.get_connection()
        c    = conn.cursor()
        c.execute(
            "UPDATE participants SET legendarity=? WHERE user_id=? AND guild_id=?",
            (legendarity, member.id, interaction.guild.id)
        )
        conn.commit()
        conn.close()

        game_username = participant[4] or participant[2] or str(member.id)
        await interaction.followup.send(
            f"✅ Updated **{game_username}**: legendarity `{old}` → `{legendarity}`",
            ephemeral=True,
        )

# ============================================================================
# Manual Approve (from manual_approve.py)
# ============================================================================

def _strip_emoji(text: str) -> str:
    """Remove leading emoji and whitespace from a field name so matching works
    regardless of whether the embed field has an emoji prefix."""
    return re.sub(
        r'^[\U00010000-\U0010ffff\U00002600-\U000027BF\U0001F300-\U0001F9FF'
        r'\u2600-\u27BF\uFE00-\uFE0F\u200d\s]+',
        '', text
    ).strip().lower()


def _field_dict(embed: discord.Embed) -> dict:
    """Return {stripped_name: value} for all embed fields."""
    return {_strip_emoji(f.name): f.value for f in embed.fields}


def _get(fields: dict, *keys: str):
    """Case-insensitive, emoji-stripped field lookup."""
    for key in keys:
        key_lower = key.lower()
        # Exact match first
        if key_lower in fields:
            return fields[key_lower].strip()
        # Substring match
        for name, value in fields.items():
            if key_lower in name:
                return value.strip()
    return None


class ManualApproveCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(
        name="manual_approve",
        description="Manually approve a registration with expired buttons"
    )
    @app_commands.checks.has_permissions(manage_channels=True)
    async def manual_approve(self, interaction: discord.Interaction):
        """Manually approve the registration in this channel"""
        await interaction.response.defer(ephemeral=True)

        try:
            # ── Find the original registration embed ─────────────────────────
            # Must contain a User ID in the footer — approved/denial embeds don't.
            registration_message = None
            async for message in interaction.channel.history(limit=100, oldest_first=True):
                if message.author.bot and message.embeds:
                    footer = message.embeds[0].footer.text or "" if message.embeds[0].footer else ""
                    if "User ID:" in footer:
                        registration_message = message
                        break

            if not registration_message:
                await interaction.followup.send(
                    "❌ No registration message found in this channel!",
                    ephemeral=True
                )
                return

            embed = registration_message.embeds[0]

            # ── Extract user ID from footer ───────────────────────────────────
            discord_id = None
            footer_text = embed.footer.text if embed.footer else ""
            m = re.search(r'User ID[:\s]+(\d{17,20})', footer_text)
            if m:
                discord_id = int(m.group(1))

            if not discord_id:
                # Try mention in Discord User field
                fields = _field_dict(embed)
                user_field = _get(fields, "discord user")
                if user_field:
                    m = re.search(r'<@!?(\d{17,20})>', user_field)
                    if m:
                        discord_id = int(m.group(1))

            if not discord_id:
                await interaction.followup.send(
                    "❌ Could not find user ID in registration embed!",
                    ephemeral=True
                )
                return

            print(f"🔍 Manual approval for user {discord_id}")

            # ── Parse all fields ──────────────────────────────────────────────
            fields = _field_dict(embed)

            game_username = _get(fields, "game username") or ""
            game_id       = re.sub(r'[^\d]', '', _get(fields, "game id") or "")
            community     = _get(fields, "community") or ""
            timezone      = _get(fields, "timezone") or "UTC"
            perks_level   = int(re.search(r'(\d+)', _get(fields, "perks level", "perks") or "0").group(1))
            legendarity   = int(re.search(r'(\d+)', _get(fields, "legendarity") or "0").group(1))

            # Crit — try several field name variants
            crit_raw = _get(fields, "base critical damage", "base crit", "adjusted crit", "crit")
            crit_level = int(re.sub(r'[^\d]', '', crit_raw or "0") or 0)

            # Division — try dedicated field first, then parse from "Calculated Strength" body
            div_raw = _get(fields, "calculated division", "division") or ""
            division = div_raw.replace("*", "").strip()
            if not division:
                strength_text = _get(fields, "calculated strength", "strength") or ""
                import re as _re
                m = _re.search(r'Division[:\s]+\*{0,2}([A-Za-z ]+?)\*{0,2}(?:\s|$)', strength_text)
                if m:
                    division = m.group(1).strip()

            # Hero
            hero_raw   = _get(fields, "hero") or ""
            hero       = hero_raw
            hero_level = 1
            if "(Lv" in hero_raw:
                parts      = hero_raw.rsplit("(Lv", 1)
                hero       = parts[0].strip()
                hero_level = int(re.sub(r'[^\d]', '', parts[1]) or 1)

            # Hero item
            hero_item       = None
            hero_item_level = None
            item_raw = _get(fields, "hero item") or ""
            if item_raw and item_raw.lower() not in ("none", "n/a", "-", ""):
                if "(Lv" in item_raw:
                    parts           = item_raw.rsplit("(Lv", 1)
                    hero_item       = parts[0].strip()
                    hero_item_level = int(re.sub(r'[^\d]', '', parts[1]) or 1)
                else:
                    hero_item = item_raw.strip()

            # Cards
            cards = []
            deck_raw = _get(fields, "deck", "cards") or ""
            for line in deck_raw.split('\n'):
                line = re.sub(r'^\d+\.\s*', '', line.strip())
                if not line:
                    continue
                m = re.match(r'^(.+?)\s*[-–]\s*(?:Lv\.?|Level)\s*(\d+)$', line, re.IGNORECASE)
                if m:
                    cards.append({"name": m.group(1).strip(), "level": int(m.group(2))})
                else:
                    cards.append({"name": line, "level": 1})

            # ── Validate minimum required fields ──────────────────────────────
            missing = []
            if not game_username: missing.append("game_username")
            if not game_id:       missing.append("game_id")
            if not community:     missing.append("community")
            if not division:      missing.append("division")
            if not cards:         missing.append("cards")

            if missing:
                await interaction.followup.send(
                    f"❌ Missing required data: `{missing}`\n"
                    f"Fields found: `{list(fields.keys())}`",
                    ephemeral=True
                )
                return

            print(f"✅ Parsed: game_username={game_username}, division={division}, "
                  f"community={community}, crit={crit_level}, perks={perks_level}, "
                  f"legendarity={legendarity}, cards={len(cards)}")

            # ── Get member ────────────────────────────────────────────────────
            member = interaction.guild.get_member(discord_id)
            if not member:
                await interaction.followup.send(
                    f"❌ User <@{discord_id}> not found in server!",
                    ephemeral=True
                )
                return

            # ── Save to database ──────────────────────────────────────────────
            participant_data = {
                'username':      member.name,
                'game_username': game_username,
                'game_id':       game_id,
                'crit_level':    crit_level,
                'perks_level':   perks_level,
                'community':     community,
                'division':      division,
                'timezone':      timezone,
                'hero':          hero,
                'hero_level':    hero_level,
                'hero_item':     hero_item,
                'hero_item_level': hero_item_level,
                'cards':         cards,
            }

            db.insert_participant(discord_id, interaction.guild.id, participant_data)
            print("✅ Saved to database")

            # ── Assign roles ──────────────────────────────────────────────────
            # utils imported at top of file

            await add_role_to_member(member, "Participant")
            await add_role_to_member(member, division)
            await add_role_to_member(member, community)
            await update_division_channel_count(interaction.guild, division)
            print("✅ Assigned roles")

            # ── Move channel to division category ─────────────────────────────
            division_category = None
            for category in interaction.guild.categories:
                cat_clean = re.sub(r'[^a-z]', '', category.name.lower())
                div_clean = re.sub(r'[^a-z]', '', division.lower())
                if div_clean in cat_clean:
                    division_category = category
                    break

            community_abbrev = get_community_abbreviation(community)
            community_emoji  = get_community_emoji(community)
            safe_username    = re.sub(r'[^a-z0-9]', '', game_username.lower())
            new_channel_name = f"{community_emoji}-{community_abbrev}-{safe_username}".lower()[:100]

            if division_category:
                await interaction.channel.edit(name=new_channel_name, category=division_category)
                await grant_judge_access(interaction.channel, interaction.guild)
                print(f"✅ Moved channel to {division_category.name}")

            # ── Send approval message ─────────────────────────────────────────
            from approval_views import PersistentDivisionView, ExportSettingsView

            approval_embed = discord.Embed(
                title="✅ Registration Manually Approved",
                description=f"{member.mention} has been approved for **{division}**!",
                color=discord.Color.green()
            )
            approval_embed.add_field(name="Approved by", value=interaction.user.mention, inline=True)
            approval_embed.add_field(name="Division",    value=division,                 inline=True)
            await interaction.channel.send(embed=approval_embed)

            # Post clone embed with persistent division dropdown so mods
            # can move the participant between divisions at any time
            clone_embed = discord.Embed(
                title="🎮 Participant Registration (APPROVED)",
                color=discord.Color.green()
            )
            clone_embed.add_field(name="👤 Discord User",   value=member.mention,    inline=False)
            clone_embed.add_field(name="🏛️ Community",      value=community,         inline=True)
            clone_embed.add_field(name="🎮 Game Username",  value=game_username,     inline=True)
            clone_embed.add_field(name="\u200b",            value="\u200b",          inline=True)
            clone_embed.add_field(name="🆔 Game ID",        value=game_id,           inline=True)
            clone_embed.add_field(name="🕐 Timezone",       value=timezone,          inline=True)
            clone_embed.add_field(name="\u200b",            value="\u200b",          inline=True)
            clone_embed.add_field(name="💥 Base Crit",      value=f"{crit_level}%",  inline=True)
            clone_embed.add_field(name="📈 Legendarity",    value=str(legendarity),  inline=True)
            clone_embed.add_field(name="⚡ Perks",          value=str(perks_level),  inline=True)
            clone_embed.add_field(name="🏆 Division",       value=f"**{division}**", inline=True)
            clone_embed.add_field(name="🦸 Hero",           value=hero,              inline=True)
            clone_embed.add_field(name="📊 Hero Level",     value=str(hero_level),   inline=True)
            if hero_item:
                hi = hero_item + (f" (Lv {hero_item_level})" if hero_item_level else "")
                clone_embed.add_field(name="🗡️ Hero Item", value=hi, inline=True)
            cards_text = "\n".join([f"{i+1}. {c['name']} - Lv {c['level']}" for i, c in enumerate(cards)])
            clone_embed.add_field(name="🃏 Deck (5 Cards)", value=cards_text, inline=False)
            clone_embed.set_footer(text=f"User ID: {discord_id} | Approved by: {interaction.user.name}")

            await interaction.channel.send(member.mention, embed=clone_embed, view=PersistentDivisionView())
            await interaction.channel.send("📤 **Export Your Settings:**", view=ExportSettingsView())

            # ── DM the user ───────────────────────────────────────────────────
            try:
                await member.send(embed=discord.Embed(
                    title="✅ Registration Approved!",
                    description=f"Your registration for **{interaction.guild.name}** has been approved!",
                    color=discord.Color.green()
                ).add_field(name="Division", value=division))
            except Exception:
                pass

            await interaction.followup.send(
                f"✅ Successfully approved {member.mention}!\n"
                f"• Division: **{division}**\n"
                f"• Roles assigned\n"
                f"• {'Moved to ' + division_category.name if division_category else 'Division category not found — move channel manually'}",
                ephemeral=True
            )

        except Exception as e:
            print(f"❌ Error in manual_approve: {e}")
            import traceback
            traceback.print_exc()
            await interaction.followup.send(f"❌ Error: {str(e)}", ephemeral=True)

# ============================================================================
# Role Events (from role_events.py)
# ============================================================================

class RoleEvents(commands.Cog):
    """Listen for role changes and update division counts"""

    def __init__(self, bot):
        self.bot = bot
        self.division_roles = [
            "Lightweight",
            "Cruiserweight",
            "Middleweight",
            "Heavyweight",
            "Super Heavyweight",
            "Champion"
        ]

    @commands.Cog.listener()
    async def on_ready(self):
        """Update all division counts when bot starts — run in background so
        startup DB work never blocks the event loop."""
        print("🔍 role_events on_ready fired — NEW VERSION (async task)")
        asyncio.create_task(self._update_all_on_startup())

    async def _update_all_on_startup(self):
        print("🔄 Updating division category counts on startup...")
        for guild in self.bot.guilds:
            for division in self.division_roles:
                try:
                    # update_division_channel_count calls db.get_connection()
                    # internally — run it in a thread so it can't freeze the loop
                    await asyncio.to_thread(
                        _sync_update_division_count, guild, division
                    )
                    print(f"✅ Updated {division} count on startup")
                except Exception as e:
                    print(f"❌ Error updating {division} on startup: {e}")
        print("✅ Division category counts updated on startup!")

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        """Detect when division roles are added or removed."""
        before_roles     = {role.name for role in before.roles}
        after_roles      = {role.name for role in after.roles}
        before_divisions = before_roles & set(self.division_roles)
        after_divisions  = after_roles  & set(self.division_roles)

        if before_divisions == after_divisions:
            return

        for old_div in before_divisions:
            if old_div not in after_divisions:
                try:
                    await update_division_channel_count(after.guild, old_div)
                    print(f"✅ Updated {old_div} count (member left)")
                except Exception as e:
                    print(f"❌ Error updating {old_div}: {e}")

        for new_div in after_divisions:
            if new_div not in before_divisions:
                try:
                    await update_division_channel_count(after.guild, new_div)
                    print(f"✅ Updated {new_div} count (member joined)")
                except Exception as e:
                    print(f"❌ Error updating {new_div}: {e}")


def _sync_update_division_count(guild, division):
    """
    Synchronous wrapper that pulls the role member count and updates the
    category name without touching the Discord API (which must stay on the
    async loop).  Only the DB read happens here in the thread.
    """
    # database imported at top of module
    division_role = discord.utils.get(guild.roles, name=division)
    if not division_role:
        return

    member_count = len(division_role.members)

    division_category = None
    for category in guild.categories:
        cat_name_lower  = category.name.lower()
        clean_cat_name  = cat_name_lower.split('-')[0].split('(')[0].strip()
        clean_div_name  = division.lower().replace(" ", "")
        if clean_div_name in clean_cat_name or division.lower() in cat_name_lower:
            division_category = category
            break

    if not division_category:
        return

    # Store result so the async caller can do the Discord API edit
    _sync_update_division_count._last = (division_category, member_count)


async def setup(bot: commands.Bot):
    await bot.add_cog(DivisionRosterCommands(bot))
    await bot.add_cog(FixLegendarityCommand(bot))
    await bot.add_cog(ManualApproveCog(bot))
    await bot.add_cog(RoleEvents(bot))