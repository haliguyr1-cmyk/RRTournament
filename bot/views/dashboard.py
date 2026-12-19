"""views/dashboard.py - Tournament dashboard view and page handlers"""
"""Interactive dashboard views for tournament information - Updated with strength displays"""

import discord
from discord.ui import View, Select, select, Button, button
import database as db
from datetime import datetime
from typing import Optional

class TournamentDashboardView(View):
    """Main dashboard view with division buttons and tabs"""
    def __init__(self):
        super().__init__(timeout=None)
    
    @button(label="📢 Announcements", style=discord.ButtonStyle.primary, custom_id="dash_announcements", row=0)
    async def announcements_button(self, interaction: discord.Interaction, button: Button):
        """Show tournament announcements"""
        await show_announcements(interaction)
    
    @button(label="📝 Register", style=discord.ButtonStyle.success, custom_id="dash_register", row=0)
    async def register_button(self, interaction: discord.Interaction, button: Button):
        """Show registration info"""
        await show_registration_info(interaction)
    
    @button(label="🏆 Results", style=discord.ButtonStyle.primary, custom_id="dash_results", row=0)
    async def results_button(self, interaction: discord.Interaction, button: Button):
        """Show tournament results"""
        await show_results(interaction)
    
    @select(
        placeholder="🎯 Select Division",
        custom_id="dash_division_select",
        options=[
            discord.SelectOption(label="Lightweight", value="Lightweight", emoji="🪶"),
            discord.SelectOption(label="Cruiserweight", value="Cruiserweight", emoji="⚓"),
            discord.SelectOption(label="Middleweight", value="Middleweight", emoji="🥊"),
            discord.SelectOption(label="Heavyweight", value="Heavyweight", emoji="🏋️"),
            discord.SelectOption(label="Super Heavyweight", value="Super Heavyweight", emoji="💪"),
            discord.SelectOption(label="Champion", value="Champion", emoji="👑"),
        ],
        row=1
    )
    async def division_select(self, interaction: discord.Interaction, select: Select):
        """Show division page"""
        division = select.values[0]
        await show_division_page(interaction, division)


async def show_announcements(interaction: discord.Interaction):
    """Display tournament announcements with strength system info"""
    tournament_state = db.get_tournament_state(interaction.guild.id)
    
    embed = discord.Embed(
        title="📢 Tournament Announcements",
        color=discord.Color.blue()
    )
    
    if tournament_state and tournament_state[1]:  # tournament_active
        tournament_name = tournament_state[2]
        tournament_weekend = tournament_state[3]
        tournament_mode = tournament_state[4] if len(tournament_state) > 4 else "free_for_all"
        
        mode_display = "Community vs Community" if tournament_mode == "community_vs_community" else "Free For All"
        
        embed.add_field(
            name="🏆 Active Tournament",
            value=f"**{tournament_name}**\n📅 {tournament_weekend}\n**Mode:** {mode_display}",
            inline=False
        )
        
        if tournament_mode == "community_vs_community" and len(tournament_state) > 6:
            community1 = tournament_state[5]
            community2 = tournament_state[6]
            embed.add_field(
                name="⚔️ Matchup",
                value=f"**{community1}** vs **{community2}**",
                inline=False
            )
        
        # Count total participants
        participants = db.get_approved_participants(interaction.guild.id)
        total_participants = len(participants)
        
        # Count by division with strength ranges
        division_counts = {}
        division_strengths = {}
        for p in participants:
            div = p[7]
            strength = p[36] if len(p) > 36 else 0
            
            if div not in division_counts:
                division_counts[div] = 0
                division_strengths[div] = []
            
            division_counts[div] += 1
            division_strengths[div].append(strength)
        
        division_text = ""
        for div in sorted(division_counts.keys()):
            count = division_counts[div]
            strengths = division_strengths[div]
            avg_str = sum(strengths) / len(strengths) if strengths else 0
            division_text += f"**{div}**: {count} players (avg: {int(avg_str)})\n"
        
        embed.add_field(
            name=f"👥 Total Participants: {total_participants}",
            value=division_text if division_text else "No participants yet",
            inline=False
        )
        
        # Show matchmaking weights
        weights = db.get_mm_weights(interaction.guild.id)
        embed.add_field(
            name="⚖️ Strength Formula",
            value=f"Crit: {weights['crit']:.0%} | Legendarity: {weights['legendarity']:.0%} | Perks: {weights['perks']:.0%}",
            inline=False
        )
        
        # Count matches
        conn = db.get_connection()
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM matches WHERE guild_id = ?", (interaction.guild.id,))
        total_matches = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM matches WHERE guild_id = ? AND completed = 1", (interaction.guild.id,))
        completed_matches = c.fetchone()[0]
        conn.close()
        
        embed.add_field(
            name="⚔️ Match Progress",
            value=f"{completed_matches}/{total_matches} matches complete",
            inline=False
        )
        
        embed.set_footer(text="Use the dropdown to view division details!")
    else:
        embed.description = "No active tournament at this time.\n\nCheck back later or contact administrators for tournament schedules."
        embed.add_field(
            name="🔔 Want to be notified?",
            value="Make sure you have the Participant role to receive tournament announcements!",
            inline=False
        )
    
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def show_registration_info(interaction: discord.Interaction):
    """Display registration information with strength system"""
    embed = discord.Embed(
        title="📝 Tournament Registration",
        description="Join the competition!",
        color=discord.Color.green()
    )
    
    settings = db.get_server_settings(interaction.guild.id)
    if settings and settings[1]:
        register_channel = interaction.guild.get_channel(settings[1])
        if register_channel:
            embed.add_field(
                name="📍 Registration Channel",
                value=f"Head to {register_channel.mention} to register!",
                inline=False
            )
    
    embed.add_field(
        name="💪 New Strength-Based System",
        value="Your division is determined by **Total Strength**, calculated from:\n"
              "• Critical Damage (with Pantheon bonuses)\n"
              "• Legendarity (legendary card levels)\n"
              "• Perks Level",
        inline=False
    )
    
    # Get current weights
    weights = db.get_mm_weights(interaction.guild.id)
    embed.add_field(
        name="⚖️ Current Formula",
        value=f"**Total Strength** = (Adjusted Crit × {weights['crit']:.0%}) + "
              f"(Legendarity × {weights['legendarity']:.0%}) + "
              f"(Perks × {weights['perks']:.0%})",
        inline=False
    )
    
    # Show division thresholds
    thresholds = db.get_division_thresholds(interaction.guild.id)
    threshold_text = ""
    for div, (min_val, max_val) in thresholds.items():
        threshold_text += f"**{div}**: {min_val}-{max_val}\n"
    
    embed.add_field(
        name="🏅 Division Thresholds (Total Strength)",
        value=threshold_text,
        inline=False
    )
    
    embed.add_field(
        name="ℹ️ How to Register",
        value=(
            "1. Go to the registration channel\n"
            "2. Click 'Register as Participant'\n"
            "3. Choose Normal or Advanced registration\n"
            "4. Fill in your details (including Perks Level!)\n"
            "5. System calculates your strength\n"
            "6. Wait for approval!"
        ),
        inline=False
    )
    
    embed.set_footer(text="💡 Save your export code after approval for quick re-registration!")
    
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def show_division_page(interaction: discord.Interaction, division: str):
    """Display division-specific information with strength data"""
    await interaction.response.defer(ephemeral=True)
    
    # Get participants
    participants = db.get_approved_participants(interaction.guild.id, division)
    
    # Get matches
    matches = db.get_matches_by_division(interaction.guild.id, division)
    
    embed = discord.Embed(
        title=f"🎯 {division} Division",
        color=discord.Color.gold()
    )
    
    # Participants section - sorted by total strength
    if participants:
        # Already sorted by total_strength DESC from database
        
        # Group by community
        community_groups = {}
        for p in participants:
            community = p[3]
            if community not in community_groups:
                community_groups[community] = []
            community_groups[community].append(p)
        
        participant_text = ""
        for community in sorted(community_groups.keys()):
            from utils import get_community_emoji
            emoji = get_community_emoji(community)
            participant_text += f"\n**{emoji} {community}**\n"
            for p in community_groups[community]:
                game_username = p[4]
                total_strength = p[36] if len(p) > 36 else 0
                participant_text += f"• {game_username} (Strength: {total_strength})\n"
        
        if participant_text:
            # Split if too long
            if len(participant_text) > 1024:
                parts = participant_text.split('\n')
                chunk = ""
                chunk_num = 1
                for part in parts:
                    if len(chunk + part) > 1000:
                        embed.add_field(
                            name=f"👥 Participants ({chunk_num})",
                            value=chunk,
                            inline=False
                        )
                        chunk = part + "\n"
                        chunk_num += 1
                    else:
                        chunk += part + "\n"
                if chunk:
                    embed.add_field(
                        name=f"👥 Participants ({chunk_num})",
                        value=chunk,
                        inline=False
                    )
            else:
                embed.add_field(
                    name=f"👥 Participants ({len(participants)})",
                    value=participant_text,
                    inline=False
                )
        
        # Show strength statistics
        strengths = [p[36] if len(p) > 36 else 0 for p in participants]
        if strengths:
            avg_strength = sum(strengths) / len(strengths)
            min_strength = min(strengths)
            max_strength = max(strengths)
            
            embed.add_field(
                name="📊 Strength Stats",
                value=f"Average: {int(avg_strength)}\nRange: {min_strength} - {max_strength}",
                inline=False
            )
    else:
        embed.add_field(
            name="👥 Participants",
            value="No participants in this division yet.",
            inline=False
        )
    
    # Schedule section
    if matches:
        upcoming_matches = [m for m in matches if not m[6]]  # not completed
        
        if upcoming_matches:
            schedule_text = ""
            for match in upcoming_matches[:10]:  # Show max 10
                match_id, p1_id, p2_id, sched, winner_id, round_num, completed, p1_name, p2_name = match
                
                try:
                    dt = datetime.fromisoformat(sched)
                    time_str = dt.strftime("%b %d, %I:%M %p UTC")
                except:
                    time_str = "TBD"
                
                schedule_text += f"**Match #{match_id}** (R{round_num}): {p1_name} vs {p2_name}\n⏰ {time_str}\n\n"
            
            if len(schedule_text) > 1024:
                schedule_text = schedule_text[:1020] + "..."
            
            embed.add_field(
                name="📅 Upcoming Matches",
                value=schedule_text if schedule_text else "No upcoming matches",
                inline=False
            )
        else:
            embed.add_field(
                name="📅 Schedule",
                value="All matches completed or no matches scheduled yet.",
                inline=False
            )
        
        # Recent results
        completed_matches = [m for m in matches if m[6]]  # completed
        if completed_matches:
            results_text = ""
            for match in completed_matches[-5:]:  # Show last 5
                match_id, p1_id, p2_id, sched, winner_id, round_num, completed, p1_name, p2_name = match
                
                winner_name = p1_name if winner_id == p1_id else p2_name
                loser_name = p2_name if winner_id == p1_id else p1_name
                
                results_text += f"**R{round_num}**: ✅ {winner_name} defeated {loser_name}\n"
            
            embed.add_field(
                name="📊 Recent Results",
                value=results_text,
                inline=False
            )
    else:
        embed.add_field(
            name="📅 Schedule",
            value="No matches scheduled yet.",
            inline=False
        )
    
    embed.set_footer(text=f"Total Players: {len(participants)} | Total Matches: {len(matches)}")
    
    await interaction.followup.send(embed=embed, ephemeral=True)


async def show_results(interaction: discord.Interaction):
    """Display tournament results - 1st, 2nd, 3rd for each division"""
    await interaction.response.defer(ephemeral=True)
    
    embed = discord.Embed(
        title="🏆 Tournament Results",
        description="Final standings by division",
        color=discord.Color.gold()
    )
    
    divisions = ["Lightweight", "Cruiserweight", "Middleweight", "Heavyweight", "Super Heavyweight", "Champion"]
    
    found_results = False
    
    for division in divisions:
        matches = db.get_matches_by_division(interaction.guild.id, division)
        
        if not matches:
            continue
        
        # Find the finals (highest round number)
        max_round = max(m[5] for m in matches)
        finals = [m for m in matches if m[5] == max_round and m[6]]  # completed finals
        
        if not finals:
            continue
        
        found_results = True
        
        # Get final match
        final_match = finals[0]
        match_id, p1_id, p2_id, sched, winner_id, round_num, completed, p1_name, p2_name = final_match
        
        # 1st place
        first_place = p1_name if winner_id == p1_id else p2_name
        first_id = p1_id if winner_id == p1_id else p2_id
        
        # 2nd place
        second_place = p2_name if winner_id == p1_id else p1_name
        second_id = p2_id if winner_id == p1_id else p1_id
        
        # 3rd place - find semifinal losers
        semi_finals = [m for m in matches if m[5] == max_round - 1 and m[6]]
        third_place_list = []
        
        for semi in semi_finals:
            _, sf_p1, sf_p2, _, sf_winner, _, _, sf_p1_name, sf_p2_name = semi
            loser_id = sf_p2 if sf_winner == sf_p1 else sf_p1
            loser_name = sf_p2_name if sf_winner == sf_p1 else sf_p1_name
            
            if loser_id not in [p1_id, p2_id]:
                third_place_list.append((loser_name, loser_id))
        
        # Get participant info for medal display with strength
        participants = db.get_approved_participants(interaction.guild.id, division)
        
        def get_participant_info(name, user_id):
            for p in participants:
                if p[0] == user_id:  # Match by user_id
                    strength = p[36] if len(p) > 36 else 0
                    return f"{name} (Strength: {strength})"
            return name
        
        results_text = f"🥇 **1st Place**: {get_participant_info(first_place, first_id)}\n"
        results_text += f"🥈 **2nd Place**: {get_participant_info(second_place, second_id)}\n"
        
        if third_place_list:
            if len(third_place_list) == 1:
                results_text += f"🥉 **3rd Place**: {get_participant_info(third_place_list[0][0], third_place_list[0][1])}\n"
            else:
                third_text = ", ".join([get_participant_info(name, uid) for name, uid in third_place_list])
                results_text += f"🥉 **3rd Place**: {third_text}\n"
        
        embed.add_field(
            name=f"🏆 {division}",
            value=results_text,
            inline=False
        )
    
    if not found_results:
        embed.description = "No completed tournaments yet.\n\nResults will appear here once divisions complete their brackets!"
        embed.add_field(
            name="🔜 Coming Soon",
            value="Check back after the tournament concludes!",
            inline=False
        )
    
    embed.set_footer(text="Congratulations to all winners! 🎉")
    
    await interaction.followup.send(embed=embed, ephemeral=True)