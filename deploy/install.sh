#!/usr/bin/env bash
# Project Dark Mafia - one-time setup on a fresh Ubuntu server (PAPER mode only, no real money).
# Run from inside the bot folder:   sudo bash deploy/install.sh
# It asks for your keys one by one (press Enter to skip any), so you never edit files by hand.
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
[ "$(id -u)" = "0" ] || { echo "sudo ke saath chalao: sudo bash deploy/install.sh"; exit 1; }
BOT_USER=darkmafia
DIR=/opt/darkmafia

apt-get update -y
apt-get install -y python3 python3-venv
python3 -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11+ chahiye (Ubuntu 24.04 lo)"'

# the bot runs as its own normal user, never as root
id "$BOT_USER" >/dev/null 2>&1 || useradd --system --create-home --shell /usr/sbin/nologin "$BOT_USER"
mkdir -p "$DIR"
if [ "$SRC" != "$DIR" ]; then
  cp -r "$SRC/copybot" "$SRC/deploy" "$SRC/sim" "$SRC/tests" "$SRC/run.py" "$SRC/.env.example" "$DIR/"
  [ -f "$DIR/config.toml" ] || cp "$SRC/config.toml" "$DIR/"
  for f in README_HINGLISH.md docs; do [ -e "$SRC/$f" ] && cp -r "$SRC/$f" "$DIR/"; done
fi
mkdir -p "$DIR/data" "$DIR/backups"

python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install --quiet --upgrade pip
"$DIR/.venv/bin/pip" install --quiet anthropic   # sirf AI analyst ke liye; key na ho to bhi bot chalta hai

if [ ! -f "$DIR/.env" ]; then
  echo
  echo "Ab keys poochunga. Koi bhi na ho to bas Enter dabao. Wallet ki private key KABHI mat daalna."
  read -r -p "1) Helius RPC link (https://mainnet.helius-rpc.com/?api-key=...): " RPC </dev/tty || RPC=""
  read -r -p "2) Telegram bot token: " TGT </dev/tty || TGT=""
  read -r -p "3) Telegram chat id: " TGC </dev/tty || TGC=""
  read -r -p "4) Anthropic API key (optional, isme paisa lagta hai): " AK </dev/tty || AK=""
  umask 077
  {
    echo "RPC_URL=${RPC:-https://api.mainnet-beta.solana.com}"
    echo "TGBOT_TOKEN=$TGT"
    echo "TGBOT_CHAT_ID=$TGC"
    echo "ANTHROPIC_API_KEY=$AK"
    echo "JUP_API_KEY="
  } > "$DIR/.env"
fi
chmod 600 "$DIR/.env"
chown -R "$BOT_USER:$BOT_USER" "$DIR"

cat > /etc/systemd/system/darkmafia.service <<UNIT
[Unit]
Description=Dark Mafia paper bot
After=network-online.target
Wants=network-online.target

[Service]
User=$BOT_USER
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python run.py
Restart=always
RestartSec=15
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
UNIT
cat > /etc/cron.d/darkmafia-backup <<CRON
30 3 * * * $BOT_USER cd $DIR && $DIR/.venv/bin/python run.py --backup >/dev/null 2>&1
CRON
systemctl daemon-reload

echo; echo "=== Jaanch (readiness) ==="
if sudo -u "$BOT_USER" bash -c "cd $DIR && .venv/bin/python run.py --readiness"; then
  systemctl enable --now darkmafia
  echo; echo "Bot chal gaya (paper mode). Band karna: sudo systemctl stop darkmafia   Log: journalctl -u darkmafia -f"
else
  echo; echo "Kuch check BAD aaya. Upar wali line ka screenshot bhejo. Bot abhi start NAHI kiya."
fi
