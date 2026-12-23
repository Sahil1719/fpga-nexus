# FPGA Nexus `systemd` Deployment Templates (NOT Installed Yet)

These unit templates target **`/opt/fpga-nexus`** for **Stage E3** deployment after explicit admin approval.
No user accounts, directories, tokens, certificates, or services have been installed on this machine.

## Planned Layout (Stage E3)
- Code checkout: `/opt/fpga-nexus` (`0755 root:root`, read-only via `ProtectSystem=strict`)
- Config & secrets: `/etc/fpga-nexus/` (`0750 root:fpga-nexus`)
  - `gateway.env` (`0640 root:fpga-nexus`) — non-secret URLs/IDs only
  - `gateway.token` (`0640 root:fpga-nexus` or `0600 fpga-nexus:fpga-nexus`) — delivered via `LoadCredential=`
  - `boards.json` (`0640 root:fpga-nexus`) — copy from `deploy/boards.json.example`, populate using `gateway.agent list-usb`
  - `tls/ca-bundle.crt` (`0644 root:root`) — institutional CA public bundle (or fallback offline Root CA cert)
- Gateway state: `/var/lib/fpga-nexus/` (`0750 fpga-nexus:fpga-nexus`)
- Server state: `/var/lib/fpga-nexus-server/` (`0750 fpga-nexus:fpga-nexus`)

## Token Provisioning (Never Prints Token)
```bash
/usr/bin/python3 -m server.main --data-dir /var/lib/fpga-nexus-server \
  --provision-gateway gw-hp280-01 --token-out /etc/fpga-nexus/gateway.token
```

## Notes
- Non-login services rely on `GROUP="plugdev", MODE="664"` in `/lib/udev/rules.d/99-openfpgaloader.rules` (line 14), satisfied by `SupplementaryGroups=plugdev`.
- Verify before enabling: `systemd-analyze verify deploy/systemd/fpga-nexus-gateway.service`.
