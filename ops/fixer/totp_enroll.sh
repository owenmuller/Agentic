#!/bin/bash
# The fixer's authenticator secret (step 5a, human ruling 2026-12-10 item 9).
# Run ONCE as root by the human (ops/fixer/SETUP.md, step 9), from a root-owned
# copy. It writes a fresh random secret to /etc/agentic-fixer/totp.key
# (0400 fixer, directory 0700 fixer: the web and the agentic user cannot read
# it) and shows it ONCE, as a QR code (if qrencode is installed) and as a
# setup key, for the human's authenticator app. It never replaces an existing
# key: to start again, the human removes the file by hand first.
# The output is the secret: it is not pasted anywhere, not even to the agent.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "refused: run as root"; exit 1; }
id fixer >/dev/null 2>&1 || { echo "refused: the fixer user does not exist"; exit 1; }
K=/etc/agentic-fixer/totp.key
if [ -e "$K" ]; then
    echo "refused: a key already exists at $K (not replaced; remove it by hand to start again)"
    exit 1
fi
install -d -m 0700 -o fixer -g fixer /etc/agentic-fixer
umask 077
S=$(python3 -I -c 'import base64, os; print(base64.b32encode(os.urandom(20)).decode())')
printf '%s\n' "$S" > "$K"
chown fixer:fixer "$K"
chmod 0400 "$K"
U="otpauth://totp/Agentic:dashboard?secret=$S&issuer=Agentic&algorithm=SHA1&digits=6&period=30"
if command -v qrencode >/dev/null 2>&1; then
    qrencode -t ANSIUTF8 "$U"
else
    echo "(qrencode is not installed: no QR code; enter the setup key by hand)"
fi
echo "setup key: $S"
echo "account: Agentic (time-based, 6 digits, every 30 seconds)"
echo "Add it to your authenticator now. This is shown once: do not paste it anywhere."
