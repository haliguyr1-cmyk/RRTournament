"""cogs/game_data.py - Export/import editable game-data config as a Markdown file.

Lets Admins/Mods export heroes, cards, heroic items, rarity levels, legacy
items, and the Pantheon roster into a single human-editable .md file, tweak
it whenever the game updates, and re-upload it to apply the changes — no
code redeploy needed.

DISABLE CONVENTION: prefix any bullet with '#' (right after the dash, e.g.
`- #Wukong: 30%`) to mark it "not currently playable" — Rush Royale/tournament
rules can ban a unit for a season without it disappearing from the game. A
disabled entry:
  - is EXCLUDED from what players see/select during registration
  - a disabled Pantheon unit gives NO crit bonus
  - stays in the file/DB so un-commenting it (removing the '#') re-enables it
    on the next import — nothing is ever deleted by disabling it.

Heroes/Cards/Items/Rarities are stored as a per-guild JSON override in the
`game_data` DB table (see database.py) and read via config.get_game_data().
Pantheon units already live in their own DB table and are replaced wholesale
on import to match the uploaded file's order, boosts, and disabled flags.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from io import BytesIO
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import database as db
import config


# ============================================================================
# Permission helper
# ============================================================================

def _is_staff(interaction: discord.Interaction) -> bool:
    if interaction.user.guild_permissions.administrator:
        return True
    return any(r.name == "Moderator" for r in interaction.user.roles)


# ============================================================================
# Markdown <-> dict helpers
# ============================================================================

_SECTION_RE = re.compile(r'^##\s+(.+?)\s*$', re.MULTILINE)


def _split_sections(md_text: str) -> dict:
    """Split the markdown into {section_title: raw_body_text} on '## Header' lines."""
    sections: dict = {}
    matches = list(_SECTION_RE.finditer(md_text))
    for i, m in enumerate(matches):
        title = m.group(1).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(md_text)
        sections[title] = md_text[start:end].strip()
    return sections


def _bullet_lines(body: str) -> list:
    """Return the raw content of every '- ...' / '* ...' bullet line, in order."""
    items = []
    for line in body.splitlines():
        line = line.strip()
        if line.startswith('- ') or line.startswith('* '):
            items.append(line[2:].strip())
    return items


def _strip_disabled(content: str):
    """If content starts with '#' (e.g. '#Wukong: 30%'), it's marked disabled.
    Returns (clean_content, is_disabled)."""
    if content.startswith('#'):
        return content[1:].strip(), True
    return content, False


def _parse_list_flagged(body: str) -> list:
    """-> [(name, disabled_bool), ...], preserving order."""
    out = []
    for raw in _bullet_lines(body):
        name, disabled = _strip_disabled(raw)
        if name:
            out.append((name, disabled))
    return out


def _parse_key_value_flagged(body: str, sep: str = ':') -> list:
    """'- Name: Value' / '- #Name: Value' -> [(name, value, disabled_bool), ...]."""
    out = []
    for raw in _bullet_lines(body):
        content, disabled = _strip_disabled(raw)
        if sep in content:
            name, _, value = content.partition(sep)
            name, value = name.strip(), value.strip()
            if name:
                out.append((name, value, disabled))
    return out


def _parse_arrow_flagged(body: str) -> list:
    """'- Hero -> Item' / '- #Hero -> Item' -> [(hero, item, disabled_bool), ...]."""
    out = []
    for raw in _bullet_lines(body):
        content, disabled = _strip_disabled(raw)
        if '->' in content:
            left, _, right = content.partition('->')
            left, right = left.strip(), right.strip()
            if left and right:
                out.append((left, right, disabled))
    return out


def _split_names_and_disabled(flagged_list):
    """[(name, disabled), ...] -> (all_names_list, disabled_names_list)."""
    names = [name for name, _ in flagged_list]
    disabled = [name for name, d in flagged_list if d]
    return names, disabled


def _bullet(name: str, disabled: bool) -> str:
    return f"- #{name}" if disabled else f"- {name}"


def _kv_bullet(name: str, value, disabled: bool) -> str:
    return f"- #{name}: {value}" if disabled else f"- {name}: {value}"


# ============================================================================
# Build markdown from effective (full, including disabled) game data
# ============================================================================

def build_game_data_markdown(guild: discord.Guild, game_data: dict, pantheon_units: list) -> str:
    disabled = game_data.get("disabled") or {}

    def is_disabled(category: str, name: str) -> bool:
        return name in (disabled.get(category) or [])

    lines = [
        "# Rush Royale Tournament Bot — Game Data Config",
        "",
        f"**Server:** {guild.name} (`{guild.id}`)",
        f"**Exported:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "> Edit the lists below, then re-upload this file with `/import_game_data` to apply changes.",
        "> Keep the `## Section Name` headers exactly as they are — the importer looks for them.",
        "> Only lines starting with `-` are read as data; anything else (notes, blank lines) is ignored.",
        "> Leaving a whole section empty keeps its previous values instead of wiping it.",
        "> Put a `#` right after the dash (e.g. `- #Wukong`) to mark something **not currently",
        "> playable** — it's excluded from registration but stays here so removing the `#`",
        "> re-enables it later. A disabled Pantheon unit gives no crit bonus.",
        "",
        "## Heroes",
    ]
    for h in game_data["heroes"]:
        lines.append(_bullet(h, is_disabled("heroes", h)))

    lines += ["", "## Cards"]
    for c in game_data["cards"]:
        lines.append(_bullet(c, is_disabled("cards", c)))

    lines += [
        "",
        "## Legendary Cards",
        "_Subset of Cards above that count toward Legendarity and can be Reincarnated (levels 16-18)._",
    ]
    for c in game_data["legendary_cards"]:
        lines.append(_bullet(c, is_disabled("legendary_cards", c)))

    lines += ["", "## Heroic Items", "_Format: `Hero -> Heroic Item`_"]
    for hero, item in game_data["heroic_items"].items():
        d = is_disabled("heroic_items", hero)
        lines.append(f"- #{hero} -> {item}" if d else f"- {hero} -> {item}")

    lines += ["", "## Hero Items", "_General hero item pool offered during registration._"]
    for item in game_data.get("hero_items", []):
        lines.append(_bullet(item, is_disabled("hero_items", item)))

    lines += ["", "## Universal Heroic Items", "_Usable by any hero._"]
    for item in game_data["universal_heroic_items"]:
        lines.append(_bullet(item, is_disabled("universal_heroic_items", item)))

    lines += ["", "## Rarity Max Levels", "_Format: `Rarity: MaxLevel`_"]
    for rarity, max_level in game_data["rarity_max_levels"].items():
        lines.append(_kv_bullet(rarity, max_level, is_disabled("rarity_max_levels", rarity)))

    legacy_items = game_data.get("legacy_items", {})
    lines += ["", "## Legacy Items - Weapon"]
    for item in legacy_items.get("Weapon", []):
        lines.append(_bullet(item, is_disabled("legacy_items_weapon", item)))

    lines += ["", "## Legacy Items - Armor"]
    for item in legacy_items.get("Armor", []):
        lines.append(_bullet(item, is_disabled("legacy_items_armor", item)))

    lines += ["", "## Legacy Items - Amulet"]
    for item in legacy_items.get("Amulet", []):
        lines.append(_bullet(item, is_disabled("legacy_items_amulet", item)))

    lines += ["", "## Legacy Item Rarities"]
    for r in game_data["legacy_item_rarities"]:
        lines.append(_bullet(r, is_disabled("legacy_item_rarities", r)))

    lines += ["", "## Legacy Rarity Max Levels", "_Format: `Rarity: MaxLevel`_"]
    for rarity, max_level in game_data["legacy_rarity_max_levels"].items():
        lines.append(_kv_bullet(rarity, max_level, is_disabled("legacy_rarity_max_levels", rarity)))

    lines += [
        "",
        "## Pantheon Units",
        "_Order matters: **top = oldest, bottom = newest**. Format: `Unit Name: Boost%`._",
        "_This fully replaces the pantheon roster on import — add/remove/reorder units here_",
        "_directly instead of using `/pantheon_add` one at a time, if you prefer._",
        "_Prefix with `#` for units not playable this tournament (e.g. banned) — they stay_",
        "_in the roster but give no crit bonus until you remove the `#`._",
    ]
    for name, boost, _order, pantheon_disabled in pantheon_units:
        lines.append(_kv_bullet(name, f"{int(round(boost * 100))}%", bool(pantheon_disabled)))
    lines.append("")

    return "\n".join(lines)


# ============================================================================
# Parse markdown back into (game_data_dict_with_disabled_registry, pantheon_units)
# ============================================================================

def parse_game_data_markdown(md_text: str):
    """Returns (game_data_dict, pantheon_units_list[(name, boost_fraction, disabled_bool), ...]).
    game_data_dict includes a "disabled" key: {category: [disabled names]}."""
    sections = _split_sections(md_text)

    def body(name):
        return sections.get(name, "")

    disabled_registry = {}

    heroes, disabled_registry["heroes"] = _split_names_and_disabled(_parse_list_flagged(body("Heroes")))
    cards, disabled_registry["cards"] = _split_names_and_disabled(_parse_list_flagged(body("Cards")))
    legendary_cards, disabled_registry["legendary_cards"] = _split_names_and_disabled(
        _parse_list_flagged(body("Legendary Cards")))
    hero_items, disabled_registry["hero_items"] = _split_names_and_disabled(
        _parse_list_flagged(body("Hero Items")))
    universal_heroic_items, disabled_registry["universal_heroic_items"] = _split_names_and_disabled(
        _parse_list_flagged(body("Universal Heroic Items")))
    legacy_item_rarities, disabled_registry["legacy_item_rarities"] = _split_names_and_disabled(
        _parse_list_flagged(body("Legacy Item Rarities")))

    heroic_items = {}
    disabled_registry["heroic_items"] = []
    for hero, item, d in _parse_arrow_flagged(body("Heroic Items")):
        heroic_items[hero] = item
        if d:
            disabled_registry["heroic_items"].append(hero)

    rarity_max_levels = {}
    disabled_registry["rarity_max_levels"] = []
    for name, value, d in _parse_key_value_flagged(body("Rarity Max Levels")):
        digits = re.sub(r'[^\d]', '', value)
        if digits:
            rarity_max_levels[name] = int(digits)
            if d:
                disabled_registry["rarity_max_levels"].append(name)

    legacy_rarity_max_levels = {}
    disabled_registry["legacy_rarity_max_levels"] = []
    for name, value, d in _parse_key_value_flagged(body("Legacy Rarity Max Levels")):
        digits = re.sub(r'[^\d]', '', value)
        if digits:
            legacy_rarity_max_levels[name] = int(digits)
            if d:
                disabled_registry["legacy_rarity_max_levels"].append(name)

    weapon, disabled_registry["legacy_items_weapon"] = _split_names_and_disabled(
        _parse_list_flagged(body("Legacy Items - Weapon")))
    armor, disabled_registry["legacy_items_armor"] = _split_names_and_disabled(
        _parse_list_flagged(body("Legacy Items - Armor")))
    amulet, disabled_registry["legacy_items_amulet"] = _split_names_and_disabled(
        _parse_list_flagged(body("Legacy Items - Amulet")))
    legacy_items = {"Weapon": weapon, "Armor": armor, "Amulet": amulet}

    game_data = {
        "heroes":                   heroes,
        "cards":                    cards,
        "legendary_cards":          legendary_cards,
        "heroic_items":             heroic_items,
        "hero_items":               hero_items,
        "universal_heroic_items":   universal_heroic_items,
        "rarity_max_levels":        rarity_max_levels,
        "legacy_items":             legacy_items,
        "legacy_item_rarities":     legacy_item_rarities,
        "legacy_rarity_max_levels": legacy_rarity_max_levels,
        "disabled":                 disabled_registry,
    }

    pantheon_units = []
    for name, value, d in _parse_key_value_flagged(body("Pantheon Units")):
        digits = re.sub(r'[^\d.]', '', value)
        if digits:
            try:
                pantheon_units.append((name, float(digits) / 100.0, d))
            except ValueError:
                pass

    return game_data, pantheon_units


# ============================================================================
# Cog
# ============================================================================

class GameDataCommands(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

    # ── /export_game_data ────────────────────────────────────────────────────

    @app_commands.command(
        name="export_game_data",
        description="Export heroes, cards, items, and pantheon units as an editable .md file (Admin/Mod only)"
    )
    async def export_game_data(self, interaction: discord.Interaction):
        if not _is_staff(interaction):
            await interaction.response.send_message(
                "❌ Only **Moderators** and **Administrators** can use this command.",
                ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)

        guild_id = interaction.guild.id
        # playable_only=False -> full data including disabled entries, so nothing
        # is lost from the file even if it's currently marked not-playable.
        game_data = config.get_game_data(guild_id, playable_only=False)
        pantheon_units = db.get_pantheon_units(guild_id)

        md_text = build_game_data_markdown(interaction.guild, game_data, pantheon_units)
        buffer = BytesIO(md_text.encode("utf-8"))
        filename = f"game_data_{guild_id}.md"

        await interaction.followup.send(
            content=(
                "📄 Current game data below. Edit the file and re-upload it with "
                "`/import_game_data` to apply changes — no code changes or restart needed.\n"
                "💡 Prefix a line with `#` (e.g. `- #Wukong`) to mark it not currently playable."
            ),
            file=discord.File(buffer, filename=filename),
            ephemeral=True
        )

    # ── /import_game_data ────────────────────────────────────────────────────

    @app_commands.command(
        name="import_game_data",
        description="Import an edited game-data .md file (Admin/Mod only)"
    )
    @app_commands.describe(file="The edited .md file from /export_game_data")
    async def import_game_data(self, interaction: discord.Interaction, file: discord.Attachment):
        if not _is_staff(interaction):
            await interaction.response.send_message(
                "❌ Only **Moderators** and **Administrators** can use this command.",
                ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)

        if not file.filename.lower().endswith(".md"):
            await interaction.followup.send(
                "❌ Please upload a `.md` file — the one from `/export_game_data`.",
                ephemeral=True
            )
            return

        try:
            raw = await file.read()
            md_text = raw.decode("utf-8")
        except Exception as e:
            await interaction.followup.send(f"❌ Could not read the file: `{e}`", ephemeral=True)
            return

        try:
            parsed_game_data, pantheon_units = parse_game_data_markdown(md_text)
        except Exception as e:
            import traceback; traceback.print_exc()
            await interaction.followup.send(f"❌ Failed to parse the file: `{e}`", ephemeral=True)
            return

        guild_id = interaction.guild.id
        warnings = []

        # Only keep sections that actually had content — an empty section in the
        # uploaded file means "leave this alone", not "wipe it".
        list_keys = ["heroes", "cards", "legendary_cards", "hero_items", "universal_heroic_items", "legacy_item_rarities"]
        dict_keys = ["heroic_items", "rarity_max_levels", "legacy_rarity_max_levels"]

        clean_override = {}
        for key in list_keys + dict_keys:
            if parsed_game_data.get(key):
                clean_override[key] = parsed_game_data[key]
            else:
                warnings.append(f"`{key}` was empty — kept previous values.")

        legacy_items = parsed_game_data.get("legacy_items", {})
        if any(legacy_items.get(k) for k in ("Weapon", "Armor", "Amulet")):
            clean_override["legacy_items"] = legacy_items
        else:
            warnings.append("`legacy_items` sections were empty — kept previous values.")

        # The disabled registry is always saved as-is (it's derived directly from
        # whatever sections were actually parsed above, so it's consistent even
        # when some sections were left untouched/empty).
        clean_override["disabled"] = parsed_game_data.get("disabled", {})

        existing_override = db.get_game_data_override(guild_id) or {}
        existing_override.update(clean_override)
        saved = db.set_game_data_override(guild_id, existing_override)

        if not saved:
            await interaction.followup.send(
                "❌ Failed to save game data to the database — check the bot logs.",
                ephemeral=True
            )
            return

        pantheon_updated = False
        pantheon_disabled_count = 0
        if pantheon_units:
            db.clear_pantheon_units(guild_id)
            for i, (name, boost, p_disabled) in enumerate(pantheon_units, start=1):
                db.add_pantheon_unit(guild_id, name, boost, i, disabled=p_disabled)
                if p_disabled:
                    pantheon_disabled_count += 1
            pantheon_updated = True
        else:
            warnings.append("`Pantheon Units` was empty — pantheon roster left unchanged.")

        embed = discord.Embed(title="✅ Game Data Imported", color=discord.Color.green())

        def _disabled_count(category):
            return len(clean_override.get("disabled", {}).get(category, []))

        summary_lines = []
        if "heroes" in clean_override:
            n = _disabled_count("heroes")
            summary_lines.append(f"• Heroes: **{len(clean_override['heroes'])}**" + (f" ({n} disabled)" if n else ""))
        if "cards" in clean_override:
            n = _disabled_count("cards")
            summary_lines.append(f"• Cards: **{len(clean_override['cards'])}**" + (f" ({n} disabled)" if n else ""))
        if "legendary_cards" in clean_override:
            n = _disabled_count("legendary_cards")
            summary_lines.append(f"• Legendary Cards: **{len(clean_override['legendary_cards'])}**" + (f" ({n} disabled)" if n else ""))
        if "heroic_items" in clean_override:
            n = _disabled_count("heroic_items")
            summary_lines.append(f"• Heroic Items: **{len(clean_override['heroic_items'])}**" + (f" ({n} disabled)" if n else ""))
        if "hero_items" in clean_override:
            n = _disabled_count("hero_items")
            summary_lines.append(f"• Hero Items: **{len(clean_override['hero_items'])}**" + (f" ({n} disabled)" if n else ""))
        if "universal_heroic_items" in clean_override:
            n = _disabled_count("universal_heroic_items")
            summary_lines.append(f"• Universal Heroic Items: **{len(clean_override['universal_heroic_items'])}**" + (f" ({n} disabled)" if n else ""))
        if "rarity_max_levels" in clean_override:
            summary_lines.append(f"• Rarity Max Levels: **{len(clean_override['rarity_max_levels'])}**")
        if "legacy_items" in clean_override:
            total_legacy = sum(len(v) for v in clean_override["legacy_items"].values())
            summary_lines.append(f"• Legacy Items: **{total_legacy}**")
        if "legacy_item_rarities" in clean_override:
            n = _disabled_count("legacy_item_rarities")
            summary_lines.append(f"• Legacy Item Rarities: **{len(clean_override['legacy_item_rarities'])}**" + (f" ({n} disabled)" if n else ""))
        if "legacy_rarity_max_levels" in clean_override:
            summary_lines.append(f"• Legacy Rarity Max Levels: **{len(clean_override['legacy_rarity_max_levels'])}**")
        if pantheon_updated:
            extra = f" ({pantheon_disabled_count} disabled — no crit bonus)" if pantheon_disabled_count else ""
            summary_lines.append(f"• Pantheon Units: **{len(pantheon_units)}** (roster replaced){extra}")

        embed.add_field(
            name="Updated",
            value="\n".join(summary_lines) if summary_lines else "Nothing changed.",
            inline=False
        )

        if warnings:
            embed.add_field(name="⚠️ Notes", value="\n".join(warnings), inline=False)

        embed.add_field(
            name="ℹ️ Where this applies",
            value=(
                "New Discord/browser registrations use the updated data immediately. "
                "Items marked with `#` are hidden from registration and (for Pantheon) give no bonus."
            ),
            inline=False
        )
        embed.set_footer(text=f"Imported by {interaction.user.display_name}")

        await interaction.followup.send(embed=embed, ephemeral=True)
        print(f"✅ /import_game_data: {interaction.user} updated game data for guild {guild_id}")


async def setup(bot: commands.Bot):
    await bot.add_cog(GameDataCommands(bot))