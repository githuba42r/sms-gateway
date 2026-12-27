# Oracle host (sms.a42r.com, sms-gateway.a42r.com)

Same layout as the other apps on this host (see `/opt/apps/README.md`): nginx + Let's Encrypt in front, the
server in rootful podman under systemd on `127.0.0.1:18097`, images from GHCR.

| File | Installed as |
|---|---|
| `nginx-sms-gateway.a42r.com.conf` | `/etc/nginx/sites-available/sms-gateway.a42r.com` (static project site, root `/opt/apps/sms-gateway/website`) |
| `nginx-sms.a42r.com.conf` | `/etc/nginx/sites-available/sms.a42r.com` (the server; enable it only after the first administrator exists) |
| `sms-gateway.service`, `sms-gateway-pull.service` | `/etc/systemd/system/` |
| `sms-gateway-deploy` | `/usr/local/bin/` (root:root 0755), the forced command of the CI key |
| `sudoers.sms-gateway` | `/etc/sudoers.d/sms-gateway` (0440) |
| `sms-gateway.env.example` | `/opt/apps/sms-gateway/sms-gateway.env` (root:root 0600) |

Users and keys: deploy user `sms-gateway-deploy` (CI key, forced command only); the website key lives in `ubuntu`'s
`authorized_keys` as `command="/usr/bin/rrsync /opt/apps/sms-gateway/website",restrict`.
Data: `/opt/apps/sms-gateway/data` (uid 10001, 0700): `master.key`, `server.pem`, the SQLite database. **Back it up.**
Certificate: certbot dns-cloudflare, name `sms-gateway.a42r.com`, SANs `sms-gateway.a42r.com` and `sms.a42r.com`.

## First start

1. Edit `/opt/apps/sms-gateway/sms-gateway.env` (SMTP at least).
2. Make sure GHCR can be read: `/etc/containers/ghcr/auth.json` is shared with the other apps (the package must be
   readable by that account, or set public).
3. Run the release workflow (or `ssh sms-gateway-deploy@host "deploy X.Y.Z"`), which starts the service and enables it at boot (install the updated `sudoers.sms-gateway` first; without it, run `sudo systemctl enable sms-gateway.service` once yourself, or the service stays down after a reboot).
4. Create the administrator before exposing the vhost: `sudo podman exec -it sms-gateway python -m smsgw admin create <username>`.
5. Install and enable `nginx-sms.a42r.com.conf`, then `nginx -t && systemctl reload nginx`.
6. Push settings (Firebase) are entered by the administrator in the web app at `/admin/fcm`.
