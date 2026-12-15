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

The `-t` flag gives a prompt. Paste the key at `Key:`; nothing echoes and nothing is saved in the shell history.

```
ssh -t root@137.184.59.200 'install -d -m 0700 /etc/agentic-investigator && umask 077 && read -rsp Key: k && printf INVESTIGATOR_ANTHROPIC_KEY=%s\\n $k > /etc/agentic-investigator/anthropic.env && unset k && echo && stat -c %a:%U /etc/agentic-investigator/anthropic.env'
```

Expected: `600:root`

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

## Remove

```
ssh root@137.184.59.200 'systemctl disable --now agentic-investigator.timer agentic-investigator.path; rm -f /etc/systemd/system/agentic-investigator@.service /etc/systemd/system/agentic-investigator.timer /etc/systemd/system/agentic-investigator.path; systemctl daemon-reload'
```

Then revoke the key in the console. The key file and the reports stay until you delete them.
