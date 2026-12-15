# Read-only dashboard: install and Tailscale access

The dashboard has two parts:

- **The feed.** A user timer of the `agentic` account. Every 5 minutes in market hours and hourly otherwise, it writes one file, `~/dashboard-feed/feed.json`, with every secret value scrubbed out.
- **The web server.** A system unit, `trading-dashboard`, running as its own user `dashboard`. It has no keys and listens only on the Unix socket `/run/dashboard/web.sock` (step 5a; before it, `127.0.0.1:8050`).

The web server is reached only over Tailscale. `tailscale serve` proxies your tailnet to the socket, so no inbound port is opened and the firewall does not change. Only `tailscaled` (root) and the `dashboard` user can open the socket, so the Tailscale identity headers on it are Tailscale's own.

Run the `sudo` steps yourself. The `agentic` steps can run as `agentic`.

## 1. The feed (as `agentic`)

```bash
cd ~/Agentic && git pull --ff-only
mkdir -p ~/dashboard-feed && chmod 750 ~/dashboard-feed
cp ops/dashboard/dashboard-feed.service ops/dashboard/dashboard-feed.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now dashboard-feed.timer
systemctl --user start dashboard-feed.service        # the first feed now (about 10 s)
ls -l ~/dashboard-feed/feed.json                     # -rw-r----- agentic agentic
```

## 2. The web server (sudo)

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin --user-group dashboard
sudo cp /home/agentic/Agentic/ops/dashboard/trading-dashboard.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now trading-dashboard
systemctl status trading-dashboard --no-pager        # active (running)
sudo ls -l /run/dashboard/                           # srwx------ dashboard dashboard web.sock
sudo curl -s -o /dev/null -w "%{http_code}\n" --unix-socket /run/dashboard/web.sock http://dashboard/         # 200
sudo curl -s -o /dev/null -w "%{http_code}\n" -X POST --unix-socket /run/dashboard/web.sock http://dashboard/ # 405
```

The unit file grants no further permissions:

- The `dashboard` user reads through the `agentic` group, granted in the unit file (`SupplementaryGroups`).
- In the unit, `/home` holds only read-only copies of `src`, `.venv`, `config`, `data-lab` and `~/dashboard-feed`.
- `.env` and `~/.config/agentic` are inaccessible.
- No network: the Unix socket is its only way in (`RestrictAddressFamilies=AF_UNIX`, `IPAddressDeny=any`).
- Memory is capped at 256 MB.

## 3. Tailscale on the droplet (sudo)

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up                       # opens a login URL: sign in with your Tailscale account
tailscale ip -4                         # 100.x.y.z: the droplet's tailnet address
```

Then go to the Tailscale admin console (login.tailscale.com/admin):

1. **DNS tab:** turn on **MagicDNS**, then **HTTPS Certificates**.
2. **Machines tab:** on the droplet's row, open the `...` menu and choose **Disable key expiry**. Otherwise the droplet drops off the tailnet after 180 days.

Back on the droplet:

```bash
sudo tailscale serve --bg unix:/run/dashboard/web.sock   # https://<droplet>.<tailnet>.ts.net -> the socket
tailscale serve status                  # shows the URL; "Funnel" must NOT be listed
```

**Never run `tailscale funnel`.** Funnel would publish the dashboard to the internet. `serve` reaches tailnet devices only.

**Firewall: nothing changes.** Tailscale connects outbound (UDP 41641, or HTTPS relays when UDP is blocked), so it needs no inbound rule. Keep the DigitalOcean firewall and `ufw` exactly as they are.

## 4. Your laptop (Windows)

1. Download and install Tailscale from tailscale.com/download/windows.
2. Sign in from the tray icon with the **same** account.
3. Open `https://<droplet>.<tailnet>.ts.net` (the URL from `tailscale serve status`).

## 5. Your phone

1. Install **Tailscale** from the App Store or Google Play.
2. Sign in with the same account and allow the VPN profile.
3. Toggle Tailscale on, then open the same `https://...ts.net` URL.
4. Optional: Share, then Add to Home Screen.

## Checks after install

- From a device that is **not** on Tailscale, nothing answers: the web listens on no port at all.
- From the laptop with Tailscale on, the URL loads.
- `systemctl show trading-dashboard -p MemoryCurrent` should read well under 256 MB (about 50 MB measured after every page).
- The Health page lists `trading-dashboard.service` and the `dashboard-feed` timer.

## Removing it

```bash
sudo tailscale serve reset
sudo systemctl disable --now trading-dashboard
systemctl --user disable --now dashboard-feed.timer
```

## 6. Step 5a: move an installed dashboard to the socket and pin the owner

Rulings 2026-12-10, items 8-9. Before any button is built, a login header the
phone sends itself must be shown stripped by `tailscale serve`. Each step is one
command pasted from PowerShell on the laptop (no double quotes inside the
remote command: Windows PowerShell 5.1 mangles them).

1. Pin the owner, the Tailscale user this server is signed in as. The login goes
   to `/etc/agentic-dashboard/owner`, never into git:

   ```powershell
   ssh root@137.184.59.200 'python3 -I /home/agentic/Agentic/ops/dashboard/pin_owner.py && ls -l /etc/agentic-dashboard/owner'
   ```

   Prints `owner pinned: <your login>` and `-rw-r--r-- 1 root root ... /etc/agentic-dashboard/owner`.

2. Install the unit that listens on the socket:

   ```powershell
   ssh root@137.184.59.200 'install -m 0644 /home/agentic/Agentic/ops/dashboard/trading-dashboard.service /etc/systemd/system/trading-dashboard.service && systemctl daemon-reload && systemctl restart trading-dashboard && sleep 2 && systemctl is-active trading-dashboard && ls -ld /run/dashboard && ls -l /run/dashboard'
   ```

   Prints `active`, `drwxr-x--- 2 dashboard dashboard ... /run/dashboard` and
   `srwx------ 1 dashboard dashboard 0 ... web.sock`. The dashboard is
   unreachable from here until step 3.

3. Point Tailscale at the socket:

   ```powershell
   ssh root@137.184.59.200 'tailscale serve reset && tailscale serve --bg unix:/run/dashboard/web.sock && tailscale serve status'
   ```

   Ends with `https://agentic.tail272788.ts.net (tailnet only)` and
   `|-- / proxy unix:/run/dashboard/web.sock`. No `Funnel` line.

   If step 2 or 3 fails, go back to the port (the code still serves it):

   ```powershell
   ssh root@137.184.59.200 'git -C /home/agentic/Agentic -c safe.directory=/home/agentic/Agentic show 4a44b96:ops/dashboard/trading-dashboard.service > /etc/systemd/system/trading-dashboard.service && systemctl daemon-reload && systemctl restart trading-dashboard && tailscale serve reset && tailscale serve --bg 8050 && tailscale serve status'
   ```

4. On the phone, open `https://agentic.tail272788.ts.net/whoami`. It shows a
   green `owner` badge, `Login header (1)` with your login, and "the Unix
   socket".

5. The forged-header test, on the phone, in the **Shortcuts** app:
   - New shortcut, add the action **Get Contents of URL**, URL
     `https://agentic.tail272788.ts.net/whoami?format=text`.
   - Tap the arrow to show more. Method `GET`. Under Headers add two:
     `Tailscale-User-Login` = `forged@example.com`, and
     `Tailscale-User-Name` = `Forged Name`.
   - Add the action **Show Result** (or **Quick Look**) and run the shortcut.

   It passes when the text reads `verdict: OWNER`, `login values (1): <your login>`
   and `forged@example.com` appears nowhere. If it shows `login values (2)`, or
   the forged login, it FAILS: stop, and no button is built.

## 7. Steps 5b-5c: the buttons

The queue key, the pinned address, the queue directory, the queue units and
this unit's write access to the queue are installed with the fixer:
`ops/fixer/SETUP.md` § 9. This unit may write only into
`/var/lib/dashboard-queue/requests`; it still holds no trading key and runs
nothing.
