"""cogs/setup.py - Server setup and configuration commands"""
"""Server setup and configuration commands"""

import discord
from discord.ext import commands
from discord import app_commands
import database as db

class SetupCommands(commands.Cog):
    """Server setup and configuration commands"""
    
    def __init__(self, bot):
        self.bot = bot
    
    @app_commands.command(
        name="setup_channels",
        description="Configure tournament channels (Admin only)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def setup_channels(
        self,
        interaction: discord.Interaction,
        register_channel: discord.TextChannel = None,
        results_channel: discord.TextChannel = None
    ):
        """Setup basic tournament channels"""
        await interaction.response.defer(ephemeral=True)
        
        if register_channel:
            db.update_server_setting(
                interaction.guild.id,
                'register_now_channel',
                register_channel.id
            )
        
        if results_channel:
            db.update_server_setting(
                interaction.guild.id,
                'results_channel',
                results_channel.id
            )
        
        embed = discord.Embed(
            title="✅ Channels Configured",
            color=discord.Color.green()
        )
        
        if register_channel:
            embed.add_field(
                name="Registration Channel",
                value=register_channel.mention,
                inline=False
            )
        
        if results_channel:
            embed.add_field(
                name="Results Channel",
                value=results_channel.mention,
                inline=False
            )
        
        embed.add_field(
            name="Next Steps",
            value=(
                "1. Use `/setup_registration` to post registration panel\n"
                "2. Use `/tournament_dashboard` to post the dashboard\n"
                "3. Use `/tournament_new` to create a tournament"
            ),
            inline=False
        )
        
        await interaction.followup.send(embed=embed, ephemeral=True)
    
    @app_commands.command(
        name="setup_division_categories",
        description="Set up division categories and channels (Admin only)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def setup_division_categories(
        self,
        interaction: discord.Interaction
    ):
        """Create division categories and channels"""
        await interaction.response.defer(ephemeral=True)
        
        divisions = [
            "Lightweight",
            "Cruiserweight",
            "Middleweight",
            "Heavyweight",
            "Super Heavyweight",
            "Champion"
        ]
        
        created_categories = []
        
        for division in divisions:
            # Check if category already exists
            existing_category = None
            for category in interaction.guild.categories:
                if division.lower() in category.name.lower():
                    existing_category = category
                    break
            
            if existing_category:
                created_categories.append(f"✅ {division}: Already exists")
                continue
            
            try:
                # Create category
                category = await interaction.guild.create_category(
                    name=f"{division}-0-24",
                    reason="Tournament division setup"
                )
                
                # Create text channel
                await category.create_text_channel(
                    name=f"{division.lower()}-general",
                    reason="Tournament division channel"
                )
                
                # Create voice channel
                await category.create_voice_channel(
                    name=f"{division} Voice",
                    reason="Tournament division voice"
                )
                
                created_categories.append(f"✅ {division}: Created")
                
            except Exception as e:
                created_categories.append(f"❌ {division}: {str(e)}")
        
        embed = discord.Embed(
            title="🏗️ Division Setup Complete",
            description="\n".join(created_categories),
            color=discord.Color.blue()
        )
        
        embed.add_field(
            name="📝 Note",
            value="Channel counts will update automatically as participants are approved.",
            inline=False
        )
        
        await interaction.followup.send(embed=embed, ephemeral=True)
    
    @app_commands.command(
        name="setup_roles",
        description="Create tournament roles (Admin only)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def setup_roles(self, interaction: discord.Interaction):
        """Create all necessary tournament roles"""
        await interaction.response.defer(ephemeral=True)
        
        roles_to_create = {
            "Participant": discord.Color.green(),
            "Spectator": discord.Color.orange(),
            "Judge": discord.Color.purple(),
            "Lightweight": discord.Color.lighter_grey(),
            "Cruiserweight": discord.Color.light_grey(),
            "Middleweight": discord.Color.dark_grey(),
            "Heavyweight": discord.Color.darker_grey(),
            "Super Heavyweight": discord.Color.dark_gold(),
            "Champion": discord.Color.gold()
        }
        
        created = []
        skipped = []
        
        for role_name, color in roles_to_create.items():
            existing_role = discord.utils.get(interaction.guild.roles, name=role_name)
            
            if existing_role:
                skipped.append(role_name)
                continue
            
            try:
                await interaction.guild.create_role(
                    name=role_name,
                    color=color,
                    mentionable=True,
                    reason="Tournament setup"
                )
                created.append(role_name)
            except Exception as e:
                print(f"Error creating role {role_name}: {e}")
        
        embed = discord.Embed(
            title="✅ Role Setup Complete",
            color=discord.Color.green()
        )
        
        if created:
            embed.add_field(
                name="Created Roles",
                value="\n".join([f"• {r}" for r in created]),
                inline=False
            )
        
        if skipped:
            embed.add_field(
                name="Already Exists",
                value="\n".join([f"• {r}" for r in skipped]),
                inline=False
            )
        
        await interaction.followup.send(embed=embed, ephemeral=True)
    
    @app_commands.command(
        name="view_settings",
        description="View current server settings (Admin only)"
    )
    @app_commands.checks.has_permissions(administrator=True)
    async def view_settings(self, interaction: discord.Interaction):
        """View current tournament settings"""
        await interaction.response.defer(ephemeral=True)
        
        settings = db.get_server_settings(interaction.guild.id)
        tournament_state = db.get_tournament_state(interaction.guild.id)
        
        embed = discord.Embed(
            title="⚙️ Server Settings",
            color=discord.Color.blue()
        )
        
        # Channels
        if settings:
            reg_channel = interaction.guild.get_channel(settings[1]) if settings[1] else None
            results_channel = interaction.guild.get_channel(settings[2]) if settings[2] else None
            
            channels_text = ""
            if reg_channel:
                channels_text += f"• Registration: {reg_channel.mention}\n"
            if results_channel:
                channels_text += f"• Results: {results_channel.mention}\n"
            
            if channels_text:
                embed.add_field(name="📺 Channels", value=channels_text, inline=False)
        
        # Tournament state
        if tournament_state:
            tournament_text = f"**Active:** {'Yes' if tournament_state[1] else 'No'}\n"
            if tournament_state[1]:
                tournament_text += f"**Name:** {tournament_state[2]}\n"
                tournament_text += f"**Date:** {tournament_state[3]}\n"
                
                if len(tournament_state) > 4:
                    mode = tournament_state[4]
                    mode_display = "Community vs Community" if mode == "community_vs_community" else "Free For All"
                    tournament_text += f"**Mode:** {mode_display}\n"
                    
                    if mode == "community_vs_community" and len(tournament_state) > 6:
                        tournament_text += f"**Communities:** {tournament_state[5]} vs {tournament_state[6]}\n"
            
            embed.add_field(name="🏆 Tournament", value=tournament_text, inline=False)
        
        # Matchmaking weights
        weights = db.get_mm_weights(interaction.guild.id)
        embed.add_field(
            name="⚖️ Matchmaking Weights",
            value=f"• Crit: {weights['crit']:.0%}\n• Legendarity: {weights['legendarity']:.0%}\n• Perks: {weights['perks']:.0%}",
            inline=False
        )
        
        # Division thresholds
        thresholds = db.get_division_thresholds(interaction.guild.id)
        threshold_text = ""
        for div, (min_val, max_val) in thresholds.items():
            threshold_text += f"• **{div}**: {min_val}-{max_val}\n"
        
        embed.add_field(name="🏅 Division Thresholds", value=threshold_text, inline=False)
        
        # Participant count
        participants = db.get_approved_participants(interaction.guild.id)
        embed.add_field(
            name="👥 Participants",
            value=f"{len(participants)} approved",
            inline=False
        )
        
        await interaction.followup.send(embed=embed, ephemeral=True)

async def setup(bot):
    await bot.add_cog(SetupCommands(bot))