---
title: README & Document Index
subtitle: Guide to the FPGA Nexus New Architecture Documentation Collection (USB-JTAG Direct Programming)
label: Document 00 · Index
doc_id: FNX-NA-00
version: 1.0
date: 2026-12-22
status: NEW ARCHITECTURE (ACTIVE)
extra: Collection=18 Numbered PDFs + Regeneration Report; Diagrams=11 PNG + 11 Mermaid (.mmd); Legacy Docs=Preserved Untouched in docs/; Python=/usr/bin/python3 (3.12.3)
summary: Welcome to the FPGA Nexus New Architecture documentation set. The previous PYNQ Linux, microSD, Ethernet, and direct SSH design has been superseded and preserved strictly as historical record in docs/. This collection explains the simplified Host PC -> Website -> Ubuntu Gateway PC -> USB-JTAG -> PYNQ-Z2 architecture using simple storytelling, accurate engineering facts, diagrams, commands, and honest status tracking.
highlights: PDFs Generated|00–17 + Report|COMPLETE; PYNQ Linux / SSH|Deprecated|BLOCKED; Prog Interface|USB-JTAG (Ch A)|PASS; Host Builds Only|Mandatory Rule|PASS
---

# Welcome to FPGA Nexus (New Architecture)

Imagine you are an engineering student sitting in Mumbai who just wrote a Verilog LED blinker on your laptop. You want to see it run on a real Xilinx PYNQ-Z2 FPGA board — except the board is sitting on a laboratory desk at IIT Dharwad.

With **FPGA Nexus**, you build your `.bit` bitstream file on your own laptop, open the FPGA Nexus website, reserve the PYNQ-Z2, and click upload. The website forwards the `.bit` file to an Ubuntu gateway PC beside the board. The gateway verifies the file, locks the board exclusively for your job, and programs the FPGA over its **USB-JTAG** cable using `openFPGALoader`. Seconds later, the website tells you whether programming succeeded — **with zero SD card, zero PYNQ Linux, zero board Ethernet, and zero SSH needed**.

> **IMPORTANT:** Why this separate folder exists | All earlier milestone PDFs (M3–M15a) and historical reports inside `docs/` remain untouched and preserved. Read those only as historical record of earlier experiments (especially the deprecated PYNQ Linux/SSH path). Use `FPGA_NEXUS_MAIN_ARCHITECTURE/` as the active technical reference going forward.

# Complete Document Index

| File | Title | Audience / Focus |
|---|---|---|
| `00_README_AND_DOCUMENT_INDEX.pdf` | README & Document Index | Start here: reading paths, directory layout, conventions |
| `01_NEW_ARCHITECTURE_OVERVIEW.pdf` | New Architecture Overview | Full Mumbai-to-IIT-Dharwad story, invariants, deprecated items |
| `02_SYSTEM_ARCHITECTURE_AND_DATA_FLOW.pdf` | System Architecture & Data Flow | End-to-end 8-step lifecycle, control vs. binary data planes |
| `03_HARDWARE_ARCHITECTURE_AND_CONNECTIVITY.pdf` | Hardware Architecture & Connectivity | HP 280 Pro G4, PYNQ-Z2, FT2232H, and PROG/UART vs. JTAG proof |
| `04_GATEWAY_PC_CONFIGURATION.pdf` | Gateway PC Configuration | Ubuntu 24.04.5, udev rules, Python split, `openFPGALoader` |
| `05_OPEN_SOURCE_SOFTWARE_STACK.pdf` | Open-Source Software Stack | Verified actual tool versions (Yosys 0.71, nextpnr, fpga-as, etc.) |
| `06_WEBSITE_TO_GATEWAY_COMMUNICATION.pdf` | Website-to-Gateway Communication | HTTPS REST APIs, outbound WSS, binary `.bit` transfer, JSON schemas |
| `07_FPGA_PROGRAMMING_WORKFLOW.pdf` | FPGA Programming Workflow | Bitstream internals, SHA-256 check, `openFPGALoader`, SRAM status |
| `08_GATEWAY_AGENT_DESIGN.pdf` | Gateway Agent Design | `agent.py`, `BoardManager`, `JobManager`, `FPGAProgrammer`, code |
| `09_BOARD_RESERVATION_AND_JOB_MANAGEMENT.pdf` | Board Reservation & Job Management | Multi-user locking, FIFO queues, TTL expiry, 6-axis states |
| `10_SECURITY_AND_ACCESS_CONTROL.pdf` | Security & Access Control | scrypt, SHA-256 tokens, SQLi PRAGMAs, CSP, rate limits, `shell=False` |
| `11_TESTING_AND_VERIFICATION_STRATEGY.pdf` | Testing & Verification Strategy | Unit, integration, HW, failure, multi-user test matrix |
| `12_COMPLETE_MILESTONE_EXPLANATION.pdf` | Complete Milestone Explanation | All 8 new-arch milestones (M1–M8) with 18 subsections each |
| `13_OLD_VS_NEW_ARCHITECTURE_COMPARISON.pdf` | Old vs. New Architecture Comparison | 14-dimension side-by-side table, trade-offs, deprecation list |
| `14_PROJECT_IMPLEMENTATION_ROADMAP.pdf` | Project Implementation Roadmap | Honest 5-category status matrix & milestone dependency DAG |
| `15_TECHNICAL_GLOSSARY.pdf` | Technical Glossary & Complete WH Q&A | Plain-English terms, WH questions, viva/evaluator Q&A |
| `16_POSSIBLE_FAILURES_AND_TROUBLESHOOTING.pdf` | Failures & Troubleshooting Guide | Symptoms, root causes, diagnostic commands, recovery steps |
| `17_MASTER_PROJECT_DOCUMENTATION.pdf` | Master Project Documentation | Single consolidated reference handbook (M1–M8 + architecture) |
| `DOCUMENTATION_REGENERATION_REPORT.pdf` | Documentation Regeneration Report | Audit of created/preserved files, corrections, open verifications |

# Reading Paths

- **New student or beginner:** Read `01` → `03` → `15` → `02` → `07`.
- **Evaluator / project guide:** Read `01` → `13` → `12` → `14` → `DOCUMENTATION_REGENERATION_REPORT.pdf`.
- **Developer extending the codebase:** Read `04` → `05` → `06` → `08` → `09` → `10` → `11`.
- **Lab operator debugging hardware:** Read `03` → `04` → `07` → `16`.

# Status Labels Used Across This Collection

| Status | Meaning |
|---|---|
| COMPLETED AND VERIFIED | Physically tested or automated-tested with real preserved evidence in this repo. |
| PARTIALLY COMPLETED | Core implementation works locally; multi-machine or live hardware validation pending. |
| REQUIRES MODIFICATION | Existing code works, but still carries legacy SSH/terminal code needing cleanup. |
| NOT STARTED | Planned for the new architecture; not yet implemented or executed. |
| DEPRECATED | Belongs to the discarded PYNQ Linux / SD card / Ethernet / SSH architecture. |

# Directory Layout

```text:FPGA_NEXUS_MAIN_ARCHITECTURE layout
FPGA_NEXUS_MAIN_ARCHITECTURE/
  00_README_AND_DOCUMENT_INDEX.pdf ... 17_MASTER_PROJECT_DOCUMENTATION.pdf
  DOCUMENTATION_REGENERATION_REPORT.pdf
  diagrams/       # 11 high-DPI PNG renders + 11 editable Mermaid (.mmd) files
  source_files/   # Editable Markdown sources + build_all_pdfs.py + generate_diagrams.py
```

To rebuild every PDF after editing any Markdown file inside `source_files/`, run:

```terminal:Rebuild all PDFs
/usr/bin/python3 FPGA_NEXUS_MAIN_ARCHITECTURE/source_files/build_all_pdfs.py
```
