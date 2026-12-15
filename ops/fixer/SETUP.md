# Self-healing T1-restart: install (the human runs every step)

What it is: a small job, run every 5 minutes as its own user `fixer`, that
restarts a FAILED non-trading unit once (ruling 2026-12-10, Tier 1). It has
no shell, no sudo, no keys and no access to the trading data. Its only power
is the polkit rule below: `restart` on exactly six units.

Units it may restart: `trading-dashboard`, `agentic-momentum`,
`agentic-lab-ai-prep` (never 09:20-16:05 ET), `agentic-earnings`,
`agentic-ai-review`, `agentic-weekly`. Never the AI trader, the live mirror,
the main session (`agentic-paper`) or the ladder.

Each step is one command, pasted from PowerShell on the laptop. No double
quotes are used inside the remote command, because Windows PowerShell 5.1
mangles them when it passes them to ssh. Run the steps in order and compare
each with what it should print.

## 1. The user (system user, no login shell, no home)

```powershell
ssh root@137.184.59.200 'useradd --system --no-create-home --shell /usr/sbin/nologin fixer && id fixer'
```
Prints: `uid=997(fixer) gid=997(fixer) groups=997(fixer)` (the number may differ;
it is below 1000).

## 2. The script, root-owned, so no other user can change what it runs

```powershell
ssh root@137.184.59.200 'install -d -m 0755 /usr/local/lib/agentic-fixer && install -m 0644 -o root -g root /home/agentic/Agentic/ops/fixer/fixer.py /usr/local/lib/agentic-fixer/fixer.py && ls -l /usr/local/lib/agentic-fixer/fixer.py && sha256sum /usr/local/lib/agentic-fixer/fixer.py'
```
Prints: `-rw-r--r-- 1 root root 9273 ... /usr/local/lib/agentic-fixer/fixer.py` and
`d225804d7072555e7f0e36f60ba18ed0e19194e21647b60c68ab86ce58048a8a  /usr/local/lib/agentic-fixer/fixer.py`
(the hash of `ops/fixer/fixer.py` since step 5a, which added the code check).

## 3. The polkit rule: restart on the six units, nothing else

```powershell
ssh root@137.184.59.200 'install -m 0644 -o root -g root /home/agentic/Agentic/ops/fixer/50-agentic-fixer.rules /etc/polkit-1/rules.d/50-agentic-fixer.rules && systemctl restart polkit && systemctl is-active polkit && ls -l /etc/polkit-1/rules.d/'
```
Prints: `active`, then the rule file: `-rw-r--r-- 1 root root ... 50-agentic-fixer.rules`.

## 4. The rule's decisions, tested before the job exists

These ask polkit for the exact decision systemd would ask for (action
`manage-units`, with the unit and verb as details), for a process owned by
`fixer`. Nothing is restarted or stopped, even if the rule were wrong. Only
root may pass details to `pkcheck`.

4a. Refused: restarting the main session.
```powershell
ssh root@137.184.59.200 'runuser -u fixer -- sleep 30 & sleep 1; P=$(pgrep -n -u fixer sleep); pkcheck -a org.freedesktop.systemd1.manage-units -p $P --detail unit agentic-paper.service --detail verb restart; echo exit=$?; kill $P'
```
Prints: `Not authorized.` then `exit=1`.

4b. Refused: stopping the dashboard.
```powershell
ssh root@137.184.59.200 'runuser -u fixer -- sleep 30 & sleep 1; P=$(pgrep -n -u fixer sleep); pkcheck -a org.freedesktop.systemd1.manage-units -p $P --detail unit trading-dashboard.service --detail verb stop; echo exit=$?; kill $P'
```
Prints: `Not authorized.` then `exit=1`.

4c. Allowed: restarting a listed unit (the one thing it may do).
```powershell
ssh root@137.184.59.200 'runuser -u fixer -- sleep 30 & sleep 1; P=$(pgrep -n -u fixer sleep); pkcheck -a org.freedesktop.systemd1.manage-units -p $P --detail unit agentic-weekly.service --detail verb restart; echo exit=$?; kill $P'
```
Prints: only `exit=0`.

If 4a or 4b prints `exit=0`, STOP: remove the rule
(`ssh root@137.184.59.200 'rm /etc/polkit-1/rules.d/50-agentic-fixer.rules'`)
and tell Claude Code. If 4c prints anything else, the rule did not load:
check `ssh root@137.184.59.200 'journalctl -u polkit -n 20 --no-pager'`.

## 5. The unit and its timer

```powershell
ssh root@137.184.59.200 'install -m 0644 /home/agentic/Agentic/ops/fixer/agentic-fixer.service /home/agentic/Agentic/ops/fixer/agentic-fixer.timer /etc/systemd/system/ && systemctl daemon-reload && systemctl enable --now agentic-fixer.timer && systemctl is-enabled agentic-fixer.timer && systemctl is-active agentic-fixer.timer'
```
Prints: `Created symlink /etc/systemd/system/timers.target.wants/agentic-fixer.timer → /etc/systemd/system/agentic-fixer.timer.`,
then `enabled` and `active`.

## 6. One pass by hand (nothing has failed, so it does nothing)

```powershell
ssh root@137.184.59.200 'systemctl start agentic-fixer.service; systemctl show -p Result --value agentic-fixer.service; ls -l /var/lib/agentic-fixer; journalctl -u agentic-fixer.service -n 2 --no-pager -o cat'
```
Prints: `success`, a listing with `state.json` only (owner `fixer`; there is no
`actions.jsonl` until the first restart), and the journal's `Starting` and
`Finished agentic-fixer.service - Agentic self-healing: restart a failed
non-trading unit once.` lines.

The log the Digest reads: `/var/lib/agentic-fixer/actions.jsonl` (world-readable,
unit names and times only).

When `ops/fixer/fixer.py` changes in a later commit, repeat step 2: the job
runs the installed copy, never the checkout.

## 7. The authenticator (step 5a, ruling 2026-12-10 item 9)

High-risk buttons (step 5c) will ask for a 6-digit code from an authenticator
app. The secret is the fixer's alone: `/etc/agentic-fixer/totp.key`, readable
by `fixer` only, so the web (and anything that breaks into it) cannot forge
a code. First re-install the fixer (step 2: it now carries the code check),
then:

```powershell
ssh root@137.184.59.200 'install -m 0755 -o root -g root /home/agentic/Agentic/ops/fixer/totp_enroll.sh /usr/local/lib/agentic-fixer/totp_enroll.sh && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq qrencode >/dev/null && /usr/local/lib/agentic-fixer/totp_enroll.sh'
```

Prints a QR code, `setup key:` and 32 letters and digits, the account line,
and "shown once". Scan the QR code with the authenticator app (or choose
"enter a setup key" and type it: time-based). **Do not paste this output
anywhere, the agent included.** Then clear the window (`cls`). Run again, it
refuses: `refused: a key already exists`.

## 8. Check a code, and that nobody else can read the secret

With the app's current code in place of 123456:

```powershell
ssh root@137.184.59.200 'runuser -u fixer -- python3 -I /usr/local/lib/agentic-fixer/fixer.py totp-check 123456; echo exit=$?'
```

Prints `ok: the code matches` and `exit=0`. A wrong code (`000000`) prints
`wrong code ...` and `exit=1`.

The refusal test: the web's user and the agentic user cannot read it.

```powershell
ssh root@137.184.59.200 'runuser -u dashboard -- cat /etc/agentic-fixer/totp.key; echo exit=$?; runuser -u agentic -- cat /etc/agentic-fixer/totp.key; echo exit=$?; ls -ld /etc/agentic-fixer; ls -l /etc/agentic-fixer'
```

Prints `Permission denied` and `exit=1` twice, then
`drwx------ 2 fixer fixer ... /etc/agentic-fixer` and
`-r-------- 1 fixer fixer 33 ... totp.key`.

## Remove

```powershell
ssh root@137.184.59.200 'systemctl disable --now agentic-fixer.timer; rm -f /etc/systemd/system/agentic-fixer.service /etc/systemd/system/agentic-fixer.timer /etc/polkit-1/rules.d/50-agentic-fixer.rules; systemctl daemon-reload; rm -rf /usr/local/lib/agentic-fixer /var/lib/agentic-fixer /etc/agentic-fixer; userdel fixer'
```
