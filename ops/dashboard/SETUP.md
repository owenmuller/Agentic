# Read-only dashboard: install and Tailscale access

The dashboard has two parts:

- **The feed.** A user timer of the `agentic` account. Every 5 minutes in market hours and hourly otherwise, it writes one file, `~/dashboard-feed/feed.json`, with every secret value scrubbed out.
- **The web server.** A system unit, `trading-dashboard`, running as its own user `dashboard`. It has no keys and binds to `127.0.0.1:8050` only.

The web server is reached only over Tailscale. `tailscale serve` proxies your tailnet to the localhost port, so no inbound port is opened and the firewall does not change.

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
ss -ltnp | grep 8050                                 # 127.0.0.1:8050 only
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8050/        # 200
curl -s -o /dev/null -w "%{http_code}\n" -X POST http://127.0.0.1:8050/ # 405
```

The unit file grants no further permissions:

- The `dashboard` user reads through the `agentic` group, granted in the unit file (`SupplementaryGroups`).
- In the unit, `/home` holds only read-only copies of `src`, `.venv`, `config`, `data-lab` and `~/dashboard-feed`.
- `.env` and `~/.config/agentic` are inaccessible.
- Network is loopback only.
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
sudo tailscale serve --bg 8050          # https://<droplet>.<tailnet>.ts.net -> http://127.0.0.1:8050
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

- From a device that is **not** on Tailscale, `http://137.184.59.200:8050` must fail (nothing listens on the public interface).
- From the laptop with Tailscale on, the URL loads.
- `systemctl show trading-dashboard -p MemoryCurrent` should read well under 256 MB (about 50 MB measured after every page).
- The Health page lists `trading-dashboard.service` and the `dashboard-feed` timer.

## Removing it

```bash
sudo tailscale serve reset
sudo systemctl disable --now trading-dashboard
systemctl --user disable --now dashboard-feed.timer
```
