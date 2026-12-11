# Self-healing T1-restart: install (the human runs every step)

What it is: a small job, run every 5 minutes as its own user `fixer`, that
restarts a FAILED non-trading unit once (ruling 2026-12-10, Tier 1). It has
no shell, no sudo, no keys and no access to the trading data. Its only power
is the polkit rule below: `restart` on exactly six units.

Units it may restart: `trading-dashboard`, `agentic-momentum`,
`agentic-lab-ai-prep` (never 09:20-16:05 ET), `agentic-earnings`,
`agentic-ai-review`, `agentic-weekly`. Never the AI trader, the live mirror,
the main session (`agentic-paper`) or the ladder.

Run from the droplet as a user with sudo, in `~agentic/Agentic` after the
deploy (or from any checkout of the same commit):

```sh
# 1. The user: a system user with no login shell and no home.
sudo useradd --system --no-create-home --shell /usr/sbin/nologin fixer

# 2. The script, root-owned, so no other user can change what it runs.
sudo install -d -m 0755 /usr/local/lib/agentic-fixer
sudo install -m 0644 -o root -g root ops/fixer/fixer.py /usr/local/lib/agentic-fixer/fixer.py

# 3. The polkit rule: restart on the six units, nothing else.
sudo install -m 0644 -o root -g root ops/fixer/50-agentic-fixer.rules /etc/polkit-1/rules.d/50-agentic-fixer.rules

# 4. The unit and its timer.
sudo install -m 0644 ops/fixer/agentic-fixer.service ops/fixer/agentic-fixer.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now agentic-fixer.timer
```

Check it (no sudo needed after step 4):

```sh
# a dry pass: it lists nothing when no unit has failed
sudo systemctl start agentic-fixer.service && journalctl -u agentic-fixer.service -n 5 --no-pager

# the rule refuses anything off the list (expect "Access denied" / interactive authentication required)
sudo -u fixer systemctl restart --no-block agentic-paper.service
sudo -u fixer systemctl stop trading-dashboard.service
```

Both of the last two commands must be REFUSED. If either succeeds, remove the
rule (`sudo rm /etc/polkit-1/rules.d/50-agentic-fixer.rules`) and tell Claude Code.

The log the Digest reads: `/var/lib/agentic-fixer/actions.jsonl` (world-readable,
unit names and times only).

When `ops/fixer/fixer.py` changes in a later commit, repeat step 2: the job
runs the installed copy, never the checkout.

Remove:

```sh
sudo systemctl disable --now agentic-fixer.timer
sudo rm /etc/systemd/system/agentic-fixer.{service,timer} /etc/polkit-1/rules.d/50-agentic-fixer.rules
sudo rm -r /usr/local/lib/agentic-fixer /var/lib/agentic-fixer
sudo userdel fixer
```
