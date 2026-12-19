"""approval_views.py - All views persistent and stateless for reboot safety"""

import re
import discord
from discord.ui import View, Select, select, button, Button
import asyncio
import database as db
from utils import (
    add_role_to_member,
    update_division_channel_count,
    remove_role_from_member,
    get_community_abbreviation,
    get_community_emoji,
    calculate_participant_strength,
    format_strength_display
)

# ── Shared permission check ──────────────────────────────────────────────────

def is_staff(interaction: discord.Interaction) -> bool:
    if interaction.user.guild_permissions.administrator:
        return True
    return any(role.name == "Moderator" for role in interaction.user.roles)

async def deny_non_staff(interaction: discord.Interaction) -> bool:
    if not is_staff(interaction):
        await interaction.response.send_message(
            "❌ Only **Moderators** and server **Administrators** can perform this action.",
            ephemeral=True
        )
        return True
    return False


# ── Embed parsing helpers ────────────────────────────────────────────────────

def _get_field(fields: dict, *keys: str):
    for key in keys:
        if key in fields:
            return fields[key].strip()
        for field_name, field_value in fields.items():
            if key.lower() in field_name.lower():
                return field_value.strip()
    return None

def _to_int(value):
    if value is None:
        return 0
    try:
        return int(str(value).replace('%', '').strip())
    except (ValueError, TypeError):
        return 0

def _parse_cards(value):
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
            cards.append({"name": line, "level": 1})
    return cards

def _parse_hero_item(value):
    if not value or value.strip().lower() in ('none', 'n/a', '-'):
        return None, None
    m = re.search(r'^(.+?)\s*\(Lv\s*(\d+)\)$', value.strip(), re.IGNORECASE)
    if m:
        return m.group(1).strip(), int(m.group(2))
    return value.strip(), None

def _extract_user_id(embed: discord.Embed):
    if embed.footer and embed.footer.text:
        m = re.search(r'User ID[:\s]+(\d{17,20})', embed.footer.text)
        if m:
            return int(m.group(1))
    return None

def _parse_data_from_embed(embed: discord.Embed):
    """Reconstruct the registration data dict from the approval embed fields.
    Uses case-insensitive substring matching so emoji variants never break lookups.
    """
    import re as _re

    def _fuzzy(keyword: str) -> str | None:
        """Find a field value by keyword anywhere in the field name (case-insensitive)."""
        kw = keyword.lower()
        for f in embed.fields:
            if kw in f.name.lower():
                return f.value.strip() if f.value else None
        return None

    hero_raw      = _fuzzy("hero item") is not None and None or _fuzzy("hero")  # hero before hero item
    # Get hero and hero item separately
    hero_val      = None
    hero_item_val = None
    for f in embed.fields:
        nl = f.name.lower()
        if "hero item" in nl or "heroic item" in nl:
            hero_item_val = f.value.strip() if f.value else None
        elif "hero" in nl and "level" not in nl and "item" not in nl:
            hero_val = f.value.strip() if f.value else None

    hero_item, hero_item_level = _parse_hero_item(hero_item_val)

    crit_raw     = _fuzzy("base crit") or _fuzzy("critical damage") or _fuzzy("crit")
    division_raw = _fuzzy("calculated division") or _fuzzy("division")

    # Strip % from crit
    if crit_raw:
        crit_raw = crit_raw.replace("%", "").strip()

    return {
        "game_username":   _fuzzy("game username") or "",
        "game_id":         _fuzzy("game id") or "",
        "community":       _fuzzy("community") or "",
        "timezone":        _fuzzy("timezone") or "",
        "hero":            hero_val or "",
        "hero_level":      _to_int(_fuzzy("hero level")),
        "hero_item":       hero_item,
        "hero_item_level": hero_item_level,
        "crit_level":      _to_int(crit_raw),
        "legendarity":     _to_int(_fuzzy("legendarity")),
        "perks_level":     _to_int(_fuzzy("perks")),
        "cards":           _parse_cards(_fuzzy("deck")),
        "division":        (division_raw or "").strip("*").strip(),
    }


# ============================================================================
# ExportSettingsView
# ============================================================================

class ExportSettingsView(View):
    def __init__(self):
        super().__init__(timeout=None)

    @button(label="Export My Settings", style=discord.ButtonStyle.primary, emoji="📤", custom_id="export_settings_persistent")
    async def export_button(self, interaction: discord.Interaction, button: Button):
        try:
            participant = db.get_participant(interaction.user.id, interaction.guild.id)
            if not participant:
                await interaction.response.send_message("❌ Could not find your registration data!", ephemeral=True)
                return

            parts = [
                str(participant[4]), str(participant[5]), str(participant[6]),
                str(participant[33] if len(participant) > 33 else 0),
                str(participant[34] if len(participant) > 34 else 0),
                str(participant[8]), str(participant[3]), str(participant[9]),
                str(participant[10]),
                str(participant[21] if len(participant) > 21 and participant[21] else 'None'),
                str(participant[22] if len(participant) > 22 and participant[22] else 0)
            ]
            for i in range(5):
                ni = 11 + (i * 2); li = 12 + (i * 2)
                parts.append(str(participant[ni]) if len(participant) > ni and participant[ni] else "")
                parts.append(str(participant[li]) if len(participant) > li and participant[li] else "1")

            export_string = ','.join(parts)
            embed = discord.Embed(
                title="📤 Your Registration Settings",
                description="Copy the code below to quickly register next time!",
                color=discord.Color.blue()
            )
            embed.add_field(
                name="How to Use",
                value="1. Copy the code below\n2. Click 'Register as Participant'\n3. Select 'Advanced Registration'\n4. Paste your code\n\n**You can edit any value in the string before pasting!**",
                inline=False
            )
            embed.add_field(name="Export Code", value=f"```{export_string}```", inline=False)
            embed.add_field(
                name="Format",
                value="GameName,GameID,Crit%,Legendarity,Perks,Timezone,Community,Hero,HeroLvl,HeroItem,HeroItemLvl,Card1,Card1Lvl,...Card5,Card5Lvl",
                inline=False
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
        except Exception as e:
            print(f"❌ Error exporting settings: {e}")
            import traceback; traceback.print_exc()
            await interaction.response.send_message("❌ Failed to export settings. Please try again.", ephemeral=True)


# ============================================================================
# ConfirmationView
# ============================================================================

class ConfirmationView(View):
    @button(label="Confirm & Submit", style=discord.ButtonStyle.green)
    async def confirm_button(self, interaction: discord.Interaction, button: Button):
        await self.create_approval_ticket(interaction, interaction)
        self.stop()

    @button(label="Cancel & Start Over", style=discord.ButtonStyle.red)
    async def cancel_button(self, interaction: discord.Interaction, button: Button):
        from views.registration import registration_data
        if interaction.user.id in registration_data:
            del registration_data[interaction.user.id]
        try:
            await interaction.message.delete()
        except:
            pass
        await interaction.response.send_message(
            "Registration cancelled. Click the registration button to start over.",
            ephemeral=True, delete_after=5
        )
        self.stop()

    async def create_approval_ticket(self, interaction: discord.Interaction, original_interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        from views.registration import registration_data
        settings = db.get_server_settings(interaction.guild.id)
        if not settings or not settings[1]:
            await interaction.followup.send("Registration channel not set up.", ephemeral=True)
            return

        data         = registration_data[interaction.user.id]
        member       = interaction.guild.get_member(interaction.user.id)
        display_name = member.display_name if member else interaction.user.name

        metrics          = calculate_participant_strength(data, interaction.guild.id)
        data['division'] = metrics['division']
        community_abbrev = get_community_abbreviation(data['community'])

        registration_category = None
        for category in interaction.guild.categories:
            if "registration" in category.name.lower() or "pending" in category.name.lower():
                registration_category = category
                break

        if not registration_category:
            await interaction.followup.send(
                "❌ No registration category found! Please create a category with 'Registration' or 'Pending' in the name.",
                ephemeral=True
            )
            return

        channel_name = f"part-{community_abbrev}-{display_name}".lower()
        overwrites = {
            interaction.guild.default_role: discord.PermissionOverwrite(read_messages=False),
            interaction.user:               discord.PermissionOverwrite(read_messages=True, send_messages=True),
            interaction.guild.me:           discord.PermissionOverwrite(read_messages=True, send_messages=True)
        }

        mod_role = discord.utils.get(interaction.guild.roles, name="Moderator")
        if mod_role:
            overwrites[mod_role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)

        for role in interaction.guild.roles:
            if role.permissions.administrator and role not in overwrites:
                overwrites[role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)

        ticket_channel = await registration_category.create_text_channel(name=channel_name, overwrites=overwrites)

        embed = discord.Embed(title="🎮 Participant Registration Request", color=discord.Color.green())
        embed.add_field(name="👤 Discord User",         value=f"{interaction.user.mention} ({display_name})", inline=False)
        embed.add_field(name="🏛️ Community",            value=data['community'],                              inline=True)
        embed.add_field(name="🎮 Game Username",        value=data['game_username'],                          inline=True)
        embed.add_field(name="\u200b",                  value="\u200b",                                       inline=True)
        embed.add_field(name="🆔 Game ID",              value=data['game_id'],                                inline=True)
        embed.add_field(name="🕐 Timezone",             value=data.get('timezone', 'Not set'),                inline=True)
        embed.add_field(name="\u200b",                  value="\u200b",                                       inline=True)
        embed.add_field(name="💥 Base Critical Damage", value=f"{data['crit_level']}%",                       inline=True)

        if metrics['pantheon_cards']:
            pantheon_text = "\n".join([f"{c['name']} (+{int(c['bonus']*100)}%)" for c in metrics['pantheon_cards']])
            embed.add_field(name="🔮 Pantheon Bonuses", value=pantheon_text,                  inline=True)
            embed.add_field(name="💥 Adjusted Crit",    value=f"{metrics['adjusted_crit']}%", inline=True)
        else:
            embed.add_field(name="\u200b", value="\u200b", inline=True)
            embed.add_field(name="\u200b", value="\u200b", inline=True)

        embed.add_field(name="📈 Legendarity",          value=str(metrics['legendarity']),       inline=True)
        embed.add_field(name="⚡ Perks Level",          value=str(data['perks_level']),           inline=True)
        embed.add_field(name="\u200b",                  value="\u200b",                           inline=True)
        embed.add_field(name="💪 Total Strength",       value=f"**{metrics['total_strength']}**", inline=True)
        embed.add_field(name="🏆 Calculated Division",  value=f"**{metrics['division']}**",       inline=True)
        embed.add_field(name="\u200b",                  value="\u200b",                           inline=True)
        embed.add_field(name="🦸 Hero",                 value=data['hero'],                       inline=True)
        embed.add_field(name="📊 Hero Level",           value=str(data['hero_level']),            inline=True)

        if data.get('hero_item'):
            hi = data['hero_item'] + (f" (Lv {data['hero_item_level']})" if data.get('hero_item_level') else "")
            embed.add_field(name="🗡️ Hero Item", value=hi, inline=True)
        else:
            embed.add_field(name="🗡️ Hero Item", value="None", inline=True)

        cards_text = "\n".join([f"{i+1}. {c['name']} - Lv {c['level']}" for i, c in enumerate(data['cards'])])
        embed.add_field(name="🃏 Deck (5 Cards)", value=cards_text, inline=False)
        embed.set_footer(text=f"User ID: {interaction.user.id}")

        view = ParticipantApprovalView()
        await ticket_channel.send(f"{interaction.user.mention}", embed=embed, view=view)
        await ticket_channel.send("📤 **Your Registration Settings:**", view=ExportSettingsView())

        if mod_role:
            await ticket_channel.send(f"New participant registration to review! {mod_role.mention}")

        try:
            await interaction.delete_original_response()
        except:
            pass

        await interaction.followup.send(
            f"✅ Registration complete! Check your ticket: {ticket_channel.mention}\n_This message will disappear in 10 seconds..._",
            ephemeral=True, delete_after=10
        )

        from views.registration import registration_data
        if interaction.user.id in registration_data:
            del registration_data[interaction.user.id]


# ============================================================================
# PersistentDivisionView
# ============================================================================

class PersistentDivisionView(View):
    def __init__(self):
        super().__init__(timeout=None)

    @select(
        placeholder="Select new division",
        custom_id="division_switch_persistent",
        options=[
            discord.SelectOption(label="Lightweight",       value="Lightweight",       emoji="🪶"),
            discord.SelectOption(label="Cruiserweight",     value="Cruiserweight",     emoji="⚓"),
            discord.SelectOption(label="Middleweight",      value="Middleweight",      emoji="🥊"),
            discord.SelectOption(label="Heavyweight",       value="Heavyweight",       emoji="🏋️"),
            discord.SelectOption(label="Super Heavyweight", value="Super Heavyweight", emoji="💪"),
            discord.SelectOption(label="Champion",          value="Champion",          emoji="👑"),
        ]
    )
    async def division_select(self, interaction: discord.Interaction, select: Select):
        if await deny_non_staff(interaction):
            return

        try:
            await interaction.response.defer(ephemeral=True)

            if not interaction.message or not interaction.message.embeds:
                await interaction.followup.send("❌ Could not find participant information!", ephemeral=True)
                return

            embed          = interaction.message.embeds[0]
            footer_text    = embed.footer.text if embed.footer else ""
            participant_id = None
            if "User ID:" in footer_text:
                try:
                    participant_id = int(footer_text.split("User ID:")[1].split("|")[0].strip())
                except Exception as e:
                    print(f"❌ Error extracting ID: {e}")

            if not participant_id:
                await interaction.followup.send("❌ Could not find participant user ID in embed footer!", ephemeral=True)
                return

            participant = db.get_participant(participant_id, interaction.guild.id)
            if not participant:
                # Participant not in DB — update division directly from embed
                new_division = select.values[0]
                member = interaction.guild.get_member(participant_id)
                if member:
                    await add_role_to_member(member, new_division)
                    # Try to update embed
                    new_embed = embed.copy()
                    for i, field in enumerate(new_embed.fields):
                        if "division" in field.name.lower():
                            new_embed.set_field_at(i, name=field.name, value=f"**{new_division}**", inline=field.inline)
                            break
                    await interaction.message.edit(embed=new_embed)
                    await interaction.followup.send(f"✅ Role updated to **{new_division}** (participant not in DB — role only).", ephemeral=True)
                else:
                    await interaction.followup.send("❌ Participant not found in database or server. Use `/manual_approve` to re-approve.", ephemeral=True)
                return

            old_division = participant[7]
            new_division = select.values[0]

            if new_division == old_division:
                await interaction.followup.send("⚠️ Select a different division!", ephemeral=True)
                return

            member = interaction.guild.get_member(participant_id)
            if not member:
                await interaction.followup.send("❌ Member not found!", ephemeral=True)
                return

            db.update_participant_division(participant_id, interaction.guild.id, new_division)
            await remove_role_from_member(member, old_division)
            await add_role_to_member(member, new_division)
            await update_division_channel_count(interaction.guild, old_division)
            await update_division_channel_count(interaction.guild, new_division)

            new_division_category = None
            for category in interaction.guild.categories:
                if new_division.lower() in category.name.lower() or new_division.lower().replace(" ", "") in category.name.lower():
                    new_division_category = category
                    break

            if new_division_category and isinstance(interaction.channel, discord.TextChannel):
                try:
                    await interaction.channel.edit(category=new_division_category)
                    success_embed = discord.Embed(
                        title="✅ Division Changed",
                        description=f"{member.mention} moved from **{old_division}** to **{new_division}**!",
                        color=discord.Color.blue()
                    )
                    success_embed.add_field(name="Old Division",  value=old_division,               inline=True)
                    success_embed.add_field(name="New Division",  value=new_division,               inline=True)
                    success_embed.add_field(name="New Category",  value=new_division_category.name, inline=False)
                    success_embed.add_field(name="Roles Updated", value=f"✅ Removed {old_division} role\n✅ Added {new_division} role", inline=False)
                    await interaction.channel.send(embed=success_embed)
                    await interaction.followup.send(f"✅ Successfully moved {member.mention} to **{new_division}**!", ephemeral=True)
                except Exception as e:
                    print(f"❌ Error moving channel: {e}")
                    await interaction.followup.send(f"✅ Division updated to **{new_division}** but could not move channel.", ephemeral=True)
            else:
                await interaction.followup.send(
                    f"✅ Updated {member.mention}'s division to **{new_division}**!\n⚠️ Category not found. Please move channel manually.",
                    ephemeral=True
                )

        except Exception as e:
            print(f"❌ CRITICAL ERROR in division_select: {e}")
            import traceback; traceback.print_exc()
            try:
                await interaction.followup.send(f"❌ An error occurred: {str(e)}", ephemeral=True)
            except:
                pass


# ============================================================================
# ParticipantApprovalView — PERSISTENT, fully stateless
# Reads all data from the embed at click time, no stored instance variables.
# ============================================================================

class ParticipantApprovalView(View):
    def __init__(self):
        super().__init__(timeout=None)

    @select(
        placeholder="Override Division (optional)",
        custom_id="participant_division_override_persistent",
        options=[
            discord.SelectOption(label="Keep Current Division", value="none", default=True),
            discord.SelectOption(label="Lightweight",       value="Lightweight"),
            discord.SelectOption(label="Cruiserweight",     value="Cruiserweight"),
            discord.SelectOption(label="Middleweight",      value="Middleweight"),
            discord.SelectOption(label="Heavyweight",       value="Heavyweight"),
            discord.SelectOption(label="Super Heavyweight", value="Super Heavyweight"),
            discord.SelectOption(label="Champion",          value="Champion")
        ]
    )
    async def division_override(self, interaction: discord.Interaction, select: Select):
        if await deny_non_staff(interaction):
            return
        if select.values[0] == "none":
            await interaction.response.send_message("No override applied.", ephemeral=True)
            return

        new_division = select.values[0]
        embed = interaction.message.embeds[0]
        new_embed = embed.copy()
        for i, field in enumerate(new_embed.fields):
            if "Calculated Division" in field.name or ("Division" in field.name and "Calculated" in field.name):
                new_embed.set_field_at(i, name=field.name, value=f"**{new_division}**", inline=field.inline)
                break
        await interaction.message.edit(embed=new_embed)
        await interaction.response.send_message(f"✅ Division overridden to **{new_division}**", ephemeral=True)

    @button(label="Approve", style=discord.ButtonStyle.green, custom_id="participant_approve_persistent", row=1)
    async def approve_button(self, interaction: discord.Interaction, button: Button):
        if await deny_non_staff(interaction):
            return
        await self._process_approval(interaction)

    @button(label="Deny", style=discord.ButtonStyle.red, custom_id="participant_deny_persistent", row=1)
    async def deny_button(self, interaction: discord.Interaction, button: Button):
        if await deny_non_staff(interaction):
            return
        await self._process_denial(interaction)

    async def _process_approval(self, interaction: discord.Interaction):
        await interaction.response.defer()

        if not interaction.message or not interaction.message.embeds:
            await interaction.followup.send("❌ Could not find registration embed.", ephemeral=True)
            return

        embed   = interaction.message.embeds[0]
        user_id = _extract_user_id(embed)
        if not user_id:
            await interaction.followup.send("❌ Could not extract user ID from embed.", ephemeral=True)
            return

        data             = _parse_data_from_embed(embed)
        data['username'] = interaction.user.name

        db.insert_participant(user_id, interaction.guild.id, data)

        member = interaction.guild.get_member(user_id)
        if member:
            await add_role_to_member(member, "Participant")
            await add_role_to_member(member, data['division'])
            await add_role_to_member(member, data['community'])
            await update_division_channel_count(interaction.guild, data['division'])

        division          = data['division']
        division_category = None
        for category in interaction.guild.categories:
            if division.lower() in category.name.lower() or division.lower().replace(" ", "") in category.name.lower():
                division_category = category
                break

        ticket_channel = interaction.channel

        if division_category and ticket_channel:
            try:
                community_abbrev = get_community_abbreviation(data['community'])
                community_emoji  = get_community_emoji(data['community'])
                display_name     = member.display_name if member else "unknown"
                new_channel_name = f"{community_emoji}-{community_abbrev}-{display_name}".lower()

                await ticket_channel.edit(name=new_channel_name, category=division_category)

                async for message in ticket_channel.history(limit=50):
                    if message.author.id == interaction.client.user.id:
                        if message.embeds or "New participant registration" in message.content:
                            try:
                                await message.delete()
                            except:
                                pass

                metrics = calculate_participant_strength(data, interaction.guild.id)

                clone_embed = discord.Embed(title="🎮 Participant Registration (APPROVED)", color=discord.Color.green())
                clone_embed.add_field(name="👤 Discord User",   value=f"{member.mention} ({display_name})" if member else str(user_id), inline=False)
                clone_embed.add_field(name="🏛️ Community",      value=data['community'],                  inline=True)
                clone_embed.add_field(name="🎮 Game Username",  value=data['game_username'],              inline=True)
                clone_embed.add_field(name="\u200b",            value="\u200b",                           inline=True)
                clone_embed.add_field(name="🆔 Game ID",        value=data['game_id'],                    inline=True)
                clone_embed.add_field(name="🕐 Timezone",       value=data.get('timezone', 'Not set'),    inline=True)
                clone_embed.add_field(name="\u200b",            value="\u200b",                           inline=True)
                clone_embed.add_field(name="💥 Base Crit",      value=f"{data['crit_level']}%",           inline=True)
                clone_embed.add_field(name="💥 Adjusted Crit",  value=f"{metrics['adjusted_crit']}%",     inline=True)
                clone_embed.add_field(name="📈 Legendarity",    value=str(metrics['legendarity']),        inline=True)
                clone_embed.add_field(name="⚡ Perks",          value=str(data['perks_level']),           inline=True)
                clone_embed.add_field(name="💪 Total Strength", value=f"**{metrics['total_strength']}**", inline=True)
                clone_embed.add_field(name="🏆 Division",       value=f"**{data['division']}**",          inline=True)
                clone_embed.add_field(name="🦸 Hero",           value=data['hero'],                       inline=True)
                clone_embed.add_field(name="📊 Hero Level",     value=str(data['hero_level']),            inline=True)

                if data.get('hero_item'):
                    hi = data['hero_item'] + (f" (Lv {data['hero_item_level']})" if data.get('hero_item_level') else "")
                    clone_embed.add_field(name="🗡️ Hero Item", value=hi, inline=True)
                else:
                    clone_embed.add_field(name="🗡️ Hero Item", value="None", inline=True)

                cards_text = "\n".join([f"{i+1}. {c['name']} - Lv {c['level']}" for i, c in enumerate(data['cards'])])
                clone_embed.add_field(name="🃏 Deck (5 Cards)", value=cards_text, inline=False)
                clone_embed.set_footer(text=f"User ID: {user_id} | Approved by: {interaction.user.name}")

                approval_embed = discord.Embed(
                    title="✅ Registration Approved",
                    description=f"<@{user_id}> has been approved for **{data['division']}**!",
                    color=discord.Color.green()
                )
                approval_embed.add_field(name="Status",   value="Participant role assigned",                    inline=False)
                approval_embed.add_field(name="Division", value=f"Moved to {division_category.name}",           inline=False)
                approval_embed.add_field(name="Strength", value=f"Total Strength: {metrics['total_strength']}", inline=False)

                await ticket_channel.send(embed=approval_embed)
                await ticket_channel.send(f"<@{user_id}>", embed=clone_embed, view=PersistentDivisionView())
                await ticket_channel.send("📤 **Export Your Settings:**", view=ExportSettingsView())
                await interaction.followup.send(
                    f"✅ Approved! <@{user_id}> added to **{data['division']}** division.\n"
                    f"Channel moved to {division_category.name}\n"
                    f"Total Strength: {metrics['total_strength']}"
                )

            except Exception as e:
                print(f"❌ Error in approval: {e}")
                import traceback; traceback.print_exc()
                await interaction.followup.send(
                    f"✅ Approved! <@{user_id}> added to **{data['division']}** division.\n"
                    f"⚠️ Could not move channel automatically: {e}"
                )
        else:
            await interaction.followup.send(
                f"✅ Approved! <@{user_id}> added to **{data['division']}** division.\n"
                f"⚠️ Division category not found. Please move channel manually."
            )

    async def _process_denial(self, interaction: discord.Interaction):
        await interaction.response.defer()

        embed   = interaction.message.embeds[0] if interaction.message and interaction.message.embeds else None
        user_id = _extract_user_id(embed) if embed else None

        try:
            await interaction.channel.edit(name=f"denied-{interaction.channel.name}"[:100])
        except:
            pass

        try:
            await interaction.channel.send(embed=discord.Embed(
                title="❌ Registration Denied",
                description="Your registration has been denied. Please contact an administrator for more information.",
                color=discord.Color.red()
            ))
        except:
            pass

        mention = f"<@{user_id}>" if user_id else "user"
        await interaction.followup.send(f"❌ Denied registration for {mention}.")


# ============================================================================
# OverrideConfirmView  (kept for backward compat)
# ============================================================================

class OverrideConfirmView(View):
    def __init__(self, parent_view, action: str):
        super().__init__(timeout=60)
        self.parent_view = parent_view
        self.action      = action

    @button(label="Yes, Override", style=discord.ButtonStyle.danger)
    async def confirm_override(self, interaction: discord.Interaction, button: Button):
        if await deny_non_staff(interaction):
            return
        if self.action == "approve":
            await self.parent_view._process_approval(interaction)
        else:
            await self.parent_view._process_denial(interaction)
        self.stop()

    @button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel_override(self, interaction: discord.Interaction, button: Button):
        await interaction.response.send_message("Cancelled.", ephemeral=True)
        self.stop()


# ============================================================================
# SpectatorApprovalView — NOW PERSISTENT & STATELESS
# Reads user_id from embed footer at click time instead of storing it.
# ============================================================================

class SpectatorApprovalView(View):
    def __init__(self):
        super().__init__(timeout=None)

    @button(label="Approve", style=discord.ButtonStyle.green, custom_id="spectator_approve_persistent")
    async def approve_button(self, interaction: discord.Interaction, button: Button):
        if await deny_non_staff(interaction):
            return
        await interaction.response.defer()

        # Read user_id from embed footer — stateless pattern
        user_id = None
        if interaction.message and interaction.message.embeds:
            user_id = _extract_user_id(interaction.message.embeds[0])

        if not user_id:
            await interaction.followup.send("❌ Could not find user ID in embed footer.", ephemeral=True)
            return

        member = interaction.guild.get_member(user_id)
        if not member:
            await interaction.followup.send("❌ Member not found in server!", ephemeral=True)
            return

        spectator_role = (
            discord.utils.get(interaction.guild.roles, name="Spectator")
            or await interaction.guild.create_role(name="Spectator", color=discord.Color.orange(), mentionable=True)
        )
        await member.add_roles(spectator_role)

        try:
            await member.send(f"✅ Your Spectator registration has been approved in **{interaction.guild.name}**!")
        except:
            pass

        await interaction.followup.send(f"✅ Approved {member.mention} as Spectator!")

        for item in self.children:
            item.disabled = True
        await interaction.message.edit(view=self)

        await interaction.channel.send("✅ Approved! This channel will be deleted in 10 seconds...")
        await asyncio.sleep(10)
        await interaction.channel.delete(reason="Spectator approved")

    @button(label="Deny", style=discord.ButtonStyle.red, custom_id="spectator_deny_persistent")
    async def deny_button(self, interaction: discord.Interaction, button: Button):
        if await deny_non_staff(interaction):
            return
        await interaction.response.defer()

        user_id = None
        if interaction.message and interaction.message.embeds:
            user_id = _extract_user_id(interaction.message.embeds[0])

        member = interaction.guild.get_member(user_id) if user_id else None

        try:
            if member:
                await member.send(
                    f"❌ Your Spectator registration was denied in **{interaction.guild.name}**.\n"
                    f"Please contact an administrator for more information."
                )
        except:
            pass

        await interaction.followup.send(f"❌ Denied spectator registration for {member.mention if member else 'user'}.")

        for item in self.children:
            item.disabled = True
        await interaction.message.edit(view=self)

        await interaction.channel.send("❌ Denied. This channel will be deleted in 10 seconds...")
        await asyncio.sleep(10)
        await interaction.channel.delete(reason="Spectator denied")


# ============================================================================
# JudgeApprovalView — NOW PERSISTENT & STATELESS
# Reads user_id from embed footer at click time instead of storing it.
# ============================================================================

class JudgeApprovalView(View):
    def __init__(self):
        super().__init__(timeout=None)

    @button(label="Approve", style=discord.ButtonStyle.green, custom_id="judge_approve_persistent")
    async def approve_button(self, interaction: discord.Interaction, button: Button):
        if await deny_non_staff(interaction):
            return
        await interaction.response.defer()

        user_id = None
        if interaction.message and interaction.message.embeds:
            user_id = _extract_user_id(interaction.message.embeds[0])

        if not user_id:
            await interaction.followup.send("❌ Could not find user ID in embed footer.", ephemeral=True)
            return

        member = interaction.guild.get_member(user_id)
        if not member:
            await interaction.followup.send("❌ Member not found in server!", ephemeral=True)
            return

        judge_role = (
            discord.utils.get(interaction.guild.roles, name="Judge")
            or await interaction.guild.create_role(name="Judge", color=discord.Color.purple(), mentionable=True)
        )
        await member.add_roles(judge_role)

        try:
            await member.send(
                f"✅ Your Judge application has been approved in **{interaction.guild.name}**!\n"
                f"You can now help moderate tournament matches."
            )
        except:
            pass

        await interaction.followup.send(f"✅ Approved {member.mention} as Judge!")

        for item in self.children:
            item.disabled = True
        await interaction.message.edit(view=self)

        await interaction.channel.send("✅ Approved! This channel will be deleted in 10 seconds...")
        await asyncio.sleep(10)
        await interaction.channel.delete(reason="Judge approved")

    @button(label="Deny", style=discord.ButtonStyle.red, custom_id="judge_deny_persistent")
    async def deny_button(self, interaction: discord.Interaction, button: Button):
        if await deny_non_staff(interaction):
            return
        await interaction.response.defer()

        user_id = None
        if interaction.message and interaction.message.embeds:
            user_id = _extract_user_id(interaction.message.embeds[0])

        member = interaction.guild.get_member(user_id) if user_id else None

        try:
            if member:
                await member.send(
                    f"❌ Your Judge application was denied in **{interaction.guild.name}**.\n"
                    f"Please contact an administrator for more information."
                )
        except:
            pass

        await interaction.followup.send(f"❌ Denied judge application for {member.mention if member else 'user'}.")

        for item in self.children:
            item.disabled = True
        await interaction.message.edit(view=self)

        await interaction.channel.send("❌ Denied. This channel will be deleted in 10 seconds...")
        await asyncio.sleep(10)
        await interaction.channel.delete(reason="Judge denied")