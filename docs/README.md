# Documentation Index

Active technical documentation for the FPGA Nexus platform (current reference commit: `468f8afa3a0ea02e928ee8c27f784dfa93c264ff`). Retired SSH, USB-Ethernet, M3–M15 snapshots, and the superseded PYNQ-only duplicate HTML (`architecture-block-diagram.html`) have been removed. Historical assets under `architecture-audio/` and `FPGA_NEXUS_MAIN_ARCHITECTURE/` are **preserved intact**.

## Canonical Architecture & Block Diagrams

| Document | Purpose |
|---|---|
| [../README.md](../README.md) | Top-level overview, current Mermaid Architecture Overview diagram, supported hardware, setup, and status |
| [ARCHITECTURE_BLOCK_DIAGRAM.md](ARCHITECTURE_BLOCK_DIAGRAM.md) | **Current canonical** detailed system block diagram, M24 P2.1 job/ACK/reconciliation sequence, DB/storage layout, and component table |
| [architecture-block-diagram-multiboard.html](architecture-block-diagram-multiboard.html) | **Current canonical** interactive 8-layer HTML block diagram (PYNQ-Z2, ECP5, Shrike-lite, iCE40UP5K-MDP, DE10 placeholder, M22–M24 P2.1) |
| [bitstream-journey-animation.html](bitstream-journey-animation.html) | Offline HTML animation showing a bitstream moving top to bottom (PYNQ-Z2, Lattice ECP5, Shrike-lite; pre-M18) |

## Milestone Reports & Design Specs (M16–M24)

| Document | Purpose |
|---|---|
| [M16_LATTICE_ECP5_VERSA_REPORT.md](M16_LATTICE_ECP5_VERSA_REPORT.md) / [PDF](FPGA_Nexus_M16_Lattice_ECP5_Versa_Report.pdf) | M16: isolated ECP5 toolchain, `0403:6010` matching, factory `J50` `ispClock`, and 4-board checks |
| [M18_LATTICE_ICE40UP5K_MDP_REPORT.md](M18_LATTICE_ICE40UP5K_MDP_REPORT.md) / [PDF](FPGA_Nexus_M18_Lattice_iCE40UP5K_MDP_Report.pdf) | M18: Lattice iCE40UP5K-MDP-EVN Rev D bring-up, `iceprog -S` adapter, and U3/U1 validation |
| [M19_4_MDP_JUMPER_CONFIGURATION_AUDIT.md](M19_4_MDP_JUMPER_CONFIGURATION_AUDIT.md) | M19.4: three-board MDP jumper audit, SW5 orientation (`LEFT=OFF`, `RIGHT=ON`), and U37 boot target |
| [M21_MDP_BROWSER_PROGRAMMING_REPORT.md](M21_MDP_BROWSER_PROGRAMMING_REPORT.md) | M21: browser-dispatched MDP-02 / MDP-03 programming and disabled MDP-01 verification |
| [M22_USB_HARDWARE_IDENTITY_REPORT.md](M22_USB_HARDWARE_IDENTITY_REPORT.md) | M22: persistent FTDI EEPROM serials (`MDP01SPI`, `MDP02RGB`, `MDP03DSP`) & port-independent detection |
| [M22_EEPROM_RECOVERY_AND_PROGRAMMING_PLAN.md](M22_EEPROM_RECOVERY_AND_PROGRAMMING_PLAN.md) | M22: 93LC56 EEPROM backups, writer hardening, and recovery notes |
| [M22_PROGRESS_LOG.md](M22_PROGRESS_LOG.md) / [M22_TEST_EVIDENCE.md](M22_TEST_EVIDENCE.md) | M22: execution log, 3×3 USB port-swap evidence, and verification records |
| [M23_MDP01_SPI_FLASH_HARDWARE_REPORT.md](M23_MDP01_SPI_FLASH_HARDWARE_REPORT.md) | M23: manual MDP-01 `U37` M25P80 SPI Flash test, full 1 MiB readback, and cold-boot persistence |
| [M23_ICE40_SPI_FLASH_ADAPTER_DESIGN.md](M23_ICE40_SPI_FLASH_ADAPTER_DESIGN.md) | M23: proposed (unimplemented) `Ice40SpiFlashAdapter` design |
| [M24_UNIVERSAL_BOARD_CLEANUP_ARCHITECTURE.md](M24_UNIVERSAL_BOARD_CLEANUP_ARCHITECTURE.md) | M24: platform-wide automatic board cleanup policy & golden baseline rules |
| [M24_PHASE2_CLEANUP_LIFECYCLE_PLAN.md](M24_PHASE2_CLEANUP_LIFECYCLE_PLAN.md) | M24 Phase 2: finalized lifecycle plan (P2.1 `468f8af`, P2.2 `7509ccd`, P2.3a `59ce6ca` committed; P2.3b uncommitted pending review) |
| [M24_P23A_STARTUP_RECOVERY.md](M24_P23A_STARTUP_RECOVERY.md) | M24 P2.3a: central server startup recovery, `503 startup_reconciling` gate, Option B `recovery_blocked`, and F1–F10 hardening (`59ce6ca`) |
| [M24_P23B_CONTINUITY_MIRROR.md](M24_P23B_CONTINUITY_MIRROR.md) | M24 P2.3b: gateway durable continuity mirror, passive recovery, dirty-before-mutate, protocol-v2 5-check reconciliation (`f48106c`) |
| [M25_MILESTONE_REPORT.md](M25_MILESTONE_REPORT.md) | M25: recovery hardening (Findings A–E, G, OpenSSL 3.5 TLS fixture), Workflow A/B governance, Admin recovery APIs, UI, and DE10 software integration |
| [DE10_STANDARD_INTEGRATION.md](DE10_STANDARD_INTEGRATION.md) | Terasic DE10-Standard software integration, verified Cyclone V / USB-Blaster II facts, 4-board addressing, and first-test connections (HW pending) |
| [M25_HARDWARE_VALIDATION_RUNBOOK.md](M25_HARDWARE_VALIDATION_RUNBOOK.md) | M25.5: pre-hardware validation checklists, live-DB backup/rollback, golden artifact gates, and sign-off sheet for all 5 board families |

## Guides, Security & Operations

| Document | Purpose |
|---|---|
| [FPGA_NEXUS_MULTIBOARD_SIMPLE_GUIDE.md](FPGA_NEXUS_MULTIBOARD_SIMPLE_GUIDE.md) / [PDF](FPGA_Nexus_MultiBoard_Simple_Guide.pdf) | Plain-English multi-board guide, viva Q&A, and glossary (pre-M18) |
| [FPGA_Nexus_Complete_Layer_and_Component_Guide.pdf](FPGA_Nexus_Complete_Layer_and_Component_Guide.pdf) | Earlier PYNQ-only layer and component guide PDF |
| [PROJECT_STATUS.md](PROJECT_STATUS.md) | Earlier implementation status snapshot (pre-M18) |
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
- `tools/`: PyCairo/PangoCairo PDF generators (`generate_component_guide_pdf.py`, `generate_m16_report_pdf.py`, `generate_multiboard_simple_guide_pdf.py`)

## Historical Archives (Preserved — Superseded)

- [`FPGA_NEXUS_MAIN_ARCHITECTURE/`](../FPGA_NEXUS_MAIN_ARCHITECTURE/): Dec 22, 2026 PYNQ-only USB-JTAG transition PDFs, Markdown, and Mermaid files (written before Step E and M16–M24; kept intact for audit history only).
- `architecture-audio/`: 31 historical MP3 narration clips from the earlier PYNQ-only diagram (preserved intact).
