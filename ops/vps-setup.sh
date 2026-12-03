#!/usr/bin/env bash
# One-time setup for bls-bot on a Debian/Ubuntu VPS. Run from anywhere -
# the script cds to the repo root itself:  bash ops/vps-setup.sh
# If pages fail to launch afterwards, run: sudo playwright install-deps chromium
set -euo pipefail
cd "$(dirname "$0")/.."

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
python -m playwright install chromium
[ -f config.yaml ] || cp config.example.yaml config.yaml

cat <<'EOF'

Next steps:
  1. Do the recon first: RECON-CHECKLIST.md (fills every TODO in config.yaml)
  2. python -m bls_bot check-config      -> must end with no "!" issues
  3. First run on your own machine: set settings.headless=false, watch the login
  4. On the VPS: adjust User=/WorkingDirectory= in ops/systemd/bls-bot.service,
     then sudo cp ops/systemd/bls-bot.service /etc/systemd/system/ && \
        sudo systemctl enable --now bls-bot
  5. Logs: journalctl -u bls-bot -f
EOF
