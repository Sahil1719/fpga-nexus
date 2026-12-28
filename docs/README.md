# Documentation Index

This directory contains active technical documentation alongside preserved historical milestone records. Use the active section below as the source of truth for the current multi-board USB-JTAG / USB-CDC architecture.

## Active Documentation

| Document | Purpose |
|---|---|
| [FPGA_NEXUS_MULTIBOARD_SIMPLE_GUIDE.md](FPGA_NEXUS_MULTIBOARD_SIMPLE_GUIDE.md) / [PDF](FPGA_Nexus_MultiBoard_Simple_Guide.pdf) | Plain-English guide to the multi-board platform, 3 board families, launcher, safety rules, viva Q&A, and glossary |
| [architecture-block-diagram-multiboard.html](architecture-block-diagram-multiboard.html) | Interactive multi-board 8-layer block diagram (37 blocks, 52 connections, 5 tabs, guided tour) |
| [bitstream-journey-animation.html](bitstream-journey-animation.html) | Self-contained HTML animation showing top-to-bottom bitstream travel for PYNQ-Z2, Lattice ECP5 & Shrike-lite |
| [M16_LATTICE_ECP5_VERSA_REPORT.md](M16_LATTICE_ECP5_VERSA_REPORT.md) / [PDF](FPGA_Nexus_M16_Lattice_ECP5_Versa_Report.pdf) | Milestone M16 report: isolated ECP5 toolchain, `0403:6010` disambiguation, factory `J50` `ispClock` fix & 4-board verification |
| [FPGA_Nexus_Complete_Layer_and_Component_Guide.pdf](FPGA_Nexus_Complete_Layer_and_Component_Guide.pdf) | Earlier PYNQ-only complete layer and component guide PDF |
| [PROJECT_STATUS.md](PROJECT_STATUS.md) | Implementation status snapshot, verified hardware state, and pending work |
| [ARCHITECTURE_BLOCK_DIAGRAM.md](ARCHITECTURE_BLOCK_DIAGRAM.md) | Earlier PYNQ-only block diagram, sequence, DB/storage layout, and component table |
| [architecture-block-diagram.html](architecture-block-diagram.html) | Earlier interactive offline HTML diagram with bundled MP3 narration (`architecture-audio/`) |
| [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md) | Architecture Decision Records (ADR-001 through ADR-020) |
| [PORTAL_SEPARATION_REPORT.md](PORTAL_SEPARATION_REPORT.md) | Separated User Portal and Admin Portal design, additive migrations, and RBAC endpoints |
| [UI_UX_REDESIGN_REPORT.md](UI_UX_REDESIGN_REPORT.md) | Arctic White UI refinements, persistent submission status, cache busting, and bitstream library UI |
| [SECURITY_AUDIT_REPORT.md](SECURITY_AUDIT_REPORT.md) | Security audit findings, backdoor review, and production recommendations |
| [SECURITY_REMEDIATION_REPORT.md](SECURITY_REMEDIATION_REPORT.md) | Summary of code-level security fixes applied per finding ID |
| [SECURITY_TEST_RESULTS.md](SECURITY_TEST_RESULTS.md) | Earlier 127-test verification breakdown and post-restart HTTPS checks |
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

## Reference Bitstreams & PDF Generators

- [versa_countdown.bit](versa_countdown.bit) — Verified Lattice ECP5-5G Versa `10 -> 0` countdown + 8-LED chase bitstream (`1,032,328 B`)
- `tools/` — PyCairo/PangoCairo PDF generator scripts (`generate_component_guide_pdf.py`, `generate_m16_report_pdf.py`, `generate_multiboard_simple_guide_pdf.py`, plus earlier milestone generators)

## Architecture Transition Package

- [`FPGA_NEXUS_NEW_ARCHITECTURE/`](../FPGA_NEXUS_NEW_ARCHITECTURE/) — PDF documentation set, Markdown sources, and Mermaid diagrams describing the USB-JTAG architecture transition (generated prior to Step E, M16, M17, and later UI/security updates).

## Historical & Deprecated Records

These files are kept unchanged for traceability and do not describe the active architecture:

- `milestone-reports/` — Separate milestone PDFs (M3–M15) and legacy master technical report (v2.5).
- [NETWORK_AND_SSH_ARCHITECTURE.md](NETWORK_AND_SSH_ARCHITECTURE.md) — Superseded direct-SSH architecture (retired by ADR-016 and Step D).
- [M15_HARDWARE_INTEGRATION_CHECKLIST.md](M15_HARDWARE_INTEGRATION_CHECKLIST.md) — Historical USB-Ethernet link experiment (not used by the active architecture).
- `FPGA_Nexus_PYNQ_Z2_Gateway_Milestone_Documentation_v2.pdf` and `FPGA_Nexus_PYNQ_Z2_Technical_Record.pdf` — Early standalone PDF snapshots.
- `mermaid-diagram.png` — Legacy unreferenced diagram image.
