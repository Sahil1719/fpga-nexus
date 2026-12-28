# Documentation Index

Active technical docs sit at the top; older milestone records are kept below for reference.

## Active Documentation

| Document | Purpose |
|---|---|
| [FPGA_NEXUS_MULTIBOARD_SIMPLE_GUIDE.md](FPGA_NEXUS_MULTIBOARD_SIMPLE_GUIDE.md) / [PDF](FPGA_Nexus_MultiBoard_Simple_Guide.pdf) | Plain-English guide to the multi-board setup, 3 board families, launcher, safety checks, viva Q&A, and glossary |
| [architecture-block-diagram-multiboard.html](architecture-block-diagram-multiboard.html) | Interactive multi-board 8-layer block diagram (37 blocks, 52 links, 5 tabs) |
| [bitstream-journey-animation.html](bitstream-journey-animation.html) | Offline HTML animation showing a bitstream moving top to bottom for PYNQ-Z2, Lattice ECP5, and Shrike-lite |
| [M16_LATTICE_ECP5_VERSA_REPORT.md](M16_LATTICE_ECP5_VERSA_REPORT.md) / [PDF](FPGA_Nexus_M16_Lattice_ECP5_Versa_Report.pdf) | M16 report: isolated ECP5 toolchain, `0403:6010` matching, factory `J50` `ispClock` fix, and 4-board checks |
| [FPGA_Nexus_Complete_Layer_and_Component_Guide.pdf](FPGA_Nexus_Complete_Layer_and_Component_Guide.pdf) | Earlier PYNQ-only layer and component guide PDF |
| [PROJECT_STATUS.md](PROJECT_STATUS.md) | Implementation status snapshot, verified hardware state, and pending work |
| [ARCHITECTURE_BLOCK_DIAGRAM.md](ARCHITECTURE_BLOCK_DIAGRAM.md) | Earlier PYNQ-only block diagram, sequence, DB/storage layout, and component table |
| [architecture-block-diagram.html](architecture-block-diagram.html) | Earlier interactive HTML diagram with bundled MP3 narration (`architecture-audio/`) |
| [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md) | Architecture Decision Records (ADR-001 through ADR-020) |
| [PORTAL_SEPARATION_REPORT.md](PORTAL_SEPARATION_REPORT.md) | Separated User and Admin portals, additive migrations, and RBAC endpoints |
| [UI_UX_REDESIGN_REPORT.md](UI_UX_REDESIGN_REPORT.md) | Arctic White UI updates, persistent submission status, cache busting, and bitstream library UI |
| [SECURITY_AUDIT_REPORT.md](SECURITY_AUDIT_REPORT.md) | Security audit findings, backdoor review, and production notes |
| [SECURITY_REMEDIATION_REPORT.md](SECURITY_REMEDIATION_REPORT.md) | Code-level security fixes applied per finding ID |
| [SECURITY_TEST_RESULTS.md](SECURITY_TEST_RESULTS.md) | Earlier 127-test breakdown and post-restart HTTPS checks |
| [PRODUCTION_TLS_CA_PLAN.md](PRODUCTION_TLS_CA_PLAN.md) | Planned institutional CA / offline Private Root CA TLS setup |
| [../deploy/systemd/README.md](../deploy/systemd/README.md) | Uninstalled `systemd` templates and `/opt/fpga-nexus` layout |

## Step Completion and Prep Records

- [NEW_ARCH_IMPLEMENTATION_PREP_REPORT.md](NEW_ARCH_IMPLEMENTATION_PREP_REPORT.md): architecture transition prep
- [SSH_RETIREMENT_APPROVAL_REPORT.md](SSH_RETIREMENT_APPROVAL_REPORT.md): dependency review before retiring SSH
- [STEP_D_COMPLETION_REPORT.md](STEP_D_COMPLETION_REPORT.md): removal of legacy SSH components
- [STEP_E_IMPLEMENTATION_PLAN.md](STEP_E_IMPLEMENTATION_PLAN.md): gateway production hardening plan
- [STEP_E1_E2_COMPLETION_REPORT.md](STEP_E1_E2_COMPLETION_REPORT.md): runtime config, token files, retention, and `usb_path` inventory
- [STEP_E3_TLS_PREPARATION_REPORT.md](STEP_E3_TLS_PREPARATION_REPORT.md): TLS validation and CSR prep
- [STEP_E3B_TLS_HARDENING_REPORT.md](STEP_E3B_TLS_HARDENING_REPORT.md): pre-bind `SSLContext`, `SIGHUP` reload, and client TLS checks

## Reference Bitstreams and PDF Generators

- [versa_countdown.bit](versa_countdown.bit): verified Lattice ECP5-5G Versa 10-to-0 countdown + 8-LED chase bitstream (`1,032,328 B`)
- `tools/`: PyCairo/PangoCairo PDF generators (`generate_component_guide_pdf.py`, `generate_m16_report_pdf.py`, `generate_multiboard_simple_guide_pdf.py`, plus earlier milestone generators)

## Architecture Transition Package

- [`FPGA_NEXUS_NEW_ARCHITECTURE/`](../FPGA_NEXUS_NEW_ARCHITECTURE/): PDFs, Markdown, and Mermaid diagrams from the USB-JTAG transition (written before Step E, M16, M17, and later UI/security work).

## Historical and Deprecated Records

Kept unchanged for traceability; these do not describe the active setup:

- `milestone-reports/`: milestone PDFs (M3 to M15) and legacy master report (v2.5).
- [NETWORK_AND_SSH_ARCHITECTURE.md](NETWORK_AND_SSH_ARCHITECTURE.md): retired direct-SSH architecture (ADR-016 and Step D).
- [M15_HARDWARE_INTEGRATION_CHECKLIST.md](M15_HARDWARE_INTEGRATION_CHECKLIST.md): old USB-Ethernet link experiment.
- `FPGA_Nexus_PYNQ_Z2_Gateway_Milestone_Documentation_v2.pdf` and `FPGA_Nexus_PYNQ_Z2_Technical_Record.pdf`: early standalone PDFs.
- `mermaid-diagram.png`: legacy unreferenced diagram image.
