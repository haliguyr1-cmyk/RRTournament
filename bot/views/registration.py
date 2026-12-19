"""views/registration.py - All registration UI: views, selects, modals

Merged from:
  - views.py              (DeckSelectionView, CardSelect, TimezoneSelectView,
                           HeroSelectView, HeroItemQuestionView, HeroItemSelectView,
                           RegistrationTypeView, ParticipantRegistrationMethodView,
                           AdvancedRegistrationView, AdvancedRegistrationConfirmView)
  - registration_modals.py (SpectatorModal, JudgeModal, ParticipantModal1-3,
                             CommunitySelectView, StatsModalTriggerView,
                             HeroItemLevelTriggerView, AdvancedRegistrationModal,
                             registration_data)
  - participant_flow.py   (CardSelectView, CardLevelView, HeroicItemSelectView,
                           HeroicItemLevelView, ItemSelectView, ItemRarityView,
                           ItemLevelView — step-by-step flow UI)
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Dict, Optional

import discord
from discord import app_commands
from discord.ext import commands
from discord.ui import View, Select, Modal, Button, TextInput, button, select

import database as db

class DeckSelectionView(View):
    """View for building a 5-card deck"""
    
    def __init__(self, user_id: int = None, guild_id: int = None):
        super().__init__(timeout=300)
        
        import config
        
        # Split cards into chunks of 25 — uses the effective (possibly imported)
        # PLAYABLE card list for this guild (excludes anything marked "#disabled"
        # in the imported game-data file)
        self.all_cards = sorted(config.get_game_data(guild_id, playable_only=True)["cards"])
        self.user_id = user_id
        
        chunk_size = 25
        for i in range(0, len(self.all_cards), chunk_size):
            chunk = self.all_cards[i:i + chunk_size]
            options = [
                discord.SelectOption(label=card, value=card)
                for card in chunk
            ]
            
            menu_number = (i // chunk_size) + 1
            self.add_item(CardSelect(options, menu_number, user_id))


class CardSelect(Select):
    """Card selection dropdown - FIXED for concurrent users"""
    
    def __init__(self, options, menu_number, user_id: int = None):
        # Include user_id in custom_id so each user gets their own component instance
        uid_suffix = f"_{user_id}" if user_id else ""
        super().__init__(
            placeholder=f"Select a card (Menu {menu_number})",
            options=options,
            min_values=1,
            max_values=1,
            custom_id=f"card_select_{menu_number}{uid_suffix}"
        )
        self.menu_number = menu_number
    
    async def callback(self, interaction: discord.Interaction):
        # CRITICAL: Defer IMMEDIATELY before any logic
        await interaction.response.defer(ephemeral=True)
        
        print(f"🔍 Card selected: {self.values[0]}")
        
        try:
            # merged into this file
            
            if interaction.user.id not in registration_data:
                await interaction.followup.send(
                    "❌ Registration expired.",
                    ephemeral=True
                )
                return
            
            if 'cards' not in registration_data[interaction.user.id]:
                registration_data[interaction.user.id]['cards'] = []
            
            current_cards = registration_data[interaction.user.id]['cards']
            selected_card = self.values[0]
            
            # Check if already in deck
            if any(c['name'] == selected_card for c in current_cards):
                await interaction.followup.send(
                    f"❌ {selected_card} is already in your deck!",
                    ephemeral=True
                )
                return
            
            if len(current_cards) >= 5:
                await interaction.followup.send(
                    "❌ Deck is full (5 cards max)!",
                    ephemeral=True
                )
                return
            
            # Check if card is legendary
            import config
            is_legendary = selected_card in config.get_game_data(interaction.guild.id, playable_only=True)["legendary_cards"]
            
            # Show level selection — pass user_id and card_name so the level
            # select component is fully self-contained (no shared state needed)
            await interaction.followup.send(
                f"✅ **{selected_card}** selected!\n"
                f"Now select its level:",
                view=CardLevelSelectView(selected_card, is_legendary, interaction.user.id),
                ephemeral=True
            )
            
        except Exception as e:
            print(f"❌ ERROR: {e}")
            import traceback
            traceback.print_exc()
            try:
                await interaction.followup.send(
                    f"❌ An error occurred: {str(e)}",
                    ephemeral=True
                )
            except:
                pass


class CardLevelSelectView(View):
    """View for selecting card level"""
    
    def __init__(self, card_name: str, is_legendary: bool, user_id: int = None):
        super().__init__(timeout=180)
        
        options = []
        
        # Normal levels 1-15
        for i in range(1, 16):
            options.append(discord.SelectOption(label=f"Level {i}", value=str(i)))
        
        # If legendary, add reincarnation levels
        if is_legendary:
            options.append(discord.SelectOption(label="Reincarnated I (16)", value="16"))
            options.append(discord.SelectOption(label="Reincarnated II (17)", value="17"))
            options.append(discord.SelectOption(label="Reincarnated III (18)", value="18"))
        
        self.add_item(CardLevelSelect(card_name, options, user_id))


class CardLevelSelect(Select):
    """Dropdown to select card level — FIXED for concurrent users.
    
    The card name is embedded in the custom_id (scoped per user) so that
    even if Discord re-routes the callback to a different instance, the
    correct card name is always recovered from the custom_id rather than
    relying on a shared in-memory attribute.
    """
    
    def __init__(self, card_name: str, options: list, user_id: int = None):
        # Encode card name into custom_id so it survives across callback routing.
        # Format: card_level_select|<user_id>|<card_name>
        # custom_id max is 100 chars — card names are short so this is safe.
        uid = str(user_id) if user_id else "0"
        # Sanitise card name: replace spaces with underscores for safe storage
        safe_card = card_name.replace(" ", "_").replace("|", "-")
        custom_id = f"cls|{uid}|{safe_card}"
        
        super().__init__(
            placeholder=f"Select level for {card_name}",
            options=options,
            custom_id=custom_id
        )
        # Still store locally as a fast-path, but we don't depend on it
        self.card_name = card_name
    
    def _parse_card_name(self) -> str:
        """Recover card name from custom_id as fallback."""
        try:
            parts = self.custom_id.split("|")
            if len(parts) == 3:
                return parts[2].replace("_", " ")
        except Exception:
            pass
        return self.card_name  # fall back to instance attribute
    
    async def callback(self, interaction: discord.Interaction):
        try:
            # merged into this file
            
            if interaction.user.id not in registration_data:
                await interaction.response.send_message(
                    "❌ Registration expired.",
                    ephemeral=True
                )
                return
            
            selected_level = self.values[0]
            # Always derive card name from custom_id — safe even if the Select
            # instance was created in a different user's context
            card_name = self._parse_card_name()
            
            # Add card with level to this specific user's deck
            user_data = registration_data[interaction.user.id]
            current_cards = user_data['cards']

            # Guard: don't add duplicates if callback fires twice
            if any(c['name'] == card_name for c in current_cards):
                await interaction.response.send_message(
                    f"❌ {card_name} is already in your deck!",
                    ephemeral=True
                )
                return

            current_cards.append({
                'name': card_name,
                'level': selected_level
            })
            
            print(f"✅ {card_name} added at level {selected_level}")
            print(f"   Deck: {len(current_cards)}/5 cards")
            
            if len(current_cards) >= 5:
                # Deck complete — show final confirmation
                await self._show_final_confirmation(interaction, user_data)
            else:
                remaining = 5 - len(current_cards)
                current_deck = "\n".join([
                    f"{i+1}. {c['name']} - Lv {c['level']}" 
                    for i, c in enumerate(current_cards)
                ])
                
                await interaction.response.send_message(
                    f"✅ Card added! **{len(current_cards)}/5 cards**\n\n"
                    f"**Current Deck:**\n{current_deck}\n\n"
                    f"Select {remaining} more card(s):",
                    view=DeckSelectionView(interaction.user.id, guild_id=interaction.guild.id),
                    ephemeral=True
                )
            
        except Exception as e:
            print(f"❌ ERROR: {e}")
            import traceback
            traceback.print_exc()
    
    async def _show_final_confirmation(self, interaction: discord.Interaction, data: dict):
        """Show final confirmation with strength calculation"""
        try:
            from utils import calculate_participant_strength, format_strength_display
            from approval_views import ConfirmationView
            
            # Calculate strength metrics
            metrics = calculate_participant_strength(data, interaction.guild.id)
            
            # Update data with calculated division
            data['division'] = metrics['division']
            
            # Build confirmation embed
            embed = discord.Embed(
                title="📋 Registration Summary",
                description="Please review your information:",
                color=discord.Color.blue()
            )
            
            embed.add_field(name="Game Username", value=data['game_username'], inline=True)
            embed.add_field(name="Game ID", value=data['game_id'], inline=True)
            embed.add_field(name="Community", value=data['community'], inline=True)
            embed.add_field(name="Timezone", value=data['timezone'], inline=True)
            embed.add_field(name="Hero", value=f"{data['hero']} (Lv {data['hero_level']})", inline=True)
            embed.add_field(name="Perks Level", value=str(data.get('perks_level', 'N/A')), inline=True)
            
            # Add hero item if present
            if data.get('hero_item'):
                hero_item_text = f"{data['hero_item']}"
                if data.get('hero_item_level'):
                    hero_item_text += f" (Lv {data['hero_item_level']})"
                embed.add_field(name="Hero Item", value=hero_item_text, inline=True)
            else:
                embed.add_field(name="Hero Item", value="None", inline=True)
            
            embed.add_field(name="\u200b", value="\u200b", inline=True)
            
            cards_text = "\n".join([f"{i+1}. {c['name']} - Lv {c['level']}" for i, c in enumerate(data['cards'])])
            embed.add_field(name="🃏 Deck (5 Cards)", value=cards_text, inline=False)
            
            strength_display = format_strength_display(metrics)
            embed.add_field(name="📊 Your Strength", value=strength_display, inline=False)
            
            embed.set_footer(text="Click 'Confirm & Submit' to complete your registration")
            
            await interaction.response.send_message(
                embed=embed,
                view=ConfirmationView(),
                ephemeral=True
            )
            
        except Exception as e:
            print(f"❌ Error showing confirmation: {e}")
            import traceback
            traceback.print_exc()
            await interaction.response.send_message(
                "❌ An error occurred. Please try again.",
                ephemeral=True
            )


# ============================================================================
# TIMEZONE, COMMUNITY, HERO SELECTION
# ============================================================================

class TimezoneSelectView(View):
    """View for timezone selection"""
    
    def __init__(self):
        super().__init__(timeout=180)
        
        # Menu 1: UTC-12 to UTC+00
        options_menu1 = [
            discord.SelectOption(label="UTC-12:00 (Baker Island)", value="UTC-12:00"),
            discord.SelectOption(label="UTC-11:00 (American Samoa)", value="UTC-11:00"),
            discord.SelectOption(label="UTC-10:00 (Hawaii)", value="UTC-10:00"),
            discord.SelectOption(label="UTC-09:00 (Alaska)", value="UTC-09:00"),
            discord.SelectOption(label="UTC-08:00 (Pacific Time)", value="UTC-08:00"),
            discord.SelectOption(label="UTC-07:00 (Mountain Time)", value="UTC-07:00"),
            discord.SelectOption(label="UTC-06:00 (Central Time)", value="UTC-06:00"),
            discord.SelectOption(label="UTC-05:00 (Eastern Time)", value="UTC-05:00"),
            discord.SelectOption(label="UTC-04:00 (Atlantic Time)", value="UTC-04:00"),
            discord.SelectOption(label="UTC-03:00 (Brazil, Argentina)", value="UTC-03:00"),
            discord.SelectOption(label="UTC-02:00 (Mid-Atlantic)", value="UTC-02:00"),
            discord.SelectOption(label="UTC-01:00 (Azores)", value="UTC-01:00"),
            discord.SelectOption(label="UTC+00:00 (GMT, London)", value="UTC+00:00"),
        ]
        
        # Menu 2: UTC+01 to UTC+12
        options_menu2 = [
            discord.SelectOption(label="UTC+01:00 (Central Europe)", value="UTC+01:00"),
            discord.SelectOption(label="UTC+02:00 (Eastern Europe)", value="UTC+02:00"),
            discord.SelectOption(label="UTC+03:00 (Moscow, Turkey)", value="UTC+03:00"),
            discord.SelectOption(label="UTC+04:00 (Dubai, Baku)", value="UTC+04:00"),
            discord.SelectOption(label="UTC+05:00 (Pakistan)", value="UTC+05:00"),
            discord.SelectOption(label="UTC+05:30 (India)", value="UTC+05:30"),
            discord.SelectOption(label="UTC+06:00 (Bangladesh)", value="UTC+06:00"),
            discord.SelectOption(label="UTC+07:00 (Bangkok, Jakarta)", value="UTC+07:00"),
            discord.SelectOption(label="UTC+08:00 (China, Singapore)", value="UTC+08:00"),
            discord.SelectOption(label="UTC+09:00 (Japan, Korea)", value="UTC+09:00"),
            discord.SelectOption(label="UTC+10:00 (Australia East)", value="UTC+10:00"),
            discord.SelectOption(label="UTC+11:00 (Solomon Islands)", value="UTC+11:00"),
            discord.SelectOption(label="UTC+12:00 (New Zealand)", value="UTC+12:00"),
        ]
        
        self.add_item(TimezoneSelect(options_menu1, 1))
        self.add_item(TimezoneSelect(options_menu2, 2))


class TimezoneSelect(Select):
    """Timezone selection dropdown"""
    
    def __init__(self, options, menu_number):
        super().__init__(
            placeholder=f"🕐 Select timezone (Menu {menu_number})",
            options=options,
            custom_id=f"timezone_select_{menu_number}"
        )
        self.menu_number = menu_number
    
    async def callback(self, interaction: discord.Interaction):
        print(f"🔍 Timezone selected: {self.values[0]}")
        
        try:
            # merged into this file
            
            if interaction.user.id not in registration_data:
                await interaction.response.send_message(
                    "❌ Registration expired. Please start over.",
                    ephemeral=True
                )
                return
            
            selected_timezone = self.values[0]
            registration_data[interaction.user.id]['timezone'] = selected_timezone
            print(f"✅ Timezone saved: {selected_timezone}")
            
            await interaction.response.send_message(
                "✅ Timezone saved! Now select your hero:",
                view=HeroSelectView(interaction.guild.id),
                ephemeral=True
            )
        
        except Exception as e:
            print(f"❌ ERROR: {e}")
            import traceback
            traceback.print_exc()


class HeroSelectView(View):
    """View for hero selection"""
    
    def __init__(self, guild_id: int = None):
        super().__init__(timeout=180)
        
        import config
        
        options = [
            discord.SelectOption(label=hero, value=hero)
            for hero in config.get_game_data(guild_id, playable_only=True)["heroes"]
        ]
        
        self.add_item(HeroSelect(options))


class HeroItemQuestionView(View):
    """Ask if user has a hero item"""
    
    def __init__(self):
        super().__init__(timeout=180)
    
    @button(label="Yes, I have a hero item", style=discord.ButtonStyle.green)
    async def yes_button(self, interaction: discord.Interaction, button: Button):
        await interaction.response.send_message(
            "Select your hero item:",
            view=HeroItemSelectView(interaction.guild.id),
            ephemeral=True
        )
    
    @button(label="No hero item", style=discord.ButtonStyle.gray)
    async def no_button(self, interaction: discord.Interaction, button: Button):
        # merged into this file
        
        if interaction.user.id not in registration_data:
            await interaction.response.send_message(
                "❌ Registration expired.",
                ephemeral=True
            )
            return
        
        registration_data[interaction.user.id]['hero_item'] = None
        registration_data[interaction.user.id]['hero_item_level'] = None
        
        await interaction.response.send_message(
            "✅ No hero item recorded. Now let's build your deck (select 5 cards):",
            view=DeckSelectionView(interaction.user.id, guild_id=interaction.guild.id),
            ephemeral=True
        )


class HeroItemSelectView(View):
    """View for hero item selection"""
    
    def __init__(self, guild_id: int = None):
        super().__init__(timeout=180)
        
        import config
        
        options = [
            discord.SelectOption(label=item, value=item)
            for item in config.get_game_data(guild_id, playable_only=True)["hero_items"]
        ]
        
        self.add_item(HeroItemSelect(options))


class HeroItemSelect(Select):
    """Hero item selection dropdown"""
    
    def __init__(self, options):
        super().__init__(
            placeholder="Select your hero item",
            options=options,
            custom_id="hero_item_select"
        )
    
    async def callback(self, interaction: discord.Interaction):
        print(f"🔍 Hero item selected: {self.values[0]}")
        
        try:
            # merged into this file
            
            if interaction.user.id not in registration_data:
                await interaction.response.send_message(
                    "❌ Registration expired. Please start over.",
                    ephemeral=True
                )
                return
            
            selected_item = self.values[0]
            registration_data[interaction.user.id]['hero_item'] = selected_item
            print(f"✅ Hero item saved: {selected_item}")
            
            # merged - available in same file:  HeroItemLevelTriggerView
            await interaction.response.send_message(
                f"✅ **{selected_item}** selected! Click below to enter its level:",
                view=HeroItemLevelTriggerView(),
                ephemeral=True
            )
            
        except Exception as e:
            print(f"❌ ERROR: {e}")
            import traceback
            traceback.print_exc()


class HeroSelect(Select):
    """Hero selection dropdown"""
    
    def __init__(self, options):
        super().__init__(
            placeholder="Select your hero",
            options=options,
            custom_id="hero_select"
        )
    
    async def callback(self, interaction: discord.Interaction):
        print(f"🔍 Hero selected: {self.values[0]}")
        
        try:
            # merged into this file
            
            if interaction.user.id not in registration_data:
                await interaction.response.send_message(
                    "❌ Registration expired. Please start over.",
                    ephemeral=True
                )
                return
            
            registration_data[interaction.user.id]['hero'] = self.values[0]
            print(f"✅ Hero saved")
            
            # merged - available in same file:  ParticipantModal3Hero
            await interaction.response.send_modal(ParticipantModal3Hero())
            
        except Exception as e:
            print(f"❌ ERROR: {e}")
            import traceback
            traceback.print_exc()


# ============================================================================
# REGISTRATION TYPE VIEW (Main entry point) - PERSISTENT
# ============================================================================

class RegistrationTypeView(View):
    """Persistent view for initial registration type selection"""
    
    def __init__(self):
        super().__init__(timeout=None)  # PERSISTENT
    
    @button(label="Participant", style=discord.ButtonStyle.green, custom_id="reg_participant_persistent", emoji="🎮", row=0)
    async def participant_registration(self, interaction: discord.Interaction, button: Button):
        try:
            print(f"🔍 Participant button clicked by {interaction.user.name}")
            await interaction.response.defer(ephemeral=True)
            
            participant = db.get_participant(interaction.user.id, interaction.guild.id)
            
            if participant:
                is_approved = participant[32] if len(participant) > 32 else 0
                
                if is_approved:
                    await interaction.followup.send(
                        "❌ **You are already registered and approved!**\n\n"
                        f"Your current registration:\n"
                        f"• Division: **{participant[7]}**\n"
                        f"• Community: **{participant[3]}**\n"
                        f"• Hero: **{participant[9]}** (Level {participant[10]})\n\n"
                        "If you need to update your registration, contact an administrator.",
                        ephemeral=True
                    )
                    return
            
            embed = discord.Embed(
                title="🎮 Participant Registration",
                description="Choose how you'd like to register:",
                color=discord.Color.green()
            )
            embed.add_field(name="💬 Discord Registration", value="Quick registration using Discord modals", inline=False)
            embed.add_field(name="🌐 Browser Registration", value="User-friendly web form with visual deck builder", inline=False)
            embed.add_field(name="📤 Advanced Registration", value="Import settings from a previous registration", inline=False)
            
            await interaction.followup.send(
                embed=embed,
                view=ParticipantRegistrationMethodView(),
                ephemeral=True
            )
            
        except Exception as e:
            print(f"❌ ERROR in participant_registration: {e}")
            import traceback
            traceback.print_exc()
            try:
                await interaction.followup.send("❌ An error occurred. Please try again.", ephemeral=True)
            except:
                pass
    
    @button(label="Spectator", style=discord.ButtonStyle.gray, custom_id="reg_spectator_persistent", emoji="👁️", row=0)
    async def spectator_registration(self, interaction: discord.Interaction, button: Button):
        spectator_role = discord.utils.get(interaction.guild.roles, name="Spectator")
        
        if spectator_role and spectator_role in interaction.user.roles:
            await interaction.response.send_message("❌ **You are already registered as a Spectator!**", ephemeral=True)
            return
        
        # merged - available in same file:  SpectatorModal
        await interaction.response.send_modal(SpectatorModal())
    
    @button(label="Judge", style=discord.ButtonStyle.blurple, custom_id="reg_judge_persistent", emoji="⚖️", row=0)
    async def judge_registration(self, interaction: discord.Interaction, button: Button):
        judge_role = discord.utils.get(interaction.guild.roles, name="Judge")
        
        if judge_role and judge_role in interaction.user.roles:
            await interaction.response.send_message("❌ **You are already registered as a Judge!**", ephemeral=True)
            return
        
        # merged - available in same file:  JudgeModal
        await interaction.response.send_modal(JudgeModal())


# ============================================================================
# PARTICIPANT REGISTRATION METHOD VIEW - PERSISTENT
# ============================================================================

class ParticipantRegistrationMethodView(View):
    """View for selecting participant registration method - PERSISTENT"""
    
    def __init__(self):
        super().__init__(timeout=None)
    
    @button(label="Discord Registration", style=discord.ButtonStyle.primary, custom_id="method_discord_persistent", emoji="💬", row=0)
    async def discord_method(self, interaction: discord.Interaction, button: Button):
        # merged - available in same file:  ParticipantModal1
        await interaction.response.send_modal(ParticipantModal1())
    
    @button(label="Browser Registration", style=discord.ButtonStyle.success, custom_id="method_browser_persistent", emoji="🌐", row=0)
    async def browser_method(self, interaction: discord.Interaction, button: Button):
        try:
            base_url = "https://rr-tournament.vercel.app/register.html"
            params = {
                'discord_id': str(interaction.user.id),
                'username': interaction.user.name,
                'guild_id': str(interaction.guild.id)
            }
            
            registration_url = f"{base_url}?{urllib.parse.urlencode(params)}"
            
            embed = discord.Embed(
                title="🌐 Browser Registration",
                description="Click the button below to complete your registration in your web browser.",
                color=discord.Color.green()
            )
            embed.add_field(
                name="✨ Why Browser Registration?",
                value=(
                    "• Easier deck building with visual card selection\n"
                    "• See your calculated strength in real-time\n"
                    "• Get an export code to quickly re-register later\n"
                    "• More user-friendly interface"
                ),
                inline=False
            )
            embed.add_field(
                name="📋 Your Pre-filled Information",
                value=(
                    f"**Discord ID:** `{interaction.user.id}`\n"
                    f"**Username:** {interaction.user.name}\n"
                    f"**Server:** {interaction.guild.name}"
                ),
                inline=False
            )
            embed.set_footer(text="This link is personalized for you and expires in 30 minutes")
            embed.timestamp = discord.utils.utcnow()
            
            link_view = View(timeout=1800)
            link_view.add_item(Button(
                label="Open Registration Form",
                url=registration_url,
                style=discord.ButtonStyle.link,
                emoji="🌐"
            ))
            
            await interaction.response.send_message(embed=embed, view=link_view, ephemeral=True)
            print(f"✅ Generated browser registration link for {interaction.user.name}")
            
        except Exception as e:
            print(f"❌ Error generating browser registration link: {e}")
            import traceback
            traceback.print_exc()
            await interaction.response.send_message("❌ An error occurred. Please try again.", ephemeral=True)
    
    @button(label="Advanced Registration", style=discord.ButtonStyle.secondary, custom_id="method_advanced_persistent", emoji="📤", row=1)
    async def advanced_method(self, interaction: discord.Interaction, button: Button):
        await interaction.response.send_message(
            "📤 **Advanced Registration**\n\nPlease paste your registration export code:",
            view=AdvancedRegistrationView(),
            ephemeral=True
        )


# ============================================================================
# ADVANCED REGISTRATION VIEWS - PERSISTENT
# ============================================================================

class AdvancedRegistrationView(View):
    """View for advanced registration with import code button - PERSISTENT"""
    
    def __init__(self):
        super().__init__(timeout=None)
    
    @button(label="📤 Paste Export Code", style=discord.ButtonStyle.primary, custom_id="paste_export_code_persistent")
    async def paste_code_button(self, interaction: discord.Interaction, button: Button):
        try:
            # merged - available in same file:  AdvancedRegistrationModal
            await interaction.response.send_modal(AdvancedRegistrationModal())
        except Exception as e:
            print(f"Error opening advanced registration modal: {e}")
            await interaction.response.send_message(f"❌ Error: {str(e)}", ephemeral=True)


class AdvancedRegistrationConfirmView(View):
    """Confirmation view for advanced registration - PERSISTENT"""
    
    def __init__(self):
        super().__init__(timeout=None)
    
    @button(label="✅ Submit Registration", style=discord.ButtonStyle.green, custom_id="confirm_advanced_persistent")
    async def confirm_button(self, interaction: discord.Interaction, button: Button):
        from approval_views import ConfirmationView
        view = ConfirmationView()
        await view.create_approval_ticket(interaction, interaction)
    
    @button(label="❌ Cancel", style=discord.ButtonStyle.red, custom_id="cancel_advanced_persistent")
    async def cancel_button(self, interaction: discord.Interaction, button: Button):
        # merged - available in same file:  registration_data
        
        if interaction.user.id in registration_data:
            del registration_data[interaction.user.id]
        
        await interaction.response.send_message("❌ Registration cancelled.", ephemeral=True)


# ============================================================================
# STATS MODAL TRIGGER VIEW
# ============================================================================


registration_data: Dict = {}

# ============================================================================
# COMMUNITIES LIST - kept in sync with config.py and registration.js
# ============================================================================
COMMUNITIES = [
    "Shining Stars",
    "Empires Gaming",
    "Apoc4lipse",
    "Quack Pack",
    "Lord Gunko",
    "LRT",
    "Nompies",
    "Moes Tavern",
    "SE7ENS",
    "Smile & Wave",
]

COMMUNITY_EMOJIS = {
    "Shining Stars":  "🌟",
    "Empires Gaming": "🦁",
    "Apoc4lipse":     "🔥",
    "Quack Pack":     "🦆",
    "Lord Gunko":     "⚔️",
    "LRT":            "🚀",
    "Nompies":        "🎮",
    "Moes Tavern":    "🍺",
    "SE7ENS":         "7️⃣",
    "Smile & Wave":   "👋",
}

# ============================================================================
# SPECTATOR MODAL
# ============================================================================

class SpectatorModal(Modal, title="Spectator Registration"):
    """Modal for spectator registration"""
    community = TextInput(
        label="What community are you in?",
        placeholder="Enter your community name",
        required=True
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        
        import database as db
        
        settings = db.get_server_settings(interaction.guild.id)
        
        if not settings or not settings[1]:
            await interaction.followup.send(
                "Registration channel not set up. Contact an administrator.",
                ephemeral=True
            )
            return
        
        # Find registration category
        registration_category = None
        for category in interaction.guild.categories:
            if "registration" in category.name.lower() or "pending" in category.name.lower():
                registration_category = category
                break
        
        if not registration_category:
            await interaction.followup.send(
                "❌ No registration category found!",
                ephemeral=True
            )
            return
        
        channel_name = f"spectator-{interaction.user.name}".lower()
        overwrites = {
            interaction.guild.default_role: discord.PermissionOverwrite(read_messages=False),
            interaction.user: discord.PermissionOverwrite(read_messages=True, send_messages=True),
            interaction.guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True)
        }
        
        mod_role   = discord.utils.get(interaction.guild.roles, name="Moderator")
        admin_role = discord.utils.get(interaction.guild.roles, name="Admin")
        if mod_role:
            overwrites[mod_role]   = discord.PermissionOverwrite(read_messages=True, send_messages=True)
        if admin_role:
            overwrites[admin_role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)
        
        ticket_channel = await registration_category.create_text_channel(
            name=channel_name,
            overwrites=overwrites
        )
        
        embed = discord.Embed(title="Spectator Registration Request", color=discord.Color.orange())
        embed.add_field(name="User",      value=interaction.user.mention, inline=False)
        embed.add_field(name="Community", value=self.community.value,     inline=False)
        embed.set_footer(text=f"User ID: {interaction.user.id}")
        
        from approval_views import SpectatorApprovalView
        view = SpectatorApprovalView(interaction.user.id)
        await ticket_channel.send(f"{interaction.user.mention}", embed=embed, view=view)
        
        mentions = [r.mention for r in [mod_role, admin_role] if r]
        if mentions:
            await ticket_channel.send(f"New spectator registration to review! {' '.join(mentions)}")
        
        await interaction.followup.send(
            f"✅ Your spectator registration has been submitted to {ticket_channel.mention}!",
            ephemeral=True
        )


# ============================================================================
# JUDGE MODAL
# ============================================================================

class JudgeModal(Modal, title="Judge Application"):
    """Modal for judge applications"""
    community = TextInput(
        label="What community are you in?",
        placeholder="Enter your community name",
        required=True
    )
    
    experience = TextInput(
        label="Why do you want to be a judge?",
        placeholder="Tell us about your experience or interest",
        style=discord.TextStyle.paragraph,
        required=True
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        
        import database as db
        
        settings = db.get_server_settings(interaction.guild.id)
        
        if not settings or not settings[1]:
            await interaction.followup.send(
                "Registration channel not set up. Contact an administrator.",
                ephemeral=True
            )
            return
        
        registration_category = None
        for category in interaction.guild.categories:
            if "registration" in category.name.lower() or "pending" in category.name.lower():
                registration_category = category
                break
        
        if not registration_category:
            await interaction.followup.send("❌ No registration category found!", ephemeral=True)
            return
        
        channel_name = f"judge-{interaction.user.name}".lower()
        overwrites = {
            interaction.guild.default_role: discord.PermissionOverwrite(read_messages=False),
            interaction.user: discord.PermissionOverwrite(read_messages=True, send_messages=True),
            interaction.guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True)
        }
        
        mod_role   = discord.utils.get(interaction.guild.roles, name="Moderator")
        admin_role = discord.utils.get(interaction.guild.roles, name="Admin")
        if mod_role:
            overwrites[mod_role]   = discord.PermissionOverwrite(read_messages=True, send_messages=True)
        if admin_role:
            overwrites[admin_role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)
        
        ticket_channel = await registration_category.create_text_channel(
            name=channel_name,
            overwrites=overwrites
        )
        
        embed = discord.Embed(title="Judge Application", color=discord.Color.purple())
        embed.add_field(name="User",        value=interaction.user.mention, inline=False)
        embed.add_field(name="Community",   value=self.community.value,     inline=False)
        embed.add_field(name="Why Judge?",  value=self.experience.value,    inline=False)
        embed.set_footer(text=f"User ID: {interaction.user.id}")
        
        from approval_views import JudgeApprovalView
        view = JudgeApprovalView(interaction.user.id)
        await ticket_channel.send(f"{interaction.user.mention}", embed=embed, view=view)
        
        mentions = [r.mention for r in [mod_role, admin_role] if r]
        if mentions:
            await ticket_channel.send(f"New judge application to review! {' '.join(mentions)}")
        
        await interaction.followup.send(
            f"✅ Your judge application has been submitted to {ticket_channel.mention}!",
            ephemeral=True
        )


# ============================================================================
# PARTICIPANT MODAL 1 - Basic Info (community removed — now a dropdown)
# ============================================================================

class ParticipantModal1(Modal, title="Participant Registration - Step 1"):
    """First step - game username and ID only. Community is selected via dropdown next."""
    
    game_username = TextInput(
        label="In-game Username",
        placeholder="Enter your in-game username",
        required=True
    )
    
    game_id = TextInput(
        label="In-game Player ID",
        placeholder="Enter your player ID number",
        required=True
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        print("=" * 60)
        print(f"🔍 ParticipantModal1.on_submit() called")
        print(f"   User: {interaction.user.name} ({interaction.user.id})")
        print(f"   Game Username: {self.game_username.value}")
        print(f"   Game ID: {self.game_id.value}")
        print("=" * 60)
        
        try:
            await interaction.response.defer(ephemeral=True)
            print("✅ Interaction deferred")
            
            # Store basic info — community will be added by CommunitySelectView
            print("🔍 Storing registration data...")
            registration_data[interaction.user.id] = {
                'game_username': self.game_username.value.strip(),
                'game_id':       self.game_id.value.strip(),
                'username':      interaction.user.name
            }
            print(f"✅ Data stored for user {interaction.user.id}")
            
            # Next step: community dropdown
            print("🔍 Sending community selection...")
            await interaction.followup.send(
                "✅ Basic info saved! Now select your community:",
                view=CommunitySelectView(),
                ephemeral=True
            )
            print("✅ Community selection sent!")
            print("=" * 60)
            
        except Exception as e:
            print(f"❌ UNEXPECTED ERROR: {e}")
            import traceback
            traceback.print_exc()
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        f"❌ An error occurred: {str(e)}\nPlease try again.", ephemeral=True
                    )
                else:
                    await interaction.followup.send(
                        f"❌ An error occurred: {str(e)}\nPlease try again.", ephemeral=True
                    )
            except Exception as e2:
                print(f"❌ Failed to send error message: {e2}")


# ============================================================================
# COMMUNITY SELECT VIEW - dropdown + "Other" text input
# ============================================================================

class CommunitySelectView(View):
    """Dropdown for community selection, matching the web registration list."""

    def __init__(self):
        super().__init__(timeout=180)

        options = [
            discord.SelectOption(
                label=name,
                value=name,
                emoji=COMMUNITY_EMOJIS.get(name)
            )
            for name in COMMUNITIES
        ]
        # Add "Other" option at the bottom
        options.append(discord.SelectOption(
            label="Other (not listed)",
            value="__OTHER__",
            emoji="✏️",
            description="Type your community name manually"
        ))

        self.add_item(CommunitySelect(options))


class CommunitySelect(Select):
    """Community dropdown handler."""

    def __init__(self, options):
        super().__init__(
            placeholder="Select your community...",
            options=options,
            custom_id="community_select"
        )

    async def callback(self, interaction: discord.Interaction):
        try:
            selected = self.values[0]

            if selected == "__OTHER__":
                # Open a modal to type the community name
                await interaction.response.send_modal(CommunityOtherModal())
            else:
                if interaction.user.id not in registration_data:
                    await interaction.response.send_message(
                        "❌ Registration expired. Please start over.", ephemeral=True
                    )
                    return

                registration_data[interaction.user.id]['community'] = selected
                print(f"✅ Community saved: {selected}")

                # Proceed to stats
                await interaction.response.send_message(
                    f"✅ Community set to **{selected}**!\n\nClick below to enter your stats:",
                    view=StatsModalTriggerView(),
                    ephemeral=True
                )

        except Exception as e:
            print(f"❌ ERROR in CommunitySelect: {e}")
            import traceback
            traceback.print_exc()


class CommunityOtherModal(Modal, title="Enter Your Community"):
    """Modal shown when the user picks 'Other' from the community dropdown."""

    community_name = TextInput(
        label="Community Name",
        placeholder="Enter your community name",
        required=True,
        max_length=50
    )

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id not in registration_data:
            await interaction.response.send_message(
                "❌ Registration expired. Please start over.", ephemeral=True
            )
            return

        community = self.community_name.value.strip()
        registration_data[interaction.user.id]['community'] = community
        print(f"✅ Community (other) saved: {community}")

        await interaction.response.send_message(
            f"✅ Community set to **{community}**!\n\nClick below to enter your stats:",
            view=StatsModalTriggerView(),
            ephemeral=True
        )


# ============================================================================
# STATS MODAL TRIGGER VIEW
# ============================================================================

class StatsModalTriggerView(View):
    """View with button to open stats modal"""
    
    def __init__(self):
        super().__init__(timeout=180)
    
    @discord.ui.button(label="Enter Stats", style=discord.ButtonStyle.primary, emoji="📊")
    async def open_stats_modal(self, interaction: discord.Interaction, button: Button):
        try:
            modal = ParticipantModal2Stats()
            await interaction.response.send_modal(modal)
        except Exception as e:
            print(f"❌ Error opening ParticipantModal2Stats: {e}")
            import traceback
            traceback.print_exc()


# ============================================================================
# STATS MODAL - Crit, Legendarity, Perks
# ============================================================================

class ParticipantModal2Stats(Modal, title="Character Stats"):
    """Second step - all stats together like the website"""
    
    crit_damage = TextInput(
        label="Critical Damage %",
        placeholder="Enter your crit % (e.g., 1500) - Min: 500%",
        required=True
    )
    
    legendarity = TextInput(
        label="Legendarity",
        placeholder="Sum of legendary card levels (e.g., 180)",
        required=True
    )
    
    perks_level = TextInput(
        label="Perks Level",
        placeholder="Total perks level (e.g., 150)",
        required=True
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id not in registration_data:
            await interaction.response.send_message(
                "❌ Registration expired. Please start over.", ephemeral=True
            )
            return
        
        try:
            crit_val       = int(self.crit_damage.value.strip())
            legendarity_val = int(self.legendarity.value.strip())
            perks_val      = int(self.perks_level.value.strip())
            
            if crit_val < 500:
                await interaction.response.send_message(
                    "❌ Critical damage must be at least 500% to participate!", ephemeral=True
                )
                return
            
            if legendarity_val < 0 or perks_val < 0:
                await interaction.response.send_message(
                    "❌ Legendarity and perks must be positive numbers!", ephemeral=True
                )
                return
            
            registration_data[interaction.user.id]['crit_level']        = crit_val
            registration_data[interaction.user.id]['legendarity']        = legendarity_val
            registration_data[interaction.user.id]['manual_legendarity'] = True
            registration_data[interaction.user.id]['perks_level']        = perks_val
            
            print(f"✅ Stats saved - Crit: {crit_val}, Legendarity: {legendarity_val}, Perks: {perks_val}")
            
            # TimezoneSelectView is defined in this file
            
            await interaction.response.send_message(
                f"✅ Stats saved!\n"
                f"**Crit:** {crit_val}%\n"
                f"**Legendarity:** {legendarity_val}\n"
                f"**Perks:** {perks_val}\n\n"
                f"Now select your timezone:",
                view=TimezoneSelectView(),
                ephemeral=True
            )
            
        except ValueError:
            await interaction.response.send_message(
                "❌ Invalid number format! Please enter valid numbers for all stats.", ephemeral=True
            )
        except Exception as e:
            print(f"❌ Error in ParticipantModal2Stats: {e}")
            import traceback
            traceback.print_exc()
            await interaction.response.send_message(
                "❌ An error occurred. Please try again.", ephemeral=True
            )


# ============================================================================
# PARTICIPANT MODAL 3 - Hero Level
# ============================================================================

class ParticipantModal3Hero(Modal, title="Hero Level"):
    """Third step - hero level"""
    
    hero_level = TextInput(
        label="Hero Level",
        placeholder="Enter your hero level (1-100)",
        required=True,
        max_length=3
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id not in registration_data:
            await interaction.response.send_message(
                "❌ Registration expired. Please start over.", ephemeral=True
            )
            return
        
        try:
            hero_level = int(self.hero_level.value)
            
            if hero_level < 1 or hero_level > 100:
                await interaction.response.send_message(
                    "❌ Hero level must be between 1 and 100!", ephemeral=True
                )
                return
            
            registration_data[interaction.user.id]['hero_level'] = hero_level
            print(f"✅ Hero level saved: {hero_level}")
            
            # HeroItemQuestionView is defined in this file
            
            await interaction.response.send_message(
                f"✅ Hero level saved: {hero_level}\n\nDo you have a hero item?",
                view=HeroItemQuestionView(),
                ephemeral=True
            )
            
        except ValueError:
            await interaction.response.send_message("❌ Invalid number format!", ephemeral=True)
        except Exception as e:
            print(f"❌ Error in ParticipantModal3Hero: {e}")
            import traceback
            traceback.print_exc()
            await interaction.response.send_message("❌ An error occurred. Please try again.", ephemeral=True)


# ============================================================================
# HERO ITEM LEVEL TRIGGER VIEW
# ============================================================================

class HeroItemLevelTriggerView(View):
    """View with button to open hero item level modal"""

    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="Enter Hero Item Level", style=discord.ButtonStyle.primary, emoji="⭐")
    async def open_hero_item_modal(self, interaction: discord.Interaction, button: Button):
        modal = HeroItemLevelModal()
        await interaction.response.send_modal(modal)


# ============================================================================
# HERO ITEM LEVEL MODAL
# ============================================================================

class HeroItemLevelModal(Modal, title="Hero Item Level"):
    """Modal for entering hero item level"""
    
    item_level = TextInput(
        label="Hero Item Level",
        placeholder="Enter your hero item level (1-20)",
        required=True,
        style=discord.TextStyle.short
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        try:
            if interaction.user.id not in registration_data:
                await interaction.response.send_message(
                    "❌ Registration expired. Please start over.", ephemeral=True
                )
                return
            
            try:
                item_lvl = int(self.item_level.value.strip())
                
                if not (1 <= item_lvl <= 20):
                    await interaction.response.send_message(
                        "❌ Hero item level must be between 1 and 20.", ephemeral=True
                    )
                    return
                
                registration_data[interaction.user.id]['hero_item_level'] = item_lvl
                print(f"✅ Hero item level saved: {item_lvl}")
                
                # DeckSelectionView is defined in this file
                
                await interaction.response.send_message(
                    f"✅ Hero item level saved: {item_lvl}\n\nNow let's build your deck (select 5 cards):",
                    view=DeckSelectionView(interaction.user.id, guild_id=interaction.guild.id),
                    ephemeral=True
                )
                
            except ValueError:
                await interaction.response.send_message(
                    "❌ Please enter a valid number for the item level.", ephemeral=True
                )
                
        except Exception as e:
            print(f"❌ Error in HeroItemLevelModal: {e}")
            import traceback
            traceback.print_exc()
            await interaction.response.send_message("❌ An error occurred. Please try again.", ephemeral=True)


# ============================================================================
# ADVANCED REGISTRATION MODAL
# ============================================================================

class AdvancedRegistrationModal(Modal, title="Import Registration Code"):
    """Modal for pasting export code"""
    
    export_code = TextInput(
        label="Export Code",
        placeholder="Paste your registration export code here...",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=4000
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        
        try:
            parts = [p.strip() for p in self.export_code.value.split(',')]
            
            if len(parts) < 21:
                await interaction.followup.send(
                    "❌ Invalid export code format! Make sure you copied the entire code.", ephemeral=True
                )
                return
            
            game_username    = parts[0]
            game_id          = parts[1]
            crit_level       = int(parts[2])
            legendarity      = int(parts[3])
            perks_level      = int(parts[4])
            timezone         = parts[5]
            community        = parts[6]
            hero             = parts[7]
            hero_level       = int(parts[8])
            hero_item        = parts[9] if parts[9] != 'None' else None
            hero_item_level  = int(parts[10]) if parts[10] != '0' else None
            
            cards = []
            for i in range(5):
                idx = 11 + (i * 2)
                if idx + 1 < len(parts):
                    cards.append({'name': parts[idx], 'level': parts[idx + 1]})
            
            from utils import calculate_participant_strength
            
            participant_data = {
                'crit_level':       crit_level,
                'legendarity':      legendarity,
                'manual_legendarity': True,
                'cards':            cards,
                'perks_level':      perks_level
            }
            
            metrics  = calculate_participant_strength(participant_data, interaction.guild.id)
            division = metrics['division']
            
            if not division:
                await interaction.followup.send(
                    "❌ Invalid stats in export code! Please check your values.", ephemeral=True
                )
                return
            
            registration_data[interaction.user.id] = {
                'game_username':     game_username,
                'game_id':           game_id,
                'crit_level':        crit_level,
                'legendarity':       legendarity,
                'manual_legendarity': True,
                'perks_level':       perks_level,
                'division':          division,
                'timezone':          timezone,
                'community':         community,
                'hero':              hero,
                'hero_level':        hero_level,
                'hero_item':         hero_item,
                'hero_item_level':   hero_item_level,
                'cards':             cards,
                'username':          interaction.user.name
            }
            
            from utils import format_strength_display
            
            embed = discord.Embed(
                title="📤 Import Preview",
                description="Please review your imported settings:",
                color=discord.Color.purple()
            )
            embed.add_field(name="Game Username", value=game_username,                   inline=True)
            embed.add_field(name="Game ID",       value=game_id,                         inline=True)
            embed.add_field(name="Community",     value=community,                       inline=True)
            embed.add_field(name="Timezone",      value=timezone,                        inline=True)
            embed.add_field(name="Hero",          value=f"{hero} (Lv {hero_level})",     inline=True)
            
            if hero_item:
                embed.add_field(name="Hero Item", value=f"{hero_item} (Lv {hero_item_level})", inline=True)
            else:
                embed.add_field(name="Hero Item", value="None", inline=True)
            
            cards_text = "\n".join([f"{i+1}. {c['name']} - Lv {c['level']}" for i, c in enumerate(cards)])
            embed.add_field(name="Deck", value=cards_text, inline=False)
            
            strength_display = format_strength_display(metrics)
            embed.add_field(name="Calculated Strength", value=strength_display, inline=False)
            
            embed.set_footer(text="Click Submit to complete registration or Cancel to start over")
            
            # AdvancedRegistrationConfirmView is defined in this file
            
            await interaction.followup.send(embed=embed, view=AdvancedRegistrationConfirmView(), ephemeral=True)
            
        except ValueError as ve:
            await interaction.followup.send(
                f"❌ Error parsing numbers in export code: {str(ve)}\n\nMake sure all levels are valid numbers.",
                ephemeral=True
            )
        except IndexError:
            await interaction.followup.send(
                "❌ Export code is incomplete or malformed.\n\nMake sure you copied the entire code.",
                ephemeral=True
            )
        except Exception as e:
            await interaction.followup.send(
                f"❌ Error parsing export code: {str(e)}\n\nMake sure you copied the entire code correctly.",
                ephemeral=True
            )
            import traceback
            traceback.print_exc()

# ============================================================================
# Participant Flow Views (from participant_flow.py)
# ============================================================================

class CardSelectView(View):
    """Card selection view with pagination"""
    def __init__(self, card_number: int):
        super().__init__()
        self.card_number = card_number
        
        cards_per_select = 25
        num_selects = min(3, (len(CARDS) + cards_per_select - 1) // cards_per_select)
        
        for i in range(num_selects):
            start_idx = i * cards_per_select
            end_idx = min(start_idx + cards_per_select, len(CARDS))
            chunk = CARDS[start_idx:end_idx]
            
            select = Select(
                placeholder=f"Card Group {i+1} ({chunk[0][:10]}...)",
                options=[discord.SelectOption(label=card, value=card) for card in chunk],
                custom_id=f"card_select_{self.card_number}_{i}",
                row=i
            )
            select.callback = self.card_callback
            self.add_item(select)
    
    async def card_callback(self, interaction: discord.Interaction):
        # merged - available in same file:  registration_data
        
        if interaction.user.id not in registration_data:
            await interaction.response.send_message(
                "Registration data lost. Please start over.", ephemeral=True
            )
            return
        
        selected_card = interaction.data['values'][0]
        
        cards = registration_data[interaction.user.id].get('cards', [])
        if any(c['name'] == selected_card for c in cards):
            await interaction.response.send_message(
                "Card already selected! Choose a different one.", ephemeral=True
            )
            return
        
        view = CardLevelView(selected_card, self.card_number)
        await interaction.response.send_message(
            f"Select level for {selected_card}:", view=view, ephemeral=True
        )

class CardLevelView(View):
    """Card level selection with reincarnation options"""
    def __init__(self, card_name: str, card_number: int):
        super().__init__()
        self.card_name = card_name
        self.card_number = card_number
        
        is_legendary = card_name in LEGENDARY_CARDS
        options = [discord.SelectOption(label=f"Level {i}", value=str(i)) 
                  for i in range(1, 16)]
        
        if is_legendary:
            options.extend([
                discord.SelectOption(label="Reincarnated I (16)", value="Reincarnated I"),
                discord.SelectOption(label="Reincarnated II (17)", value="Reincarnated II"),
                discord.SelectOption(label="Reincarnated III (18)", value="Reincarnated III")
            ])
        
        select = Select(placeholder="Choose card level", options=options[:25])
        select.callback = self.level_callback
        self.add_item(select)
    
    async def level_callback(self, interaction: discord.Interaction):
        # merged - available in same file:  registration_data
        
        if interaction.user.id not in registration_data:
            await interaction.response.send_message(
                "Registration data lost. Please start over.", ephemeral=True
            )
            return
        
        level = interaction.data['values'][0]
        registration_data[interaction.user.id]['cards'].append({
            'name': self.card_name,
            'level': level
        })
        
        if self.card_number < 5:
            view = CardSelectView(self.card_number + 1)
            await interaction.response.send_message(
                f"Card {self.card_number} selected! Now select Card {self.card_number + 1}:",
                view=view, ephemeral=True
            )
        else:
            data = registration_data[interaction.user.id]
            hero_name = data['hero']
            view = HeroicItemSelectView(hero_name)
            await interaction.response.send_message(
                f"Cards saved! Now let's set up your equipment.\n\n"
                f"**Step 1/4:** Select your Heroic Item for {hero_name}:",
                view=view, ephemeral=True
            )

class HeroicItemSelectView(View):
    """Heroic item selection"""
    def __init__(self, hero_name: str):
        super().__init__()
        self.hero_name = hero_name
        
        heroic_item = HEROIC_ITEMS.get(hero_name)
        options = []
        
        # Add "No Item" option first
        options.append(discord.SelectOption(
            label="No Heroic Item",
            value="None",
            description="I don't have a heroic item yet",
            emoji="❌"
        ))
        
        if heroic_item:
            options.append(discord.SelectOption(
                label=heroic_item, value=heroic_item,
                description=f"For {hero_name}", emoji="⭐"
            ))
        
        for item in UNIVERSAL_HEROIC_ITEMS:
            if item != heroic_item:
                options.append(discord.SelectOption(
                    label=item, value=item,
                    description="Universal item", emoji="🦆"
                ))
        
        if len(options) == 1:  # Only "No Item" option
            options.append(discord.SelectOption(
                label="Royal Duck", value="Royal Duck",
                description="Universal", emoji="🦆"
            ))
        
        select = Select(
            placeholder=f"Choose Heroic Item for {hero_name}",
            options=options[:25],  # Discord limit
            custom_id="heroic_item_select"
        )
        select.callback = self.item_callback
        self.add_item(select)
    
    async def item_callback(self, interaction: discord.Interaction):
        # merged - available in same file:  registration_data
        
        if interaction.user.id not in registration_data:
            await interaction.response.send_message(
                "Registration data lost. Please start over.", ephemeral=True
            )
            return
        
        selected_item = interaction.data['values'][0]
        
        # Initialize items dict if it doesn't exist
        if 'items' not in registration_data[interaction.user.id]:
            registration_data[interaction.user.id]['items'] = {}
        
        # If "None" selected, set heroic item to None and move to weapon
        if selected_item == "None":
            registration_data[interaction.user.id]['items']['heroic'] = {
                'name': 'None',
                'level': 0
            }
            
            view = ItemSelectView("Weapon")
            await interaction.response.send_message(
                f"No heroic item selected. **Step 2/4:** Now select your Weapon:",
                view=view, ephemeral=True
            )
            return
        
        # Otherwise, show level selection
        view = HeroicItemLevelView(selected_item)
        await interaction.response.send_message(
            f"Select level for {selected_item} (1-20):",
            view=view, ephemeral=True
        )

class HeroicItemLevelView(View):
    """Heroic item level selection"""
    def __init__(self, item_name: str):
        super().__init__()
        self.item_name = item_name
        
        select = Select(
            placeholder="Levels 1-20",
            options=[discord.SelectOption(label=f"Level {i}", value=str(i)) 
                    for i in range(1, 21)],
            custom_id="heroic_level_select_1"
        )
        select.callback = self.level_callback
        self.add_item(select)
    
    async def level_callback(self, interaction: discord.Interaction):
        # merged - available in same file:  registration_data
        
        if interaction.user.id not in registration_data:
            await interaction.response.send_message(
                "Registration data lost. Please start over.", ephemeral=True
            )
            return
        
        level = int(interaction.data['values'][0])
        
        if 'items' not in registration_data[interaction.user.id]:
            registration_data[interaction.user.id]['items'] = {}
        
        registration_data[interaction.user.id]['items']['heroic'] = {
            'name': self.item_name,
            'level': level
        }
        
        view = ItemSelectView("Weapon")
        await interaction.response.send_message(
            f"Heroic Item saved! **Step 2/4:** Now select your Weapon:",
            view=view, ephemeral=True
        )

class ItemSelectView(View):
    """Weapon/Armor/Amulet selection"""
    def __init__(self, item_type: str):
        super().__init__()
        self.item_type = item_type
        
        items = ITEMS[item_type]
        select = Select(
            placeholder=f"Choose your {item_type}",
            options=[discord.SelectOption(label=item, value=item) for item in items],
            custom_id=f"{item_type}_select"
        )
        select.callback = self.item_callback
        self.add_item(select)
    
    async def item_callback(self, interaction: discord.Interaction):
        # merged - available in same file:  registration_data
        
        if interaction.user.id not in registration_data:
            await interaction.response.send_message(
                "Registration data lost. Please start over.", ephemeral=True
            )
            return
        
        selected_item = interaction.data['values'][0]
        view = ItemRarityView(selected_item, self.item_type)
        await interaction.response.send_message(
            f"Select rarity for {selected_item}:", view=view, ephemeral=True
        )

class ItemRarityView(View):
    """Item rarity selection"""
    def __init__(self, item_name: str, item_type: str):
        super().__init__()
        self.item_name = item_name
        self.item_type = item_type
        
        options = [
            discord.SelectOption(label="Common", value="Common", emoji="⚪"),
            discord.SelectOption(label="Rare", value="Rare", emoji="🔵"),
            discord.SelectOption(label="Epic", value="Epic", emoji="🟣"),
            discord.SelectOption(label="Legendary", value="Legendary", emoji="🟠"),
            discord.SelectOption(label="Mythic", value="Mythic", emoji="🔴")
        ]
        
        select = Select(placeholder="Choose item rarity", options=options,
                       custom_id=f"rarity_select_{item_type}")
        select.callback = self.rarity_callback
        self.add_item(select)
    
    async def rarity_callback(self, interaction: discord.Interaction):
        # merged - available in same file:  registration_data
        
        if interaction.user.id not in registration_data:
            await interaction.response.send_message(
                "Registration data lost. Please start over.", ephemeral=True
            )
            return
        
        rarity = interaction.data['values'][0]
        max_level = RARITY_MAX_LEVELS[rarity]
        view = ItemLevelView(self.item_name, self.item_type, rarity, max_level)
        await interaction.response.send_message(
            f"Select level for {self.item_name} ({rarity}, max: {max_level}):",
            view=view, ephemeral=True
        )

class ItemLevelView(View):
    """Item level selection"""
    def __init__(self, item_name: str, item_type: str, rarity: str, max_level: int):
        super().__init__()
        self.item_name = item_name
        self.item_type = item_type
        self.rarity = rarity
        self.max_level = max_level
        
        options = [discord.SelectOption(label=f"Level {i}", value=str(i))
                  for i in range(1, max_level + 1)]
        
        select = Select(
            placeholder=f"Choose level (1-{max_level})",
            options=options[:25], custom_id=f"level_select_{item_type}"
        )
        select.callback = self.level_callback
        self.add_item(select)
        
        if max_level > 25:
            select2 = Select(
                placeholder=f"Levels 26-{max_level}",
                options=[discord.SelectOption(label=f"Level {i}", value=str(i))
                        for i in range(26, max_level + 1)],
                custom_id=f"level_select_{item_type}_2", row=1
            )
            select2.callback = self.level_callback
            self.add_item(select2)
    
    async def level_callback(self, interaction: discord.Interaction):
        # merged - available in same file:  registration_data
        from approval_views import ConfirmationView
        
        if interaction.user.id not in registration_data:
            await interaction.response.send_message(
                "Registration data lost. Please start over.", ephemeral=True
            )
            return
        
        level = int(interaction.data['values'][0])
        
        if 'items' not in registration_data[interaction.user.id]:
            registration_data[interaction.user.id]['items'] = {}
        
        registration_data[interaction.user.id]['items'][self.item_type.lower()] = {
            'name': self.item_name,
            'rarity': self.rarity,
            'level': level
        }
        
        if self.item_type == "Weapon":
            view = ItemSelectView("Armor")
            msg = "Weapon saved! **Step 3/4:** Now select your Armor:"
        elif self.item_type == "Armor":
            view = ItemSelectView("Amulet")
            msg = "Armor saved! **Step 4/4:** Now select your Amulet:"
        else:
            # Show confirmation
            data = registration_data[interaction.user.id]
            
            confirm_embed = discord.Embed(
                title="Confirm Your Registration",
                description="Please review your information before submitting:",
                color=discord.Color.blue()
            )
            confirm_embed.add_field(name="Community", value=data['community'], inline=True)
            confirm_embed.add_field(name="Game Username", value=data['game_username'], inline=True)
            confirm_embed.add_field(name="Game ID", value=data['game_id'], inline=True)
            confirm_embed.add_field(name="Timezone", value=data.get('timezone', 'Not set'), inline=True)
            confirm_embed.add_field(name="Division", value=data['division'], inline=True)
            confirm_embed.add_field(name="Crit Level", value=str(data['crit_level']), inline=True)
            confirm_embed.add_field(name="Hero", value=data['hero'], inline=True)
            confirm_embed.add_field(name="Hero Level", value=str(data['hero_level']), inline=True)
            
            cards_text = "\n".join([f"{i+1}. {c['name']} - Level {c['level']}" 
                                   for i, c in enumerate(data['cards'])])
            confirm_embed.add_field(name="Deck (5 Cards)", value=cards_text, inline=False)
            
            items = data['items']
            heroic_display = (f"{items['heroic']['name']} - Lv {items['heroic']['level']}" 
                            if items['heroic']['name'] != 'None' 
                            else "No Heroic Item")
            
            items_text = (
                f"⭐ **Heroic Item:** {heroic_display}\n"
                f"⚔️ **Weapon:** {items['weapon']['name']} ({items['weapon']['rarity']}) - Lv {items['weapon']['level']}\n"
                f"🛡️ **Armor:** {items['armor']['name']} ({items['armor']['rarity']}) - Lv {items['armor']['level']}\n"
                f"📿 **Amulet:** {items['amulet']['name']} ({items['amulet']['rarity']}) - Lv {items['amulet']['level']}"
            )
            confirm_embed.add_field(name="Equipment", value=items_text, inline=False)
            
            view = ConfirmationView()
            await interaction.response.send_message(embed=confirm_embed, view=view, ephemeral=True)
            return
        
        await interaction.response.send_message(msg, view=view, ephemeral=True)