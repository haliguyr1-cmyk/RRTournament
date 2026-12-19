"""database.py - COMPLETE with Dynamic Communities, Browser Webhooks, and Pantheon Units"""
import sqlite3
from typing import Optional, Tuple, List
import json

DB_FILE = 'tournament.db'


def get_connection():
    """Open and return a fresh SQLite connection every time.
    Each caller is responsible for closing it via try/finally.
    Fresh-per-call is the safest pattern for asyncio.to_thread usage —
    no shared state, no thread-local races, no stale connections."""
    conn = sqlite3.connect(DB_FILE, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def init_db():
    conn = get_connection()
    c = conn.cursor()

    # ── SERVER SETTINGS ──────────────────────────────────────────────────────
    c.execute('''CREATE TABLE IF NOT EXISTS server_settings
                 (guild_id INTEGER PRIMARY KEY,
                  register_now_channel INTEGER,
                  results_channel INTEGER,
                  lightweight_channel INTEGER,
                  cruiserweight_channel INTEGER,
                  middleweight_channel INTEGER,
                  heavyweight_channel INTEGER,
                  superheavyweight_channel INTEGER,
                  lightweight_voice INTEGER,
                  cruiserweight_voice INTEGER,
                  middleweight_voice INTEGER,
                  heavyweight_voice INTEGER,
                  superheavyweight_voice INTEGER,
                  lightweight_role_id INTEGER,
                  cruiserweight_role_id INTEGER,
                  middleweight_role_id INTEGER,
                  heavyweight_role_id INTEGER,
                  superheavyweight_role_id INTEGER,
                  browser_webhook_url TEXT)''')

    # ── PARTICIPANTS ─────────────────────────────────────────────────────────
    c.execute('''CREATE TABLE IF NOT EXISTS participants
                 (user_id INTEGER,
                  guild_id INTEGER,
                  username TEXT,
                  community TEXT,
                  game_username TEXT,
                  game_id TEXT,
                  crit_level INTEGER,
                  division TEXT,
                  timezone TEXT,
                  hero TEXT,
                  hero_level INTEGER,
                  card1 TEXT, card1_level TEXT,
                  card2 TEXT, card2_level TEXT,
                  card3 TEXT, card3_level TEXT,
                  card4 TEXT, card4_level TEXT,
                  card5 TEXT, card5_level TEXT,
                  heroic_item TEXT, heroic_item_level INTEGER,
                  weapon TEXT, weapon_rarity TEXT, weapon_level INTEGER,
                  armor TEXT, armor_rarity TEXT, armor_level INTEGER,
                  amulet TEXT, amulet_rarity TEXT, amulet_level INTEGER,
                  approved INTEGER DEFAULT 0,
                  legendarity INTEGER DEFAULT 0,
                  perks_level INTEGER DEFAULT 0,
                  adjusted_crit INTEGER DEFAULT 0,
                  total_strength INTEGER DEFAULT 0,
                  PRIMARY KEY (user_id, guild_id))''')

    # ── COMMUNITIES ──────────────────────────────────────────────────────────
    c.execute('''CREATE TABLE IF NOT EXISTS communities
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  guild_id INTEGER,
                  name TEXT,
                  abbreviation TEXT,
                  emoji TEXT DEFAULT '⭐',
                  active INTEGER DEFAULT 1,
                  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  UNIQUE(guild_id, name))''')

    c.execute("SELECT COUNT(*) FROM communities WHERE guild_id = 0")
    if c.fetchone()[0] == 0:
        print("Seeding default communities...")
        for name, abbr, emoji in [
            ('Shinning Stars', 'SS',  '🌟'),
            ('Empires Gaming', 'EMP', '🦁'),
            ('Ronin Gaming',   'RBS', '🥷'),
        ]:
            c.execute("INSERT OR IGNORE INTO communities (guild_id,name,abbreviation,emoji) VALUES (0,?,?,?)",
                      (name, abbr, emoji))

    # ── GAME DATA OVERRIDES (heroes, cards, items, rarities — editable via .md) ─
    c.execute('''CREATE TABLE IF NOT EXISTS game_data
                 (guild_id INTEGER PRIMARY KEY,
                  data_json TEXT NOT NULL,
                  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')

    # ── PANTHEON UNITS ───────────────────────────────────────────────────────
    c.execute('''CREATE TABLE IF NOT EXISTS pantheon_units
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  guild_id INTEGER NOT NULL,
                  unit_name TEXT NOT NULL,
                  boost REAL NOT NULL DEFAULT 0.15,
                  added_order INTEGER NOT NULL DEFAULT 0,
                  disabled INTEGER NOT NULL DEFAULT 0,
                  UNIQUE(guild_id, unit_name))''')

    c.execute("SELECT COUNT(*) FROM pantheon_units WHERE guild_id = 0")
    if c.fetchone()[0] == 0:
        print("Seeding default pantheon units...")
        for unit_name, boost, order in [
            ("Twilight Ranger", 0.15, 2),
            ("Franky & Stein",  0.15, 3),
            ("Twins",           0.15, 4),
            ("Valkerie",        0.15, 5),
            ("Wukong",          0.25, 6),
        ]:
            c.execute("INSERT OR IGNORE INTO pantheon_units (guild_id,unit_name,boost,added_order) VALUES (0,?,?,?)",
                      (unit_name, boost, order))

    # ── TOURNAMENT STATE ─────────────────────────────────────────────────────
    c.execute('''CREATE TABLE IF NOT EXISTS tournament_state
                 (guild_id INTEGER PRIMARY KEY,
                  tournament_active INTEGER DEFAULT 0,
                  tournament_name TEXT,
                  tournament_weekend TEXT,
                  tournament_mode TEXT DEFAULT 'free_for_all',
                  community1 TEXT,
                  community2 TEXT,
                  mm_weight_crit REAL DEFAULT NULL,
                  mm_weight_legendarity REAL DEFAULT NULL,
                  mm_weight_perks REAL DEFAULT NULL,
                  division_thresholds TEXT,
                  reincarnation_enabled INTEGER DEFAULT NULL,
                  reincarnation_bonus REAL DEFAULT NULL)''')

    # ── MATCHES ──────────────────────────────────────────────────────────────
    c.execute('''CREATE TABLE IF NOT EXISTS matches
                 (match_id INTEGER PRIMARY KEY AUTOINCREMENT,
                  guild_id INTEGER,
                  division TEXT,
                  player1_id INTEGER,
                  player2_id INTEGER,
                  scheduled_time TEXT,
                  winner_id INTEGER,
                  round_number INTEGER,
                  completed INTEGER DEFAULT 0)''')

    # ── SCHEDULE POSTS ────────────────────────────────────────────────────────
    # Tracks the Discord message posted per division per round so the bot can
    # edit it in-place when a round completes and the next round is generated.
    c.execute('''CREATE TABLE IF NOT EXISTS schedule_posts
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  guild_id INTEGER NOT NULL,
                  channel_id INTEGER NOT NULL,
                  message_id INTEGER NOT NULL,
                  division TEXT NOT NULL,
                  round_number INTEGER NOT NULL,
                  UNIQUE(guild_id, division, round_number))''')

    # ── BYES ─────────────────────────────────────────────────────────────────
    c.execute('''CREATE TABLE IF NOT EXISTS byes
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  guild_id INTEGER NOT NULL,
                  division TEXT NOT NULL,
                  round_number INTEGER NOT NULL,
                  player_id INTEGER NOT NULL,
                  UNIQUE(guild_id, division, round_number))''')

    _run_migrations(c)
    conn.commit()
    conn.close()
    print("✅ DB init complete")


def _run_migrations(c):
    migrations = [
        "ALTER TABLE pantheon_units ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE participants ADD COLUMN heroic_item TEXT",
        "ALTER TABLE participants ADD COLUMN heroic_item_level INTEGER",
        "ALTER TABLE participants ADD COLUMN weapon TEXT",
        "ALTER TABLE participants ADD COLUMN weapon_rarity TEXT",
        "ALTER TABLE participants ADD COLUMN weapon_level INTEGER",
        "ALTER TABLE participants ADD COLUMN armor TEXT",
        "ALTER TABLE participants ADD COLUMN armor_rarity TEXT",
        "ALTER TABLE participants ADD COLUMN armor_level INTEGER",
        "ALTER TABLE participants ADD COLUMN amulet TEXT",
        "ALTER TABLE participants ADD COLUMN amulet_rarity TEXT",
        "ALTER TABLE participants ADD COLUMN amulet_level INTEGER",
        "ALTER TABLE server_settings ADD COLUMN lightweight_role_id INTEGER",
        "ALTER TABLE server_settings ADD COLUMN cruiserweight_role_id INTEGER",
        "ALTER TABLE server_settings ADD COLUMN middleweight_role_id INTEGER",
        "ALTER TABLE server_settings ADD COLUMN heavyweight_role_id INTEGER",
        "ALTER TABLE server_settings ADD COLUMN superheavyweight_role_id INTEGER",
        "ALTER TABLE participants ADD COLUMN legendarity INTEGER DEFAULT 0",
        "ALTER TABLE participants ADD COLUMN perks_level INTEGER DEFAULT 0",
        "ALTER TABLE participants ADD COLUMN adjusted_crit INTEGER DEFAULT 0",
        "ALTER TABLE participants ADD COLUMN total_strength INTEGER DEFAULT 0",
        "ALTER TABLE tournament_state ADD COLUMN tournament_mode TEXT DEFAULT 'free_for_all'",
        "ALTER TABLE tournament_state ADD COLUMN community1 TEXT",
        "ALTER TABLE tournament_state ADD COLUMN community2 TEXT",
        "ALTER TABLE tournament_state ADD COLUMN mm_weight_crit REAL DEFAULT NULL",
        "ALTER TABLE tournament_state ADD COLUMN mm_weight_legendarity REAL DEFAULT NULL",
        "ALTER TABLE tournament_state ADD COLUMN mm_weight_perks REAL DEFAULT NULL",
        "ALTER TABLE tournament_state ADD COLUMN division_thresholds TEXT",
        "ALTER TABLE tournament_state ADD COLUMN reincarnation_enabled INTEGER DEFAULT NULL",
        "ALTER TABLE tournament_state ADD COLUMN reincarnation_bonus REAL DEFAULT NULL",
        "ALTER TABLE server_settings ADD COLUMN browser_webhook_url TEXT",
        # byes tracking
        """CREATE TABLE IF NOT EXISTS byes
           (id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            division TEXT NOT NULL,
            round_number INTEGER NOT NULL,
            player_id INTEGER NOT NULL,
            UNIQUE(guild_id, division, round_number))""",
        # schedule posts tracking
        """CREATE TABLE IF NOT EXISTS schedule_posts
           (id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            channel_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            division TEXT NOT NULL,
            round_number INTEGER NOT NULL,
            UNIQUE(guild_id, division, round_number))""",
    ]
    for sql in migrations:
        try:
            c.execute(sql)
        except sqlite3.OperationalError:
            pass


# ============================================================================
# PANTHEON UNIT MANAGEMENT
# ============================================================================

def get_pantheon_units(guild_id: int):
    """Returns (unit_name, boost, added_order, disabled) tuples, oldest → newest.
    disabled=1 means the unit is marked not-currently-playable (e.g. banned this
    tournament) — it's kept in the roster/export but excluded from the crit bonus."""
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT unit_name, boost, added_order, disabled FROM pantheon_units WHERE guild_id = ? ORDER BY added_order ASC", (guild_id,))
        rows = c.fetchall()
        if not rows:
            c.execute("SELECT unit_name, boost, added_order, disabled FROM pantheon_units WHERE guild_id = 0 ORDER BY added_order ASC")
            rows = c.fetchall()
        return rows
    finally:
        conn.close()


def get_pantheon_dict(guild_id: int) -> dict:
    """Only includes ENABLED units — this is what actually feeds the crit bonus
    calculation, so a disabled (not-currently-playable) unit gives no bonus."""
    return {name: boost for name, boost, _order, disabled in get_pantheon_units(guild_id) if not disabled}


def add_pantheon_unit(guild_id: int, unit_name: str, boost: float, added_order: int, disabled: bool = False) -> bool:
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute("INSERT OR REPLACE INTO pantheon_units (guild_id,unit_name,boost,added_order,disabled) VALUES (?,?,?,?,?)",
                      (guild_id, unit_name, boost, added_order, 1 if disabled else 0))
            conn.commit()
        finally:
            conn.close()
        print(f"✅ Pantheon: added {unit_name} boost={boost} order={added_order} disabled={disabled} guild={guild_id}")
        return True
    except Exception as e:
        print(f"❌ Pantheon add error: {e}")
        return False


def set_pantheon_unit_disabled(guild_id: int, unit_name: str, disabled: bool) -> bool:
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute("UPDATE pantheon_units SET disabled = ? WHERE guild_id = ? AND unit_name = ?",
                      (1 if disabled else 0, guild_id, unit_name))
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as e:
        print(f"❌ Pantheon disabled-flag update error: {e}")
        return False


def remove_pantheon_unit(guild_id: int, unit_name: str) -> bool:
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute("DELETE FROM pantheon_units WHERE guild_id = ? AND unit_name = ?", (guild_id, unit_name))
            conn.commit()
        finally:
            conn.close()
        print(f"✅ Pantheon: removed {unit_name} guild={guild_id}")
        return True
    except Exception as e:
        print(f"❌ Pantheon remove error: {e}")
        return False


def update_pantheon_unit_boost(guild_id: int, unit_name: str, boost: float) -> bool:
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute("UPDATE pantheon_units SET boost = ? WHERE guild_id = ? AND unit_name = ?",
                      (boost, guild_id, unit_name))
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as e:
        print(f"❌ Pantheon boost update error: {e}")
        return False


def clear_pantheon_units(guild_id: int) -> bool:
    """Wipe the entire pantheon roster for this guild (used by /import_game_data
    to replace the roster wholesale with what's in the uploaded file)."""
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute("DELETE FROM pantheon_units WHERE guild_id = ?", (guild_id,))
            conn.commit()
        finally:
            conn.close()
        print(f"✅ Pantheon: cleared roster for guild={guild_id}")
        return True
    except Exception as e:
        print(f"❌ Pantheon clear error: {e}")
        return False


# ============================================================================
# GAME DATA OVERRIDES (heroes, cards, heroic items, rarities, legacy items)
# Editable via /export_game_data + /import_game_data (.md file round-trip).
# Falls back to config.py's hardcoded defaults when no override exists.
# ============================================================================

def get_game_data_override(guild_id: int) -> Optional[dict]:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT data_json FROM game_data WHERE guild_id=?", (guild_id,))
        row = c.fetchone()
    finally:
        conn.close()
    if row and row[0]:
        try:
            return json.loads(row[0])
        except Exception as e:
            print(f"⚠️ get_game_data_override: bad JSON for guild {guild_id}: {e}")
            return None
    return None


def set_game_data_override(guild_id: int, data: dict) -> bool:
    try:
        payload = json.dumps(data)
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute(
                """INSERT INTO game_data (guild_id, data_json, updated_at)
                   VALUES (?, ?, CURRENT_TIMESTAMP)
                   ON CONFLICT(guild_id)
                   DO UPDATE SET data_json=excluded.data_json, updated_at=CURRENT_TIMESTAMP""",
                (guild_id, payload)
            )
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as e:
        print(f"❌ set_game_data_override: {e}")
        return False


# ============================================================================
# BROWSER WEBHOOK MANAGEMENT
# ============================================================================

def set_browser_webhook(guild_id: int, webhook_url: str) -> bool:
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute("INSERT OR IGNORE INTO server_settings (guild_id) VALUES (?)", (guild_id,))
            c.execute("UPDATE server_settings SET browser_webhook_url = ? WHERE guild_id = ?", (webhook_url, guild_id))
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as e:
        print(f"❌ set_browser_webhook: {e}")
        return False

def get_browser_webhook(guild_id: int) -> Optional[str]:
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute("SELECT browser_webhook_url FROM server_settings WHERE guild_id = ?", (guild_id,))
            result = c.fetchone()
        finally:
            conn.close()
        return result[0] if result and result[0] else None
    except Exception as e:
        print(f"❌ get_browser_webhook: {e}")
        return None

def delete_browser_webhook(guild_id: int) -> bool:
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute("UPDATE server_settings SET browser_webhook_url = NULL WHERE guild_id = ?", (guild_id,))
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as e:
        print(f"❌ delete_browser_webhook: {e}")
        return False


# ============================================================================
# COMMUNITY MANAGEMENT
# ============================================================================

def get_communities(guild_id: int, include_inactive: bool = False) -> list:
    conn = get_connection()
    try:
        c = conn.cursor()
        if include_inactive:
            c.execute("SELECT name,abbreviation,emoji,active FROM communities WHERE guild_id=? OR guild_id=0 ORDER BY name", (guild_id,))
        else:
            c.execute("SELECT name,abbreviation,emoji,active FROM communities WHERE (guild_id=? OR guild_id=0) AND active=1 ORDER BY name", (guild_id,))
        rows = c.fetchall()
    finally:
        conn.close()
    return [{'name': r[0], 'abbreviation': r[1], 'emoji': r[2], 'active': bool(r[3]) if len(r)>3 else True} for r in rows]

def add_community(guild_id: int, name: str, abbreviation: str, emoji: str = '⭐') -> bool:
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute("INSERT INTO communities (guild_id,name,abbreviation,emoji) VALUES (?,?,?,?)", (guild_id, name, abbreviation, emoji))
            conn.commit()
        finally:
            conn.close()
        return True
    except sqlite3.IntegrityError:
        return False
    except Exception as e:
        print(f"❌ add_community: {e}")
        return False

def remove_community(guild_id: int, name: str) -> bool:
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute("UPDATE communities SET active=0 WHERE (guild_id=? OR guild_id=0) AND name=?", (guild_id, name))
            affected = c.rowcount
            conn.commit()
        finally:
            conn.close()
        return affected > 0
    except Exception as e:
        print(f"❌ remove_community: {e}")
        return False

def update_community(guild_id: int, current_name: str, new_name: str = None, abbreviation: str = None, emoji: str = None) -> bool:
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            updates, values = [], []
            if new_name:      updates.append("name=?");         values.append(new_name)
            if abbreviation:  updates.append("abbreviation=?"); values.append(abbreviation)
            if emoji:         updates.append("emoji=?");        values.append(emoji)
            if not updates:
                return False
            values.extend([guild_id, current_name])
            c.execute(f"UPDATE communities SET {', '.join(updates)} WHERE (guild_id=? OR guild_id=0) AND name=?", values)
            affected = c.rowcount
            conn.commit()
        finally:
            conn.close()
        return affected > 0
    except Exception as e:
        print(f"❌ update_community: {e}")
        return False

def get_community_abbreviation(guild_id: int, community_name: str) -> str:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT abbreviation FROM communities WHERE (guild_id=? OR guild_id=0) AND name=? AND active=1", (guild_id, community_name))
        result = c.fetchone()
    finally:
        conn.close()
    return result[0] if result else community_name[:3].upper()

def get_community_emoji(guild_id: int, community_name: str) -> str:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT emoji FROM communities WHERE (guild_id=? OR guild_id=0) AND name=? AND active=1", (guild_id, community_name))
        result = c.fetchone()
    finally:
        conn.close()
    return result[0] if result else '⭐'


# ============================================================================
# PARTICIPANT QUERIES
# ============================================================================

def get_participant(user_id: int, guild_id: int) -> Optional[Tuple]:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM participants WHERE user_id=? AND guild_id=?", (user_id, guild_id))
        result = c.fetchone()
    finally:
        conn.close()
    return result

def get_approved_participants(guild_id: int, division: Optional[str] = None) -> List[Tuple]:
    conn = get_connection()
    try:
        c = conn.cursor()
        if division:
            c.execute("SELECT * FROM participants WHERE guild_id=? AND approved=1 AND division=? ORDER BY total_strength DESC", (guild_id, division))
        else:
            c.execute("SELECT * FROM participants WHERE guild_id=? AND approved=1 ORDER BY division, total_strength DESC", (guild_id,))
        results = c.fetchall()
    finally:
        conn.close()
    return results

def insert_participant(user_id: int, guild_id: int, data: dict) -> bool:
    cards = data.get('cards', [])
    heroic_item = data.get('heroic_item', {'name': 'None', 'level': 0})
    legacy_equipment = {
        'weapon': {'name': '', 'rarity': '', 'level': 0},
        'armor':  {'name': '', 'rarity': '', 'level': 0},
        'amulet': {'name': '', 'rarity': '', 'level': 0},
    }

    from config import calculate_pantheon_bonus, calculate_total_strength

    base_crit   = data.get('crit_level', 0)
    legendarity = data.get('legendarity', 0)
    perks       = data.get('perks_level', 0)

    adjusted_crit = calculate_pantheon_bonus(cards, base_crit, guild_id=guild_id)

    weights                = get_mm_weights(guild_id)
    reincarnation_settings = get_reincarnation_settings(guild_id)
    total_strength = calculate_total_strength(
        base_crit, legendarity, perks, cards,
        weights,
        reincarnation_settings['enabled'],
        reincarnation_settings['bonus'],
        guild_id=guild_id
    )

    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute('''INSERT OR REPLACE INTO participants VALUES
                    (?,?,?,?,?,?,?,?,?,?,?,
                     ?,?,?,?,?,?,?,?,?,?,
                     ?,?,?,?,?,?,?,?,?,?,?,1,
                     ?,?,?,?)''',
                  (user_id, guild_id, data.get('username',''),
                   data.get('community',''), data.get('game_username',''), data.get('game_id',''),
                   base_crit, data.get('division',''), data.get('timezone',''),
                   data.get('hero',''), data.get('hero_level', 0),
                   cards[0]['name'] if len(cards)>0 else '', cards[0]['level'] if len(cards)>0 else '',
                   cards[1]['name'] if len(cards)>1 else '', cards[1]['level'] if len(cards)>1 else '',
                   cards[2]['name'] if len(cards)>2 else '', cards[2]['level'] if len(cards)>2 else '',
                   cards[3]['name'] if len(cards)>3 else '', cards[3]['level'] if len(cards)>3 else '',
                   cards[4]['name'] if len(cards)>4 else '', cards[4]['level'] if len(cards)>4 else '',
                   heroic_item.get('name','None'), heroic_item.get('level', 0),
                   legacy_equipment['weapon']['name'], legacy_equipment['weapon']['rarity'], legacy_equipment['weapon']['level'],
                   legacy_equipment['armor']['name'],  legacy_equipment['armor']['rarity'],  legacy_equipment['armor']['level'],
                   legacy_equipment['amulet']['name'], legacy_equipment['amulet']['rarity'], legacy_equipment['amulet']['level'],
                   legendarity, perks, adjusted_crit, total_strength))
        conn.commit()
    finally:
        conn.close()
    return True

def update_participant_division(user_id: int, guild_id: int, division: str) -> bool:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("UPDATE participants SET division=? WHERE user_id=? AND guild_id=?", (division, user_id, guild_id))
        conn.commit()
    finally:
        conn.close()
    return True

def get_all_participants(guild_id: int) -> List[Tuple]:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM participants WHERE guild_id=?", (guild_id,))
        results = c.fetchall()
    finally:
        conn.close()
    return results

def remove_participant(user_id: int, guild_id: int) -> bool:
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute("DELETE FROM participants WHERE user_id=? AND guild_id=?", (user_id, guild_id))
            affected = c.rowcount
            conn.commit()
        finally:
            conn.close()
        return affected > 0
    except Exception as e:
        print(f"❌ remove_participant: {e}")
        return False


# ============================================================================
# SCHEDULE POST TRACKING
# ============================================================================

def upsert_schedule_post(guild_id: int, channel_id: int, message_id: int,
                          division: str, round_number: int) -> bool:
    """Store or update the Discord message ID for a division's round embed."""
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute(
                """INSERT INTO schedule_posts (guild_id, channel_id, message_id, division, round_number)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(guild_id, division, round_number)
                   DO UPDATE SET message_id=excluded.message_id, channel_id=excluded.channel_id""",
                (guild_id, channel_id, message_id, division, round_number)
            )
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as e:
        print(f"❌ upsert_schedule_post: {e}")
        return False


def get_schedule_post(guild_id: int, division: str,
                       round_number: int) -> Optional[Tuple]:
    """Return (channel_id, message_id) for a division's round embed, or None."""
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute(
                "SELECT channel_id, message_id FROM schedule_posts "
                "WHERE guild_id=? AND division=? AND round_number=?",
                (guild_id, division, round_number)
            )
            result = c.fetchone()
        finally:
            conn.close()
        return result
    except Exception as e:
        print(f"❌ get_schedule_post: {e}")
        return None


def get_matches_for_round(guild_id: int, division: str,
                           round_number: int) -> List[Tuple]:
    """Return all match rows for a given guild/division/round."""
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute(
            """SELECT match_id, player1_id, player2_id, winner_id, completed
               FROM matches
               WHERE guild_id=? AND division=? AND round_number=?
               ORDER BY match_id""",
            (guild_id, division, round_number)
        )
        return c.fetchall()
    finally:
        conn.close()


def get_current_round(guild_id: int, division: str) -> int:
    """Return the highest round_number that has at least one match."""
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute(
            "SELECT MAX(round_number) FROM matches WHERE guild_id=? AND division=?",
            (guild_id, division)
        )
        result = c.fetchone()
        return result[0] if result and result[0] else 1
    finally:
        conn.close()


# ============================================================================
# BYE MANAGEMENT
# ============================================================================

def set_bye(guild_id: int, division: str, round_number: int, player_id: int) -> bool:
    """Record a bye player for a given division/round. Overwrites if already set."""
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute(
                """INSERT INTO byes (guild_id, division, round_number, player_id)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(guild_id, division, round_number)
                   DO UPDATE SET player_id=excluded.player_id""",
                (guild_id, division, round_number, player_id)
            )
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as e:
        print(f"❌ set_bye: {e}")
        return False


def get_bye(guild_id: int, division: str, round_number: int) -> Optional[int]:
    """Return the player_id with a bye for this division/round, or None."""
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute(
                "SELECT player_id FROM byes WHERE guild_id=? AND division=? AND round_number=?",
                (guild_id, division, round_number)
            )
            row = c.fetchone()
        finally:
            conn.close()
        return row[0] if row else None
    except Exception as e:
        print(f"❌ get_bye: {e}")
        return None


def get_all_byes_for_player(guild_id: int, player_id: int) -> list:
    """Return list of (division, round_number) where this player has a bye."""
    try:
        conn = get_connection()
        try:
            c = conn.cursor()
            c.execute(
                "SELECT division, round_number FROM byes "
                "WHERE guild_id=? AND player_id=? ORDER BY round_number",
                (guild_id, player_id)
            )
            return c.fetchall()
        finally:
            conn.close()
    except Exception as e:
        print(f"❌ get_all_byes_for_player: {e}")
        return []


# ============================================================================
# MATCH QUERIES
# ============================================================================

def insert_match(guild_id, division, p1_id, p2_id, scheduled_time, round_num) -> bool:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("INSERT INTO matches (guild_id,division,player1_id,player2_id,scheduled_time,round_number,completed) VALUES (?,?,?,?,?,?,0)",
                  (guild_id, division, p1_id, p2_id, scheduled_time, round_num))
        conn.commit()
    finally:
        conn.close()
    return True

def get_matches_by_division(guild_id: int, division: str) -> List[Tuple]:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute('''SELECT m.match_id,m.player1_id,m.player2_id,m.scheduled_time,
                            m.winner_id,m.round_number,m.completed,
                            p1.game_username,p2.game_username
                     FROM matches m
                     LEFT JOIN participants p1 ON m.player1_id=p1.user_id
                     LEFT JOIN participants p2 ON m.player2_id=p2.user_id
                     WHERE m.guild_id=? AND m.division=?
                     ORDER BY m.round_number, m.match_id''', (guild_id, division))
        results = c.fetchall()
    finally:
        conn.close()
    return results

def get_all_matches(guild_id: int) -> List[Tuple]:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM matches WHERE guild_id=? ORDER BY division,round_number,match_id", (guild_id,))
        results = c.fetchall()
    finally:
        conn.close()
    return results

def update_match_winner(match_id: int, winner_id: int, guild_id: int) -> bool:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("UPDATE matches SET winner_id=?,completed=1 WHERE match_id=? AND guild_id=?", (winner_id, match_id, guild_id))
        conn.commit()
    finally:
        conn.close()
    return True

def clear_matches(guild_id: int) -> bool:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("DELETE FROM matches WHERE guild_id=?", (guild_id,))
        conn.commit()
    finally:
        conn.close()
    return True


def clear_all_participants(guild_id: int) -> int:
    """
    Delete every participant row for this guild.
    Returns the number of rows deleted.
    """
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("DELETE FROM participants WHERE guild_id=?", (guild_id,))
        deleted = c.rowcount
        conn.commit()
    finally:
        conn.close()
    return deleted


def clear_schedule_posts(guild_id: int) -> bool:
    """
    Delete all schedule_posts rows for this guild so stale message IDs
    don't confuse the next tournament's bracket posting.
    """
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("DELETE FROM schedule_posts WHERE guild_id=?", (guild_id,))
        conn.commit()
    finally:
        conn.close()
    return True


def clear_byes(guild_id: int) -> bool:
    """Delete all bye records for this guild."""
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("DELETE FROM byes WHERE guild_id=?", (guild_id,))
        conn.commit()
    finally:
        conn.close()
    return True


# ============================================================================
# TOURNAMENT STATE
# ============================================================================

def get_tournament_state(guild_id: int) -> Optional[Tuple]:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM tournament_state WHERE guild_id=?", (guild_id,))
        result = c.fetchone()
    finally:
        conn.close()
    return result

def set_tournament_state(guild_id, name, weekend, mode='free_for_all', community1=None, community2=None) -> bool:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("INSERT OR REPLACE INTO tournament_state (guild_id,tournament_active,tournament_name,tournament_weekend,tournament_mode,community1,community2) VALUES (?,1,?,?,?,?,?)",
                  (guild_id, name, weekend, mode, community1, community2))
        conn.commit()
    finally:
        conn.close()
    return True

def get_mm_weights(guild_id: int) -> dict:
    from config import DEFAULT_MM_WEIGHTS
    state = get_tournament_state(guild_id)
    if state and len(state) > 7 and state[7] is not None and state[8] is not None and state[9] is not None:
        return {'crit': state[7], 'legendarity': state[8], 'perks': state[9]}
    return DEFAULT_MM_WEIGHTS

def set_mm_weights(guild_id: int, crit: float, legendarity: float, perks: float) -> bool:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("INSERT OR IGNORE INTO tournament_state (guild_id) VALUES (?)", (guild_id,))
        c.execute("UPDATE tournament_state SET mm_weight_crit=?,mm_weight_legendarity=?,mm_weight_perks=? WHERE guild_id=?",
                  (crit, legendarity, perks, guild_id))
        conn.commit()
    finally:
        conn.close()
    return True

def get_division_thresholds(guild_id: int) -> dict:
    state = get_tournament_state(guild_id)
    if state and len(state) > 10 and state[10]:
        try:
            return json.loads(state[10])
        except Exception:
            pass
    from config import DEFAULT_DIVISION_THRESHOLDS
    return DEFAULT_DIVISION_THRESHOLDS

def set_division_thresholds(guild_id: int, thresholds: dict) -> bool:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("INSERT OR IGNORE INTO tournament_state (guild_id) VALUES (?)", (guild_id,))
        c.execute("UPDATE tournament_state SET division_thresholds=? WHERE guild_id=?", (json.dumps(thresholds), guild_id))
        conn.commit()
    finally:
        conn.close()
    return True

def get_reincarnation_settings(guild_id: int) -> dict:
    from config import DEFAULT_REINCARNATION_ENABLED, DEFAULT_REINCARNATION_BONUS
    state = get_tournament_state(guild_id)
    if state and len(state) > 12 and state[11] is not None and state[12] is not None:
        return {'enabled': bool(state[11]), 'bonus': float(state[12])}
    return {'enabled': DEFAULT_REINCARNATION_ENABLED, 'bonus': DEFAULT_REINCARNATION_BONUS}

def set_reincarnation_settings(guild_id: int, enabled: bool, bonus: float) -> bool:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("INSERT OR IGNORE INTO tournament_state (guild_id) VALUES (?)", (guild_id,))
        c.execute("UPDATE tournament_state SET reincarnation_enabled=?,reincarnation_bonus=? WHERE guild_id=?",
                  (1 if enabled else 0, bonus, guild_id))
        conn.commit()
    finally:
        conn.close()
    return True


# ============================================================================
# SERVER SETTINGS
# ============================================================================

def get_server_settings(guild_id: int) -> Optional[Tuple]:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM server_settings WHERE guild_id=?", (guild_id,))
        result = c.fetchone()
    finally:
        conn.close()
    return result

def update_server_setting(guild_id: int, setting: str, value: int) -> bool:
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("INSERT OR IGNORE INTO server_settings (guild_id) VALUES (?)", (guild_id,))
        c.execute(f"UPDATE server_settings SET {setting}=? WHERE guild_id=?", (value, guild_id))
        conn.commit()
    finally:
        conn.close()
    return True