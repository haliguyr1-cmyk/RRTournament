"""utils.py - FIXED"""
"""Utility helper functions for the tournament bot"""

import discord
import database as db
from config import (
    COMMUNITIES, 
    PANTHEON_BONUSES,
    calculate_legendarity_score,
    calculate_pantheon_bonus,
    calculate_total_strength,
    get_division_from_strength
)

# ============================================================================
# COMMUNITY FUNCTIONS
# ============================================================================

def get_community_abbreviation(community_name: str, guild_id: int = None) -> str:
    """
    Get abbreviation for a community name.
    Tries DB first (if guild_id provided), then config, then auto-generates.
    """
    # 1. Try DB lookup (most up-to-date)
    if guild_id:
        try:
            communities = db.get_communities(guild_id)
            for c in communities:
                if c['name'].lower() == community_name.lower():
                    return c['abbreviation']
        except Exception as e:
            print(f"⚠️ DB community abbreviation lookup failed: {e}")

    # 2. Fall back to config hardcoded map
    abbrev = COMMUNITIES.get(community_name, None)
    if abbrev:
        return abbrev

    # 3. Auto-generate from words
    words = community_name.split()
    if len(words) > 1:
        return ''.join(word[0].upper() for word in words[:3])
    else:
        return community_name[:3].upper()


def get_community_emoji(community: str, guild_id: int = None) -> str:
    """
    Get emoji for community.
    Tries DB first (if guild_id provided), then hardcoded map, then auto-assigns.
    """
    # 1. Try DB lookup
    if guild_id:
        try:
            communities = db.get_communities(guild_id)
            for c in communities:
                if c['name'].lower() == community.lower():
                    return c['emoji']
        except Exception as e:
            print(f"⚠️ DB community emoji lookup failed: {e}")

    # 2. Hardcoded fallback map
    emoji_map = {
        "Ronin Gaming":   "🥷",
        "Empires Gaming": "🦁",
        "Shinning Stars": "🌟"
    }
    if community in emoji_map:
        return emoji_map[community]

    # 3. Deterministic emoji from community name hash
    emoji_options = [
        "🔷", "🔶", "🟢", "🟣", "🟡", "🟠",
        "⚡", "🌊", "🔥", "💎", "⭐", "🎯",
        "🎮", "🏆", "⚔️", "🛡️", "👾", "🎪"
    ]
    hash_value = sum(ord(c) for c in community)
    return emoji_options[hash_value % len(emoji_options)]


# ============================================================================
# STRENGTH CALCULATION FUNCTIONS
# ============================================================================

def calculate_participant_strength(participant_data: dict, guild_id: int) -> dict:
    """
    Calculate all strength metrics for a participant (with reincarnation boost)
    
    Args:
        participant_data: Dictionary with participant info (crit_level, cards, perks_level)
        guild_id: Guild ID to get tournament-specific weights and settings
    
    Returns:
        Dictionary with calculated metrics including reincarnation boost
    """
    base_crit = participant_data.get('crit_level', 0)
    cards = participant_data.get('cards', [])
    perks = participant_data.get('perks_level', 0)
    
    # Check if manual legendarity was provided (takes priority)
    if participant_data.get('manual_legendarity') and 'legendarity' in participant_data:
        legendarity = participant_data['legendarity']
    else:
        legendarity = calculate_legendarity_score(cards)
    
    adjusted_crit = calculate_pantheon_bonus(cards, base_crit)
    
    # Get guild-specific settings
    weights = db.get_mm_weights(guild_id)
    thresholds = db.get_division_thresholds(guild_id)
    reincarnation_settings = db.get_reincarnation_settings(guild_id)
    
    # Calculate total strength with reincarnation boost
    total_strength = calculate_total_strength(
        base_crit, 
        legendarity, 
        perks, 
        cards, 
        weights,
        reincarnation_settings['enabled'],
        reincarnation_settings['bonus']
    )
    
    division = get_division_from_strength(total_strength, thresholds)
    
    # Find pantheon cards
    pantheon_cards = []
    for card in cards:
        card_name = card if isinstance(card, str) else card.get('name', '')
        if card_name in PANTHEON_BONUSES:
            pantheon_cards.append({
                'name': card_name,
                'bonus': PANTHEON_BONUSES[card_name]
            })
    
    # Find reincarnated cards
    reincarnated_cards = []
    reincarnation_boost_total = 0.0
    
    if reincarnation_settings['enabled']:
        from config import REINCARNATION_MULTIPLIERS
        
        for card in cards:
            card_level = card.get('level', 0) if isinstance(card, dict) else 0
            card_name = card.get('name', '') if isinstance(card, dict) else card
            
            if isinstance(card_level, str):
                try:
                    card_level = int(card_level)
                except:
                    card_level = 0
            
            if card_level in REINCARNATION_MULTIPLIERS:
                multiplier = REINCARNATION_MULTIPLIERS[card_level]
                boost = reincarnation_settings['bonus'] * multiplier
                reincarnation_boost_total += boost
                
                reincarnated_cards.append({
                    'name': card_name,
                    'level': card_level,
                    'boost': boost
                })
    
    return {
        'base_crit':                 base_crit,
        'adjusted_crit':             adjusted_crit,
        'legendarity':               legendarity,
        'perks':                     perks,
        'total_strength':            total_strength,
        'division':                  division,
        'pantheon_cards':            pantheon_cards,
        'reincarnated_cards':        reincarnated_cards,
        'reincarnation_boost_total': reincarnation_boost_total
    }


# ============================================================================
# STRENGTH DISPLAY
# ============================================================================

def format_strength_display(metrics: dict) -> str:
    """
    Format strength metrics for display (with reincarnation boost).
    The output MUST contain "Division: <name>" for _parse_division() in
    browser_approval_handler.py to extract it correctly.
    """
    lines = [
        f"Base Crit: {metrics['base_crit']}%"
    ]
    
    if metrics.get('pantheon_cards'):
        bonus_text = ", ".join([
            f"{c['name']} (+{int(c['bonus']*100)}%)"
            for c in metrics['pantheon_cards']
        ])
        lines.append(f"Pantheon Bonuses: {bonus_text}")
        lines.append(f"Adjusted Crit: {metrics['adjusted_crit']}%")
    
    lines.extend([
        f"Legendarity: {metrics['legendarity']}",
        f"Perks: {metrics['perks']}",
    ])
    
    if metrics.get('reincarnated_cards'):
        reinc_text = ", ".join([
            f"{c['name']}(R{c['level']-15}) +{int(c['boost']*100)}%"
            for c in metrics['reincarnated_cards']
        ])
        total_reinc_boost = metrics.get('reincarnation_boost_total', 0) * 100
        lines.append(f"🔄 Reincarnation Boost: {reinc_text}")
        lines.append(f"Total Reincarnation: +{total_reinc_boost:.0f}%")
    
    lines.extend([
        f"Total Strength: {metrics['total_strength']}",
        f"Division: {metrics['division']}"   # ← plain "Division: X" for _parse_division()
    ])
    
    return "\n".join(lines)


# ============================================================================
# DIVISION FUNCTIONS
# ============================================================================

def get_division_from_crit(crit_level: int) -> str:
    """
    LEGACY FUNCTION - For backward compatibility only.
    Use calculate_participant_strength() for new code.
    """
    from config import DEFAULT_DIVISION_THRESHOLDS
    
    for division, (min_val, max_val) in DEFAULT_DIVISION_THRESHOLDS.items():
        if min_val <= crit_level <= max_val:
            return division
    
    return None


def get_division_abbreviation(division: str) -> str:
    """Get short abbreviation for division"""
    abbrev_map = {
        "Lightweight":      "LW",
        "Cruiserweight":    "CW",
        "Middleweight":     "MW",
        "Heavyweight":      "HW",
        "Super Heavyweight":"SHW",
        "Champion":         "CHAMP"
    }
    return abbrev_map.get(division, "UNK")


async def update_division_channel_count(guild: discord.Guild, division: str):
    """Update the division CATEGORY name with current player count based on ROLES"""
    
    division_role = discord.utils.get(guild.roles, name=division)
    if division_role:
        member_count = len(division_role.members)
        print(f"📊 Counted {member_count} participants in {division} from role")
    else:
        print(f"❌ Could not find role for {division}")
        return
    
    division_category = None
    for category in guild.categories:
        cat_name_lower = category.name.lower()
        div_lower = division.lower()
        
        clean_cat_name = cat_name_lower.split('-')[0].split('(')[0].strip()
        clean_div_name = div_lower.replace(" ", "")
        
        if clean_div_name in clean_cat_name or div_lower in cat_name_lower:
            division_category = category
            break
    
    if not division_category:
        print(f"⚠️ Category not found for {division}")
        return
    
    current_name = division_category.name
    max_count = 24
    base_name = current_name
    
    if '-' in current_name:
        parts = current_name.split('-')
        if len(parts) >= 1:
            base_name = parts[0].strip()
        if len(parts) >= 3:
            try:
                max_count = int(parts[2])
            except:
                max_count = 24
    
    new_category_name = f"{base_name}-{member_count}-{max_count}"
    
    try:
        if division_category.name != new_category_name:
            await division_category.edit(name=new_category_name)
            print(f"✅ Updated {division} category: {current_name} -> {new_category_name}")
        else:
            print(f"ℹ️ Category name already correct: {new_category_name}")
    except Exception as e:
        print(f"❌ Failed to update category name for {division}: {e}")


# ============================================================================
# ROLE MANAGEMENT FUNCTIONS
# ============================================================================

async def add_role_to_member(member: discord.Member, role_name: str) -> bool:
    """Add a role to a member, creating it if necessary"""
    role = discord.utils.get(member.guild.roles, name=role_name)
    
    if not role:
        try:
            role = await member.guild.create_role(name=role_name)
            print(f"✅ Created new role: {role_name}")
        except Exception as e:
            print(f"❌ Failed to create role {role_name}: {e}")
            return False
    
    try:
        await member.add_roles(role)
        print(f"✅ Added role {role_name} to {member.name}")
        return True
    except Exception as e:
        print(f"❌ Failed to add role {role_name} to {member.name}: {e}")
        return False


async def remove_role_from_member(member: discord.Member, role_name: str) -> bool:
    """Remove a role from a member"""
    role = discord.utils.get(member.guild.roles, name=role_name)
    
    if not role:
        return False
    
    try:
        await member.remove_roles(role)
        print(f"✅ Removed role {role_name} from {member.name}")
        return True
    except Exception as e:
        print(f"❌ Failed to remove role {role_name} from {member.name}: {e}")
        return False


# ============================================================================
# JUDGE TICKET ACCESS
# ============================================================================

async def grant_judge_access(channel: discord.TextChannel, guild: discord.Guild) -> bool:
    """Give the Judge role view/send access to an approved ticket channel."""
    judge_role = discord.utils.get(guild.roles, name="Judge")
    if not judge_role:
        print("⚠️ No 'Judge' role found — skipping judge ticket access")
        return False
    try:
        await channel.set_permissions(judge_role, read_messages=True, send_messages=True)
        print(f"✅ Granted Judge access to #{channel.name}")
        return True
    except Exception as e:
        print(f"⚠️ Could not grant Judge access to #{channel.name}: {e}")
        return False


# ============================================================================
# THREAD MANAGEMENT FUNCTIONS
# ============================================================================

async def add_users_to_thread(thread: discord.Thread, guild: discord.Guild, requesting_user: discord.Member):
    """Add moderators and administrators to a private thread"""
    mod_role   = discord.utils.get(guild.roles, name="Moderator")
    admin_role = discord.utils.get(guild.roles, name="Administrator")
    
    if mod_role:
        for member in mod_role.members:
            if member.id != requesting_user.id:
                try:
                    await thread.add_user(member)
                except Exception as e:
                    print(f"Failed to add moderator {member.name} to thread: {e}")
    
    if admin_role:
        for member in admin_role.members:
            if member.id != requesting_user.id:
                try:
                    await thread.add_user(member)
                except Exception as e:
                    print(f"Failed to add admin {member.name} to thread: {e}")