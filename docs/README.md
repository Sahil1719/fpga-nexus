# Documentation Index

This directory contains active technical documentation alongside preserved historical milestone records. Use the active section below as the source of truth for the current USB-JTAG architecture.

## Active Documentation

| Document | Purpose |
|---|---|
| [PROJECT_STATUS.md](PROJECT_STATUS.md) | Current implementation status, verified hardware state, and pending work |
| [ARCHITECTURE_BLOCK_DIAGRAM.md](ARCHITECTURE_BLOCK_DIAGRAM.md) | System block diagram, end-to-end sequence, DB/storage layout, and component table |
| [architecture-block-diagram.html](architecture-block-diagram.html) | Interactive offline HTML diagram with search, flow filters, and bundled MP3 narration (`architecture-audio/`) |
| [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md) | Architecture Decision Records (ADR-001 through ADR-020) |
| [PORTAL_SEPARATION_REPORT.md](PORTAL_SEPARATION_REPORT.md) | Separated User Portal and Admin Portal design, additive migrations, and RBAC endpoints |
| [UI_UX_REDESIGN_REPORT.md](UI_UX_REDESIGN_REPORT.md) | Arctic White UI refinements, persistent submission status, cache busting, and bitstream library UI |
| [SECURITY_AUDIT_REPORT.md](SECURITY_AUDIT_REPORT.md) | Security audit findings, backdoor review, and production recommendations |
| [SECURITY_REMEDIATION_REPORT.md](SECURITY_REMEDIATION_REPORT.md) | Summary of code-level security fixes applied per finding ID |
| [SECURITY_TEST_RESULTS.md](SECURITY_TEST_RESULTS.md) | Full 127-test verification breakdown and post-restart HTTPS checks |
| [PRODUCTION_TLS_CA_PLAN.md](PRODUCTION_TLS_CA_PLAN.md) | Planned institutional CA / offline Private Root CA TLS strategy |
| [../deploy/systemd/README.md](../deploy/systemd/README.md) | Uninstalled `systemd` deployment templates and `/opt/fpga-nexus` layout |

## Step Completion & Preparation Records

- [NEW_ARCH_IMPLEMENTATION_PREP_REPORT.md](NEW_ARCH_IMPLEMENTATION_PREP_REPORT.md) — Architecture transition prep
- [SSH_RETIREMENT_APPROVAL_REPORT.md](SSH_RETIREMENT_APPROVAL_REPORT.md) — Dependency review before retiring SSH
- [STEP_D_COMPLETION_REPORT.md](STEP_D_COMPLETION_REPORT.md) — Removal of legacy SSH components
- [STEP_E_IMPLEMENTATION_PLAN.md](STEP_E_IMPLEMENTATION_PLAN.md) — Gateway production hardening plan
- [STEP_E1_E2_COMPLETION_REPORT.md](STEP_E1_E2_COMPLETION_REPORT.md) — Runtime config, token files, retention, and `usb_path` inventory
- [STEP_E3_TLS_PREPARATION_REPORT.md](STEP_E3_TLS_PREPARATION_REPORT.md) — TLS validation and CSR preparation
- [STEP_E3B_TLS_HARDENING_REPORT.md](STEP_E3B_TLS_HARDENING_REPORT.md) — Pre-bind `SSLContext`, `SIGHUP` reload, and client TLS checks

## Architecture Transition Package

- [`FPGA_NEXUS_NEW_ARCHITECTURE/`](../FPGA_NEXUS_NEW_ARCHITECTURE/) — PDF documentation set, Markdown sources, and Mermaid diagrams describing the USB-JTAG architecture transition (generated prior to Step E and later UI/security updates).

## Historical & Deprecated Records

These files are kept unchanged for traceability and do not describe the active architecture:

- `milestone-reports/` — Separate milestone PDFs (M3–M15) and legacy master technical report (v2.5).
- [NETWORK_AND_SSH_ARCHITECTURE.md](NETWORK_AND_SSH_ARCHITECTURE.md) — Superseded direct-SSH architecture (retired by ADR-016 and Step D).
- [M15_HARDWARE_INTEGRATION_CHECKLIST.md](M15_HARDWARE_INTEGRATION_CHECKLIST.md) — Historical USB-Ethernet link experiment (not used by the USB-JTAG architecture).
- `FPGA_Nexus_PYNQ_Z2_Gateway_Milestone_Documentation_v2.pdf` and `FPGA_Nexus_PYNQ_Z2_Technical_Record.pdf` — Early standalone PDF snapshots.
- `mermaid-diagram.png` — Legacy unreferenced diagram image.
