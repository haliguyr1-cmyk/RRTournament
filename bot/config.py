"""config.py - UPDATED with DB-backed Pantheon and Reincarnation Boost"""
"""Configuration and constants for the Rush Royale Tournament Bot"""

# ============================================================================
# TOURNAMENT MODES
# ============================================================================
TOURNAMENT_MODES = {
    "COMMUNITY_VS_COMMUNITY": "community_vs_community",
    "FREE_FOR_ALL": "free_for_all"
}

# ============================================================================
# COMMUNITIES - Now extensible with abbreviations
# ============================================================================
COMMUNITIES = {
    "Shining Stars":  "SS",
    "Empires Gaming": "EMP",
    "Apoc4lipse":     "APOC",
    "Quack Pack":     "QP",
    "Lord Gunko":     "LG",
    "LRT":            "LRT",
    "Nompies":        "NOM",
    "Moes Tavern":    "MOE",
    "SE7ENS":         "SE7",
    "Smile & Wave":   "S&W",
}

COMMUNITY_ABBREVIATIONS = {v: k for k, v in COMMUNITIES.items()}

# ============================================================================
# PANTHEON BONUSES - FALLBACK ONLY
# Live values are stored in the pantheon_units DB table and managed via
# /pantheon_add, /pantheon_remove, /pantheon_list slash commands.
# Current active roster (as of last update):
#   Wukong (newest, +30%), Valkerie (+15%), Twins (+15%),
#   Franky & Stein (+15%), Twilight Ranger (+15%)
#   Phoenix → REMOVED (oldest, dropped when Wukong was added)
# ============================================================================
PANTHEON_BONUSES = {
    "Twilight Ranger": 0.15,
    "Franky & Stein":  0.15,
    "Twins":           0.15,
    "Valkerie":        0.15,
    "Wukong":          0.30,
}

# ============================================================================
# REINCARNATION BOOST
# ============================================================================
DEFAULT_REINCARNATION_ENABLED = True
DEFAULT_REINCARNATION_BONUS   = 0.02

REINCARNATION_MULTIPLIERS = {
    16: 1,  # R1 = 1x base bonus
    17: 2,  # R2 = 2x base bonus
    18: 3   # R3 = 3x base bonus
}

# ============================================================================
# MATCHMAKING FORMULA WEIGHTS (Default values)
# ============================================================================
DEFAULT_MM_WEIGHTS = {
    "crit":        0.50,
    "legendarity": 0.25,
    "perks":       0.25
}

# ============================================================================
# DIVISION THRESHOLDS
# ============================================================================
DEFAULT_DIVISION_THRESHOLDS = {
    "Lightweight":       (0,    499),
    "Cruiserweight":     (500,  999),
    "Middleweight":      (1000, 1499),
    "Heavyweight":       (1500, 1999),
    "Super Heavyweight": (2000, 2499),
    "Champion":          (2500, 10000)
}

# ============================================================================
# TIMEZONES
# ============================================================================
TIMEZONES = [
    "UTC-12:00", "UTC-11:00", "UTC-10:00", "UTC-09:00", "UTC-08:00", "UTC-07:00",
    "UTC-06:00", "UTC-05:00", "UTC-04:00", "UTC-03:00", "UTC-02:00", "UTC-01:00",
    "UTC+00:00", "UTC+01:00", "UTC+02:00", "UTC+03:00", "UTC+04:00", "UTC+05:00",
    "UTC+06:00", "UTC+07:00", "UTC+08:00", "UTC+09:00", "UTC+10:00", "UTC+11:00", "UTC+12:00"
]

# ============================================================================
# HEROES
# ============================================================================
HEROES = [
    "Necromancer (Legendary)", "Fortuna (Legendary)", "Zeus (Legendary)",
    "Lucia (Legendary)",
    "Gadget (Epic)", "Mari (Epic)", "Snowflake (Epic)", "Flicker (Epic)",
    "Jake Paul (Epic)", "Mermaid (Epic)",
    "Trickster (Rare)", "Elementalist (Rare)", "Jay (Rare)",
    "Captain (Common)", "Bestie (Common)"
]

# ============================================================================
# HERO ITEMS
# ============================================================================
HERO_ITEMS = [
    "Shadow Blade", "Ethereal Phylactery", "Lucky Coin", "Star Gaze",
    "Rhandumization Key", "Unstable Jelly", "Ice Reflection", "Royal Duck",
    "RR Champion Belt", "Bubble Wand", "Mana Power-up Flask",
    "Scroll of the Elements", "Ring of Rhandum", "Treasure Compass", "Favorite Horn"
]

RARITY_MAX_LEVELS = {
    "Common": 20, "Uncommon": 20, "Rare": 20,
    "Epic": 20, "Legendary": 20, "Mythic": 20
}

ITEM_RARITIES        = ["Common", "Uncommon", "Rare", "Epic", "Legendary", "Mythic"]
HERO_ITEM_MIN_LEVEL  = 1
HERO_ITEM_MAX_LEVEL  = 20

# ============================================================================
# CARDS
# ============================================================================
CARDS = [
    "Banshee", "Bard", "Bruiser", "Blade Dancer", "Boreas", "Corsair", "Cultist",
    "Demon Hunter", "Demonologist", "Spirit Master", "Dryad", "Franky & Stein",
    "Frost", "Gun Slinger", "Harlequin", "Inquisitor", "Genie", "Hex",
    "Knight Statue", "Kobold", "Twilight Ranger", "Clock", "Meteor", "Minotaur",
    "Monk", "Swords", "Phoenix", "Riding Hood", "Robot", "Scrapper", "Stasis",
    "Summoner", "Tesla", "Trapper", "Treant", "Sea Dog", "Twins", "Witch", "Shaman",
    "Valkerie", "Wukong",
    "Catapult", "Clown", "Crystalmancer", "Earth Elemental", "Cold Elemental",
    "Engineer", "Gargoyle", "Executioner", "Mime", "Plague Doctor", "Ivy",
    "Portal Keeper", "Pyrotechnic", "Reaper", "Portal Mage", "Thunderer",
    "Vampire", "Wind Archer",
    "Alchemist", "Banner", "Magic Cauldron", "Chemist", "Grindstone",
    "Priestess", "Sentry", "Sharpshooter", "Zealot",
    "Archer", "Bombardier", "Cold Mage", "Fire Mage", "Hunter",
    "Lightning Mage", "Poisoner", "Rogue", "Thrower"
]

LEGENDARY_CARDS = [
    "Banshee", "Bard", "Bruiser", "Blade Dancer", "Boreas", "Corsair", "Cultist",
    "Demon Hunter", "Demonologist", "Spirit Master", "Dryad", "Franky & Stein",
    "Frost", "Gun Slinger", "Harlequin", "Inquisitor", "Genie", "Hex",
    "Knight Statue", "Kobold", "Twilight Ranger", "Clock", "Meteor", "Minotaur",
    "Monk", "Swords", "Phoenix", "Riding Hood", "Robot", "Scrapper", "Stasis",
    "Summoner", "Tesla", "Trapper", "Treant", "Sea Dog", "Twins", "Witch", "Shaman",
    "Valkerie", "Wukong"
]

HEROIC_ITEMS = {
    "Lucia (Legendary)":       "Shadow Blade",
    "Necromancer (Legendary)": "Ethereal Phylactery",
    "Fortuna (Legendary)":     "Lucky Coin",
    "Zeus (Legendary)":        "Star Gaze",
    "Gadget (Epic)":           "Rhandumization Key",
    "Mari (Epic)":             "Unstable Jelly",
    "Snowflake (Epic)":        "Ice Reflection",
    "Flicker (Epic)":          "Royal Duck",
    "Jake Paul (Epic)":        "RR Champion Belt",
    "Mermaid (Epic)":          "Bubble Wand",
    "Trickster (Rare)":        "Mana Power-up Flask",
    "Elementalist (Rare)":     "Scroll of the Elements",
    "Jay (Rare)":              "Ring of Rhandum",
    "Captain (Common)":        "Treasure Compass",
    "Bestie (Common)":         "Favorite Horn"
}

UNIVERSAL_HEROIC_ITEMS = ["Royal Duck"]

LEGACY_ITEMS = {
    "Weapon": ["Spear", "Sword", "Bow", "Staff", "Grimoire"],
    "Armor":  ["Hunter's Jacket", "Chainmail", "Knight's Armor", "Mage Robes"],
    "Amulet": ["Amulet of Growth", "Amulet of Weakness", "Amulet of Swiftness", "Magic Amulet"]
}

LEGACY_ITEM_RARITIES     = ["Common", "Rare", "Epic", "Legendary", "Mythic"]
LEGACY_RARITY_MAX_LEVELS = {
    "Common": 5, "Rare": 10, "Epic": 15, "Legendary": 20, "Mythic": 20
}

# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def get_community_abbreviation(community_name: str) -> str:
    return COMMUNITIES.get(community_name, "UNK")

def get_community_name(abbreviation: str) -> str:
    return COMMUNITY_ABBREVIATIONS.get(abbreviation, "Unknown")


def calculate_pantheon_bonus(cards: list, base_crit: int, guild_id: int = None) -> int:
    """
    Calculate total crit including pantheon bonuses.

    Reads the live pantheon roster from the DB when guild_id is provided.
    Falls back to the hardcoded PANTHEON_BONUSES dict if DB is unavailable.
    """
    pantheon_map = PANTHEON_BONUSES  # fallback
    if guild_id is not None:
        try:
            import database as _db
            db_map = _db.get_pantheon_dict(guild_id)
            if db_map:
                pantheon_map = db_map
        except Exception:
            pass

    total_bonus = 0.0
    for card in cards:
        card_name = card if isinstance(card, str) else card.get('name', '')
        if card_name in pantheon_map:
            total_bonus += pantheon_map[card_name]

    return int(base_crit * (1 + total_bonus))


def calculate_reincarnation_boost(cards: list, base_bonus: float = None) -> float:
    if base_bonus is None:
        base_bonus = DEFAULT_REINCARNATION_BONUS

    total_boost = 0.0
    for card in cards:
        card_level = card.get('level', 0) if isinstance(card, dict) else 0
        if isinstance(card_level, str):
            try:
                card_level = int(card_level)
            except ValueError:
                card_level = 0
        if card_level in REINCARNATION_MULTIPLIERS:
            total_boost += base_bonus * REINCARNATION_MULTIPLIERS[card_level]

    return total_boost


def calculate_legendarity_score(cards: list) -> int:
    legendarity = 0
    for card in cards:
        card_name  = card.get('name', '')  if isinstance(card, dict) else card
        card_level = card.get('level', 0) if isinstance(card, dict) else 0
        if isinstance(card_level, str):
            try:
                if 'Reincarnated' in card_level:
                    if   'III' in card_level: card_level = 18
                    elif 'II'  in card_level: card_level = 17
                    else:                     card_level = 16
                else:
                    card_level = int(card_level)
            except ValueError:
                card_level = 0
        if card_name in LEGENDARY_CARDS:
            legendarity += card_level
    return legendarity


def calculate_total_strength(
    crit: int,
    legendarity: int,
    perks: int,
    cards: list = None,
    weights: dict = None,
    reincarnation_enabled: bool = None,
    reincarnation_bonus: float = None,
    guild_id: int = None
) -> int:
    if weights is None:
        weights = DEFAULT_MM_WEIGHTS
    if reincarnation_enabled is None:
        reincarnation_enabled = DEFAULT_REINCARNATION_ENABLED
    if reincarnation_bonus is None:
        reincarnation_bonus = DEFAULT_REINCARNATION_BONUS

    adjusted_crit = crit
    if cards:
        adjusted_crit = calculate_pantheon_bonus(cards, crit, guild_id=guild_id)

    base_strength = (
        (adjusted_crit * weights['crit']) +
        (legendarity   * weights['legendarity']) +
        (perks         * weights['perks'])
    )

    reincarnation_multiplier = 1.0
    if reincarnation_enabled and cards:
        reincarnation_multiplier = 1.0 + calculate_reincarnation_boost(cards, reincarnation_bonus)

    return int(base_strength * reincarnation_multiplier)


def get_division_from_strength(total_strength: int, thresholds: dict = None) -> str:
    if thresholds is None:
        thresholds = DEFAULT_DIVISION_THRESHOLDS
    for division, (min_val, max_val) in thresholds.items():
        if min_val <= total_strength <= max_val:
            return division
    return None


def validate_hero_item_level(level: int) -> bool:
    return HERO_ITEM_MIN_LEVEL <= level <= HERO_ITEM_MAX_LEVEL


# ============================================================================
# ALIASES FOR COMPATIBILITY
# ============================================================================
ITEMS = HERO_ITEMS


# ============================================================================
# EFFECTIVE GAME DATA (DB override + hardcoded fallback)
# Used by /export_game_data + /import_game_data so mods/admins can edit
# heroes, cards, heroic items, rarity levels, and legacy items without a
# code redeploy. Pantheon units are handled separately (already DB-backed —
# see database.py's pantheon_units table).
# ============================================================================

DEFAULT_GAME_DATA = {
    "heroes":                  HEROES,
    "cards":                   CARDS,
    "legendary_cards":         LEGENDARY_CARDS,
    "hero_items":              HERO_ITEMS,
    "heroic_items":            HEROIC_ITEMS,
    "universal_heroic_items":  UNIVERSAL_HEROIC_ITEMS,
    "rarity_max_levels":       RARITY_MAX_LEVELS,
    "legacy_items":            LEGACY_ITEMS,
    "legacy_item_rarities":    LEGACY_ITEM_RARITIES,
    "legacy_rarity_max_levels":LEGACY_RARITY_MAX_LEVELS,
    "disabled":                {},   # category -> [names marked "not currently playable"]
}


def _filter_playable(data: dict) -> dict:
    """Strip out anything marked disabled (e.g. `#Wukong` in the .md file) so
    registration flows never offer a not-currently-playable hero/card/item."""
    disabled = data.get("disabled") or {}

    def _list(items, names):
        names = set(names or [])
        return [x for x in items if x not in names]

    def _dict(d, names):
        names = set(names or [])
        return {k: v for k, v in d.items() if k not in names}

    legacy_items = data.get("legacy_items", {})

    return {
        "heroes":                  _list(data["heroes"], disabled.get("heroes")),
        "cards":                   _list(data["cards"], disabled.get("cards")),
        "legendary_cards":         _list(data["legendary_cards"], disabled.get("legendary_cards")),
        "hero_items":              _list(data["hero_items"], disabled.get("hero_items")),
        "heroic_items":            _dict(data["heroic_items"], disabled.get("heroic_items")),
        "universal_heroic_items":  _list(data["universal_heroic_items"], disabled.get("universal_heroic_items")),
        "rarity_max_levels":       _dict(data["rarity_max_levels"], disabled.get("rarity_max_levels")),
        "legacy_items": {
            "Weapon": _list(legacy_items.get("Weapon", []), disabled.get("legacy_items_weapon")),
            "Armor":  _list(legacy_items.get("Armor", []), disabled.get("legacy_items_armor")),
            "Amulet": _list(legacy_items.get("Amulet", []), disabled.get("legacy_items_amulet")),
        },
        "legacy_item_rarities":    _list(data["legacy_item_rarities"], disabled.get("legacy_item_rarities")),
        "legacy_rarity_max_levels":_dict(data["legacy_rarity_max_levels"], disabled.get("legacy_rarity_max_levels")),
        "disabled":                disabled,
    }


def get_game_data(guild_id: int = None, playable_only: bool = False) -> dict:
    """
    Return the game-data dict for this guild: any DB override (set via
    /import_game_data) layered over the hardcoded defaults above.
    Missing/empty keys in the override fall back to the default automatically.
    Pass guild_id=None to get the raw defaults (e.g. for the browser
    registration page when no guild context is available).

    playable_only=True strips out anything marked "not currently playable"
    (a `#` prefix in the exported .md) — use this for anything a player
    actually selects from (registration views, the browser form).
    playable_only=False (default) returns everything including disabled
    entries — use this for /export_game_data so nothing gets lost.
    """
    result = {k: v for k, v in DEFAULT_GAME_DATA.items()}
    if guild_id is not None:
        try:
            import database as _db
            override = _db.get_game_data_override(guild_id)
            if override:
                for key in result:
                    if override.get(key):
                        result[key] = override[key]
        except Exception as e:
            print(f"⚠️ get_game_data: override lookup failed for guild {guild_id}: {e}")

    if playable_only:
        return _filter_playable(result)
    return result