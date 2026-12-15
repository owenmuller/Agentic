# The investigator: install (step 6a)

The investigator diagnoses red Digest items. It reads logs, the system journal and the code, and writes one report per item. It changes nothing.

- It runs as its own user, `investigator`, with no login shell and no sudo.
- It uses its own Anthropic API key. The key sits in a root-only file that systemd reads before it drops to that user.
- Its network reaches the Claude API only (`IPAddressAllow`).
- The whole file system is read-only to it, except `/var/lib/agentic-investigator`.

The human runs every step as root. Each step is one line, paste-ready from PowerShell.

## 1. Create the key (Claude Console, in the browser)

1. Create a new workspace, `investigator`, separate from production's.
2. Set the workspace's spend limit. The console limit is monthly, so $150 (30 days of $5) or lower. The code also stops at $1 a run and $5 a day.
3. Create one API key in that workspace. Keep it on screen for step 4. Never paste it into a chat or a file you keep.

## 2. The user

```
ssh root@137.184.59.200 'useradd --system --no-create-home --home-dir /var/lib/agentic-investigator --shell /usr/sbin/nologin investigator && usermod -aG agentic,systemd-journal investigator && id investigator'
```

Expected: `uid=...(investigator) gid=...(investigator) groups=...(investigator),1000(agentic),999(systemd-journal)`

## 3. Its folders

| Folder | Owner and mode | Who uses it |
|---|---|---|
| `/var/lib/agentic-investigator` | investigator, 0755 | the investigator's state |
| `reports/` | investigator:dashboard, 2750 | the investigator writes, the web reads |
| `requests/` | fixer:investigator, 2750 | the fixer writes, the investigator reads |

```
ssh root@137.184.59.200 'install -d -m 0755 -o investigator -g investigator /var/lib/agentic-investigator && install -d -m 2750 -o investigator -g dashboard /var/lib/agentic-investigator/reports && install -d -m 2750 -o fixer -g investigator /var/lib/agentic-investigator/requests && stat -c %A:%U:%G:%n /var/lib/agentic-investigator /var/lib/agentic-investigator/reports /var/lib/agentic-investigator/requests'
```

Expected:
```
drwxr-xr-x:investigator:investigator:/var/lib/agentic-investigator
drwxr-s---:investigator:dashboard:/var/lib/agentic-investigator/reports
drwxr-s---:fixer:investigator:/var/lib/agentic-investigator/requests
```

## 4. The key file

Use an editor, not a hidden prompt. On the first install (2026-12-15) a hidden `read -s` prompt dropped the pasted key twice and left an empty line.

This creates the file empty at 0600 and opens it in nano:

```
ssh -t root@137.184.59.200 'install -d -m 0700 /etc/agentic-investigator && install -m 0600 -o root -g root /dev/null /etc/agentic-investigator/anthropic.env && nano /etc/agentic-investigator/anthropic.env'
```

In nano:
1. Type `INVESTIGATOR_ANTHROPIC_KEY=`, then paste the key right after the `=`, on the same line, with no spaces or quotes.
2. Save and quit: Ctrl+O, Enter, Ctrl+X.

On a re-install, this command empties an existing key file. To replace a key, open it with nano alone.

Then check the file without showing the key:

```
ssh root@137.184.59.200 'f=/etc/agentic-investigator/anthropic.env; stat -c %a:%U $f; wc -c < $f; grep -c ^INVESTIGATOR_ANTHROPIC_KEY=sk-ant- $f'
```

Expected:
- `600:root`;
- a size above 100 bytes (about 135 for a current key; 28 means the key is missing);
- `1`.

## 5. The units, and the fixer's new copy

This step installs:
- the investigator's three units;
- the fixer's queue unit, which may now write `requests/`;
- the fixer itself, which now passes Investigate and Reply on.

```
ssh root@137.184.59.200 'cd /home/agentic/Agentic/ops && cp investigator/agentic-investigator@.service investigator/agentic-investigator.timer investigator/agentic-investigator.path fixer/agentic-fixer-queue.service /etc/systemd/system/ && install -m 0644 -o root -g root fixer/fixer.py /usr/local/lib/agentic-fixer/fixer.py && sha256sum /usr/local/lib/agentic-fixer/fixer.py && systemctl daemon-reload && systemd-analyze verify agentic-investigator@run.service; echo verify=$?'
```

Expected: the fixer's hash as reported with this step, then `verify=0`.

## 6. The self-test

The self-test runs as `investigator`, inside the unit.

```
ssh root@137.184.59.200 'systemctl start agentic-investigator@selftest.service; journalctl -u agentic-investigator@selftest.service -n 16 --no-pager -o cat'
```

Expected, ending with `selftest: PASSED`:
- every key file refused: `.env`, the OAuth grant, the queue key, the authenticator key, its own key file;
- a write into the checkout refused;
- connections to `1.1.1.1` and `github.com` refused;
- the feed, `CLAUDE.md` and the journal readable;
- `the key works: claude-sonnet-4-6 is served`.

If any line says FAIL, stop and send the output.

## 7. The live round trip

This investigates the newest real production fault card, at any age, on the production request path. It costs at most $1 of the new key.

```
ssh root@137.184.59.200 'systemctl start agentic-investigator@replay.service; journalctl -u agentic-investigator@replay.service -n 5 --no-pager -o cat'
```

Expected: one line, `done: <incident key>: <one sentence> ($0.xx)`. The report is on the dashboard: Controls, then "The investigator's reports".

## 8. Switch it on, and restart the web

```
ssh root@137.184.59.200 'systemctl enable --now agentic-investigator.timer agentic-investigator.path && systemctl restart trading-dashboard && systemctl is-active agentic-investigator.timer agentic-investigator.path trading-dashboard'
```

Expected: `active` three times.

From then on:
- Every red Inbox item has an "Investigate" link. Its diagnosis appears under it, with "Reply" on the report.
- Failed programs, data gaps and fault cards that stay red for 20 minutes are investigated without being asked, at most 6 a day.

## 9. Proposed fixes (step 6b)

When a diagnosis is a code bug, the investigator writes the fix and a test as a branch, `fix/<id>`, in its own repository (`/var/lib/agentic-investigator/proposals.git`), never in `~/agentic.git`. The full test suite then runs on exactly that commit in `investigator-suite@<commit>.service`:
- another user (systemd's DynamicUser), so the code under test cannot see the investigator's processes or key;
- no network at all;
- read-only everywhere except its results folder;
- only 16:30-08:00 ET on weekdays (any time at weekends), one at a time, about 6 minutes each.

Nothing is deployed: approving a fix is step 6c.

9a. The results folder, writable by the suite's user through the `investigator` group:
```
ssh root@137.184.59.200 'install -d -m 2770 -o investigator -g investigator /var/lib/agentic-investigator/suite && stat -c %A:%U:%G:%n /var/lib/agentic-investigator/suite'
```
Expected: `drwxrws---:investigator:investigator:/var/lib/agentic-investigator/suite`

9b. The units and the polkit rule. The investigator unit's time limit rises to 45 minutes; the rule lets the investigator START `investigator-suite@<40 hex>.service` and nothing else.
```
ssh root@137.184.59.200 'cd /home/agentic/Agentic/ops/investigator && cp agentic-investigator@.service investigator-suite@.service /etc/systemd/system/ && install -m 0644 -o root -g root 50-agentic-investigator.rules /etc/polkit-1/rules.d/50-agentic-investigator.rules && systemctl daemon-reload && systemctl restart polkit && systemctl is-active polkit && systemd-analyze verify investigator-suite@selftest.service; echo verify=$?'
```
Expected: `active`, then `verify=0`.

9c. The rule's decisions. These ask polkit for the decision systemd would ask for, as the investigator, and start nothing even if the rule were wrong:
```
ssh root@137.184.59.200 'runuser -u investigator -- sleep 30 & sleep 1; P=$(pgrep -n -u investigator sleep); for c in investigator-suite@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.service:start investigator-suite@selftest.service:start investigator-suite@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.service:restart agentic-paper.service:start; do pkcheck -a org.freedesktop.systemd1.manage-units -p $P --detail unit ${c%%:*} --detail verb ${c##*:} >/dev/null 2>&1; echo ${c##*:} ${c%%:*} exit=$?; done; kill $P'
```
Expected:
```
start investigator-suite@aaaa...aaaa.service exit=0
start investigator-suite@selftest.service exit=1
restart investigator-suite@aaaa...aaaa.service exit=1
start agentic-paper.service exit=1
```
If any of the last three prints `exit=0`, STOP: remove the rule (`ssh root@137.184.59.200 'rm /etc/polkit-1/rules.d/50-agentic-investigator.rules'`) and send the output.

9d. The suite unit's self-test, as its own user:
```
ssh root@137.184.59.200 'systemctl start investigator-suite@selftest.service; journalctl -u investigator-suite@selftest.service -n 20 --no-pager -o cat'
```
Expected, ending in `suite selftest: PASSED`:
- every key file, the investigator's state and its requests refused;
- connections to `1.1.1.1`, the Claude API and the DNS stub refused;
- `processes of investigator: 0 visible` and `processes of agentic: 0 visible`;
- a write into the checkout refused, a write into the results folder working;
- pytest importing.

9e. The investigator's self-test again. It now also checks that the server's repository is readable and the results folder exists:
```
ssh root@137.184.59.200 'systemctl start agentic-investigator@selftest.service; journalctl -u agentic-investigator@selftest.service -n 18 --no-pager -o cat'
```
Expected: ends with `selftest: PASSED`.

9f. The live round trip of the fix path. A canned diagnosis asks for one harmless new note, `docs/investigator-fix-test.md`. The real model writes it, code commits it as a branch, and the branch goes into the investigator's repository. It costs at most $1.50 of the investigator's key:
```
ssh root@137.184.59.200 'systemctl start agentic-investigator@fixtest.service; journalctl -u agentic-investigator@fixtest.service -n 5 --no-pager -o cat'
```
Expected: `fix proposed: fix/<12 hex> <12 hex> <one line> ($0.xx)`.

The report "(install test) the investigator's fix path" is on Controls → The investigator's reports, with a "Proposed fix" card that says the tests wait for the window. At the first timer pass after 16:30 ET (every 15 minutes), the investigator starts the suite on that commit; the suite takes about 6 minutes, and the pass after it puts the result on the card. Allow up to about 30 minutes after 16:30.

9g. Restart the web for the new card:
```
ssh root@137.184.59.200 'systemctl restart trading-dashboard && systemctl is-active trading-dashboard'
```
Expected: `active`.

## Remove

```
ssh root@137.184.59.200 'systemctl disable --now agentic-investigator.timer agentic-investigator.path; rm -f /etc/systemd/system/agentic-investigator@.service /etc/systemd/system/agentic-investigator.timer /etc/systemd/system/agentic-investigator.path /etc/systemd/system/investigator-suite@.service /etc/polkit-1/rules.d/50-agentic-investigator.rules; systemctl daemon-reload; systemctl restart polkit'
```

Then revoke the key in the console. The key file and the reports stay until you delete them.
