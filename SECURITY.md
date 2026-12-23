# Security Policy

## Reporting a Vulnerability

Do not open a public GitHub issue containing exploit code, credentials, private keys, database contents, or unpatched vulnerability details.

Instead, report security issues privately through GitHub's **Private vulnerability reporting** feature (if enabled on the repository) or directly to the repository maintainer. Include:

- Affected component and file paths.
- Clear reproduction steps using an isolated test database or mock hardware.
- Potential impact and any suggested remediation.

## Scope and Deployment Status

FPGA Nexus is currently tested as a local/LAN prototype using a single gateway and PYNQ-Z2 board. It has not yet been deployed behind an institutional CA certificate, reverse proxy, or hardened `systemd` units.

Known deferred items are tracked in [docs/SECURITY_AUDIT_REPORT.md](docs/SECURITY_AUDIT_REPORT.md) and [docs/SECURITY_REMEDIATION_REPORT.md](docs/SECURITY_REMEDIATION_REPORT.md):

- Replace self-signed development certificates with CA-issued certificates before network-wide use.
- Place port `8443` behind a reverse proxy and firewall if accessed outside a trusted lab LAN.
- Consider migrating browser bearer tokens from `sessionStorage` to `HttpOnly; Secure; SameSite=Strict` cookies with CSRF protection for public multi-tenant deployments.
