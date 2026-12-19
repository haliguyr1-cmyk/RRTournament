"""cogs/community.py - Community management commands

Merged from:
  - community_commands.py  (community_add, community_remove, community_list,
                             community_update, community_set_emoji)
  - community_refresh_channels.py (community_refresh_channels)
"""

import asyncio
import re

import discord
from discord import app_commands
from discord.ext import commands

import database as db

RENAME_DELAY = 1.5  # seconds between channel rename API calls

class CommunityCommands(commands.Cog):
    """Admin commands for managing tournament communities"""
    
    def __init__(self, bot):
        self.bot = bot
    
    # ========================================================================
    # ADD COMMUNITY
    # ========================================================================
    
    @app_commands.command(
        name="community_add",
        description="Add a new community to the tournament (Admin only)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def community_add(
        self,
        interaction: discord.Interaction,
        name: str,
        abbreviation: str,
        emoji: str = "⭐"
    ):
        await interaction.response.defer(ephemeral=True)
        
        communities = db.get_communities(interaction.guild.id)
        if any(c['name'].lower() == name.lower() for c in communities):
            await interaction.followup.send(
                f"❌ Community **{name}** already exists!",
                ephemeral=True
            )
            return
        
        success = db.add_community(interaction.guild.id, name, abbreviation, emoji)
        
        if success:
            embed = discord.Embed(
                title="✅ Community Added",
                color=discord.Color.green()
            )
            embed.add_field(name="Name", value=name, inline=True)
            embed.add_field(name="Abbreviation", value=abbreviation, inline=True)
            embed.add_field(name="Emoji", value=emoji, inline=True)
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.followup.send(
                "❌ Failed to add community. Please try again.",
                ephemeral=True
            )
    
    # ========================================================================
    # REMOVE COMMUNITY
    # ========================================================================
    
    @app_commands.command(
        name="community_remove",
        description="Remove a community from the tournament (Admin only)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def community_remove(
        self,
        interaction: discord.Interaction,
        name: str
    ):
        await interaction.response.defer(ephemeral=True)
        
        participants = db.get_approved_participants(interaction.guild.id)
        community_members = [p for p in participants if p[3] == name]
        
        if community_members:
            await interaction.followup.send(
                f"⚠️ Cannot remove **{name}** - {len(community_members)} participant(s) are still registered!\n\n"
                f"Please reassign or remove these participants first.",
                ephemeral=True
            )
            return
        
        success = db.remove_community(interaction.guild.id, name)
        
        if success:
            embed = discord.Embed(
                title="✅ Community Removed",
                description=f"**{name}** has been removed from the community list.",
                color=discord.Color.orange()
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.followup.send(
                f"❌ Community **{name}** not found!",
                ephemeral=True
            )
    
    # ========================================================================
    # LIST COMMUNITIES - UPDATED with emoji change buttons
    # ========================================================================
    
    @app_commands.command(
        name="community_list",
        description="View all registered communities and manage their emojis (Admin only)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def community_list(self, interaction: discord.Interaction):
        """View all communities with participant counts and emoji change buttons"""
        await interaction.response.defer(ephemeral=True)
        
        communities = db.get_communities(interaction.guild.id)
        
        if not communities:
            await interaction.followup.send(
                "❌ No communities registered yet!\n\nAdd communities with `/community_add`",
                ephemeral=True
            )
            return
        
        # Get participant counts per community
        participants = db.get_approved_participants(interaction.guild.id)
        community_counts = {}
        for p in participants:
            comm = p[3]
            community_counts[comm] = community_counts.get(comm, 0) + 1
        
        embed = discord.Embed(
            title="🏛️ Tournament Communities",
            description=(
                f"**{len(communities)} communities registered**\n\n"
                "Use the dropdown below to change a community's emoji.\n"
                "The emoji appears on ticket channels and match displays."
            ),
            color=discord.Color.blue()
        )
        
        for comm in sorted(communities, key=lambda x: x['name']):
            count = community_counts.get(comm['name'], 0)
            embed.add_field(
                name=f"{comm['emoji']} {comm['name']}",
                value=f"**Abbr:** `{comm['abbreviation']}`\n**Members:** {count}",
                inline=True
            )
        
        embed.set_footer(text="Use /community_update to change name or abbreviation")
        
        view = CommunityEmojiManagerView(communities, interaction.guild.id)
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)
    
    # ========================================================================
    # UPDATE COMMUNITY
    # ========================================================================
    
    @app_commands.command(
        name="community_update",
        description="Update a community's name, abbreviation, or emoji (Admin only)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def community_update(
        self,
        interaction: discord.Interaction,
        current_name: str,
        new_name: str = None,
        abbreviation: str = None,
        emoji: str = None
    ):
        await interaction.response.defer(ephemeral=True)
        
        if not any([new_name, abbreviation, emoji]):
            await interaction.followup.send(
                "❌ Please provide at least one field to update!",
                ephemeral=True
            )
            return
        
        success = db.update_community(
            interaction.guild.id,
            current_name,
            new_name=new_name,
            abbreviation=abbreviation,
            emoji=emoji
        )
        
        if success:
            embed = discord.Embed(
                title="✅ Community Updated",
                color=discord.Color.green()
            )
            
            if new_name:
                embed.add_field(name="New Name", value=new_name, inline=False)
                db.update_participants_community(interaction.guild.id, current_name, new_name)
            if abbreviation:
                embed.add_field(name="New Abbreviation", value=abbreviation, inline=True)
            if emoji:
                embed.add_field(name="New Emoji", value=emoji, inline=True)
            
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.followup.send(
                f"❌ Community **{current_name}** not found!",
                ephemeral=True
            )
    
    # ========================================================================
    # SET COMMUNITY EMOJI - Dedicated quick command
    # ========================================================================
    
    @app_commands.command(
        name="community_set_emoji",
        description="Quickly set the emoji for a community (Admin only)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def community_set_emoji(
        self,
        interaction: discord.Interaction,
        community_name: str,
        emoji: str
    ):
        """
        Quickly update just the emoji for a community.
        The emoji shows on ticket channels and match displays.
        
        Example: /community_set_emoji community_name:Empires Gaming emoji:🦁
        """
        await interaction.response.defer(ephemeral=True)
        
        # Verify community exists
        communities = db.get_communities(interaction.guild.id)
        match = next((c for c in communities if c['name'].lower() == community_name.lower()), None)
        
        if not match:
            # Show available communities
            names = [c['name'] for c in communities]
            await interaction.followup.send(
                f"❌ Community **{community_name}** not found!\n\n"
                f"Available communities:\n" + "\n".join(f"• {n}" for n in names),
                ephemeral=True
            )
            return
        
        old_emoji = match['emoji']
        success = db.update_community(
            interaction.guild.id,
            match['name'],
            emoji=emoji
        )
        
        if success:
            embed = discord.Embed(
                title="✅ Community Emoji Updated",
                color=discord.Color.green()
            )
            embed.add_field(name="Community", value=match['name'], inline=True)
            embed.add_field(name="Old Emoji", value=old_emoji, inline=True)
            embed.add_field(name="New Emoji", value=emoji, inline=True)
            embed.add_field(
                name="Where this applies",
                value=(
                    "• Ticket channel names (new registrations)\n"
                    "• Match schedule displays\n"
                    "• Division overview embeds\n"
                    "• Bracket generation"
                ),
                inline=False
            )
            embed.set_footer(text="Existing channel names won't change, but new tickets will use the new emoji.")
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.followup.send(
                "❌ Failed to update emoji. Please try again.",
                ephemeral=True
            )


# ============================================================================
# COMMUNITY EMOJI MANAGER VIEW
# ============================================================================

class CommunityEmojiManagerView(discord.ui.View):
    """Interactive view to manage community emojis from /community_list"""
    
    def __init__(self, communities: list, guild_id: int):
        super().__init__(timeout=300)
        self.communities = communities
        self.guild_id = guild_id
        self.selected_community = None
        
        # Build the community selector dropdown
        options = [
            discord.SelectOption(
                label=c['name'],
                value=c['name'],
                emoji=c['emoji'],
                description=f"Currently: {c['emoji']} | Abbr: {c['abbreviation']}"
            )
            for c in sorted(communities, key=lambda x: x['name'])
        ]
        
        select = discord.ui.Select(
            placeholder="Select a community to change its emoji...",
            options=options,
            custom_id="community_emoji_select"
        )
        select.callback = self.community_selected
        self.add_item(select)
    
    async def community_selected(self, interaction: discord.Interaction):
        """Community was selected - show emoji input modal"""
        selected_name = interaction.data['values'][0]
        
        # Find current emoji
        comm = next((c for c in self.communities if c['name'] == selected_name), None)
        current_emoji = comm['emoji'] if comm else "⭐"
        
        # Show the emoji change modal
        modal = EmojiChangeModal(selected_name, current_emoji, self.guild_id)
        await interaction.response.send_modal(modal)


class EmojiChangeModal(discord.ui.Modal, title="Change Community Emoji"):
    """Modal for entering new emoji for a community"""
    
    new_emoji = discord.ui.TextInput(
        label="New Emoji",
        placeholder="Paste or type an emoji, e.g. 🦁 or 🌟",
        required=True,
        max_length=10,
        min_length=1
    )
    
    def __init__(self, community_name: str, current_emoji: str, guild_id: int):
        super().__init__()
        self.community_name = community_name
        self.current_emoji = current_emoji
        self.guild_id = guild_id
        # Show current emoji as placeholder hint
        self.new_emoji.placeholder = f"Current: {current_emoji} — enter new emoji"
    
    async def on_submit(self, interaction: discord.Interaction):
        try:
            await interaction.response.defer(ephemeral=True)
            
            new_emoji_value = self.new_emoji.value.strip()
            
            if not new_emoji_value:
                await interaction.followup.send(
                    "❌ Please enter a valid emoji!",
                    ephemeral=True
                )
                return
            
            success = db.update_community(
                self.guild_id,
                self.community_name,
                emoji=new_emoji_value
            )
            
            if success:
                embed = discord.Embed(
                    title="✅ Emoji Updated!",
                    color=discord.Color.green()
                )
                embed.add_field(name="Community", value=self.community_name, inline=True)
                embed.add_field(name="Before", value=self.current_emoji, inline=True)
                embed.add_field(name="After", value=new_emoji_value, inline=True)
                embed.add_field(
                    name="ℹ️ Note",
                    value=(
                        "New tickets will use this emoji in their channel name.\n"
                        "Existing ticket channels won't be renamed automatically.\n"
                        "Use `/community_list` to change another community's emoji."
                    ),
                    inline=False
                )
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.followup.send(
                    f"❌ Could not update **{self.community_name}**. Community may not exist.",
                    ephemeral=True
                )
        
        except Exception as e:
            print(f"❌ Error in EmojiChangeModal: {e}")
            import traceback
            traceback.print_exc()
            try:
                await interaction.followup.send(
                    f"❌ Error updating emoji: {str(e)}",
                    ephemeral=True
                )
            except:
                pass




class CommunityRefreshChannels(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(
        name="community_refresh_channels",
        description="Rename existing ticket channels to use the current community emoji (Admin only)"
    )
    @app_commands.describe(
        dry_run="Preview changes without actually renaming (default: True)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def community_refresh_channels(
        self,
        interaction: discord.Interaction,
        dry_run: bool = True
    ):
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild

        # ── 1. Load communities ──────────────────────────────────────────────
        communities = db.get_communities(guild.id)
        if not communities:
            await interaction.followup.send(
                "❌ No communities found in the database.",
                ephemeral=True
            )
            return

        # Build lookup: abbreviation (lower) → {name, emoji}
        abbr_map = {
            c["abbreviation"].lower(): c
            for c in communities
        }

        print(f"🔍 Community abbreviation map: { {k: v['emoji'] for k, v in abbr_map.items()} }")

        # ── 2. Find ticket channels ──────────────────────────────────────────
        ticket_channels = _find_ticket_channels(guild)
        print(f"🔍 Found {len(ticket_channels)} candidate ticket channels")

        if not ticket_channels:
            await interaction.followup.send(
                "⚠️ No ticket channels found. Make sure there is a category whose "
                "name contains **registration**, **pending**, or **ticket**.",
                ephemeral=True
            )
            return

        # ── 3. Work out what needs renaming ──────────────────────────────────
        to_rename   = []   # (channel, old_name, new_name)
        no_match    = []   # channels we couldn't map to a community
        already_ok  = []   # channels already correct

        for channel in ticket_channels:
            result = _compute_new_name(channel.name, abbr_map)

            if result is None:
                no_match.append(channel)
                continue

            new_name, community_info = result

            if new_name == channel.name:
                already_ok.append(channel)
            else:
                to_rename.append((channel, channel.name, new_name))

        # ── 4. Build preview embed ───────────────────────────────────────────
        mode_label = "🔍 DRY RUN — no changes made" if dry_run else "✏️ LIVE RUN — renaming channels"

        embed = discord.Embed(
            title=f"{'🔍' if dry_run else '✏️'} Community Channel Emoji Refresh",
            description=mode_label,
            color=discord.Color.orange() if dry_run else discord.Color.green()
        )

        if to_rename:
            rename_lines = "\n".join(
                f"`{old}` → `{new}`"
                for _, old, new in to_rename[:20]   # cap at 20 to avoid embed overflow
            )
            if len(to_rename) > 20:
                rename_lines += f"\n…and {len(to_rename) - 20} more"
            embed.add_field(
                name=f"{'Would rename' if dry_run else 'Renaming'} ({len(to_rename)})",
                value=rename_lines,
                inline=False
            )
        else:
            embed.add_field(
                name="Nothing to rename",
                value="All matched channels already have the correct emoji.",
                inline=False
            )

        if already_ok:
            embed.add_field(
                name=f"Already correct ({len(already_ok)})",
                value=", ".join(f"`{c.name}`" for c in already_ok[:10])
                      + (f" …+{len(already_ok)-10}" if len(already_ok) > 10 else ""),
                inline=False
            )

        if no_match:
            embed.add_field(
                name=f"Skipped — no community match ({len(no_match)})",
                value=", ".join(f"`{c.name}`" for c in no_match[:10])
                      + (f" …+{len(no_match)-10}" if len(no_match) > 10 else ""),
                inline=False
            )

        if dry_run and to_rename:
            embed.set_footer(
                text="Run /community_refresh_channels dry_run:False to apply these changes."
            )

        await interaction.followup.send(embed=embed, ephemeral=True)

        # ── 5. Perform renames if not a dry run ──────────────────────────────
        if dry_run or not to_rename:
            return

        renamed   = []
        failed    = []

        for channel, old_name, new_name in to_rename:
            try:
                await channel.edit(name=new_name, reason=f"Community emoji refresh by {interaction.user}")
                renamed.append((old_name, new_name))
                print(f"✅ Renamed #{old_name} → #{new_name}")
            except discord.Forbidden:
                failed.append(old_name)
                print(f"❌ No permission to rename #{old_name}")
            except discord.HTTPException as e:
                failed.append(old_name)
                print(f"❌ HTTPException renaming #{old_name}: {e}")

            await asyncio.sleep(RENAME_DELAY)

        # ── 6. Final summary ─────────────────────────────────────────────────
        summary = discord.Embed(
            title="✅ Channel Rename Complete",
            color=discord.Color.green() if not failed else discord.Color.orange()
        )
        summary.add_field(
            name=f"Renamed ({len(renamed)})",
            value=(
                "\n".join(f"`{o}` → `{n}`" for o, n in renamed[:20])
                + (f"\n…+{len(renamed)-20} more" if len(renamed) > 20 else "")
            ) if renamed else "None",
            inline=False
        )
        if failed:
            summary.add_field(
                name=f"Failed ({len(failed)})",
                value="\n".join(f"`{n}`" for n in failed),
                inline=False
            )
            summary.set_footer(text="Failed renames usually mean missing Manage Channels permission.")

        await interaction.followup.send(embed=summary, ephemeral=True)


# ============================================================================
# Helpers
# ============================================================================

def _find_ticket_channels(guild: discord.Guild) -> list[discord.TextChannel]:
    """
    Return all text channels that live inside a 'registration / pending / ticket'
    category, falling back to any channel whose name starts with an emoji or
    matches the expected ticket name pattern.
    """
    ticket_keywords = ("registration", "pending", "ticket", "web-")
    channels = []

    for category in guild.categories:
        if any(kw in category.name.lower() for kw in ticket_keywords):
            channels.extend(category.text_channels)

    # If no category matched, fall back to channels whose names look like tickets
    if not channels:
        pattern = re.compile(r'^[\w]+-[\w]+-', re.UNICODE)
        for channel in guild.text_channels:
            if pattern.match(channel.name):
                channels.append(channel)

    return channels


def _compute_new_name(
    channel_name: str,
    abbr_map: dict
) -> tuple[str, dict] | None:
    """
    Given a channel name and the abbreviation→community map, return
    (new_channel_name, community_info) or None if no community matches.

    Expected channel name formats:
      {emoji}-{ABBR}-{username}      e.g.  🦁-EG-DragonSlayer
      {ABBR}-{username}              e.g.  EG-DragonSlayer   (no emoji yet)
      web-{username}                 e.g.  web-DragonSlayer  (browser reg, no community)

    The function tries to detect the abbreviation in position 0 or 1 (after
    stripping a leading emoji segment) and replaces/prepends the correct emoji.
    """
    # Normalise: lowercase, split on '-'
    parts = channel_name.split('-')
    if len(parts) < 2:
        return None

    # ── Case A: first segment is an emoji (non-alphanumeric) ──────────────
    # e.g.  ["🦁", "EG", "DragonSlayer"]
    first = parts[0].strip()
    rest  = parts[1:]

    if not first.isascii() or not first.isalnum():
        # First part looks like an emoji — check if second part is an abbreviation
        if rest and rest[0].lower() in abbr_map:
            abbr  = rest[0].lower()
            comm  = abbr_map[abbr]
            new_emoji = comm["emoji"]
            new_parts = [new_emoji, rest[0]] + rest[1:]
            new_name  = "-".join(new_parts)
            return new_name, comm

    # ── Case B: first segment is the abbreviation (no emoji prefix yet) ───
    # e.g.  ["EG", "DragonSlayer"]
    if first.lower() in abbr_map:
        comm      = abbr_map[first.lower()]
        new_emoji = comm["emoji"]
        new_name  = "-".join([new_emoji, first] + rest)
        return new_name, comm

    # ── Case C: check all parts for an abbreviation match ─────────────────
    for i, part in enumerate(parts):
        if part.lower() in abbr_map:
            comm      = abbr_map[part.lower()]
            new_emoji = comm["emoji"]
            # Rebuild: drop any leading emoji segment, put new emoji first
            non_emoji_parts = [p for p in parts if p.isascii() and p]
            new_name = "-".join([new_emoji] + non_emoji_parts)
            return new_name, comm

    return None




async def setup(bot: commands.Bot):
    await bot.add_cog(CommunityCommands(bot))
    await bot.add_cog(CommunityRefreshChannels(bot))
