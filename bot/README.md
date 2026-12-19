# Rush Royale Tournament bot

The Discord bot's code lives in this `bot/` folder. The website (index.html,
register.html, api/) stays at the top of the repo and is what Vercel deploys.

## Running the bot on your PC (auto-updating)

One-time setup:

1. Download `launcher.py` and `start_bot.bat` from this folder and put them in
   your existing bot folder, next to `TournamentBot.py`, `.env` and
   `tournament.db`.
2. Double-click `start_bot.bat` (or run `python launcher.py`).

Every time the launcher starts, and every time the bot stops or crashes, it:

1. downloads the latest code from the `main` branch of this repo (`bot/` folder),
2. copies any changed files into your bot folder,
3. installs Python packages if `requirements.txt` changed,
4. starts `TournamentBot.py`.

So after an update is merged on GitHub, just close the bot window and
double-click `start_bot.bat` again.

Your `.env` (Discord token) and `tournament.db` (database) are never in the
repo and the launcher never overwrites them. Git is not needed on the PC.

## Secrets

Never commit `.env`, `*.db` or `serviceAccountKey.json`. `.gitignore` blocks
them. The token is read from `DISCORD_TOKEN` in `.env`.
