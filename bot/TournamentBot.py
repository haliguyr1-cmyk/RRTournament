"""TournamentBot.py - Main bot file with Browser Registration API"""
"""Main bot file for Rush Royale Tournament Bot with strength-based matchmaking"""

import discord
from discord.ext import commands
import os
import asyncio
import database as db

# ============================================================================
# LOAD ENVIRONMENT VARIABLES FROM .env FILE
# ============================================================================
try:
    from dotenv import load_dotenv
    load_dotenv()
    print("✅ Environment variables loaded from .env file")
except ImportError:
    print("⚠️ python-dotenv not installed. Install with: pip install python-dotenv")
    print("   Falling back to system environment variables only")
except Exception as e:
    print(f"⚠️ Error loading .env file: {e}")

#debug
print(f"Discord.py version: {discord.__version__}")

# ============================================================================
# BOT CONFIGURATION
# ============================================================================

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.guilds = True

bot = commands.Bot(command_prefix="!", intents=intents)

# ============================================================================
# BOT EVENTS
# ============================================================================

@bot.event
async def on_ready():
    """Initialize bot when ready"""
    print(f"✅ {bot.user} is now online!")
    print(f"   Connected to {len(bot.guilds)} guild(s)")
    
    # Initialize database in a worker thread so the main thread's connection
    # is released immediately and never blocks asyncio.to_thread DB calls.
    try:
        await asyncio.to_thread(db.init_db)
        print("✅ Database initialized")
    except Exception as e:
        print(f"❌ Database init failed: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # Sync slash commands
    try:
        # Clear ALL guild-specific overrides so commands aren't duplicated
        for guild in bot.guilds:
            bot.tree.clear_commands(guild=guild)
            await bot.tree.sync(guild=guild)
        # Single global sync — this is the only registration
        synced = await bot.tree.sync()
        print(f"✅ Synced {len(synced)} slash command(s) globally")
    except Exception as e:
        print(f"❌ Failed to sync commands: {e}")
    
    # Set bot status
    await bot.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.watching,
            name="🏆 Tournament Battles"
        )
    )
    
    # Register persistent views so buttons/dropdowns survive bot restarts.
    # Rules:
    #   1. Every View here must have timeout=None
    #   2. Every component must have a unique custom_id string
    #   3. Views must be stateless — no user_id/discord_id constructor args
    #      (data is read from the embed at click time instead)
    try:
        from views.registration import (
            RegistrationTypeView,
            ParticipantRegistrationMethodView,
            AdvancedRegistrationView,
            AdvancedRegistrationConfirmView,
        )
        from approval_views import (
            ParticipantApprovalView,
            PersistentDivisionView,
            ExportSettingsView,
            SpectatorApprovalView,
            JudgeApprovalView,
        )
        from views.dashboard import TournamentDashboardView
        from views.browser_approval import BrowserApprovalView, DivisionOverrideBrowserView
        from cogs.webhooks import DivisionOverrideView

        # Discord registration path
        bot.add_view(RegistrationTypeView())
        bot.add_view(ParticipantRegistrationMethodView())
        bot.add_view(AdvancedRegistrationView())
        bot.add_view(AdvancedRegistrationConfirmView())
        bot.add_view(ParticipantApprovalView())

        # Post-approval persistent views
        bot.add_view(PersistentDivisionView())
        bot.add_view(ExportSettingsView())

        # Browser / web registration path
        bot.add_view(BrowserApprovalView())
        bot.add_view(DivisionOverrideBrowserView())
        bot.add_view(DivisionOverrideView())   # stateless — no args needed now

        # Other approval types
        bot.add_view(SpectatorApprovalView())  # stateless, has custom_ids
        bot.add_view(JudgeApprovalView())      # stateless, has custom_ids

        # Dashboard
        bot.add_view(TournamentDashboardView())

        print("✅ Persistent views registered")

    except Exception as e:
        print(f"⚠️ Error loading persistent views: {e}")
        import traceback
        traceback.print_exc()
    
    # Start web dashboard if enabled
    try:
        import web_app
        web_app.start_web_dashboard(bot)
    except Exception as e:
        print(f"⚠️ Web dashboard not started: {e}")
    
    print("=" * 60)
    print("🎮 Rush Royale Tournament Bot Ready!")
    print("🌐 Browser registrations: ENABLED with ticket channels")
    print("📡 API Endpoint: http://YOUR_IP:5000/api/register")
    print("=" * 60)

@bot.event
async def on_guild_join(guild):
    """Handle bot joining a new guild"""
    print(f"✅ Joined new guild: {guild.name} (ID: {guild.id})")
    try:
        await asyncio.to_thread(db.init_db)
        print(f"   Database initialized for {guild.name}")
    except Exception as e:
        print(f"   Error initializing database: {e}")

@bot.event
async def on_command_error(ctx, error):
    """Handle command errors"""
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.MissingPermissions):
        await ctx.send("❌ You don't have permission to use this command!")
        return
    print(f"❌ Command error: {error}")
    import traceback
    traceback.print_exc()

# ============================================================================
# SHUTDOWN HANDLER
# ============================================================================

async def shutdown():
    """Gracefully shutdown the bot and API"""
    try:
        from browser_registration_receiver import shutdown_browser_api
        await shutdown_browser_api()
        print("✅ Browser registration API shut down")
    except Exception as e:
        print(f"⚠️ Error shutting down API: {e}")

# ============================================================================
# LOAD COGS (Command Modules)
# ============================================================================

async def load_cogs():
    """Load all command cogs"""
    cogs = [
        'cogs.tournaments',
        'cogs.admin',
        'cogs.mod_ticket',
        'cogs.schedule',
        'cogs.community',
        'cogs.events',
        'cogs.setup',
        'cogs.view_commands',
        'cogs.moderation',         # was: division_roster_commands, fix_legendarity_command, manual_approve, role_events
        'cogs.webhooks',            # was: webhook_commands, webhook_listener
        'cogs.game_data',           # /export_game_data, /import_game_data
        'cogs.maintenance',         # /bot-reboot (update from GitHub + restart)
        # pantheon_commands merged into cogs.admin
    ]
    
    for cog in cogs:
        try:
            await bot.load_extension(cog)
            print(f"✅ Loaded cog: {cog}")
        except Exception as e:
            print(f"❌ Failed to load {cog}: {e}")
            import traceback
            traceback.print_exc()

# ============================================================================
# MAIN BOT STARTUP
# ============================================================================

async def main():
    """Main bot startup sequence"""
    async with bot:
        await load_cogs()
        
        token = os.getenv('DISCORD_TOKEN')
        
        if not token:
            print("\n" + "=" * 60)
            print("❌ ERROR: DISCORD_TOKEN not found!")
            print("=" * 60)
            input("Press Enter to exit...")
            return
        
        print(f"✅ Discord token found (length: {len(token)} chars)")
        
        try:
            await bot.start(token)
        finally:
            await shutdown()

# ============================================================================
# RUN THE BOT
# ============================================================================

if __name__ == "__main__":
    try:
        asyncio.run(main())
        # /bot-reboot sets exit_code so launcher.py updates and restarts right away
        if getattr(bot, "exit_code", 0):
            raise SystemExit(bot.exit_code)
    except KeyboardInterrupt:
        print("\n⚠️ Bot stopped by user (Ctrl+C)")
    except Exception as e:
        print(f"❌ Fatal error: {e}")
        import traceback
        traceback.print_exc()
        input("\nPress Enter to exit...")