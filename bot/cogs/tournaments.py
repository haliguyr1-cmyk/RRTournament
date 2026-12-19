"""cogs/tournaments.py - All tournament management commands

Merged from:
  - tournament_commands.py  (export, dashboard, setup_registration, view_participant, clear_registration)
  - tournament_update_cog.py (tournament_update, set_tournament_dates, tournament_restrictions)
  - commands.py (cleanup_all_registrations, tournament_new, tournament_clear_roles,
                 check_division_data, sync_database_to_roles, my_next_match, ThreadKeepAlive)
"""

import asyncio
import io
import discord
from discord import app_commands
from discord.ext import commands, tasks
from datetime import datetime, timezone, date, timedelta
from typing import Optional
import database as db
from utils import update_division_channel_count
import openpyxl
from openpyxl.styles import Font, PatternFill

DIVISION_ORDER = [
    "Lightweight", "Cruiserweight", "Middleweight",
    "Heavyweight", "Super Heavyweight", "Champion",
]

DIVISION_EMOJI = {
    "Lightweight":       "🥊",
    "Cruiserweight":     "⚔️",
    "Middleweight":      "🛡️",
    "Heavyweight":       "💪",
    "Super Heavyweight": "🔥",
    "Champion":          "🏆",
}

PILL_THRESHOLDS = (6, 3)


# ── tournament_update_cog DB helpers ─────────────────────────────────────────

def _get_tournament_dates(guild_id: int) -> dict:
    conn = db.get_connection()
    c = conn.cursor()
    try:
        c.execute(
            "SELECT registration_deadline, start_date, end_date "
            "FROM tournament_state WHERE guild_id=?", (guild_id,)
        )
        row = c.fetchone()
    except Exception:
        row = None
    conn.close()
    if row:
        return {"registration_deadline": row[0], "start_date": row[1], "end_date": row[2]}
    return {"registration_deadline": None, "start_date": None, "end_date": None}

def _set_tournament_dates(guild_id, registration_deadline=None, start_date=None, end_date=None):
    conn = db.get_connection()
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO tournament_state (guild_id) VALUES (?)", (guild_id,))
    updates, vals = [], []
    if registration_deadline is not None:
        updates.append("registration_deadline=?"); vals.append(registration_deadline)
    if start_date is not None:
        updates.append("start_date=?"); vals.append(start_date)
    if end_date is not None:
        updates.append("end_date=?"); vals.append(end_date)
    if updates:
        vals.append(guild_id)
        c.execute(f"UPDATE tournament_state SET {', '.join(updates)} WHERE guild_id=?", vals)
    conn.commit(); conn.close()

def _ensure_restrictions_table():
    conn = db.get_connection()
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS tournament_restrictions
                 (guild_id INTEGER, restriction TEXT, PRIMARY KEY (guild_id, restriction))''')
    conn.commit(); conn.close()

def _get_restrictions(guild_id):
    conn = db.get_connection()
    c = conn.cursor()
    try:
        c.execute("SELECT restriction FROM tournament_restrictions WHERE guild_id=? ORDER BY restriction", (guild_id,))
        rows = c.fetchall()
    except Exception:
        rows = []
    conn.close()
    return [r[0] for r in rows]

def _add_restriction(guild_id, restriction):
    try:
        conn = db.get_connection()
        c = conn.cursor()
        c.execute("INSERT OR IGNORE INTO tournament_restrictions (guild_id, restriction) VALUES (?,?)", (guild_id, restriction))
        conn.commit(); conn.close()
        return True
    except Exception:
        return False

def _remove_restriction(guild_id, restriction):
    try:
        conn = db.get_connection()
        c = conn.cursor()
        c.execute("DELETE FROM tournament_restrictions WHERE guild_id=? AND restriction=?", (guild_id, restriction))
        affected = c.rowcount
        conn.commit(); conn.close()
        return affected > 0
    except Exception:
        return False

def _clear_restrictions(guild_id):
    conn = db.get_connection()
    c = conn.cursor()
    c.execute("DELETE FROM tournament_restrictions WHERE guild_id=?", (guild_id,))
    conn.commit(); conn.close()

def _ensure_date_columns():
    conn = db.get_connection()
    c = conn.cursor()
    for col in ("registration_deadline TEXT", "start_date TEXT", "end_date TEXT"):
        try:
            c.execute(f"ALTER TABLE tournament_state ADD COLUMN {col}")
        except Exception:
            pass
    conn.commit(); conn.close()

def _days_until(date_str):
    if not date_str:
        return None
    try:
        return (datetime.strptime(date_str, "%Y-%m-%d").date() - date.today()).days
    except ValueError:
        return None

def _fmt_date(date_str):
    if not date_str:
        return "Not set"
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").strftime("%b %d, %Y")
    except ValueError:
        return date_str

def _date_field(date_str, days):
    value = _fmt_date(date_str)
    if days is None:
        sub = "*(not set)*"
    elif days < 0:
        sub = f"✅ Passed {abs(days)}d ago"
    elif days == 0:
        sub = "⚠️ **Today!**"
    else:
        sub = f"⏳ {days} day{'s' if days != 1 else ''} left"
    return f"{value}\n{sub}"

def _pill_colour(count):
    green_min, yellow_min = PILL_THRESHOLDS
    if count >= green_min: return "🟢"
    if count >= yellow_min: return "🟡"
    return "🔴"

def _build_update_embed(guild_id: int) -> discord.Embed:
    state           = db.get_tournament_state(guild_id)
    tournament_name = state[2] if state and len(state) > 2 else "Tournament"
    mode            = state[4] if state and len(state) > 4 else "free_for_all"
    dates           = _get_tournament_dates(guild_id)
    thresholds      = db.get_division_thresholds(guild_id)

    reg_days   = _days_until(dates["registration_deadline"])
    start_days = _days_until(dates["start_date"])
    end_days   = _days_until(dates["end_date"])

    settings       = db.get_server_settings(guild_id)
    reg_channel_id = settings[1] if settings and len(settings) > 1 else None
    reg_channel_str = f"<#{reg_channel_id}>" if reg_channel_id else "<#register-now>"

    desc_duration = ""
    if dates["start_date"] and dates["end_date"]:
        try:
            s = datetime.strptime(dates["start_date"], "%Y-%m-%d").date()
            e = datetime.strptime(dates["end_date"],   "%Y-%m-%d").date()
            desc_duration = f" · {(e - s).days + 1}-day event"
        except ValueError:
            pass

    restrictions    = _get_restrictions(guild_id)
    restriction_str = ""
    if restrictions:
        restriction_str = "\n🚫 **Restrictions:** " + " · ".join(f"No {r}" for r in restrictions)

    embed = discord.Embed(
        title=f"📊 {tournament_name} — Live Status",
        description=(
            f"⚡ **Free For All PvP**{desc_duration} — Open to all players\n"
            f"📋 Register now in {reg_channel_str}"
            f"{restriction_str}"
        ),
        color=discord.Color.from_str("#f5a623"),
        timestamp=datetime.now(timezone.utc),
    )

    embed.add_field(name="\u200b", value="\u200b", inline=False)
    embed.add_field(name="📋 Registration Closes", value=_date_field(dates["registration_deadline"], reg_days), inline=True)
    embed.add_field(name="🗓️ Tournament Starts",   value=_date_field(dates["start_date"], start_days),          inline=True)
    embed.add_field(name="🏁 Tournament Ends",      value=_date_field(dates["end_date"], end_days),              inline=True)
    embed.add_field(name="\u200b", value="\u200b", inline=False)

    total = 0
    left_lines  = []
    right_lines = []
    for div in DIVISION_ORDER:
        participants = db.get_approved_participants(guild_id, division=div)
        count = len(participants)
        total += count
        emoji = DIVISION_EMOJI.get(div, "🏅")
        pill  = _pill_colour(count)
        left_lines.append(f"{emoji} **{div}**")
        right_lines.append(f"{pill} **{count}** player{'s' if count != 1 else ''}")

    embed.add_field(name="🏷️ Division", value="\n".join(left_lines),              inline=True)
    embed.add_field(name="\u200b",       value="\u200b",                           inline=True)
    embed.add_field(name="👥 Players",  value="\n".join(right_lines) + "\n\u200b", inline=True)

    mode_display = "Free For All" if mode == "free_for_all" else "Community vs Community"
    embed.add_field(name="👥 Total Registered", value=f"**{total}** players", inline=True)
    embed.add_field(name="🎮 Mode",             value=mode_display,           inline=True)

    if reg_days is not None and reg_days >= 0:
        WINDOW  = 30
        elapsed = max(0, min(WINDOW, WINDOW - reg_days))
        filled  = round((elapsed / WINDOW) * 20)
        bar     = "█" * filled + "░" * (20 - filled)
        embed.add_field(name="⏱️ Registration Progress", value=f"`{bar}` {reg_days}d remaining", inline=False)

    embed.set_footer(text=f"🔄 Updated just now  ·  {tournament_name}")
    return embed


# ============================================================================
# TournamentCommands Cog
# ============================================================================

class TournamentCommands(commands.Cog):
    """Tournament management commands"""

    def __init__(self, bot):
        self.bot = bot
        asyncio.get_event_loop().run_in_executor(None, _ensure_date_columns)
        asyncio.get_event_loop().run_in_executor(None, _ensure_restrictions_table)

    # ── /tournament_export ───────────────────────────────────────────────────

    @app_commands.command(name="tournament_export", description="Export tournament data to Excel (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def tournament_export(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            tournament_state = db.get_tournament_state(interaction.guild.id)
            tournament_name  = tournament_state[2] if tournament_state else "Tournament"
            participants     = db.get_approved_participants(interaction.guild.id)

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Participants"
            headers = [
                "Discord Name", "Game Username", "Game ID", "Community",
                "Base Crit %", "Adjusted Crit %", "Legendarity", "Perks Level",
                "Total Strength", "Division", "Timezone", "Hero", "Hero Level",
                "Card 1", "Card 1 Level", "Card 2", "Card 2 Level",
                "Card 3", "Card 3 Level", "Card 4", "Card 4 Level", "Card 5", "Card 5 Level"
            ]
            ws.append(headers)

            for row in participants:
                try:
                    member       = interaction.guild.get_member(row[0])
                    discord_name = member.display_name if member else (str(row[2]) if len(row) > 2 else "")
                    ws.append([
                        discord_name,
                        str(row[4])  if len(row) > 4  and row[4]  else "",
                        str(row[5])  if len(row) > 5  and row[5]  else "",
                        str(row[3])  if len(row) > 3  and row[3]  else "",
                        row[6]       if len(row) > 6  else 0,
                        row[35]      if len(row) > 35 else row[6],
                        row[33]      if len(row) > 33 else 0,
                        row[34]      if len(row) > 34 else 0,
                        row[36]      if len(row) > 36 else 0,
                        str(row[7])  if len(row) > 7  and row[7]  else "",
                        str(row[8])  if len(row) > 8  and row[8]  else "",
                        str(row[9])  if len(row) > 9  and row[9]  else "",
                        str(row[10]) if len(row) > 10 and row[10] else "",
                        *[str(row[11 + i]) if len(row) > 11 + i and row[11 + i] else "" for i in range(10)],
                    ])
                except Exception as e:
                    print(f"Error adding participant row: {e}")

            for cell in ws[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
            for column in ws.columns:
                max_length = max((len(str(cell.value)) for cell in column if cell.value), default=0)
                ws.column_dimensions[column[0].column_letter].width = min(max_length + 2, 50)

            # Summary sheet
            ws_s = wb.create_sheet("Summary")
            ws_s.append(["Tournament Summary"]); ws_s.append([])
            ws_s.append(["Tournament Name:", tournament_name])
            if tournament_state and len(tournament_state) > 3:
                ws_s.append(["Tournament Date:", tournament_state[3]])
            ws_s.append([]); ws_s.append(["Total Participants:", len(participants)])
            ws_s.append([]); ws_s.append(["Division", "Players", "Avg Strength", "Min Strength", "Max Strength"])
            divs = {}
            for p in participants:
                d = p[7]; s = p[36] if len(p) > 36 else 0
                divs.setdefault(d, []).append(s)
            for d in sorted(divs):
                ss = divs[d]
                ws_s.append([d, len(ss), round(sum(ss)/len(ss), 1) if ss else 0, min(ss) if ss else 0, max(ss) if ss else 0])
            ws_s['A1'].font = Font(bold=True, size=14)

            excel_file = io.BytesIO()
            wb.save(excel_file); excel_file.seek(0)
            await interaction.followup.send(
                f"✅ Exported {len(participants)} participants with strength metrics!",
                file=discord.File(excel_file, filename=f"{tournament_name.replace(' ', '_')}_Export.xlsx"),
                ephemeral=True
            )
        except Exception as e:
            import traceback; traceback.print_exc()
            await interaction.followup.send(f"❌ Error generating export: {e}", ephemeral=True)

    # ── /tournament_dashboard ────────────────────────────────────────────────

    @app_commands.command(name="tournament_dashboard", description="Post the interactive tournament dashboard (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def tournament_dashboard(self, interaction: discord.Interaction):
        from dashboard_views import TournamentDashboardView
        tournament_state = db.get_tournament_state(interaction.guild.id)
        embed = discord.Embed(title="🏆 Rush Royale Tournament Dashboard", description="Your one-stop hub for all tournament information!", color=discord.Color.gold())
        if tournament_state and tournament_state[1]:
            mode_display = "Community vs Community" if (len(tournament_state) > 4 and tournament_state[4] == "community_vs_community") else "Free For All"
            embed.add_field(name="📅 Current Tournament", value=f"**{tournament_state[2]}**\n{tournament_state[3]}\n**Mode:** {mode_display}", inline=False)
            if len(tournament_state) > 6 and tournament_state[4] == "community_vs_community":
                embed.add_field(name="⚔️ Matchup", value=f"**{tournament_state[5]}** vs **{tournament_state[6]}**", inline=False)
        else:
            embed.add_field(name="📅 Tournament Status", value="No active tournament", inline=False)
        weights = db.get_mm_weights(interaction.guild.id)
        embed.add_field(name="⚖️ Strength Formula", value=f"Crit: {weights['crit']:.0%} | Legendarity: {weights['legendarity']:.0%} | Perks: {weights['perks']:.0%}", inline=False)
        embed.add_field(name="📢 Announcements", value="View tournament news and updates", inline=True)
        embed.add_field(name="📝 Register",      value="Learn how to join the tournament", inline=True)
        embed.add_field(name="🏆 Results",        value="View final standings",             inline=True)
        embed.add_field(name="🎯 Division Pages", value="Use the dropdown to view:\n• Participant rosters\n• Match schedules\n• Division results", inline=False)
        embed.set_footer(text="💪 Strength-Based Matchmaking")
        await interaction.response.send_message(embed=embed, view=TournamentDashboardView())

    # ── /setup_registration ──────────────────────────────────────────────────

    @app_commands.command(name="setup_registration", description="Post the registration message in this channel")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(web_url="Optional URL for browser-based registration")
    async def setup_registration(self, interaction: discord.Interaction, web_url: str = None):
        await interaction.response.defer(ephemeral=True)
        try:
            from views import RegistrationTypeView
            embed = discord.Embed(title="Rush Royale Tournament Registration", description="Choose your registration type below!", color=discord.Color.gold())
            embed.add_field(name="🎮 Participant", value="Register to compete in tournaments", inline=False)
            embed.add_field(name="👁️ Spectator",  value="Register to watch tournaments",      inline=False)
            embed.add_field(name="⚖️ Judge",       value="Apply to oversee matches",           inline=False)
            if web_url:
                embed.add_field(name="🌐 Browser Registration", value=f"Use a web form for easier registration\n[Click here to register]({web_url})", inline=False)
            embed.set_footer(text="Click the buttons below to begin!")
            view = RegistrationTypeView()
            if web_url:
                for item in view.children:
                    if hasattr(item, 'custom_id') and item.custom_id == 'reg_browser':
                        view.remove_item(item)
                view.add_item(discord.ui.Button(label="Browser Registration", style=discord.ButtonStyle.link, emoji="🌐", url=web_url, row=1))
            await interaction.channel.send(embed=embed, view=view)
            await interaction.followup.send("✅ Registration message created!" + (f"\n🌐 Browser URL: {web_url}" if web_url else ""), ephemeral=True)
        except Exception as e:
            import traceback
            traceback.print_exc()
            await interaction.followup.send(f"❌ Error: {e}", ephemeral=True)

    # ── /clear_registration ──────────────────────────────────────────────────

    @app_commands.command(name="clear_registration", description="Remove a user's registration (Admin only)")
    @app_commands.default_permissions(administrator=True)
    async def clear_registration(self, interaction: discord.Interaction, user: discord.Member):
        await interaction.response.defer(ephemeral=True)
        participant = await asyncio.to_thread(db.get_participant, user.id, interaction.guild.id)
        if not participant:
            await interaction.followup.send(f"❌ {user.mention} has no registration in the database.", ephemeral=True)
            return
        division    = participant[7] if len(participant) > 7 else None
        is_approved = participant[32] if len(participant) > 32 else 0
        def _delete():
            conn = db.get_connection(); c = conn.cursor()
            c.execute("DELETE FROM participants WHERE user_id = ? AND guild_id = ?", (user.id, interaction.guild.id))
            conn.commit(); conn.close()
        await asyncio.to_thread(_delete)
        try:
            p_role = discord.utils.get(interaction.guild.roles, name="Participant")
            if p_role and p_role in user.roles: await user.remove_roles(p_role)
            if division:
                d_role = discord.utils.get(interaction.guild.roles, name=division)
                if d_role and d_role in user.roles: await user.remove_roles(d_role)
                await update_division_channel_count(interaction.guild, division)
        except Exception as e:
            print(f"Error removing roles: {e}")
        try:
            await user.send("❌ Your tournament registration has been cleared by an administrator.")
        except:
            pass
        await interaction.followup.send(
            f"✅ Cleared {user.mention}'s registration!\n• Status: {'approved' if is_approved else 'pending'}\n• Division: {division or 'N/A'}\n• Removed from database\n• Roles removed",
            ephemeral=True
        )

    # ── /view_participant ────────────────────────────────────────────────────

    @app_commands.command(name="view_participant", description="View detailed info for a participant (Admin/Mod only)")
    @app_commands.checks.has_any_role("Administrator", "Moderator")
    async def view_participant(self, interaction: discord.Interaction, user: discord.Member):
        await interaction.response.defer(ephemeral=True)
        participant = db.get_participant(user.id, interaction.guild.id)
        if not participant:
            await interaction.followup.send(f"❌ {user.mention} is not registered!", ephemeral=True)
            return
        embed = discord.Embed(title=f"👤 Participant: {user.display_name}", color=discord.Color.blue())
        embed.add_field(name="🎮 Game Username", value=participant[4],                                       inline=True)
        embed.add_field(name="🆔 Game ID",       value=participant[5],                                       inline=True)
        embed.add_field(name="🏛️ Community",     value=participant[3],                                       inline=True)
        embed.add_field(name="💥 Base Crit",     value=f"{participant[6]}%",                                 inline=True)
        embed.add_field(name="💥 Adjusted Crit", value=f"{participant[35] if len(participant) > 35 else participant[6]}%", inline=True)
        embed.add_field(name="📈 Legendarity",   value=str(participant[33] if len(participant) > 33 else 0), inline=True)
        embed.add_field(name="⚡ Perks",         value=str(participant[34] if len(participant) > 34 else 0), inline=True)
        embed.add_field(name="💪 Total Strength",value=f"**{participant[36] if len(participant) > 36 else 0}**", inline=True)
        embed.add_field(name="🏆 Division",      value=f"**{participant[7]}**",                              inline=True)
        embed.add_field(name="🦸 Hero",          value=f"{participant[9]} (Lv {participant[10]})",           inline=True)
        embed.add_field(name="🕐 Timezone",      value=participant[8],                                       inline=True)
        embed.add_field(name="\u200b",           value="\u200b",                                             inline=True)
        cards_text = "\n".join(f"{i+1}. {participant[11+(i*2)]} - Lv {participant[12+(i*2)]}" for i in range(5) if participant[11+(i*2)])
        if cards_text:
            embed.add_field(name="🃏 Deck", value=cards_text, inline=False)
        embed.set_footer(text=f"User ID: {user.id}")
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /cleanup_all_registrations ───────────────────────────────────────────

    @app_commands.command(name="cleanup_all_registrations", description="Clean up ALL registration-related channels (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def cleanup_all_registrations(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        total_deleted = 0; channels_cleaned = []
        for category in interaction.guild.categories:
            if "registration" in category.name.lower() or "pending" in category.name.lower():
                for channel in category.text_channels:
                    try:
                        deleted = 0
                        async for message in channel.history(limit=50):
                            if message.author.id == interaction.client.user.id:
                                if message.embeds and "Registration Request" in (message.embeds[0].title or ""):
                                    continue
                                try:
                                    await message.delete(); deleted += 1
                                except:
                                    pass
                        if deleted > 0:
                            channels_cleaned.append(f"{channel.name} ({deleted})"); total_deleted += deleted
                    except:
                        pass
        settings = await asyncio.to_thread(db.get_server_settings, interaction.guild.id)
        if settings and settings[1]:
            reg_ch = interaction.guild.get_channel(settings[1])
            if reg_ch:
                deleted = 0
                async for msg in reg_ch.history(limit=100):
                    if msg.author.id == interaction.client.user.id:
                        try:
                            await msg.delete(); deleted += 1
                        except:
                            pass
                if deleted > 0:
                    channels_cleaned.append(f"{reg_ch.name} ({deleted})"); total_deleted += deleted
        summary = f"✅ **Cleanup Complete!**\n\n**Total Messages Deleted:** {total_deleted}\n**Channels Cleaned:** {len(channels_cleaned)}\n\n"
        if channels_cleaned:
            summary += "**Details:**\n" + "\n".join(f"• {ch}" for ch in channels_cleaned[:10])
        await interaction.followup.send(summary, ephemeral=True)

    # ── /tournament_new ──────────────────────────────────────────────────────

    @app_commands.command(name="tournament_new", description="Create a new tournament (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def tournament_new(self, interaction: discord.Interaction, tournament_name: str, weekend_date: str):
        await asyncio.to_thread(db.set_tournament_state, interaction.guild.id, tournament_name, weekend_date)
        await asyncio.to_thread(db.clear_matches, interaction.guild.id)
        await interaction.response.send_message(f"✅ Tournament '{tournament_name}' created for {weekend_date}!", ephemeral=True)

    # ── /tournament_clear_roles ──────────────────────────────────────────────

    @app_commands.command(name="tournament_clear_roles", description="Remove all tournament roles from members (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def tournament_clear_roles(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        roles_to_remove = [r for name in ["Participant", "Spectator", "Judge"] if (r := discord.utils.get(interaction.guild.roles, name=name))]
        if not roles_to_remove:
            await interaction.followup.send("No tournament roles found!", ephemeral=True); return
        members_affected = 0
        for role in roles_to_remove:
            for member in role.members:
                try:
                    await member.remove_roles(role); members_affected += 1
                except:
                    pass
        for division in DIVISION_ORDER:
            await update_division_channel_count(interaction.guild, division)
        await interaction.followup.send(f"Cleared {', '.join(f'**{r.name}**' for r in roles_to_remove)} from {members_affected} members!", ephemeral=True)

    # ── /check_division_data ─────────────────────────────────────────────────

    @app_commands.command(name="check_division_data", description="Check for mismatches between DB and roles (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def check_division_data(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        all_participants = await asyncio.to_thread(db.get_approved_participants, interaction.guild.id)
        report = "📊 **Division Data Report**\n\n"
        for division in DIVISION_ORDER:
            db_players    = [p for p in all_participants if p[7] == division]
            division_role = discord.utils.get(interaction.guild.roles, name=division)
            role_count    = len(division_role.members) if division_role else 0
            report += f"**{division}**\n• Database: {len(db_players)} players\n• Role: {role_count} members\n"
            if len(db_players) != role_count:
                report += "⚠️ **MISMATCH DETECTED!**\n"
            report += "\n"
        for part in [report[i:i+1900] for i in range(0, len(report), 1900)]:
            await interaction.followup.send(part, ephemeral=True)

    # ── /sync_database_to_roles ──────────────────────────────────────────────

    @app_commands.command(name="sync_database_to_roles", description="Sync division roles to database records (Admin only)")
    @app_commands.checks.has_permissions(administrator=True)
    async def sync_database_to_roles(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        removed = []; errors = []
        all_participants     = await asyncio.to_thread(db.get_approved_participants, interaction.guild.id)
        approved_user_ids    = {p[0] for p in all_participants}
        for division in DIVISION_ORDER:
            division_role = discord.utils.get(interaction.guild.roles, name=division)
            if not division_role: continue
            for member in division_role.members:
                if member.id not in approved_user_ids:
                    try:
                        await member.remove_roles(division_role)
                        removed.append(f"{member.display_name} (removed {division} role)")
                    except Exception as e:
                        errors.append(f"{member.display_name}: {e}")
            await update_division_channel_count(interaction.guild, division)
        report = "🔄 **Database → Role Sync Report**\n\n"
        if removed:
            report += f"🗑️ **Removed {len(removed)} roles:**\n" + "\n".join(f"• {e}" for e in removed[:15]) + "\n\n"
        if not removed and not errors:
            report += "✅ All roles match database!\n"
        await interaction.followup.send(report, ephemeral=True)

    # ── /my_next_match ───────────────────────────────────────────────────────

    @app_commands.command(name="my_next_match", description="View your next upcoming match")
    async def my_next_match(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        participant = await asyncio.to_thread(db.get_participant, interaction.user.id, interaction.guild.id)
        if not participant or participant[32] != 1:
            await interaction.followup.send("❌ You are not registered as an approved participant!", ephemeral=True)
            return
        division      = participant[7]
        user_timezone = participant[8] or "UTC+00:00"
        try:
            tz_offset = int(user_timezone.replace("UTC","").replace(":","").replace("+","").replace("-",""))
            tz_hours  = -(tz_offset//100 if tz_offset >= 100 else tz_offset) if "-" in user_timezone else (tz_offset//100 if tz_offset >= 100 else tz_offset)
        except:
            tz_hours = 0
        matches    = await asyncio.to_thread(db.get_matches_by_division, interaction.guild.id, division)
        next_match = next((m for m in matches if not m[6] and (m[1] == interaction.user.id or m[2] == interaction.user.id)), None)
        if not next_match:
            await interaction.followup.send("🎉 You have no upcoming matches!", ephemeral=True); return
        match_id, p1_id, p2_id, sched, winner_id, round_num, completed, p1_name, p2_name = next_match
        opponent_id          = p2_id if p1_id == interaction.user.id else p1_id
        opponent_participant = await asyncio.to_thread(db.get_participant, opponent_id, interaction.guild.id)
        opponent_member      = interaction.guild.get_member(opponent_id)
        opponent_display     = opponent_member.display_name if opponent_member else (p2_name if p1_id == interaction.user.id else p1_name)
        opp_game_username    = opponent_participant[4] if opponent_participant and len(opponent_participant) > 4 else "Unknown"
        opp_game_id          = opponent_participant[5] if opponent_participant and len(opponent_participant) > 5 else "Unknown"
        opp_community        = opponent_participant[3] if opponent_participant and len(opponent_participant) > 3 else "Unknown"
        try:
            dt            = datetime.fromisoformat(sched)
            dt_user       = dt + timedelta(hours=tz_hours)
            time_str      = dt_user.strftime("%A, %B %d at %I:%M %p")
            countdown     = dt - datetime.now()
            countdown_str = f"{countdown.days}d {countdown.seconds//3600}h" if countdown.total_seconds() > 0 else "Match time has passed!"
        except:
            time_str = "TBD"; countdown_str = "Time not set"
        community_emoji = {"Shinning Stars":"🌟","Empires Gaming":"🦁","Ronin Gaming":"🥷"}.get(opp_community,"")
        embed = discord.Embed(title="⚔️ Your Next Match", description=f"**{division} Division • Round {round_num}**", color=discord.Color.blue())
        embed.add_field(name="👤 Opponent",         value=f"{community_emoji} {opponent_display}",             inline=False)
        embed.add_field(name="🎮 Opponent In-Game", value=f"**Username:** {opp_game_username}\n**Player ID:** `{opp_game_id}`", inline=False)
        embed.add_field(name="🕐 Match Time",       value=f"{time_str}\n({user_timezone})",                   inline=False)
        embed.add_field(name="⏱️ Time Until Match", value=countdown_str,                                       inline=False)
        embed.add_field(name="🔢 Match ID",         value=f"#{match_id}",                                      inline=False)
        embed.set_footer(text="💡 Use the Player ID above to add your opponent in-game! Good luck! 🍀")
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── /tournament_update ───────────────────────────────────────────────────

    @app_commands.command(name="tournament_update", description="Show a live status update for the current tournament")
    @app_commands.describe(public="Post visibly in channel (default: only you see it)", channel="Post to a different channel")
    @app_commands.default_permissions(manage_guild=True)
    async def tournament_update(self, interaction: discord.Interaction, public: bool = False, channel: discord.TextChannel = None):
        await interaction.response.defer(ephemeral=not public)
        embed = await asyncio.to_thread(_build_update_embed, interaction.guild.id)
        if public and channel:
            await channel.send(embed=embed)
            await interaction.followup.send(f"✅ Tournament update posted to {channel.mention}", ephemeral=True)
        else:
            await interaction.followup.send(embed=embed, ephemeral=not public)

    # ── /set_tournament_dates ────────────────────────────────────────────────

    @app_commands.command(name="set_tournament_dates", description="Set the registration deadline, start date, and end date")
    @app_commands.describe(registration_deadline="Cut-off date (YYYY-MM-DD)", start_date="Start date (YYYY-MM-DD)", end_date="End date (YYYY-MM-DD)")
    @app_commands.default_permissions(manage_guild=True)
    async def set_tournament_dates(self, interaction: discord.Interaction, registration_deadline: str = None, start_date: str = None, end_date: str = None):
        await interaction.response.defer(ephemeral=True)
        errors = []
        for label, val in [("registration_deadline", registration_deadline), ("start_date", start_date), ("end_date", end_date)]:
            if val:
                try:
                    datetime.strptime(val, "%Y-%m-%d")
                except ValueError:
                    errors.append(f"`{label}` — `{val}` is not a valid date (use YYYY-MM-DD)")
        if errors:
            await interaction.followup.send("❌ Invalid date(s):\n" + "\n".join(errors), ephemeral=True); return
        await asyncio.to_thread(_set_tournament_dates, interaction.guild.id, registration_deadline, start_date, end_date)
        lines = []
        if registration_deadline: lines.append(f"📋 Registration deadline → `{registration_deadline}`")
        if start_date:             lines.append(f"🗓️ Start date            → `{start_date}`")
        if end_date:               lines.append(f"🏁 End date              → `{end_date}`")
        await interaction.followup.send("✅ Tournament dates updated:\n" + "\n".join(lines), ephemeral=True)

    # ── /tournament_restrictions ─────────────────────────────────────────────

    @app_commands.command(name="tournament_restrictions", description="Add, remove, or list banned units/cards")
    @app_commands.describe(action="What to do", restriction="The unit or card name (e.g. Wukong)")
    @app_commands.choices(action=[
        app_commands.Choice(name="Add restriction",    value="add"),
        app_commands.Choice(name="Remove restriction", value="remove"),
        app_commands.Choice(name="List restrictions",  value="list"),
        app_commands.Choice(name="Clear all",          value="clear"),
    ])
    @app_commands.default_permissions(manage_guild=True)
    async def tournament_restrictions(self, interaction: discord.Interaction, action: str, restriction: str = None):
        await interaction.response.defer(ephemeral=True)
        guild_id = interaction.guild.id
        if action == "list":
            items = await asyncio.to_thread(_get_restrictions, guild_id)
            await interaction.followup.send("✅ No restrictions set." if not items else "🚫 **Current restrictions:**\n" + "\n".join(f"• {r}" for r in items), ephemeral=True)
            return
        if action == "clear":
            await asyncio.to_thread(_clear_restrictions, guild_id)
            await interaction.followup.send("✅ All restrictions cleared.", ephemeral=True); return
        if not restriction:
            await interaction.followup.send("❌ Please provide a unit/card name with `restriction:`.", ephemeral=True); return
        if action == "add":
            await asyncio.to_thread(_add_restriction, guild_id, restriction.strip())
            await interaction.followup.send(f"✅ Added restriction: **No {restriction.strip()}**", ephemeral=True)
        elif action == "remove":
            removed = await asyncio.to_thread(_remove_restriction, guild_id, restriction.strip())
            await interaction.followup.send(f"✅ Removed restriction: **{restriction.strip()}**" if removed else f"❌ `{restriction.strip()}` wasn't in the restrictions list.", ephemeral=True)


# ============================================================================
# ThreadKeepAlive Cog (from commands.py)
# ============================================================================

class ThreadKeepAlive(commands.Cog):
    """Keep tournament threads active"""

    def __init__(self, bot):
        self.bot = bot
        self.keep_threads_alive.start()

    def cog_unload(self):
        self.keep_threads_alive.cancel()

    @tasks.loop(hours=23)
    async def keep_threads_alive(self):
        for guild in self.bot.guilds:
            try:
                settings = await asyncio.to_thread(db.get_server_settings, guild.id)
                if not settings:
                    continue
                for idx in [3, 4, 5, 6, 7]:
                    if idx < len(settings) and settings[idx]:
                        channel = guild.get_channel(settings[idx])
                        if not channel:
                            continue
                        for thread in channel.threads:
                            try:
                                msg = await thread.send("🔄")
                                await msg.delete()
                            except:
                                pass
            except Exception as e:
                print(f"Error in keep_threads_alive for {guild.name}: {e}")

    @keep_threads_alive.before_loop
    async def before_keep_threads_alive(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(TournamentCommands(bot))
    await bot.add_cog(ThreadKeepAlive(bot))