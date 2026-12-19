"""cogs/mod_ticket.py - Mod/Admin ticket generation, bulk approve, and export code commands.

Originally mod_ticket_cog.py — moved to cogs/ folder. No logic changes.
"""
from __future__ import annotations

import asyncio
import re
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import database as db


# ── permission guard ──────────────────────────────────────────────────────────

def _is_staff(interaction: discord.Interaction) -> bool:
    """True if the caller has Administrator permission or Moderator role."""
    print("🔍 _is_staff: entered")
    try:
        roles = interaction.user.roles
        print(f"🔍 _is_staff: got roles, count={len(roles)}")
        for role in roles:
            print(f"🔍 _is_staff: checking role {role.name}")
            if role.name in ("Moderator", "Admin", "Administrator") or role.permissions.administrator:
                print(f"🔍 _is_staff: PASS via role {role.name}")
                return True
    except Exception as e:
        print(f"🔍 _is_staff: exception {e}")
    print("🔍 _is_staff: FAIL")
    return False


# ── async DB wrappers ─────────────────────────────────────────────────────────
# Every one of these calls sqlite3 under the hood (blocking I/O).
# asyncio.to_thread() runs them in a thread-pool worker so the event loop
# stays free and Discord interactions don't time out.

async def _get_communities(guild_id: int) -> list:
    return await asyncio.to_thread(db.get_communities, guild_id)

async def _insert_participant(user_id: int, guild_id: int, data: dict) -> bool:
    return await asyncio.to_thread(db.insert_participant, user_id, guild_id, data)

async def _calc_strength(participant_data: dict, guild_id: int) -> dict:
    """calculate_participant_strength hits DB internally — run in thread."""
    from utils import calculate_participant_strength  # type: ignore
    return await asyncio.to_thread(calculate_participant_strength, participant_data, guild_id)

async def _format_strength(metrics: dict) -> str:
    from utils import format_strength_display  # type: ignore
    return await asyncio.to_thread(format_strength_display, metrics)


# ── export-code parser ────────────────────────────────────────────────────────

class ParsedExportCode:
    """Holds every field decoded from a registration export code."""

    __slots__ = (
        "game_username", "game_id",
        "crit_level", "legendarity", "perks_level",
        "timezone", "community",
        "hero", "hero_level",
        "hero_item", "hero_item_level",
        "cards",
        "division",
    )

    def __init__(self) -> None:
        self.game_username: str = ""
        self.game_id: str = ""
        self.crit_level: int = 0
        self.legendarity: int = 0
        self.perks_level: int = 0
        self.timezone: str = ""
        self.community: str = ""
        self.hero: str = ""
        self.hero_level: int = 0
        self.hero_item: Optional[str] = None
        self.hero_item_level: Optional[int] = None
        self.cards: list[dict] = []
        self.division: Optional[str] = None


def parse_export_code(code: str) -> ParsedExportCode:
    """
    Parse the comma-delimited export string.

    Expected format (21 values):
        GameUsername, GameID,
        Crit, Legendarity, Perks, Timezone, Community,
        Hero, HeroLvl,
        HeroItem, HeroItemLvl,
        Card1, Card1Lvl, Card2, Card2Lvl, Card3, Card3Lvl,
        Card4, Card4Lvl, Card5, Card5Lvl

    Raises ValueError with a human-readable message on any problem.
    """
    parts = [p.strip() for p in code.split(",")]

    if len(parts) < 21:
        raise ValueError(
            f"Export code has only {len(parts)} parts — need at least 21. "
            "Make sure you copied the **entire** code."
        )

    result = ParsedExportCode()
    result.game_username = parts[0]
    result.game_id       = parts[1]

    try:
        result.crit_level  = int(parts[2])
        result.legendarity = int(parts[3])
        result.perks_level = int(parts[4])
    except ValueError as exc:
        raise ValueError(
            f"Crit / Legendarity / Perks must be whole numbers — got "
            f"'{parts[2]}', '{parts[3]}', '{parts[4]}'."
        ) from exc

    result.timezone  = parts[5]
    result.community = parts[6]
    result.hero      = parts[7]

    try:
        result.hero_level = int(parts[8])
    except ValueError as exc:
        raise ValueError(
            f"Hero level must be a whole number — got '{parts[8]}'."
        ) from exc

    result.hero_item = parts[9] if parts[9].lower() not in ("none", "") else None
    try:
        hi_lvl = int(parts[10])
        result.hero_item_level = hi_lvl if hi_lvl > 0 else None
    except ValueError:
        result.hero_item_level = None

    for i in range(5):
        name_idx  = 11 + i * 2
        level_idx = 12 + i * 2
        if name_idx >= len(parts):
            raise ValueError(f"Missing card {i + 1} in export code.")
        card_name      = parts[name_idx]
        card_level_raw = parts[level_idx] if level_idx < len(parts) else ""
        try:
            card_level = int(card_level_raw)
        except ValueError as exc:
            raise ValueError(
                f"Card {i + 1} level must be a whole number — got '{card_level_raw}'."
            ) from exc
        result.cards.append({"name": card_name, "level": card_level})

    return result


# ── shared helpers ────────────────────────────────────────────────────────────

def _build_deck_text(cards: list[dict]) -> str:
    return "\n".join(
        f"{i + 1}. {c['name']} - Lv {c['level']}" for i, c in enumerate(cards)
    )


def _build_hero_item_value(parsed: ParsedExportCode) -> str:
    if not parsed.hero_item:
        return "None"
    if parsed.hero_item_level:
        return f"{parsed.hero_item} - Level {parsed.hero_item_level}"
    return parsed.hero_item


def _find_registration_category(guild: discord.Guild) -> Optional[discord.CategoryChannel]:
    for cat in guild.categories:
        if "registration" in cat.name.lower() or "pending" in cat.name.lower():
            return cat
    return None


def _find_division_category(guild: discord.Guild, division: str) -> Optional[discord.CategoryChannel]:
    div_base = re.sub(r"[^a-z]", "", division.lower())
    for cat in guild.categories:
        cat_base = re.sub(r"[^a-z]", "", cat.name.lower())
        if div_base in cat_base or cat_base.startswith(div_base):
            return cat
    return None


async def _find_community_channel(
    guild: discord.Guild, community: str
) -> Optional[discord.TextChannel]:
    """DB abbreviation lookup (async) then fallback name-match."""
    try:
        communities = await _get_communities(guild.id)
        for c in communities:
            if c["name"].lower() == community.lower():
                abbr = c["abbreviation"].lower()
                for ch in guild.text_channels:
                    if abbr in ch.name.lower():
                        return ch
    except Exception:
        pass

    target = community.lower().replace(" ", "-")
    for ch in guild.text_channels:
        if target in ch.name.lower():
            return ch
    return None


async def _build_ticket_channel_name(
    guild: discord.Guild, community: str, game_username: str
) -> str:
    """Async — DB lookup wrapped in to_thread."""
    emoji = abbr = None
    try:
        communities = await _get_communities(guild.id)
        for c in communities:
            if c["name"].lower() == community.lower():
                emoji = c.get("emoji") or None
                abbr  = c.get("abbreviation") or None
                break
    except Exception:
        pass

    if not emoji:
        fallbacks = ["🔷","🔶","🟢","🟣","🟡","🟠","⚡","🌊","🔥","💎","⭐","🎯"]
        emoji = fallbacks[sum(ord(ch) for ch in community) % len(fallbacks)]
    if not abbr:
        words = community.split()
        abbr  = ("".join(w[0].upper() for w in words[:3]) if len(words) > 1
                 else community[:3].upper())

    clean = re.sub(r"[^a-z0-9]", "", game_username.lower()) if game_username else "unknown"
    return f"{emoji}-{abbr.lower()}-{clean}"[:100]


async def _build_registration_embed(
    parsed: ParsedExportCode,
    discord_id: int,
    username: str,
    submitter: discord.Member,
) -> discord.Embed:
    """
    Build the embed that mirrors what api/register.js posts.
    Field names are identical so BrowserApprovalView can parse them unchanged.
    All DB/calc work is awaited via to_thread.
    """
    metrics = await _calc_strength(
        {
            "crit_level":         parsed.crit_level,
            "legendarity":        parsed.legendarity,
            "manual_legendarity": True,
            "perks_level":        parsed.perks_level,
            "cards":              parsed.cards,
        },
        submitter.guild.id,
    )
    parsed.division  = metrics.get("division")
    strength_display = await _format_strength(metrics)

    embed = discord.Embed(
        title="🌐 Browser Registration - PENDING APPROVAL",
        description="Ticket generated by staff on behalf of the participant.",
        color=discord.Color.orange(),
    )
    embed.add_field(name="👤 Discord User",        value=f"<@{discord_id}>",                        inline=True)
    embed.add_field(name="📝 Username",            value=username or "N/A",                         inline=True)
    embed.add_field(name="🎮 Game Username",       value=parsed.game_username,                      inline=True)
    embed.add_field(name="🆔 Game ID",             value=parsed.game_id,                            inline=True)
    embed.add_field(name="🏛️ Community",           value=parsed.community,                          inline=True)
    embed.add_field(name="🕐 Timezone",            value=parsed.timezone,                           inline=True)
    embed.add_field(name="💥 Critical Damage",     value=f"{parsed.crit_level}%",                   inline=True)
    embed.add_field(name="📈 Legendarity",         value=str(parsed.legendarity),                   inline=True)
    embed.add_field(name="🎯 Perks Level",         value=str(parsed.perks_level),                   inline=True)
    embed.add_field(name="🦸 Hero",                value=f"{parsed.hero} (Lv {parsed.hero_level})", inline=True)
    embed.add_field(name="⭐ Hero Item",           value=_build_hero_item_value(parsed),             inline=True)
    embed.add_field(name="🃏 Deck (5 Cards)",      value=_build_deck_text(parsed.cards),             inline=False)
    embed.add_field(name="📊 Calculated Strength", value=strength_display,                           inline=False)
    embed.set_footer(
        text=(
            f"User ID: {discord_id} | Source: Browser | Status: Pending | "
            f"Ticket by: {submitter.display_name}"
        )
    )
    embed.timestamp = discord.utils.utcnow()
    return embed


# ── combined approval view ────────────────────────────────────────────────────

class _CombinedApprovalView(discord.ui.View):
    """
    Merges BrowserApprovalView + DivisionOverrideBrowserView into one View
    so both button rows go in a single message. Callbacks live in
    browser_approval_handler.py and persist via custom_id.
    """

    def __init__(self) -> None:
        super().__init__(timeout=None)
        from browser_approval_handler import BrowserApprovalView, DivisionOverrideBrowserView  # type: ignore
        for item in BrowserApprovalView().children:
            self.add_item(item)
        for item in DivisionOverrideBrowserView().children:
            self.add_item(item)


# ============================================================================
# Cog
# ============================================================================

class ModTicketCog(commands.Cog):
    """Staff-only commands for generating and bulk-approving registration tickets."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ── /generate_ticket ─────────────────────────────────────────────────────

    @app_commands.command(
        name="generate_ticket",
        description="[Staff] Create a pending registration ticket for a user from their export code.",
    )
    @app_commands.describe(
        user="The Discord member this registration belongs to",
        export_code="Their full export code from the registration website",
    )
    async def generate_ticket(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        export_code: str,
    ) -> None:
        print("🔍 GT STEP 0: command received")
        await interaction.response.defer(ephemeral=True)
        print("🔍 GT STEP 1: deferred")

        print("🔍 GT STEP 1.65: about to call _is_staff")
        is_staff_result = _is_staff(interaction)
        print(f"🔍 GT STEP 1.7: is_staff={is_staff_result}")
        if not is_staff_result:
            await interaction.followup.send(
                "❌ Only **Moderators** and **Administrators** can use this command.",
                ephemeral=True,
            )
            return
        print("🔍 GT STEP 2: staff check passed")

        # 1. Parse
        try:
            parsed = parse_export_code(export_code)
        except ValueError as exc:
            await interaction.followup.send(
                f"❌ **Invalid export code:** {exc}", ephemeral=True
            )
            return
        print(f"🔍 GT STEP 3: export code parsed — community={parsed.community}, hero={parsed.hero}, division=TBD")

        guild = interaction.guild

        # 2. Registration category
        reg_cat = _find_registration_category(guild)
        if not reg_cat:
            await interaction.followup.send(
                "❌ No registration category found "
                "(needs 'registration' or 'pending' in the category name).",
                ephemeral=True,
            )
            return
        print(f"🔍 GT STEP 4: reg category found — {reg_cat.name}")

        # 3. Build embed — all DB/calc runs in thread via _build_registration_embed
        print("🔍 GT STEP 5: starting embed build (DB + calc in thread)...")
        try:
            embed = await _build_registration_embed(
                parsed, user.id, user.name, interaction.user
            )
        except Exception as exc:
            import traceback; traceback.print_exc()
            await interaction.followup.send(
                f"❌ Failed to build registration embed: `{exc}`", ephemeral=True
            )
            return
        print(f"🔍 GT STEP 6: embed built — division={parsed.division}")

        # 4. Channel name (async DB lookup)
        print("🔍 GT STEP 7: building channel name...")
        channel_name = (
            "web-" + await _build_ticket_channel_name(
                guild, parsed.community, parsed.game_username
            )
        )[:100]
        print(f"🔍 GT STEP 8: channel name = {channel_name}")

        mod_role   = discord.utils.get(guild.roles, name="Moderator")
        admin_role = discord.utils.get(guild.roles, name="Admin")

        overwrites: dict = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            user:               discord.PermissionOverwrite(read_messages=True, send_messages=True),
            guild.me:           discord.PermissionOverwrite(read_messages=True, send_messages=True),
        }
        if mod_role:
            overwrites[mod_role]   = discord.PermissionOverwrite(read_messages=True, send_messages=True)
        if admin_role:
            overwrites[admin_role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)

        print("🔍 GT STEP 9: creating ticket channel...")
        ticket_channel = await reg_cat.create_text_channel(
            name=channel_name, overwrites=overwrites
        )
        print(f"🔍 GT STEP 10: ticket channel created — #{ticket_channel.name}")

        # 5. Post embed with approval buttons
        print("🔍 GT STEP 11: posting embed to ticket channel...")
        await ticket_channel.send(
            content=f"{user.mention}",
            embed=embed,
            view=_CombinedApprovalView(),
        )
        print("🔍 GT STEP 12: embed posted")

        # 6. Ping staff
        ping_parts = ["🔔 Staff-generated ticket ready for review!"]
        if mod_role:   ping_parts.append(mod_role.mention)
        if admin_role: ping_parts.append(admin_role.mention)
        await ticket_channel.send(" ".join(ping_parts))
        print("🔍 GT STEP 13: staff pinged")

        # 7. Confirm to invoker
        await interaction.followup.send(
            f"✅ Ticket created: {ticket_channel.mention}\n"
            f"**User:** {user.mention}\n"
            f"**Division:** {parsed.division or 'Unknown'}\n"
            f"**Community:** {parsed.community}",
            ephemeral=True,
        )
        print(
            f"✅ GT STEP 14 COMPLETE: {interaction.user} created ticket for {user} "
            f"(division={parsed.division}, community={parsed.community})"
        )

    # ── /bulk_approve ─────────────────────────────────────────────────────────

    @app_commands.command(
        name="bulk_approve",
        description="[Staff] Approve a registration instantly from an export code — no ticket review needed.",
    )
    @app_commands.describe(
        user="The Discord member to approve",
        export_code="Their full export code from the registration website",
    )
    async def bulk_approve(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        export_code: str,
    ) -> None:
        # defer FIRST
        await interaction.response.defer(ephemeral=True)

        if not _is_staff(interaction):
            await interaction.followup.send(
                "❌ Only **Moderators** and **Administrators** can use this command.",
                ephemeral=True,
            )
            return

        # 1. Parse
        try:
            parsed = parse_export_code(export_code)
        except ValueError as exc:
            await interaction.followup.send(
                f"❌ **Invalid export code:** {exc}", ephemeral=True
            )
            return

        # 2. Strength / division — in thread
        try:
            metrics = await _calc_strength(
                {
                    "crit_level":         parsed.crit_level,
                    "legendarity":        parsed.legendarity,
                    "manual_legendarity": True,
                    "perks_level":        parsed.perks_level,
                    "cards":              parsed.cards,
                },
                interaction.guild.id,
            )
            parsed.division = metrics.get("division")
        except Exception as exc:
            import traceback; traceback.print_exc()
            await interaction.followup.send(
                f"❌ Strength calculation failed: `{exc}`", ephemeral=True
            )
            return

        if not parsed.division:
            await interaction.followup.send(
                "❌ Could not determine division — check crit / legendarity / perks values.",
                ephemeral=True,
            )
            return

        # 3. DB insert — in thread
        data = {
            "game_username":     parsed.game_username,
            "game_id":           parsed.game_id,
            "crit_level":        parsed.crit_level,
            "legendarity":       parsed.legendarity,
            "perks_level":       parsed.perks_level,
            "community":         parsed.community,
            "timezone":          parsed.timezone,
            "hero":              parsed.hero,
            "hero_level":        parsed.hero_level,
            "hero_item":         parsed.hero_item,
            "hero_item_level":   parsed.hero_item_level,
            "cards":             parsed.cards,
            "division":          parsed.division,
            "registration_type": "browser",
        }

        success = await _insert_participant(user.id, interaction.guild.id, data)
        if not success:
            await interaction.followup.send(
                "❌ Database insert failed — participant may already be registered. "
                "Use `/manual_approve` if the issue persists.",
                ephemeral=True,
            )
            return

        guild = interaction.guild

        # 4. Division role
        division_role = discord.utils.get(guild.roles, name=parsed.division)
        if division_role:
            try:
                await user.add_roles(division_role)
                print(f"✅ Assigned role '{parsed.division}' to {user.name}")
            except discord.Forbidden:
                print(f"⚠️ Missing permission to assign role '{parsed.division}'")

        # 5. Record channel in division category
        record_channel = None
        try:
            div_cat      = _find_division_category(guild, parsed.division)
            channel_name = await _build_ticket_channel_name(
                guild, parsed.community, parsed.game_username
            )
            mod_role   = discord.utils.get(guild.roles, name="Moderator")
            admin_role = discord.utils.get(guild.roles, name="Admin")

            create_kwargs: dict = {
                "name": channel_name,
                "overwrites": {
                    guild.default_role: discord.PermissionOverwrite(read_messages=False),
                    user:               discord.PermissionOverwrite(read_messages=True, send_messages=True),
                    guild.me:           discord.PermissionOverwrite(read_messages=True, send_messages=True),
                },
            }
            if div_cat:
                create_kwargs["category"] = div_cat

            record_channel = await guild.create_text_channel(**create_kwargs)

            if mod_role:
                await record_channel.set_permissions(
                    mod_role, read_messages=True, send_messages=True
                )
            if admin_role:
                await record_channel.set_permissions(
                    admin_role, read_messages=True, send_messages=True
                )
            judge_role = discord.utils.get(guild.roles, name="Judge")
            if judge_role:
                await record_channel.set_permissions(
                    judge_role, read_messages=True, send_messages=True
                )

            # Calculate strength for display
            try:
                ba_metrics = await _calc_strength(
                    {
                        "crit_level":         parsed.crit_level,
                        "legendarity":        parsed.legendarity,
                        "manual_legendarity": True,
                        "perks_level":        parsed.perks_level,
                        "cards":              parsed.cards,
                    },
                    guild.id,
                )
                ba_strength_display = await _format_strength(ba_metrics)
            except Exception:
                ba_strength_display = f"Division: {parsed.division}"

            summary_embed = discord.Embed(
                title="✅ Registration Approved (Bulk)",
                color=discord.Color.green(),
            )
            summary_embed.add_field(name="👤 Player",          value=user.mention,                            inline=True)
            summary_embed.add_field(name="🎮 Game Username",   value=parsed.game_username,                    inline=True)
            summary_embed.add_field(name="🆔 Game ID",         value=parsed.game_id,                          inline=True)
            summary_embed.add_field(name="📊 Division",        value=parsed.division,                         inline=True)
            summary_embed.add_field(name="🏛️ Community",       value=parsed.community,                        inline=True)
            summary_embed.add_field(name="🕐 Timezone",        value=parsed.timezone,                         inline=True)
            summary_embed.add_field(name="💥 Base Crit",       value=f"{parsed.crit_level}%",                 inline=True)
            summary_embed.add_field(name="📈 Legendarity",     value=str(parsed.legendarity),                 inline=True)
            summary_embed.add_field(name="🎯 Perks Level",     value=str(parsed.perks_level),                 inline=True)
            summary_embed.add_field(name="🦸 Hero",            value=f"{parsed.hero} (Lv {parsed.hero_level})", inline=True)
            summary_embed.add_field(name="⭐ Hero Item",       value=_build_hero_item_value(parsed),           inline=True)
            summary_embed.add_field(name="\u200b",             value="\u200b",                                inline=True)
            summary_embed.add_field(name="🃏 Deck",            value=_build_deck_text(parsed.cards),          inline=False)
            summary_embed.add_field(name="📊 Calculated Strength", value=ba_strength_display,                 inline=False)
            summary_embed.set_footer(
                text=f"Bulk-approved by {interaction.user.display_name} | User ID: {user.id}"
            )
            summary_embed.timestamp = discord.utils.utcnow()

            await record_channel.send(
                content=f"✅ {user.mention} — bulk approval complete!",
                embed=summary_embed,
            )
        except discord.Forbidden:
            print("⚠️ Could not create record channel — missing permissions.")
        except Exception as exc:
            import traceback; traceback.print_exc()
            print(f"⚠️ Record channel error: {exc}")

        # 6. Community channel access
        comm_channel = await _find_community_channel(guild, parsed.community)
        if comm_channel:
            try:
                await comm_channel.set_permissions(
                    user, read_messages=True, send_messages=True
                )
                print(f"✅ Granted access to #{comm_channel.name}")
            except discord.Forbidden:
                print(f"⚠️ Could not set permissions on #{comm_channel.name}")

        # 7. DM the user
        try:
            dm_embed = discord.Embed(
                title="✅ Registration Approved!",
                description=f"Your registration for **{guild.name}** has been approved!",
                color=discord.Color.green(),
            )
            dm_embed.add_field(name="📊 Division",  value=parsed.division,  inline=True)
            dm_embed.add_field(name="🏛️ Community", value=parsed.community, inline=True)
            dm_embed.set_footer(text="Rush Royale Tournament Bot")
            await user.send(embed=dm_embed)
        except discord.Forbidden:
            print(f"⚠️ Could not DM {user.id}")

        # 8. Confirm to invoker
        await interaction.followup.send(
            f"✅ **Bulk approval complete!**\n"
            f"**User:** {user.mention}\n"
            f"**Division:** {parsed.division}\n"
            f"**Community:** {parsed.community}\n"
            f"**Record channel:** "
            f"{record_channel.mention if record_channel else 'N/A (check bot permissions)'}",
            ephemeral=True,
        )
        print(
            f"✅ /bulk_approve: {interaction.user} approved {user} "
            f"(division={parsed.division}, community={parsed.community})"
        )


    # ── /set_division ─────────────────────────────────────────────────────────

    @app_commands.command(
        name="set_division",
        description="[Staff] Manually set a participant's division — updates DB, roles, and moves their channel.",
    )
    @app_commands.describe(
        user="The Discord member to update",
        division="The division to assign them to",
        notify="DM the user about the change (default: False)",
    )
    @app_commands.choices(division=[
        app_commands.Choice(name="Lightweight",       value="Lightweight"),
        app_commands.Choice(name="Cruiserweight",     value="Cruiserweight"),
        app_commands.Choice(name="Middleweight",      value="Middleweight"),
        app_commands.Choice(name="Heavyweight",       value="Heavyweight"),
        app_commands.Choice(name="Super Heavyweight", value="Super Heavyweight"),
        app_commands.Choice(name="Champion",          value="Champion"),
    ])
    async def set_division(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        division: str,
        notify: bool = False,
    ) -> None:
        await interaction.response.defer(ephemeral=True)

        if not _is_staff(interaction):
            await interaction.followup.send(
                "❌ Only **Moderators** and **Administrators** can use this command.",
                ephemeral=True,
            )
            return

        guild = interaction.guild

        # 1. Check participant exists in DB
        participant = await asyncio.to_thread(db.get_participant, user.id, guild.id)
        if not participant:
            await interaction.followup.send(
                f"❌ {user.mention} is not in the database. "
                "Use `/bulk_approve` with their export code first.",
                ephemeral=True,
            )
            return

        old_division = participant[7]
        community    = participant[3]
        game_username = participant[4]

        # 2. Update DB
        await asyncio.to_thread(db.update_participant_division, user.id, guild.id, division)

        # 3. Swap division roles
        if old_division:
            old_role = discord.utils.get(guild.roles, name=old_division)
            if old_role and old_role in user.roles:
                try:
                    await user.remove_roles(old_role)
                    print(f"✅ Removed role '{old_division}' from {user.name}")
                except discord.Forbidden:
                    print(f"⚠️ Could not remove role '{old_division}'")

        new_role = discord.utils.get(guild.roles, name=division)
        if new_role:
            try:
                await user.add_roles(new_role)
                print(f"✅ Assigned role '{division}' to {user.name}")
            except discord.Forbidden:
                print(f"⚠️ Could not assign role '{division}'")

        # 4. Find participant's channel and move it to the new division category
        channel_moved = False
        participant_channel = None

        # Search for their channel across all categories
        for ch in guild.text_channels:
            # Check channel permissions — if user has explicit read access it's their channel
            overwrite = ch.overwrites_for(user)
            if overwrite.read_messages:
                participant_channel = ch
                break

        if participant_channel:
            new_div_cat = _find_division_category(guild, division)
            try:
                edit_kwargs = {}
                if new_div_cat:
                    edit_kwargs["category"] = new_div_cat

                # Also rename the channel to reflect new community/username if needed
                new_channel_name = await _build_ticket_channel_name(
                    guild, community or "", game_username or ""
                )
                if new_channel_name:
                    edit_kwargs["name"] = new_channel_name

                if edit_kwargs:
                    await participant_channel.edit(**edit_kwargs)
                    channel_moved = True
                    print(f"✅ Moved #{participant_channel.name} to {division} category")
            except discord.Forbidden:
                print(f"⚠️ Could not move channel #{participant_channel.name}")
            except Exception as exc:
                print(f"⚠️ Channel move error: {exc}")

        # 5. Grant community channel access
        if community:
            comm_channel = await _find_community_channel(guild, community)
            if comm_channel:
                try:
                    await comm_channel.set_permissions(user, read_messages=True, send_messages=True)
                    print(f"✅ Granted access to #{comm_channel.name}")
                except discord.Forbidden:
                    print(f"⚠️ Could not set permissions on #{comm_channel.name}")

        # 6. DM the user (only if notify=True)
        if notify:
            try:
                dm_embed = discord.Embed(
                    title="📊 Division Updated",
                    description=f"Your division in **{guild.name}** has been updated by a moderator.",
                    color=discord.Color.blue(),
                )
                dm_embed.add_field(name="Old Division", value=old_division or "None", inline=True)
                dm_embed.add_field(name="New Division", value=division,               inline=True)
                dm_embed.set_footer(text="Rush Royale Tournament Bot")
                await user.send(embed=dm_embed)
            except discord.Forbidden:
                print(f"⚠️ Could not DM {user.id}")

        # 7. Confirm
        channel_status = f"✅ Moved to {division} category" if channel_moved else "⚠️ Channel not found/moved"
        await interaction.followup.send(
            f"✅ **Division updated!**\n"
            f"**User:** {user.mention}\n"
            f"**Old Division:** {old_division or 'None'}\n"
            f"**New Division:** {division}\n"
            f"**Channel:** {channel_status}\n"
            f"**DB + Roles:** ✅ Updated",
            ephemeral=True,
        )
        print(f"✅ /set_division: {interaction.user} moved {user} from {old_division} → {division}")



    @app_commands.command(
        name="update_ticket",
        description="[Staff] Update the record embed in this channel. Uses DB data by default.",
    )
    @app_commands.describe(
        export_code="Optional — paste a new export code to override DB data",
    )
    async def update_ticket(
        self,
        interaction: discord.Interaction,
        export_code: str = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True)

        if not _is_staff(interaction):
            await interaction.followup.send(
                "❌ Only **Moderators** and **Administrators** can use this command.",
                ephemeral=True,
            )
            return

        guild = interaction.guild

        # ── Find the target message in this channel ───────────────────────────
        target_message = None
        async for message in interaction.channel.history(limit=100):
            if message.author.id == guild.me.id and message.embeds:
                title = message.embeds[0].title or ""
                if "Approved" in title or "Registration" in title or "Bulk" in title:
                    target_message = message
                    break

        if not target_message:
            await interaction.followup.send(
                "❌ Could not find a registration embed in this channel. "
                "Run this command inside the participant's ticket channel.",
                ephemeral=True,
            )
            return

        # ── Extract discord_id — try multiple footer patterns ─────────────────
        old_embed  = target_message.embeds[0]
        discord_id = None

        # Try footer first
        if old_embed.footer and old_embed.footer.text:
            import re as _re
            # Handles "User ID: 123", "User ID 123", etc.
            m = _re.search(r'User\s*ID[:\s]+(\d{17,20})', old_embed.footer.text, _re.IGNORECASE)
            if m:
                discord_id = int(m.group(1))

        # Try embed fields — manual approval embeds put the mention in "Discord User" field
        if discord_id is None:
            import re as _re2
            for field in old_embed.fields:
                fn = (field.name or "").lower()
                fv = field.value or ""
                if any(k in fn for k in ("discord user", "player", "discord")):
                    # Value is typically "<@123456789>" or "@Username (123456789)"
                    m2 = _re2.search(r'<@!?(\d{17,20})>', fv)
                    if m2:
                        discord_id = int(m2.group(1))
                        break
                    m3 = _re2.search(r'\b(\d{17,20})\b', fv)
                    if m3:
                        discord_id = int(m3.group(1))
                        break

        print(f"🔍 update_ticket: discord_id={discord_id}")

        # ── Get data — export code > DB > existing embed fields ───────────────
        parsed = None

        if export_code:
            try:
                parsed = parse_export_code(export_code)
            except ValueError as exc:
                await interaction.followup.send(f"❌ **Invalid export code:** {exc}", ephemeral=True)
                return

        elif discord_id:
            participant = await asyncio.to_thread(db.get_participant, discord_id, guild.id)
            if participant:
                print(f"🔍 update_ticket: DB row found — legendarity={participant[33]}, crit={participant[6]}, perks={participant[34]}")
                parsed = ParsedExportCode()
                parsed.game_username   = participant[4]  or ""
                parsed.game_id         = participant[5]  or ""
                parsed.crit_level      = participant[6]  or 0
                parsed.division        = participant[7]  or ""
                parsed.timezone        = participant[8]  or ""
                parsed.hero            = participant[9]  or ""
                parsed.hero_level      = participant[10] or 0
                parsed.community       = participant[3]  or ""
                parsed.hero_item       = participant[21] if participant[21] and participant[21] != "None" else None
                parsed.hero_item_level = participant[22] if participant[22] else None
                parsed.legendarity     = participant[33] or 0
                parsed.perks_level     = participant[34] or 0
                for i in range(5):
                    name  = participant[11 + i * 2]
                    level = participant[12 + i * 2]
                    if name:
                        try:    level = int(level)
                        except: level = 0
                        parsed.cards.append({"name": name, "level": level})

        # ── Fallback: read data straight from the existing embed fields ───────
        if not parsed and old_embed:
            import re as _re3
            fields = {f.name: f.value for f in old_embed.fields}

            def _gf(*keys):
                for k in keys:
                    for fn, fv in fields.items():
                        if k.lower() in (fn or "").lower():
                            return (fv or "").strip()
                return ""

            parsed = ParsedExportCode()
            parsed.game_username = _gf("Game Username", "Username")
            parsed.game_id       = _gf("Game ID")
            parsed.community     = _gf("Community")
            parsed.timezone      = _gf("Timezone")
            parsed.perks_level   = int(_re3.sub(r"[^\d]", "", _gf("Perks Level", "Perks")) or "0")

            # Crit
            crit_raw = _gf("Critical Damage", "Base Crit", "Crit")
            if crit_raw:
                parsed.crit_level = int(_re3.sub(r"[^\d]", "", crit_raw) or "0")
            else:
                strength_raw = _gf("Calculated Strength")
                cm = _re3.search(r"Base Crit[:\s]+(\d+)", strength_raw, _re3.IGNORECASE)
                if cm:
                    parsed.crit_level = int(cm.group(1))

            # Legendarity — check standalone field AND Calculated Strength block
            leg_raw = _gf("Legendarity")
            if leg_raw:
                leg_clean = _re3.sub(r"[^\d]", "", leg_raw)
                parsed.legendarity = int(leg_clean) if leg_clean else 0
                print(f"🔍 update_ticket embed fallback: legendarity field raw='{leg_raw}' → {parsed.legendarity}")
            else:
                # Try extracting from Calculated Strength field
                strength_raw = _gf("Calculated Strength")
                lm = _re3.search(r"Legendarity[:\s]+(\d+)", strength_raw, _re3.IGNORECASE)
                if lm:
                    parsed.legendarity = int(lm.group(1))
                    print(f"🔍 update_ticket embed fallback: legendarity from strength block → {parsed.legendarity}")
                else:
                    print("⚠️ update_ticket embed fallback: could not find legendarity — defaulting to 0")

            # Hero
            hero_raw = _gf("Hero")
            hm = _re3.match(r"^(.+?)\s*\(Lv\s*(\d+)\)\s*$", hero_raw)
            if hm:
                parsed.hero       = hm.group(1).strip()
                parsed.hero_level = int(hm.group(2))
            else:
                hm2 = _re3.search(r"^(.*?)\s*\(Lv\s*(\d+)\)", hero_raw)
                if hm2:
                    parsed.hero       = hm2.group(1).strip()
                    parsed.hero_level = int(hm2.group(2))
                else:
                    parsed.hero = hero_raw

            # Division
            strength_raw = _gf("Calculated Strength")
            dm = _re3.search(r"Division[:\s]+([A-Za-z ]+?)(?:\n|$)", strength_raw)
            if dm:
                parsed.division = dm.group(1).strip()
            if not parsed.division:
                parsed.division = _gf("Division", "Calculated Division")

            # Deck
            deck_raw = _gf("Deck (5 Cards)", "Deck")
            for line in deck_raw.splitlines():
                line = _re3.sub(r"^\d+\.\s*", "", line.strip())
                cm2  = _re3.match(r"^(.+?)\s*[-–]\s*Lv\s*(\d+)$", line, _re3.IGNORECASE)
                if cm2:
                    parsed.cards.append({"name": cm2.group(1).strip(), "level": int(cm2.group(2))})

            # Hero item
            hi_raw = _gf("Hero Item")
            if hi_raw and hi_raw.lower() not in ("none", ""):
                him = _re3.match(r"^(.+?)\s*[-–]\s*Level\s*(\d+)$", hi_raw, _re3.IGNORECASE)
                if him:
                    parsed.hero_item       = him.group(1).strip()
                    parsed.hero_item_level = int(him.group(2))
                else:
                    parsed.hero_item = hi_raw

        if not parsed:
            await interaction.followup.send(
                "❌ Could not find participant data. "
                "Either provide an export code or make sure the user is in the database.",
                ephemeral=True,
            )
            return

        print(f"🔍 update_ticket: final parsed — crit={parsed.crit_level}, legendarity={parsed.legendarity}, perks={parsed.perks_level}")

        # ── Calculate strength ────────────────────────────────────────────────
        try:
            metrics = await _calc_strength(
                {
                    "crit_level":         parsed.crit_level,
                    "legendarity":        parsed.legendarity,
                    "manual_legendarity": True,
                    "perks_level":        parsed.perks_level,
                    "cards":              parsed.cards,
                },
                guild.id,
            )
            if not parsed.division:
                parsed.division = metrics.get("division")
            strength_display = await _format_strength(metrics)
        except Exception:
            strength_display = f"Division: {parsed.division or 'Unknown'}"

        # ── Build updated embed ───────────────────────────────────────────────
        new_embed = discord.Embed(
            title="✅ Registration Approved (Bulk)",
            color=discord.Color.green(),
        )
        user_val = f"<@{discord_id}>" if discord_id else "Unknown"
        new_embed.add_field(name="👤 Player",              value=user_val,                                    inline=True)
        new_embed.add_field(name="🎮 Game Username",       value=parsed.game_username,                        inline=True)
        new_embed.add_field(name="🆔 Game ID",             value=parsed.game_id,                              inline=True)
        new_embed.add_field(name="📊 Division",            value=parsed.division or "Unknown",                inline=True)
        new_embed.add_field(name="🏛️ Community",           value=parsed.community or "Unknown",               inline=True)
        new_embed.add_field(name="🕐 Timezone",            value=parsed.timezone,                             inline=True)
        new_embed.add_field(name="💥 Base Crit",           value=f"{parsed.crit_level}%",                     inline=True)
        new_embed.add_field(name="📈 Legendarity",         value=str(parsed.legendarity),                     inline=True)
        new_embed.add_field(name="🎯 Perks Level",         value=str(parsed.perks_level),                     inline=True)
        new_embed.add_field(name="🦸 Hero",                value=f"{parsed.hero} (Lv {parsed.hero_level})",   inline=True)
        new_embed.add_field(name="⭐ Hero Item",           value=_build_hero_item_value(parsed),               inline=True)
        new_embed.add_field(name="\u200b",                 value="\u200b",                                    inline=True)
        new_embed.add_field(name="🃏 Deck",                value=_build_deck_text(parsed.cards),              inline=False)
        new_embed.add_field(name="📊 Calculated Strength", value=strength_display,                            inline=False)
        new_embed.set_footer(
            text=f"Updated by {interaction.user.display_name} | User ID: {discord_id or 'Unknown'}"
        )
        new_embed.timestamp = discord.utils.utcnow()

        await target_message.edit(embed=new_embed)

        source = "export code" if export_code else ("database" if discord_id else "existing embed")
        await interaction.followup.send(
            f"✅ Ticket embed updated from **{source}**!\n"
            f"**Division:** {parsed.division or 'Unknown'}\n"
            f"**Community:** {parsed.community or 'Unknown'}\n"
            f"**Legendarity:** {parsed.legendarity}",
            ephemeral=True,
        )
        print(f"✅ /update_ticket: {interaction.user} updated #{interaction.channel.name} from {source}")





    @app_commands.command(
        name="update_stats",
        description="Update your stats in the database and refresh your ticket panel.",
    )
    @app_commands.describe(
        target_user="[Staff only] Mention (@User) or paste the User ID of the participant to update",
        crit="New Critical Damage % (e.g. 1989)",
        legendarity="New Legendarity value",
        perks="New Perks Level",
        hero_level="New Hero Level (1-100)",
        hero_item_level="New Hero Item Level (1-20)",
        card1_level="New level for Card 1 in deck",
        card2_level="New level for Card 2 in deck",
        card3_level="New level for Card 3 in deck",
        card4_level="New level for Card 4 in deck",
        card5_level="New level for Card 5 in deck",
    )
    async def update_stats(
        self,
        interaction: discord.Interaction,
        target_user: str = None,
        crit: int = None,
        legendarity: int = None,
        perks: int = None,
        hero_level: int = None,
        hero_item_level: int = None,
        card1_level: int = None,
        card2_level: int = None,
        card3_level: int = None,
        card4_level: int = None,
        card5_level: int = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild

        # If target_user is specified, enforce staff-only access and resolve the member
        if target_user is not None:
            if not _is_staff(interaction):
                await interaction.followup.send(
                    "❌ Only **Moderators** and **Administrators** can update another participant's stats.",
                    ephemeral=True,
                )
                return

            # Resolve from mention like <@123456> or bare ID like 123456
            import re as _re_id
            id_match = _re_id.search(r'\d{17,20}', target_user)
            if not id_match:
                await interaction.followup.send(
                    "❌ Could not parse a user from that input. "
                    "Please @mention the user or paste their Discord User ID (17-20 digit number).",
                    ephemeral=True,
                )
                return

            resolved_id = int(id_match.group())
            resolved_member = guild.get_member(resolved_id)
            if resolved_member is None:
                try:
                    resolved_member = await guild.fetch_member(resolved_id)
                except discord.NotFound:
                    await interaction.followup.send(
                        f"❌ No member with ID `{resolved_id}` found in this server.",
                        ephemeral=True,
                    )
                    return

            subject_id   = resolved_member.id
            subject_name = resolved_member.display_name
            acting_on_self = False
        else:
            # Participant updating their own stats
            subject_id   = interaction.user.id
            subject_name = interaction.user.display_name
            acting_on_self = True

        # Look up participant
        participant = await asyncio.to_thread(db.get_participant, subject_id, guild.id)
        if not participant:
            if acting_on_self:
                await interaction.followup.send(
                    "❌ You don't have a registration on record. "
                    "Please register through the registration channel first.",
                    ephemeral=True,
                )
            else:
                await interaction.followup.send(
                    f"❌ {target_user.mention} doesn't have a registration on record.",
                    ephemeral=True,
                )
            return

        # If nothing provided, show current values
        card_levels = [card1_level, card2_level, card3_level, card4_level, card5_level]
        anything_provided = any(v is not None for v in [
            crit, legendarity, perks, hero_level, hero_item_level, *card_levels
        ])
        if not anything_provided:
            old_cards = []
            for i in range(5):
                n = participant[11 + i * 2]
                l = participant[12 + i * 2]
                if n:
                    old_cards.append(f"{i+1}. {n} Lv {l}")
            subject_label = "Your" if acting_on_self else f"{subject_name}'s"
            await interaction.followup.send(
                f"ℹ️ **{subject_label} current stats:**\n"
                f"**Crit:** {participant[6]}%  |  **Legendarity:** {participant[33]}  |  "
                f"**Perks:** {participant[34]}  |  **Hero Level:** {participant[10]}\n"
                f"**Deck:** {', '.join(old_cards)}\n\n"
                f"Use `/update_stats` with any combination of parameters to update.",
                ephemeral=True,
            )
            return

        # Validate
        if crit is not None and crit < 0:
            await interaction.followup.send("❌ Crit must be a positive number.", ephemeral=True)
            return
        if legendarity is not None and legendarity < 0:
            await interaction.followup.send("❌ Legendarity must be a positive number.", ephemeral=True)
            return
        if perks is not None and perks < 0:
            await interaction.followup.send("❌ Perks must be a positive number.", ephemeral=True)
            return
        if hero_level is not None and not (1 <= hero_level <= 100):
            await interaction.followup.send("❌ Hero level must be between 1 and 100.", ephemeral=True)
            return
        if hero_item_level is not None and not (1 <= hero_item_level <= 20):
            await interaction.followup.send("❌ Hero item level must be between 1 and 20.", ephemeral=True)
            return

        # Build new values — keep existing if not provided
        new_crit            = crit            if crit            is not None else (participant[6]  or 0)
        new_legendarity     = legendarity     if legendarity     is not None else (participant[33] or 0)
        new_perks           = perks           if perks           is not None else (participant[34] or 0)
        new_hero_level      = hero_level      if hero_level      is not None else (participant[10] or 0)
        new_hero_item_level = hero_item_level if hero_item_level is not None else (participant[22] or 0)

        # Rebuild cards — apply any level overrides
        new_card_levels = [card1_level, card2_level, card3_level, card4_level, card5_level]
        cards = []
        card_changes = []
        for i in range(5):
            name  = participant[11 + i * 2]
            old_level = participant[12 + i * 2]
            if name:
                try: old_level_int = int(old_level)
                except: old_level_int = 0
                new_level = new_card_levels[i] if new_card_levels[i] is not None else old_level_int
                cards.append({"name": name, "level": new_level})
                if new_card_levels[i] is not None and new_card_levels[i] != old_level_int:
                    card_changes.append(f"**{name}:** Lv {old_level_int} → Lv {new_level}")

        # Update DB
        def _do_db_update():
            conn = db.get_connection()
            c = conn.cursor()
            # Build card level updates
            card_cols = []
            card_vals = []
            for i, card in enumerate(cards):
                card_cols.append(f"card{i+1}_level=?")
                card_vals.append(str(card["level"]))
            set_clause = (
                "crit_level=?, legendarity=?, perks_level=?, hero_level=?, heroic_item_level=?, "
                + ", ".join(card_cols)
            )
            vals = [new_crit, new_legendarity, new_perks, new_hero_level, new_hero_item_level] + card_vals
            vals += [subject_id, guild.id]
            c.execute(
                f"UPDATE participants SET {set_clause} WHERE user_id=? AND guild_id=?",
                vals
            )
            conn.commit()
            conn.close()

        await asyncio.to_thread(_do_db_update)

        # Recalculate strength
        try:
            metrics = await _calc_strength(
                {
                    "crit_level":         new_crit,
                    "legendarity":        new_legendarity,
                    "manual_legendarity": True,
                    "perks_level":        new_perks,
                    "cards":              cards,
                },
                guild.id,
            )
            new_division     = metrics.get("division")
            strength_display = await _format_strength(metrics)
        except Exception:
            new_division     = participant[7]
            strength_display = f"Division: {new_division}"

        # Update division in DB + swap roles if changed
        old_division = participant[7]
        if new_division and new_division != old_division:
            await asyncio.to_thread(
                db.update_participant_division, subject_id, guild.id, new_division
            )
            old_role = discord.utils.get(guild.roles, name=old_division)
            new_role = discord.utils.get(guild.roles, name=new_division)
            member   = guild.get_member(subject_id)
            if member:
                if old_role and old_role in member.roles:
                    try: await member.remove_roles(old_role)
                    except discord.Forbidden: pass
                if new_role:
                    try: await member.add_roles(new_role)
                    except discord.Forbidden: pass

        # Rebuild deck text for embed
        deck_text = "\n".join(
            f"{i+1}. {c['name']} - Lv {c['level']}" for i, c in enumerate(cards)
        )

        # Find and update the embed in their ticket channel
        embed_updated = False
        member_obj = guild.get_member(subject_id)
        subject_user_obj = guild.get_member(subject_id)
        for ch in guild.text_channels:
            overwrite = ch.overwrites_for(subject_user_obj) if subject_user_obj else ch.overwrites_for(interaction.user)
            has_access = overwrite.read_messages is True
            if not has_access and member_obj:
                perms_obj = ch.permissions_for(member_obj)
                if perms_obj.read_messages and ch.category and any(
                    kw in (ch.category.name or "").lower()
                    for kw in ("weight", "champion", "division", "registration", "pending")
                ):
                    has_access = True
            if not has_access:
                continue
            async for message in ch.history(limit=100):
                if message.author.id == guild.me.id and message.embeds:
                    title = message.embeds[0].title or ""
                    if "Approved" in title or "Registration" in title:
                        old_embed = message.embeds[0]
                        new_embed = discord.Embed(title=old_embed.title, color=old_embed.color)
                        for field in old_embed.fields:
                            nl = field.name.lower()
                            if ("crit" in nl and "damage" in nl) or ("base crit" in nl):
                                new_embed.add_field(name=field.name, value=f"{new_crit}%", inline=field.inline)
                            elif "legendarity" in nl:
                                new_embed.add_field(name=field.name, value=str(new_legendarity), inline=field.inline)
                            elif "perks" in nl:
                                new_embed.add_field(name=field.name, value=str(new_perks), inline=field.inline)
                            elif "hero" in nl and "item" not in nl and "level" not in nl:
                                new_embed.add_field(name=field.name, value=f"{participant[9]} (Lv {new_hero_level})", inline=field.inline)
                            elif "hero item" in nl or "heroic item" in nl:
                                hi_name = participant[21] or "None"
                                hi_val  = f"{hi_name} - Level {new_hero_item_level}" if hi_name and hi_name != "None" and new_hero_item_level else hi_name
                                new_embed.add_field(name=field.name, value=hi_val, inline=field.inline)
                            elif "deck" in nl:
                                new_embed.add_field(name=field.name, value=deck_text, inline=field.inline)
                            elif "calculated strength" in nl:
                                new_embed.add_field(name=field.name, value=strength_display, inline=field.inline)
                            elif "division" in nl and "calculated" not in nl:
                                new_embed.add_field(name=field.name, value=new_division or field.value, inline=field.inline)
                            else:
                                new_embed.add_field(name=field.name, value=field.value, inline=field.inline)
                        if acting_on_self:
                            footer_text = f"Stats updated by {interaction.user.display_name}"
                        else:
                            footer_text = f"Stats updated by {interaction.user.display_name} (staff) for {subject_name}"
                        if old_embed.footer:
                            footer_text += f" | {old_embed.footer.text}"
                        new_embed.set_footer(text=footer_text)
                        new_embed.timestamp = discord.utils.utcnow()
                        await message.edit(embed=new_embed)
                        embed_updated = True
                        # Add ✅ to channel name
                        try:
                            if not ch.name.startswith("✅"):
                                await ch.edit(name=f"✅-{ch.name}")
                        except (discord.Forbidden, Exception):
                            pass
                        break
            if embed_updated:
                break

        # Build response summary
        changes = []
        if crit is not None:
            changes.append(f"**Crit:** {participant[6]}% → {new_crit}%")
        if legendarity is not None:
            changes.append(f"**Legendarity:** {participant[33]} → {new_legendarity}")
        if perks is not None:
            changes.append(f"**Perks:** {participant[34]} → {new_perks}")
        if hero_level is not None:
            changes.append(f"**Hero Level:** {participant[10]} → {new_hero_level}")
        if hero_item_level is not None:
            changes.append(f"**Hero Item Level:** {participant[22] or 0} → {new_hero_item_level}")
        changes.extend(card_changes)
        if new_division and new_division != old_division:
            changes.append(f"**Division:** {old_division} → {new_division}")

        subject_label = "your" if acting_on_self else f"{subject_name}'s"
        ticket_msg = (
            f"\n\n📊 {subject_name}'s ticket panel refreshed."
            if embed_updated and not acting_on_self
            else ("\n\n📊 Ticket panel refreshed." if embed_updated else "\n\n⚠️ Could not find the ticket panel to update.")
        )

        await interaction.followup.send(
            f"✅ **Stats updated for {subject_label} profile!**\n" +
            "\n".join(changes) +
            ticket_msg,
            ephemeral=True,
        )
        print(f"✅ /update_stats: {interaction.user} updated {subject_name} ({subject_id}) — {', '.join(changes)}")






class ExportCodeCommands(commands.Cog):
    """Prefix commands for participants to get their own export code."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.command(name="exportcode", aliases=["export", "mycode", "getcode"])
    async def exportcode(self, ctx: commands.Context) -> None:
        """
        DM the participant their export code built from the database.
        Usage: !exportcode  (in any channel)
        """
        guild = ctx.guild
        if not guild:
            await ctx.send("❌ This command must be used in a server.", delete_after=10)
            return

        # Delete the trigger message to keep channels clean
        try:
            await ctx.message.delete()
        except (discord.Forbidden, discord.NotFound):
            pass

        # Look up the participant
        participant = await asyncio.to_thread(db.get_participant, ctx.author.id, guild.id)
        if not participant:
            try:
                await ctx.author.send(
                    "❌ You don't have a registration on record yet. "
                    "Please register through the registration channel first."
                )
            except discord.Forbidden:
                pass
            return

        # Rebuild export code from DB
        # Format: GameUsername,GameID,Crit,Legendarity,Perks,Timezone,Community,
        #         Hero,HeroLvl,HeroItem,HeroItemLvl,
        #         Card1,Card1Lvl,...,Card5,Card5Lvl
        game_username  = participant[4]  or ""
        game_id        = participant[5]  or ""
        crit           = participant[6]  or 0
        timezone       = participant[8]  or "UTC+00:00"
        community      = participant[3]  or ""
        hero           = participant[9]  or ""
        hero_level     = participant[10] or 0
        hero_item      = participant[21] if participant[21] and participant[21] != "None" else "None"
        hero_item_level = participant[22] if participant[22] else 0
        legendarity    = participant[33] or 0
        perks          = participant[34] or 0

        parts = [
            game_username, game_id,
            str(crit), str(legendarity), str(perks),
            timezone, community,
            hero, str(hero_level),
            hero_item, str(hero_item_level),
        ]
        for i in range(5):
            name  = participant[11 + i * 2] or ""
            level = participant[12 + i * 2] or 0
            parts.append(name)
            parts.append(str(level))

        export_code = ",".join(parts)

        # Build a nice embed to DM
        embed = discord.Embed(
            title="📤 Your Registration Export Code",
            description=(
                "Keep this safe! You can use it with **Advanced Registration** "
                "to re-register quickly in the future, or give it to a moderator "
                "to update your ticket."
            ),
            color=discord.Color.blue(),
        )
        embed.add_field(name="🎮 Game Username", value=game_username, inline=True)
        embed.add_field(name="📊 Division",      value=participant[7] or "Unknown", inline=True)
        embed.add_field(name="🏛️ Community",     value=community,     inline=True)
        embed.add_field(
            name="📋 Export Code",
            value=f"```{export_code}```",
            inline=False,
        )
        embed.add_field(
            name="📖 Format Guide",
            value=(
                "`GameName,GameID,Crit,Legendarity,Perks,Timezone,Community,"
                "Hero,HeroLvl,HeroItem,HeroItemLvl,"
                "Card1,Card1Lvl,...,Card5,Card5Lvl`"
            ),
            inline=False,
        )
        embed.set_footer(text=f"Requested from {guild.name} | Rush Royale Tournament Bot")
        embed.timestamp = discord.utils.utcnow()

        try:
            await ctx.author.send(embed=embed)
            # Confirm in channel briefly
            confirm = await ctx.send(
                f"✅ {ctx.author.mention} — your export code has been sent to your DMs!",
                delete_after=8,
            )
        except discord.Forbidden:
            # If DMs are closed, send ephemerally in the channel
            await ctx.send(
                f"{ctx.author.mention} — couldn't DM you (DMs may be closed).\n"
                f"Here's your code (only visible briefly):\n```{export_code}```",
                delete_after=30,
            )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ModTicketCog(bot))
    await bot.add_cog(ExportCodeCommands(bot))