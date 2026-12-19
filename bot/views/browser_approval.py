"""views/browser_approval.py - Handles approval of web/browser registrations"""

import discord
import re
import database as db


# ── Shared permission check ──────────────────────────────────────────────────

def is_staff(interaction: discord.Interaction) -> bool:
    """Return True if the user has Administrator permission OR the Moderator role."""
    if interaction.user.guild_permissions.administrator:
        return True
    return any(role.name == "Moderator" for role in interaction.user.roles)

async def deny_non_staff(interaction: discord.Interaction) -> bool:
    """
    Send an ephemeral error if the user is not staff and return True.
    Returns False if the user IS staff and the action can proceed.
    """
    if not is_staff(interaction):
        await interaction.response.send_message(
            "❌ Only **Moderators** and server **Administrators** can perform this action.",
            ephemeral=True
        )
        return True
    return False


# ============================================================================
# BrowserApprovalView
# ============================================================================

class BrowserApprovalView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="✅ Approve",
        style=discord.ButtonStyle.success,
        custom_id="browser_approve"
    )
    async def approve_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if await deny_non_staff(interaction):
            return

        await interaction.response.defer(ephemeral=True)

        try:
            if not interaction.message.embeds:
                await interaction.followup.send("❌ Could not find registration embed.", ephemeral=True)
                return

            embed  = interaction.message.embeds[0]
            fields = {f.name: f.value for f in embed.fields}

            print(f"🔍 Parsing browser registration embed with fields: {list(fields.keys())}")

            discord_id = _extract_discord_id(fields, embed)
            if not discord_id:
                await interaction.followup.send(
                    "❌ Could not extract Discord ID. Use `/manual_approve` instead.",
                    ephemeral=True
                )
                return

            # ── Parse all fields ─────────────────────────────────────────────
            game_username  = _get_field(fields, "Game Username", "🎮 Game Username")
            game_id        = _get_field(fields, "Game ID", "🆔 Game ID")
            community      = _get_field(fields, "Community", "🏛️ Community")
            timezone       = _get_field(fields, "Timezone", "🕐 Timezone")
            hero           = _get_field(fields, "Hero", "🦸 Hero")
            hero_item_raw  = _get_field(fields, "Hero Item", "⭐ Hero Item")
            hero_item, hero_item_level = _parse_hero_item(hero_item_raw)
            cards          = _parse_cards(_get_field(fields, "Deck (5 Cards)", "🃏 Deck (5 Cards)"))
            division       = _parse_division(_get_field(fields, "Calculated Strength", "📊 Calculated Strength"))

            crit_level      = _to_int(_parse_crit(_get_field(fields, "Critical Damage", "💥 Critical Damage")))
            legendarity     = _to_int(_get_field(fields, "Legendarity", "📈 Legendarity"))
            perks_level     = _to_int(_get_field(fields, "Perks Level", "🎯 Perks Level"))
            hero_level      = _to_int(_parse_hero_level(_get_field(fields, "Hero", "🦸 Hero")))
            hero_item_level = _to_int(hero_item_level)

            print(f"📦 Parsed: discord_id={discord_id}, game_username={game_username}, "
                  f"crit={crit_level}, legendarity={legendarity}, perks={perks_level}, "
                  f"hero_level={hero_level}, division={division}")

            if community:
                community = _strip_emoji_prefix(community)

            data = {
                "game_username":     game_username,
                "game_id":           game_id,
                "crit_level":        crit_level,
                "legendarity":       legendarity,
                "perks_level":       perks_level,
                "community":         community,
                "timezone":          timezone,
                "hero":              hero,
                "hero_level":        hero_level,
                "hero_item":         hero_item,
                "hero_item_level":   hero_item_level,
                "cards":             cards,
                "division":          division,
                "registration_type": "browser",
            }

            print(f"📦 Inserting participant {discord_id} with data: {data}")

            guild_id = interaction.guild.id
            success  = db.insert_participant(discord_id, guild_id, data)

            if not success:
                await interaction.followup.send(
                    "❌ Database insert failed. Participant may already be registered. "
                    "Use `/manual_approve` if the issue persists.",
                    ephemeral=True
                )
                return

            # ── Assign division role ─────────────────────────────────────────
            member = interaction.guild.get_member(discord_id)
            if member and division:
                division_role = discord.utils.get(interaction.guild.roles, name=division)
                if division_role:
                    try:
                        await member.add_roles(division_role)
                        print(f"✅ Assigned role '{division}' to {member.name}")
                    except discord.Forbidden:
                        print(f"⚠️ Missing permissions to assign role '{division}'")

            # ── Move ticket channel to division category & rename ─────────────
            if division:
                division_category = _find_division_category(interaction.guild, division)

                new_channel_name = _build_approved_channel_name(
                    interaction.guild, community, game_username
                )

                edit_kwargs = {}
                if division_category:
                    edit_kwargs['category'] = division_category
                if new_channel_name:
                    edit_kwargs['name'] = new_channel_name

                if edit_kwargs:
                    try:
                        await interaction.channel.edit(**edit_kwargs)
                        print(f"✅ Channel renamed to #{new_channel_name} and moved to "
                              f"{division_category.name if division_category else 'same category'}")
                    except discord.Forbidden:
                        print(f"⚠️ Could not rename/move ticket channel")
                    except Exception as e:
                        print(f"⚠️ Error renaming/moving ticket: {e}")

            # ── Community channel access ─────────────────────────────────────
            if member and community:
                comm_channel = _find_community_channel(interaction.guild, community)
                if comm_channel:
                    try:
                        await comm_channel.set_permissions(
                            member, read_messages=True, send_messages=True
                        )
                        print(f"✅ Granted access to #{comm_channel.name}")
                    except discord.Forbidden:
                        print(f"⚠️ Could not set permissions on #{comm_channel.name}")

            # ── DM the user ───────────────────────────────────────────────────
            if member:
                try:
                    dm_embed = discord.Embed(
                        title="✅ Registration Approved!",
                        description=f"Your registration for **{interaction.guild.name}** has been approved!",
                        color=discord.Color.green()
                    )
                    if division:
                        dm_embed.add_field(name="📊 Division",  value=division,  inline=True)
                    if community:
                        dm_embed.add_field(name="🏛️ Community", value=community, inline=True)
                    dm_embed.set_footer(text="Rush Royale Tournament Bot")
                    await member.send(embed=dm_embed)
                except discord.Forbidden:
                    print(f"⚠️ Could not DM user {discord_id}")

            # ── Update ticket embed ───────────────────────────────────────────
            approved_embed = embed.copy()
            approved_embed.title = "✅ Browser Registration - APPROVED"
            approved_embed.color = discord.Color.green()
            approved_embed.set_footer(
                text=f"Approved by {interaction.user.name} | {embed.footer.text if embed.footer else ''}"
            )

            for child in self.children:
                child.disabled = True
            await interaction.message.edit(embed=approved_embed, view=self)

            mention  = f"<@{discord_id}>"
            div_text = f" → **{division}**" if division else ""
            await interaction.channel.send(
                f"✅ {mention} has been **approved**{div_text}! Welcome to the tournament! 🎉"
            )

            await interaction.followup.send(
                f"✅ Participant approved!\n"
                f"**User:** <@{discord_id}>\n"
                f"**Division:** {division or 'Unknown'}\n"
                f"**Community:** {community or 'Unknown'}",
                ephemeral=True
            )

            print(f"✅ Browser registration approved: discord_id={discord_id}, division={division}")

        except Exception as e:
            print(f"❌ Error in approve_button: {e}")
            import traceback
            traceback.print_exc()
            try:
                await interaction.followup.send(
                    f"❌ Unexpected error during approval: `{e}`\n"
                    f"Use `/manual_approve` as a fallback.",
                    ephemeral=True
                )
            except Exception:
                pass

    @discord.ui.button(
        label="❌ Reject",
        style=discord.ButtonStyle.danger,
        custom_id="browser_reject"
    )
    async def reject_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if await deny_non_staff(interaction):
            return

        modal = RejectionReasonModal()
        await interaction.response.send_modal(modal)


# ============================================================================
# Rejection reason modal
# ============================================================================

class RejectionReasonModal(discord.ui.Modal, title="Reject Registration"):
    reason = discord.ui.TextInput(
        label="Reason for rejection",
        placeholder="e.g. Stats don't match screenshot, incomplete info…",
        required=False,
        style=discord.TextStyle.paragraph,
        max_length=500,
    )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        reason_text = self.reason.value.strip() or "No reason provided."

        discord_id = None
        if interaction.message.embeds:
            embed  = interaction.message.embeds[0]
            fields = {f.name: f.value for f in embed.fields}
            discord_id = _extract_discord_id(fields, embed)

        if discord_id:
            member = interaction.guild.get_member(discord_id)
            if member:
                try:
                    dm_embed = discord.Embed(
                        title="❌ Registration Rejected",
                        description=f"Your registration for **{interaction.guild.name}** was not approved.",
                        color=discord.Color.red()
                    )
                    dm_embed.add_field(name="Reason", value=reason_text, inline=False)
                    dm_embed.set_footer(text="Contact a moderator if you believe this is an error.")
                    await member.send(embed=dm_embed)
                except discord.Forbidden:
                    pass

        if interaction.message.embeds:
            rejected_embed = interaction.message.embeds[0].copy()
            rejected_embed.title = "❌ Browser Registration - REJECTED"
            rejected_embed.color = discord.Color.red()
            rejected_embed.set_footer(text=f"Rejected by {interaction.user.name}: {reason_text}")
            await interaction.message.edit(embed=rejected_embed, view=discord.ui.View())

        await interaction.channel.send(
            f"❌ Registration **rejected** by {interaction.user.mention}.\n"
            f"**Reason:** {reason_text}\n\n"
            f"This ticket will remain open for reference."
        )
        await interaction.followup.send("✅ Registration rejected.", ephemeral=True)


# ============================================================================
# DivisionOverrideBrowserView
# ============================================================================

class DivisionOverrideBrowserView(discord.ui.View):
    """Handles the division override dropdown — Administrator permission or Moderator role only."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.select(
        custom_id="division_override_browser",
        placeholder="Keep Current Division",
        options=[
            discord.SelectOption(label="Keep Current Division", value="none", default=True),
            discord.SelectOption(label="Lightweight",       value="Lightweight",       emoji="\U0001fab6"),
            discord.SelectOption(label="Cruiserweight",     value="Cruiserweight",     emoji="\u2696\ufe0f"),
            discord.SelectOption(label="Middleweight",      value="Middleweight",      emoji="\U0001f94a"),
            discord.SelectOption(label="Heavyweight",       value="Heavyweight",       emoji="\U0001f4aa"),
            discord.SelectOption(label="Super Heavyweight", value="Super Heavyweight", emoji="\U0001f3cb\ufe0f"),
            discord.SelectOption(label="Champion",          value="Champion",          emoji="\U0001f451"),
        ]
    )
    async def division_select(self, interaction: discord.Interaction, select: discord.ui.Select):
        if await deny_non_staff(interaction):
            return

        chosen = select.values[0]
        if chosen == "none":
            await interaction.response.send_message("✅ Division kept as-is.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        import re as _re
        messages = [msg async for msg in interaction.channel.history(limit=10)]
        for msg in messages:
            if msg.embeds and "Browser Registration" in msg.embeds[0].title:
                old_embed = msg.embeds[0]
                new_embed = old_embed.copy()
                for i, field in enumerate(new_embed.fields):
                    if "Calculated Strength" in field.name:
                        new_value = _re.sub(
                            r"Division:\s*[\w ]+",
                            f"Division: {chosen}",
                            field.value
                        )
                        new_embed.set_field_at(i, name=field.name, value=new_value, inline=field.inline)
                        break
                await msg.edit(embed=new_embed)
                break

        await interaction.followup.send(
            f"✅ Division overridden to **{chosen}**. This will apply when approved.",
            ephemeral=True
        )
        print(f"✅ Division override to {chosen} by {interaction.user.name}")


# ============================================================================
# Helper functions
# ============================================================================

def _get_field(fields: dict, *keys: str) -> str | None:
    for key in keys:
        if key in fields:
            return fields[key].strip()
        for field_name, field_value in fields.items():
            if key.lower() in field_name.lower():
                return field_value.strip()
    return None


def _extract_discord_id(fields: dict, embed: discord.Embed) -> int | None:
    if embed.footer and embed.footer.text:
        m = re.search(r'User ID[:\s]+(\d{17,20})', embed.footer.text)
        if m:
            return int(m.group(1))

    discord_user_value = _get_field(fields, "Discord User", "👤 Discord User")
    if discord_user_value:
        m = re.search(r'<@!?(\d{17,20})>', discord_user_value)
        if m:
            return int(m.group(1))
        m = re.search(r'(\d{17,20})', discord_user_value)
        if m:
            return int(m.group(1))

    return None


def _to_int(value) -> int | None:
    if value is None:
        return None
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return None


def _parse_crit(value: str | None) -> str | None:
    if not value:
        return None
    return value.replace('%', '').strip()


def _parse_hero_level(value: str | None) -> str | None:
    if not value:
        return None
    m = re.search(r'\(Lv\s*(\d+)\)', value, re.IGNORECASE)
    if m:
        return m.group(1)
    return None


def _parse_hero_item(value: str | None) -> tuple[str | None, str | None]:
    if not value or value.strip().lower() in ('none', 'n/a', '-'):
        return None, None
    m = re.search(r'^(.+?)\s*[-–]\s*(?:Level|Lv\.?)\s*(\d+)$', value.strip(), re.IGNORECASE)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    m = re.search(r'^(.+?)\s+[Ll]v\.?\s*(\d+)$', value.strip())
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return value.strip(), None


def _parse_cards(value: str | None) -> list[dict]:
    if not value:
        return []
    cards = []
    for line in value.splitlines():
        line = line.strip()
        if not line:
            continue
        line = re.sub(r'^\d+\.\s*', '', line)
        m = re.match(r'^(.+?)\s*[-–]\s*(?:Lv\.?|Level)\s*(\d+)$', line, re.IGNORECASE)
        if m:
            cards.append({"name": m.group(1).strip(), "level": int(m.group(2))})
        else:
            cards.append({"name": line, "level": None})
    return cards


def _parse_division(value: str | None) -> str | None:
    if not value:
        return None
    m = re.search(r'Division[:\s]+\*{0,2}([A-Za-z ]+?)\*{0,2}(?:\s|$)', value)
    if m:
        return m.group(1).strip()
    return None


def _strip_emoji_prefix(text: str) -> str:
    cleaned = re.sub(
        r'^[\U00010000-\U0010ffff\U00002600-\U000027BF\U0001F300-\U0001F9FF\s]+',
        '', text
    ).strip()
    return cleaned if cleaned else text


def _find_community_channel(guild: discord.Guild, community: str) -> discord.TextChannel | None:
    try:
        communities = db.get_communities(guild.id)
        for c in communities:
            if c['name'].lower() == community.lower():
                abbr = c['abbreviation'].lower()
                for channel in guild.text_channels:
                    if abbr in channel.name.lower():
                        return channel
    except Exception as e:
        print(f"⚠️ DB community lookup failed: {e}")

    community_lower = community.lower().replace(' ', '-')
    for channel in guild.text_channels:
        if community_lower in channel.name.lower():
            return channel
    return None


def _find_division_category(guild, division):
    import re as _re
    div_base = _re.sub(r'[^a-z]', '', division.lower())
    for category in guild.categories:
        cat_base = _re.sub(r'[^a-z]', '', category.name.lower())
        if div_base in cat_base or cat_base.startswith(div_base):
            return category
    return None


def _build_approved_channel_name(guild, community: str, game_username: str) -> str:
    import re as _re

    emoji = None
    abbr  = None

    try:
        communities = db.get_communities(guild.id)
        for c in communities:
            if c['name'].lower() == (community or '').lower():
                emoji = c.get('emoji') or None
                abbr  = c.get('abbreviation') or None
                break
    except Exception as e:
        print(f"⚠️ Community DB lookup failed: {e}")

    if not emoji:
        fallback_emojis = ["🔷","🔶","🟢","🟣","🟡","🟠","⚡","🌊","🔥","💎","⭐","🎯"]
        hash_val = sum(ord(c) for c in (community or ""))
        emoji = fallback_emojis[hash_val % len(fallback_emojis)]

    if not abbr:
        words = (community or "").split()
        abbr = ''.join(w[0].upper() for w in words[:3]) if len(words) > 1 else (community or "X")[:3].upper()

    clean_username = _re.sub(r'[^a-z0-9]', '', game_username.lower()) if game_username else 'unknown'
    return f"{emoji}-{abbr.lower()}-{clean_username}"[:100]


async def setup(bot):
    pass