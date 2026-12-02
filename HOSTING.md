# Hosting cpfree for the iPhone Shortcut

The host runs `cpfree` only when the iPhone Shortcut connects over SSH. Nothing polls in the background.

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

## 3. Copy the project and install it

From the Mac. This also copies `.env`, which holds the ChargePoint token:

```bash
rsync -a --exclude .venv --exclude .git --exclude '*_cache' --exclude __pycache__ \
  ~/Repos/charge-point-utils/ <user>@<host>:charge-point-utils/
```

On the host:

```bash
cd ~/charge-point-utils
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
printf 'command="cd ~/charge-point-utils && .venv/bin/cpfree status --compact 2>&1; exit 0",restrict %s\n' \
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

ChargePoint ends a session left idle for about 2 hours, after which every check fails until you paste a fresh token. `cpfree login` only logs in with the saved session (2 small requests, no station checks), which keeps it alive. Run it every 30 minutes with cron (`crontab -e` on the host):

```
*/30 * * * * cd ~/Repos/charge-point-utils && echo "$(date '+\%F \%T')" $(.venv/bin/cpfree login 2>&1) >> ~/.cache/cpfree/login.log
```

Each run appends one timestamped line to `~/.cache/cpfree/login.log`, e.g. `2026-12-01 19:30:01 ChargePoint login OK`. If the session dies anyway, the log shows when.

## Maintenance

- **Update the code:** re-run the `rsync` from step 3, then `uv sync --no-dev` on the host.
- **Token expired:** the Shortcut shows "CP_COULOMB_TOKEN was rejected". Copy a fresh `coulomb_sess` cookie (see the README) into `CP_COULOMB_TOKEN` in the host's `~/charge-point-utils/.env`. The rejected session cache is discarded automatically.
- **Security updates (Pi):** `sudo apt install unattended-upgrades` installs them automatically.
