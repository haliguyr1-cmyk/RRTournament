"""web_app.py"""
"""Flask web dashboard for tournament registration and viewing"""

from flask import Flask, render_template, request, jsonify
import database as db
import config
from utils import get_division_from_crit
import secrets
import asyncio
from datetime import datetime
import threading

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)

# Store pending registrations for Discord bot to process
pending_registrations = {}

# ✅ Store bot reference globally
_bot_instance = None

def set_bot_instance(bot):
    """Set the bot instance for Discord integration"""
    global _bot_instance
    _bot_instance = bot
    print("✅ Bot instance set in web_app")

@app.route('/')
def index():
    """Welcome page"""
    return render_template('welcome.html')

@app.route('/register')
def register():
    """Registration form page"""
    guild_id = request.args.get('guild_id', type=int)
    game_data = config.get_game_data(guild_id, playable_only=True)
    return render_template('register.html', 
                         heroes=game_data["heroes"],
                         cards=game_data["cards"],
                         legendary_cards=game_data["legendary_cards"],
                         items=game_data["hero_items"],
                         rarities=list(game_data["rarity_max_levels"].keys()),
                         rarity_levels=game_data["rarity_max_levels"],
                         heroic_items=game_data["heroic_items"],
                         universal_heroic=game_data["universal_heroic_items"])

@app.route('/api/register', methods=['POST'])
def api_register():
    """Process registration submission"""
    try:
        data = request.json
        
        required = ['discord_id', 'guild_id', 'game_username', 'game_id', 'crit_level', 
                   'timezone', 'community', 'hero', 'hero_level']
        
        for field in required:
            if field not in data:
                return jsonify({'success': False, 'error': f'Missing field: {field}'}), 400
        
        guild_id   = int(data['guild_id'])
        crit_level = int(data['crit_level'])

        if crit_level < 500:
            return jsonify({'success': False, 'error': 'Critical damage must be at least 500% to participate'}), 400

        division   = get_division_from_crit(crit_level)
        
        if not division:
            return jsonify({'success': False, 'error': 'Invalid crit level'}), 400
        
        if 'cards' not in data or len(data['cards']) != 5:
            return jsonify({'success': False, 'error': 'Must provide exactly 5 cards'}), 400
        
        if 'items' not in data:
            return jsonify({'success': False, 'error': 'Must provide equipment'}), 400
        
        registration = {
            'discord_id':      data['discord_id'],
            'guild_id':        guild_id,
            'game_username':   data['game_username'],
            'game_id':         data['game_id'],
            'crit_level':      crit_level,
            'division':        division,
            'timezone':        data['timezone'],
            'community':       data['community'],
            'hero':            data['hero'],
            'hero_level':      int(data['hero_level']),
            'hero_item':       data.get('hero_item'),
            'hero_item_level': data.get('hero_item_level'),
            'legendarity':     data.get('legendarity', 0),
            'perks_level':     data.get('perks_level', 0),
            'cards':           data['cards'],
            'items':           data['items'],
            'username':        data.get('username', ''),
            'timestamp':       datetime.now().isoformat()
        }
        
        parts = [
            registration['game_username'],
            registration['game_id'],
            str(registration['crit_level']),
            registration['timezone'],
            registration['community'],
            registration['hero'],
            str(registration['hero_level'])
        ]
        for card in registration['cards']:
            parts.append(card['name'])
            parts.append(str(card['level']))
        items = registration['items']
        parts.extend([
            items['heroic']['name'],
            str(items['heroic']['level']),
            items['weapon']['name'],
            items['weapon']['rarity'],
            str(items['weapon']['level']),
            items['armor']['name'],
            items['armor']['rarity'],
            str(items['armor']['level']),
            items['amulet']['name'],
            items['amulet']['rarity'],
            str(items['amulet']['level'])
        ])
        export_string = ','.join(parts)
        
        reg_id = secrets.token_hex(8)
        pending_registrations[reg_id] = registration

        try:
            if _bot_instance is None:
                raise Exception("Bot instance not set")
            loop = _bot_instance.loop
            if loop is None or not loop.is_running():
                raise Exception(f"Bot event loop not running (loop={loop})")

            future = asyncio.run_coroutine_threadsafe(
                notify_discord_registration(registration, reg_id),
                loop
            )

            def _on_done(fut):
                exc = fut.exception()
                if exc:
                    import traceback as _tb
                    print(f"❌ notify_discord_registration raised: {exc}")
                    _tb.print_exception(type(exc), exc, exc.__traceback__)

            future.add_done_callback(_on_done)
            print(f"✅ Scheduled Discord ticket creation for {registration['game_username']} in guild {guild_id}")
            message = 'Registration submitted! A ticket has been created in Discord for approval.'
        except Exception as e:
            print(f"⚠️ Could not create Discord ticket: {e}")
            import traceback
            traceback.print_exc()
            message = 'Registration submitted! Contact a moderator in Discord for approval.'
        
        return jsonify({
            'success':         True,
            'division':        division,
            'export_string':   export_string,
            'registration_id': reg_id,
            'message':         message
        })
        
    except Exception as e:
        print(f"Registration error: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/import_settings', methods=['POST'])
def api_import_settings():
    """Import settings from export string"""
    try:
        export_string = request.json.get('export_string', '')
        parts = [p.strip() for p in export_string.split(',')]
        if len(parts) < 28:
            return jsonify({'success': False, 'error': 'Invalid export string'}), 400
        data = {
            'game_username': parts[0],
            'game_id':       parts[1],
            'crit_level':    int(parts[2]),
            'timezone':      parts[3],
            'community':     parts[4],
            'hero':          parts[5],
            'hero_level':    int(parts[6]),
            'cards':         [],
            'items':         {}
        }
        for i in range(5):
            idx = 7 + (i * 2)
            data['cards'].append({'name': parts[idx], 'level': parts[idx + 1]})
        data['items'] = {
            'heroic': {'name': parts[17], 'level': int(parts[18])},
            'weapon': {'name': parts[19], 'rarity': parts[20], 'level': int(parts[21])},
            'armor':  {'name': parts[22], 'rarity': parts[23], 'level': int(parts[24])},
            'amulet': {'name': parts[25], 'rarity': parts[26], 'level': int(parts[27])}
        }
        data['division'] = get_division_from_crit(data['crit_level'])
        return jsonify({'success': True, 'data': data})
    except Exception as e:
        print(f"Import error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 400

@app.route('/divisions')
def divisions():
    return render_template('divisions.html')

@app.route('/api/divisions')
def api_divisions():
    try:
        guild_id = request.args.get('guild_id', type=int)
        if not guild_id:
            return jsonify({'error': 'Guild ID required'}), 400
        divisions_data = {}
        division_names = ["Lightweight", "Cruiserweight", "Middleweight",
                         "Heavyweight", "Super Heavyweight", "Champion"]
        for division in division_names:
            participants = db.get_approved_participants(guild_id, division)
            division_info = {
                'name':         division,
                'count':        len(participants),
                'participants': []
            }
            for p in participants:
                division_info['participants'].append({
                    'game_username': p[4],
                    'crit_level':    p[6],
                    'community':     p[3],
                    'hero':          p[9],
                    'hero_level':    p[10]
                })
            division_info['participants'].sort(key=lambda x: x['crit_level'], reverse=True)
            divisions_data[division] = division_info
        return jsonify(divisions_data)
    except Exception as e:
        print(f"Division API error: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/schedule')
def schedule():
    return render_template('schedule.html')

@app.route('/api/schedule')
def api_schedule():
    try:
        guild_id = request.args.get('guild_id', type=int)
        division = request.args.get('division')
        if not guild_id:
            return jsonify({'error': 'Guild ID required'}), 400
        if division:
            matches = db.get_matches_by_division(guild_id, division)
        else:
            conn = db.get_connection()
            c = conn.cursor()
            c.execute('''SELECT m.match_id, m.division, m.player1_id, m.player2_id,
                               m.scheduled_time, m.winner_id, m.round_number, m.completed,
                               p1.game_username, p2.game_username
                        FROM matches m
                        LEFT JOIN participants p1 ON m.player1_id = p1.user_id AND m.guild_id = p1.guild_id
                        LEFT JOIN participants p2 ON m.player2_id = p2.user_id AND m.guild_id = p2.guild_id
                        WHERE m.guild_id = ?
                        ORDER BY m.scheduled_time, m.division''', (guild_id,))
            matches = c.fetchall()
            conn.close()
        schedule_data = []
        for match in matches:
            if len(match) >= 10:
                match_id, division, p1_id, p2_id, sched, winner_id, round_num, completed, p1_name, p2_name = match[:10]
            else:
                match_id, p1_id, p2_id, sched, winner_id, round_num, completed, p1_name, p2_name = match
                division = "Unknown"
            try:
                dt = datetime.fromisoformat(sched)
                time_str = dt.strftime("%Y-%m-%d %I:%M %p UTC")
            except:
                time_str = "TBD"
            schedule_data.append({
                'match_id':  match_id,
                'division':  division,
                'round':     round_num,
                'player1':   p1_name or f"Player {p1_id}",
                'player2':   p2_name or f"Player {p2_id}",
                'time':      time_str,
                'completed': bool(completed),
                'winner':    p1_name if winner_id == p1_id else (p2_name if winner_id == p2_id else None)
            })
        return jsonify(schedule_data)
    except Exception as e:
        print(f"Schedule API error: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/results')
def results():
    return render_template('results.html')

@app.route('/api/results')
def api_results():
    try:
        guild_id = request.args.get('guild_id', type=int)
        if not guild_id:
            return jsonify({'error': 'Guild ID required'}), 400
        results_data = {}
        division_names = ["Lightweight", "Cruiserweight", "Middleweight",
                         "Heavyweight", "Super Heavyweight", "Champion"]
        for division in division_names:
            matches = db.get_matches_by_division(guild_id, division)
            if not matches:
                continue
            max_round = max(m[5] for m in matches)
            finals    = [m for m in matches if m[5] == max_round and m[6]]
            if not finals:
                continue
            final_match = finals[0]
            match_id, p1_id, p2_id, sched, winner_id, round_num, completed, p1_name, p2_name = final_match
            first_place  = p1_name if winner_id == p1_id else p2_name
            second_place = p2_name if winner_id == p1_id else p1_name
            semi_finals  = [m for m in matches if m[5] == max_round - 1 and m[6]]
            third_place  = []
            for semi in semi_finals:
                _, sf_p1, sf_p2, _, sf_winner, _, _, sf_p1_name, sf_p2_name = semi
                loser_id   = sf_p2 if sf_winner == sf_p1 else sf_p1
                loser_name = sf_p2_name if sf_winner == sf_p1 else sf_p1_name
                if loser_id not in [p1_id, p2_id]:
                    third_place.append(loser_name)
            results_data[division] = {
                'first':  first_place,
                'second': second_place,
                'third':  third_place
            }
        return jsonify(results_data)
    except Exception as e:
        print(f"Results API error: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/export')
def export():
    return render_template('export.html')

@app.route('/api/pantheon', methods=['GET'])
def get_pantheon():
    try:
        guild_id = request.args.get('guild_id', type=int)
        if not guild_id:
            guild_id = 0
        units  = db.get_pantheon_units(guild_id)
        result = []
        for i, (name, boost, order) in enumerate(units):
            result.append({
                'name':          name,
                'boost':         boost,
                'boost_percent': int(boost * 100),
                'is_newest':     i == len(units) - 1
            })
        return jsonify({'success': True, 'pantheon': result, 'guild_id': guild_id})
    except Exception as e:
        print(f"❌ /api/pantheon error: {e}")
        return jsonify({'success': False, 'error': str(e), 'pantheon': []}), 500


def run_flask_app():
    app.run(host='0.0.0.0', port=5000, debug=False, use_reloader=False)

def start_web_dashboard(bot):
    set_bot_instance(bot)
    thread = threading.Thread(target=run_flask_app, daemon=True)
    thread.start()
    print("✅ Web dashboard started on http://localhost:5000")


# ============================================================================
# notify_discord_registration
# All DB/calc calls wrapped in asyncio.to_thread() so they never block the
# bot's event loop — this was the root cause of the /generate_ticket hang.
# ============================================================================

async def notify_discord_registration(registration, reg_id):
    """Create a Discord ticket channel for a web/browser registration."""
    try:
        if _bot_instance is None:
            raise Exception("Bot instance not available")

        import discord
        from utils import (
            get_community_abbreviation,
            get_division_abbreviation,
            calculate_participant_strength,
            format_strength_display,
        )

        guild_id = registration['guild_id']
        guild    = _bot_instance.get_guild(int(guild_id))

        if not guild:
            print(f"❌ Guild {guild_id} not found!")
            return

        # ── DB calls — all in threads so the event loop stays free ───────
        settings = await asyncio.to_thread(db.get_server_settings, guild.id)
        if not settings or not settings[1]:
            print(f"⚠️ No settings configured for guild {guild.name}")
            return

        # ── Find registration category ────────────────────────────────────
        registration_category = None
        for category in guild.categories:
            if any(kw in category.name.lower() for kw in ("registration", "pending", "ticket")):
                registration_category = category
                break

        if not registration_category:
            print(f"⚠️ No registration category found in {guild.name}")
            return

        # ── Channel name ──────────────────────────────────────────────────
        community_abbrev = get_community_abbreviation(registration['community'], guild_id)
        division_abbrev  = get_division_abbreviation(registration['division'])
        channel_name = (
            f"web-{community_abbrev}-{division_abbrev}-{registration['game_username']}"
        )[:100].lower().replace(' ', '-')

        # ── Permission overwrites ─────────────────────────────────────────
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            guild.me:           discord.PermissionOverwrite(read_messages=True, send_messages=True),
        }
        mod_role   = discord.utils.get(guild.roles, name="Moderator")
        admin_role = discord.utils.get(guild.roles, name="Administrator")
        if mod_role:
            overwrites[mod_role]   = discord.PermissionOverwrite(read_messages=True, send_messages=True)
        if admin_role:
            overwrites[admin_role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)

        user = None
        try:
            user = await _bot_instance.fetch_user(int(registration['discord_id']))
            overwrites[user] = discord.PermissionOverwrite(read_messages=True, send_messages=True)
        except Exception as e:
            print(f"⚠️ Could not fetch user {registration['discord_id']}: {e}")

        ticket_channel = await registration_category.create_text_channel(
            name=channel_name, overwrites=overwrites
        )

        # ── Strength calculation — in thread ──────────────────────────────
        participant_data = {
            'crit_level':         registration['crit_level'],
            'legendarity':        registration.get('legendarity', 0),
            'manual_legendarity': True,
            'cards':              registration['cards'],
            'perks_level':        registration.get('perks_level', 0),
        }

        try:
            metrics          = await asyncio.to_thread(
                calculate_participant_strength, participant_data, guild.id
            )
            division         = metrics['division']
            strength_display = await asyncio.to_thread(format_strength_display, metrics)
        except Exception as e:
            print(f"⚠️ Strength calc failed: {e}")
            division         = registration.get('division', 'Unknown')
            strength_display = f"Division: **{division}**"

        # ── Build embed ───────────────────────────────────────────────────
        embed = discord.Embed(
            title="🌐 Browser Registration - PENDING APPROVAL",
            description="Please review the participant information below:",
            color=discord.Color.orange()
        )

        user_mention = f"<@{registration['discord_id']}>"

        embed.add_field(name="👤 Discord User",       value=user_mention,                             inline=True)
        embed.add_field(name="🎮 Game Username",       value=registration['game_username'],             inline=True)
        embed.add_field(name="🆔 Game ID",             value=registration['game_id'],                   inline=True)
        embed.add_field(name="🏛️ Community",           value=registration['community'],                 inline=True)
        embed.add_field(name="🕐 Timezone",            value=registration['timezone'],                  inline=True)
        embed.add_field(name="💥 Critical Damage",     value=f"{registration['crit_level']}%",         inline=True)
        embed.add_field(name="📈 Legendarity",         value=str(registration.get('legendarity', 0)),  inline=True)
        embed.add_field(name="🎯 Perks Level",         value=str(registration.get('perks_level', 0)),  inline=True)
        embed.add_field(name="🦸 Hero",                value=registration['hero'],                      inline=True)
        embed.add_field(name="📊 Hero Level",          value=str(registration['hero_level']),           inline=True)

        hero_item       = registration.get('hero_item') or 'None'
        hero_item_level = registration.get('hero_item_level')
        hero_item_value = (
            f"{hero_item} - Level {hero_item_level}"
            if hero_item != 'None' and hero_item_level
            else hero_item
        )
        embed.add_field(name="⭐ Hero Item",           value=hero_item_value,                           inline=True)
        embed.add_field(name="\u200b",                 value="\u200b",                                  inline=True)

        cards_text = "\n".join(
            f"{i+1}. {c['name']} - Lv {c['level']}"
            for i, c in enumerate(registration['cards'])
        )
        embed.add_field(name="🃏 Deck (5 Cards)",      value=cards_text,                                inline=False)
        embed.add_field(name="📊 Calculated Strength", value=strength_display,                          inline=False)

        embed.set_footer(
            text=f"User ID: {registration['discord_id']} | Guild: {guild_id} | Web Reg: {reg_id}"
        )
        from datetime import timezone as tz
        embed.timestamp = datetime.now(tz.utc)

        # ── Send with approval buttons ────────────────────────────────────
        from views.browser_approval import BrowserApprovalView
        view = BrowserApprovalView()
        await ticket_channel.send(user_mention, embed=embed, view=view)

        from cogs.webhooks import DivisionOverrideView
        await ticket_channel.send(
            "🔧 **Moderator Tools:** Override division if needed:",
            view=DivisionOverrideView()  # stateless — reads discord_id from embed
        )

        mentions = [r.mention for r in [mod_role, admin_role] if r]
        if mentions:
            await ticket_channel.send(f"🌐 New web registration to review! {' '.join(mentions)}")

        print(f"✅ Created Discord ticket: #{channel_name} in {guild.name}")

    except Exception as e:
        print(f"❌ Error creating Discord ticket: {e}")
        import traceback
        traceback.print_exc()