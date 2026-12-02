# Hosting cpfree for the iPhone Shortcut

The host checks stations only when the iPhone Shortcut connects over SSH. The only background activity is a small keep-alive for the login session (step 6).

**Host requirements:** always on, at home (ChargePoint's bot protection is much stricter with cloud/datacenter IP addresses), 64-bit Linux or macOS. A Raspberry Pi 3, 4, 5 or Zero 2 W works.

Below, `<user>` is the login on the host and `<host>` is its address on your home network (e.g. `cpfree.local`).

## 1. Prepare the host

On a Raspberry Pi: flash **Raspberry Pi OS Lite (64-bit)** with Raspberry Pi Imager. In its settings, set the hostname (e.g. `cpfree`), the user, your Wi-Fi, and **SSH with public-key authentication** using your Mac's public key. Check from the Mac:

```bash
ssh <user>@<host> uname -m        # Should print aarch64 (or x86_64).
```

## 2. Install Tailscale and uv on the host

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up                                   # Open the link and log in with your personal account.
curl -LsSf https://astral.sh/uv/install.sh | sh     # Installs to ~/.local/bin/uv.
```

Note the host's Tailscale name: `tailscale status`, or the Tailscale admin console.

## 3. Get the project and install it

On the host:

```bash
git clone https://github.com/AndruGomes13/charge-point-utils.git ~/Repos/charge-point-utils
```

`.env` (the ChargePoint token) is not in git. Copy it from the Mac:

```bash
scp ~/Repos/charge-point-utils/.env <user>@<host>:Repos/charge-point-utils/.env
```

Then, on the host:

```bash
cd ~/Repos/charge-point-utils
chmod 600 .env
~/.local/bin/uv sync --no-dev                       # Installs Python 3.12 and the dependencies.
.venv/bin/cpfree status --compact                   # Live check.
```

## 4. Authorize the iPhone's key for one command only

Get the phone's public key from the Shortcut (Run Script over SSH → SSH Key → Share Public Key) onto the Mac, then copy it to the host:

```bash
scp ~/.ssh/iphone_charge_point_id_ed25519.pub <user>@<host>:iphone.pub
```

Then, on the host:

```bash
umask 077; mkdir -p ~/.ssh
printf 'command="cd ~/Repos/charge-point-utils && .venv/bin/cpfree status --compact 2>&1; exit 0",restrict %s\n' \
  "$(cat ~/iphone.pub)" >> ~/.ssh/authorized_keys
```

The key can only run that command: no shell, no port forwarding.

## 5. Point the Shortcut at the host

In the **Run Script over SSH** action:

- **Host:** the host's Tailscale name, e.g. `cpfree.tailXXXX.ts.net`.
- **User:** `<user>`.
- **Script:** anything, e.g. `status` (the key decides what runs).

The iPhone must be on the same tailnet (Tailscale app → switch account).

## 6. Keep the session alive

A session from a browser login expires 2 hours after login, after which every check fails until you paste a fresh token. `cpfree login` logs in with the saved session and asks ChargePoint's mobile API to extend it, as the phone app does: the session then lasts months instead of 2 hours (3 small requests, no station checks). Run it regularly with cron (`crontab -e` on the host). Every 30 minutes is plenty:

```
*/30 * * * * cd ~/Repos/charge-point-utils && echo "$(date '+\%F \%T')" $(.venv/bin/cpfree login 2>&1) >> ~/.cache/cpfree/login.log
```

Each run appends one timestamped line to `~/.cache/cpfree/login.log`, e.g. `2026-12-01 19:30:01 ChargePoint login OK`. If the session dies anyway, the log shows when.

After pasting a fresh token, run `.venv/bin/cpfree login` once by hand, so the new session is extended before its 2 hours run out.

## 7. Optional: no Tailscale on the phone (Funnel)

[Tailscale Funnel](https://tailscale.com/kb/1223/funnel) publishes the host at `https://<host>.<tailnet>.ts.net` on the public internet, so the phone can check from any network with Tailscale off. Instead of SSH, the Shortcut then calls `cpfree serve`, a small HTTP endpoint that:

- answers only `GET /status` and `GET /status/<location>`, with the `status --compact` text;
- requires the header `Authorization: Bearer <CPFREE_API_SECRET>` (otherwise `401`), and refuses to start without a secret of at least 32 characters;
- checks each location at most once per 30 seconds (`--cache-seconds`, minimum 10), however many requests arrive, so a leaked secret still can't make the account hammer ChargePoint;
- listens on `127.0.0.1` only; Funnel forwards public HTTPS to it.

On the host:

```bash
cd ~/Repos/charge-point-utils
echo "CPFREE_API_SECRET=$(openssl rand -hex 32)" >> .env     # The shared secret.
mkdir -p ~/.config/systemd/user && cp deploy/cpfree-serve.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now cpfree-serve
loginctl enable-linger "$USER"                              # Keep it running when logged out.
sudo tailscale funnel --bg 8787                             # Publish it (approve Funnel if asked).
```

Check it: `systemctl --user status cpfree-serve`, `journalctl --user -u cpfree-serve`, `tailscale funnel status`.

On the iPhone, create a Shortcut with **Get Contents of URL**:

- **URL:** `https://<host>.<tailnet>.ts.net/status`
- **Method:** GET. **Headers:** `Authorization` = `Bearer <secret>` (see it with `ssh <host> 'grep CPFREE_API_SECRET ~/Repos/charge-point-utils/.env'`).

Then **Show Result**, and add it to the Home Screen.

To turn it off: `sudo tailscale funnel reset` (stops publishing) and `systemctl --user disable --now cpfree-serve`. To change the secret, edit `.env`, restart the service (`systemctl --user restart cpfree-serve`) and update the Shortcut.

## Maintenance

- **Update the code:** on the host, `cd ~/Repos/charge-point-utils && git pull && ~/.local/bin/uv sync --no-dev`, then `systemctl --user restart cpfree-serve` if you use section 7.
- **Token expired:** the Shortcut shows "CP_COULOMB_TOKEN was rejected". Copy a fresh `coulomb_sess` cookie (see the README) into `CP_COULOMB_TOKEN` in the host's `~/Repos/charge-point-utils/.env`. The rejected session cache is discarded automatically.
- **Security updates (Pi):** `sudo apt install unattended-upgrades` installs them automatically.
