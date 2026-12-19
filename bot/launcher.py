"""launcher.py - Update the bot from GitHub, then start it.

Put this file in your bot folder (next to TournamentBot.py, .env and
tournament.db) and run it instead of TournamentBot.py:

    python launcher.py

Each time it starts (and each time the bot stops or crashes) it downloads
the latest code from the GitHub repo's bot/ folder and copies it over the
files in this folder. Your .env (token) and *.db (database) files are never
in the repo, so they are never touched.

Press Ctrl+C to stop the bot for good.
"""

import hashlib
import io
import os
import subprocess
import sys
import time
import urllib.request
import zipfile

REPO = "haliguyr1-cmyk/RRTournament"
BRANCH = "main"
REPO_FOLDER = "bot/"          # folder inside the repo that holds the bot
BOT_FILE = "TournamentBot.py"
RESTART_DELAY = 10            # seconds to wait before restarting after a stop
REBOOT_EXIT_CODE = 42         # /bot-reboot exits with this: restart right away

HERE = os.path.dirname(os.path.abspath(__file__))
NEVER_OVERWRITE = {".env"}    # plus anything ending in .db (checked below)


def file_hash(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def update_code():
    """Download the repo zip and copy bot/ files here. Returns the changed files."""
    url = f"https://codeload.github.com/{REPO}/zip/refs/heads/{BRANCH}"
    print(f"🔄 Checking GitHub for updates ({REPO}, {BRANCH})...")
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:
            data = resp.read()
    except Exception as e:
        print(f"⚠️ Could not download updates ({e}). Starting with the code already here.")
        return []

    changed = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            # Zip entries look like "RRTournament-main/bot/cogs/admin.py"
            parts = info.filename.split("/", 1)
            if len(parts) < 2 or not parts[1].startswith(REPO_FOLDER):
                continue
            rel = parts[1][len(REPO_FOLDER):]
            if not rel or info.is_dir():
                continue
            name = os.path.basename(rel)
            if name in NEVER_OVERWRITE or name.endswith(".db"):
                continue
            target = os.path.normpath(os.path.join(HERE, rel))
            if not target.startswith(HERE + os.sep):
                continue  # ignore anything that would land outside this folder
            content = zf.read(info)
            if file_hash(target) == hashlib.sha256(content).hexdigest():
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(content)
            changed.append(rel)

    if changed:
        print(f"✅ Updated {len(changed)} file(s):")
        for rel in changed:
            print(f"   - {rel}")
    else:
        print("✅ Already up to date.")
    return changed


def install_requirements():
    """Install packages only when requirements.txt has changed since last time."""
    req = os.path.join(HERE, "requirements.txt")
    stamp = os.path.join(HERE, ".requirements_installed")
    current = file_hash(req)
    if current is None:
        return
    try:
        with open(stamp) as f:
            if f.read().strip() == current:
                return
    except OSError:
        pass
    print("📦 Installing/updating Python packages...")
    result = subprocess.run([sys.executable, "-m", "pip", "install", "-r", req])
    if result.returncode == 0:
        with open(stamp, "w") as f:
            f.write(current)
    else:
        print("⚠️ Package install failed. The bot will still try to start.")


def main():
    os.chdir(HERE)
    while True:
        changed = update_code()
        install_requirements()
        env = dict(os.environ, BOT_LAUNCHER="1", BOT_UPDATED_FILES=";".join(changed))
        print(f"🚀 Starting {BOT_FILE}...\n")
        try:
            code = subprocess.call([sys.executable, BOT_FILE], cwd=HERE, env=env)
        except KeyboardInterrupt:
            print("\n👋 Stopped.")
            return
        if code == REBOOT_EXIT_CODE:
            print("\n🔄 Reboot requested from Discord. Updating and restarting now...")
            continue
        print(f"\n⏹️ Bot stopped (exit code {code}). Updating and restarting in {RESTART_DELAY}s. Press Ctrl+C to quit.")
        try:
            time.sleep(RESTART_DELAY)
        except KeyboardInterrupt:
            print("\n👋 Stopped.")
            return


if __name__ == "__main__":
    main()
