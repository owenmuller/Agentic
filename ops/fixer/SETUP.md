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
Prints: `-rw-r--r-- 1 root root 33880 ... /usr/local/lib/agentic-fixer/fixer.py` and
`d33668a87242774346a16a25baea57f5ed50af7d5b58d32be6ce1783d00a2442  /usr/local/lib/agentic-fixer/fixer.py`
(the hash of `ops/fixer/fixer.py` since the ruling of 2026-12-22, which added Seen on red strategy
cards; until this copy is installed the fixer refuses a Seen request, the safe direction).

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

## 9. The action queue: buttons (steps 5b-5c, rulings 2026-12-10, items 7-9)

What it adds. The web writes one signed request file per confirmed button into
`/var/lib/dashboard-queue/requests` and executes nothing. A path unit wakes
`agentic-fixer-queue.service` (user `fixer`), which re-checks each request
(signature, owner, 5-minute expiry, never seen before, the allowlist; for halt
and resume also the typed account name, the reason and the authenticator code)
and then either restarts a listed unit that is still failed, or starts
`agentic-action@<id>.service`. That unit runs as `agentic` and runs the same
`lab halt|resume` or `orchestrator halt|resume` command you would type, once,
and sends an #urgent card. Every decision is a line in
`/var/lib/agentic-fixer/audit.jsonl` (never the code).

9a. Re-install the fixer (step 2's command). Prints the new size and
`5cc874545034dde7999d2e5e526f89f8d3926f43b0f738e66b0642b9ae2a0c74  /usr/local/lib/agentic-fixer/fixer.py` (21639 bytes).

9b. Pin the dashboard's own address (the only page a POST may come from):
```powershell
ssh root@137.184.59.200 'python3 -I /home/agentic/Agentic/ops/dashboard/pin_owner.py && cat /etc/agentic-dashboard/origin'
```
Prints `owner already pinned: <your login>`, `address pinned: https://agentic.tail272788.ts.net`
and the address again.

9c. The queue key (signs requests; the web and the fixer read it, nobody else):
```powershell
ssh root@137.184.59.200 'umask 077; test -e /etc/agentic-dashboard/queue.key || head -c 48 /dev/urandom | base64 -w0 > /etc/agentic-dashboard/queue.key; chown dashboard:fixer /etc/agentic-dashboard/queue.key && chmod 0440 /etc/agentic-dashboard/queue.key && ls -l /etc/agentic-dashboard/queue.key'
```
Prints `-r--r----- 1 dashboard fixer 64 ... /etc/agentic-dashboard/queue.key`.
Run again, it keeps the key.

9d. The queue directory (the web writes, the fixer reads and deletes):
```powershell
ssh root@137.184.59.200 'install -d -m 0755 -o root -g root /var/lib/dashboard-queue && install -d -m 2770 -o dashboard -g fixer /var/lib/dashboard-queue/requests && ls -ld /var/lib/dashboard-queue /var/lib/dashboard-queue/requests'
```
Prints `drwxr-xr-x ... root root ... /var/lib/dashboard-queue` and
`drwxrws--- ... dashboard fixer ... /var/lib/dashboard-queue/requests`.

9e. The polkit rule, now also `start` on `agentic-action@<32 hex>.service` (step 3's command).

9f. The rule's new decisions:
```powershell
ssh root@137.184.59.200 'runuser -u fixer -- sleep 30 & sleep 1; P=$(pgrep -n -u fixer sleep); for U in agentic-action@0123456789abcdef0123456789abcdef.service agentic-paper.service agentic-action@x.service; do pkcheck -a org.freedesktop.systemd1.manage-units -p $P --detail unit $U --detail verb start; echo $U exit=$?; done; pkcheck -a org.freedesktop.systemd1.manage-units -p $P --detail unit agentic-action@0123456789abcdef0123456789abcdef.service --detail verb stop; echo stop exit=$?; kill $P'
```
Prints `agentic-action@0123...cdef.service exit=0`, then `Not authorized.` before
`agentic-paper.service exit=1`, `agentic-action@x.service exit=1` and `stop exit=1`.
If the paper line or the `x` line prints `exit=0`, STOP and remove the rule (step 4).

9g. The queue units and the executor's template:
```powershell
ssh root@137.184.59.200 'install -m 0644 /home/agentic/Agentic/ops/fixer/agentic-fixer-queue.path /home/agentic/Agentic/ops/fixer/agentic-fixer-queue.service /home/agentic/Agentic/ops/fixer/agentic-action@.service /etc/systemd/system/ && systemctl daemon-reload && systemctl enable --now agentic-fixer-queue.path && systemctl is-active agentic-fixer-queue.path'
```
Prints a `Created symlink ... paths.target.wants/agentic-fixer-queue.path` line and `active`.

9h. The web unit, now allowed to write into the queue (and nothing else):
```powershell
ssh root@137.184.59.200 'install -m 0644 /home/agentic/Agentic/ops/dashboard/trading-dashboard.service /etc/systemd/system/ && systemctl daemon-reload && systemctl restart trading-dashboard && sleep 2 && systemctl is-active trading-dashboard && systemctl show -p ReadWritePaths --value trading-dashboard'
```
Prints `active` and `/var/lib/dashboard-queue/requests`.

9i. Nobody else can write a request or read the key:
```powershell
ssh root@137.184.59.200 'runuser -u agentic -- touch /var/lib/dashboard-queue/requests/x.json; echo exit=$?; runuser -u agentic -- cat /etc/agentic-dashboard/queue.key; echo exit=$?'
```
Prints `Permission denied` and `exit=1` twice.

9j. On the phone, two tests on the ladder (no kill switch of its own to
disturb; it rebalances only on the first session of a month):
1. **Wrong code.** Controls, ladder, Halt. Type `ladder`, reason `wrong code test`,
   code `000000`, tap Halt ladder. The Actions page shows `refused`, "wrong or
   already-used code", and within 5 minutes the Digest shows it red.
2. **Real code.** Halt the ladder with the app's current code. The Actions page
   shows `started`, then `ran` (exit 0) and the command's own output; #urgent
   gets "Dashboard: halt ladder done". Then Resume the ladder the same way
   (a new code: each works once).

Five wrong codes in 15 minutes lock halt and resume for 15 minutes.
## 10. Risk limits from the phone (step 5d, human ruling 2026-12-15)

Only one root step: re-install the fixer (step 2's command; it now knows the limit table). Prints
`23285` bytes and `1ce161abb233c1bb1f2155113b1612910183b634f73159199e97011459bd06a8`.
The executor runs from the checkout, so the deploy brings it. The polkit rule and the units are unchanged.

A tightening edits `config/lab.yaml` or `config/risk_limits.yaml` in `/home/agentic/Agentic` as `agentic`,
commits it with a line in `docs/dashboard-rulings.md`, and pushes to `/home/agentic/agentic.git`. It is
refused while the checkout has local changes to those files or is behind its repository (deploy first).

## 11. Deploy a proposed fix from the phone (step 6c)

The investigator's fix card gets a Deploy button (high risk: type `deploy`, a reason, the code). The
fixer starts the executor inside the deploy window (weekdays 16:30-08:00 ET, any time at a weekend);
outside it the approval waits, and the fixer's 5-minute pass starts it when the window opens. The
executor, as `agentic`, checks the commit from git and the suite's own result, then fast-forwards
`~/agentic.git` and `~/Agentic`. It restarts nothing.

11a. Re-install the fixer (step 2's command). Prints `31759` bytes and
`f018679f6db1dbfcae9ef5fe939b0fd3e48d21d3a056c83eb929e072c6246a33`.

11b. Re-install the executor's template, which now reads the investigator's folder read-only, and
restart the web so it serves the Deploy button:
```powershell
ssh root@137.184.59.200 'install -m 0644 /home/agentic/Agentic/ops/fixer/agentic-action@.service /etc/systemd/system/ && systemctl daemon-reload && systemctl cat agentic-action@.service | grep -e ^SupplementaryGroups= -e ^ReadOnlyPaths= && systemctl restart trading-dashboard && sleep 2 && systemctl is-active trading-dashboard'
```
Prints `SupplementaryGroups=investigator`, `ReadOnlyPaths=-/var/lib/agentic-investigator` and `active`.

11c. What the executor can see, run with the template's own settings:
```powershell
ssh root@137.184.59.200 'r() { systemd-run -q -P -p User=agentic -p SupplementaryGroups=investigator -p ReadOnlyPaths=-/var/lib/agentic-investigator $@; }; r ls /var/lib/agentic-investigator/suite; echo ls exit=$?; r /usr/bin/git -c safe.directory=* --git-dir=/var/lib/agentic-investigator/proposals.git for-each-ref --format=%\(refname\) refs/heads/fix; echo git exit=$?; r touch /var/lib/agentic-investigator/suite/x; echo touch exit=$?'
```
Prints the suite's result files (`9ed048fedea196c415c72a2d6c78f9e3324ec1e5.json` among them) and
`ls exit=0`; `refs/heads/fix/904263a39616` and `git exit=0`; then `touch: cannot touch
'/var/lib/agentic-investigator/suite/x': Read-only file system` and `touch exit=1`.
If `touch exit=0`, STOP: re-run 11b.

11d. On the phone, two tests (any evening: the window is open):
1. **Refused, nothing moves.** Open the 9f fix (Digest, or `/investigation`, `fix/904263a39616`). If
   its tests passed it shows **Deploy this fix**: type `deploy`, a reason, the code. Actions shows
   `started`, then `refused or failed` (exit 2): "the fix is not one commit on today's main", because
   this deploy moved main after the fix was written. #urgent gets "Dashboard: deploy fix/904263a39616
   REFUSED or FAILED". This proves the button, the fixer, and the executor's reads across users.
2. **A real deploy.** Make a fresh test fix on today's code (step 9f's command,
   `agentic-investigator@fixtest`). Its suite runs at the next pass (about 20 minutes in all). Then
   Deploy it from its card. Actions shows `ran` (exit 0): "Deployed fix/...: main X -> Y"; #urgent
   gets "Dashboard: deploy fix/... done"; within 5 minutes the Digest shows the grey note "GitHub
   behind by 1 commit". The laptop pulls it at its next session.

## Remove

```powershell
ssh root@137.184.59.200 'systemctl disable --now agentic-fixer.timer agentic-fixer-queue.path; rm -f /etc/systemd/system/agentic-fixer.service /etc/systemd/system/agentic-fixer.timer /etc/systemd/system/agentic-fixer-queue.path /etc/systemd/system/agentic-fixer-queue.service /etc/systemd/system/agentic-action@.service /etc/polkit-1/rules.d/50-agentic-fixer.rules; systemctl daemon-reload; rm -rf /usr/local/lib/agentic-fixer /var/lib/agentic-fixer /etc/agentic-fixer /var/lib/dashboard-queue /etc/agentic-dashboard/queue.key; userdel fixer'
```
