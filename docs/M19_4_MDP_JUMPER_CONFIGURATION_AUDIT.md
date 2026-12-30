# M19.4 Engineering Audit: Lattice iCE40UP5K-MDP-EVN Rev D Three-Board Jumper Configuration

**Date:** 2026-12-30  
**Repository:** `/home/sahiln/fpga-nexus`  
**Board Family:** `lattice_ice40up5k_mdp` (Pactron `305-PD-17-0802` / Lattice `iCE40UP5K-MDP-EVN REV D`, code `4118 003`)  
**Audit Type:** Initial read-only documentation and electrical verification (subsequently updated by the M19.4 Follow-Up Addendum and M19.6 documentation cleanup; zero hardware, DB, `slots.json`, service, or Git mutations).  
**SPI Flash Safety:** `mdp_spi_flash` remains discovery-only and programming-disabled (`programming_enabled=False`).

---

## Executive Summary *(Initial M19.4 Audit Snapshot — Updated by Follow-Up Addendum Below)*

| Board Slot | Intended Role | Initial Audit Verdict | Critical Findings |
|---|---|---|---|
| **MDP-01** | SPI Flash (`mdp_spi_flash`, `U37 Micron M25P80`, 8 Mb) | **PARTIAL / DISCREPANCIES** *(Follow-Up: operator selected `U3` boot target; still disabled)* | `J19` vertical + `J28=1-2` + `J23=2-3` + `SW2=ON` + `SW9=all OFF` are correct for `U37` access, **but** `J17/J25/J26/J27` were observed at `1-2` (all 4 FPGAs leave reset together) and `SW5=(OFF,OFF)` selects **`U1` (Display)** rather than **`U3`**. Keep discovery-only. |
| **MDP-02** | `U3` RGB + Discrete LEDs (`mdp_u3_rgb_led`) | **INCORRECT AS OBSERVED** *(Follow-Up: operator-reported corrected; **unverified**)* | **`SW5=(OFF,OFF)` selects `U1` (Display), NOT `U3`!** (`SW5` is rotated **90°**: `LEFT=OFF`, `RIGHT=ON`, so the operator's *"downward = OFF"* assumption does **not** apply to `SW5`.) `J26` `1-2` **and** `3-4` simultaneously shorted is **electrically safe** (`1-2` resets `U3`; `3-4` powers `D13` RGB anode). `J17/J25/J27=1-2` leave `U1`/`U2`/`U4` out of reset, risking shared-net contention. |
| **MDP-03** | `U1` Display / MIPI DSI (`mdp_u1_display`) | **HISTORICALLY VERIFIED (physical `SW5` & USB-port check pending)** | Reported jumper layout matches Schematic Sheets 2–6 & 13, UG Table 7.1/7.2 (disregarding UG Table 7.2's swapped label typo), UG Figure 7.1, and the historical M18 `U1` `LH154Q01` `HELLO WORLD` test. Physical `SW5` **LEFT (`OFF`)** orientation and current USB-port-to-slot correlation have **not** yet been re-inspected on this unit. |

> **Important Coexistence & Power Note:** All three boards are electrically isolated PCBs and can run simultaneously on separate USB ports with zero cross-board bus interference. Because each FT2232H enumerates at `500 mA` max (`1.5 A` total), use a powered USB hub if brownouts occur.

---

## Phase 1: Source Verification

### 1.1 Primary Sources Inspected Directly

| Source File | Revision / Version | Pages / Sheets Inspected | Relevant Content |
|---|---|---|---|
| [FPGA-EB-02007_MDP_User_Guide.pdf](file:///home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_docs/FPGA-EB-02007_MDP_User_Guide.pdf) | `FPGA-EB-02007-1.2` (2017–2018) | pp. 14–20 (§7, §8, §10), Appendix A pp. 22–25, 27, 33–34 | §7.1 jumpers/switches, Table 7.1, Fig 7.1 (p. 15), Table 7.2 (p. 16), §7.2–§7.3 CRAM vs Flash, §10 Rev C/D history, Rev D schematics (14 sheets, Nov 2–3, 2017). |
| [iCE40UP5K_MDP_Schematic.pdf](file:///home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/mdp_docs/iCE40UP5K_MDP_Schematic.pdf) | Rev C (Aug 26, 2016) | Sheet 4 (p. 4), Sheet 7 (p. 7), Sheet 14 (p. 14) + full refdes index (pp. 1–14) | Cross-check vs Rev D Appendix A; Rev C `R154`/`R155` (`0Ω`) vs Rev D (`DNI`); `J26` pin 6 `VCC3V3_PMOD` (`100 mA track`); `U11`/`U13`/`J2` display circuitry; `U15 BQ24232` charger & `D8` `USB5V`. |
| [M18_HARDWARE_INSPECTION_REPORT.md](file:///home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/pre_m18_checkpoint/M18_HARDWARE_INSPECTION_REPORT.md) | M18 Pre-Phase-D | Full file (lines 1–34) | Initial `REV D` (`4118 003`) photo audit before any jumper change. |
| [M18_LATTICE_ICE40UP5K_MDP_REPORT.md](file:///home/sahiln/fpga-nexus/docs/M18_LATTICE_ICE40UP5K_MDP_REPORT.md) | M18 Milestone | Full file (lines 1–136) | Verified `U3` `D7`/`D2` blink, `U3` `D13` SOS (with `J26=3-4`), `U1` `LH154Q01` `HELLO WORLD`. |
| [common/mdp_configs.py](file:///home/sahiln/fpga-nexus/common/mdp_configs.py) | M19.1 baseline (lines 1–111) *(Superseded in follow-up: 139 lines)* | Full file at audit time | `MDP_CONFIG_PROFILES` (`mdp_spi_flash`, `mdp_u3_rgb_led`, `mdp_u1_display`). |
| PCB photograph & crops | Operator photo (`uploaded_media_1798524362104.jpg`) | [sw5_real.png](file:///home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/m19_4_crops/sw5_real.png), [sw9_crop.png](file:///home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/m19_4_crops/sw9_crop.png), [j19_crop.png](file:///home/sahiln/.gemini/antigravity-cli/brain/5c0d6fde-b35e-4067-9079-d25b321cdcee/scratch/m19_4_crops/j19_crop.png) | Silkscreen proof for `SW5`, `SW9`, `J19`, `SW2`. |

### 1.2 Rev C vs. Rev D Differences Observed Directly

UG §10 (p. 20) states *"Rev C and Rev D schematics are identical"* aside from converting the two Rev C fly-wires (`U9-38` → `J33-1`, `U9-39` → `J33-3`) into PCB traces. Direct comparison of `UG Appendix A` (Rev D, 14 sheets) against `iCE40UP5K_MDP_Schematic.pdf` (Rev C, 15 sheets) confirms the functional pinouts of `J17/J19/J23/J25/J26/J27/J28/SW2/SW5/SW9` match, with minor BOM/note updates already noted in UG Fig A.1 (p. 22):
- `J25` gained pins `7–8` (`PDM_SD_mic1_mic2_onboard`) in Rev C/D.
- `U41`/`U42` changed to `DG409LDQ-T1-E3` powered from `VSUPPLY` (`ENABLE` tied high via `R224 0Ω`, `R223 DNI`).
- `D2` (`LED2`) changed from Red to Green.
- On `U3` (Sheet 4, Fig A.4 p. 25), Rev D marks `R154`/`R155` (`proc_cs_C`, `proc_intr_C`) as `DNI` (Rev C showed `0Ω`), while `R152`/`R153` (`UART_TX_C`, `UART_RX_C`) remain `0Ω` populated. `R205`/`R206` (`0Ω`) are populated and `R207`/`R208` are `DNI` (`GLED`→`A5`, `RLED`→`B5`, `BLED`→`C5`).

### 1.3 Verified Lattice & Internal Documentation Errors (Do Not Silently Ignore)

| Document & Location | Printed Text / Graphic | Actual Verified Truth (Proof) | Classification |
|---|---|---|---|
| **UG `FPGA-EB-02007-1.2`, p. 19, bullet 1** | *"Board jumpers on J19: Vertical for CRAM programming and horizontal for SPI Flash programming."* | **Backwards.** Vertical (`\|\|`) = `PROG FLASH` (`1–3`, `2–4`); Horizontal (`==`) = `PROG iCE` / CRAM (`1–2`, `3–4`). Proven by PCB silkscreen (`j19_crop.png`), UG §7.1 (p. 14), Fig 7.1 (p. 15), §7.2 (p. 17), §7.3 (p. 18), and live M18 CRAM runs. | `CONFLICTING` (UG typo) |
| **Schematic Sheet 6 / UG Fig A.6, p. 27 (`J19` graphic)** | Draws `==` next to *"For programming Flash - Shunt 1,3 and 2,4 (default)"* and `\|\|` next to *"For programming iCE - Shunt 3,4 and 1,2"*. | **Graphical bars rotated 90°.** The pin-pair text (`1,3 & 2,4` = Flash; `3,4 & 1,2` = iCE) is **correct** and matches PCB silkscreen (`\|\| PROG FLASH`, `== PROG iCE`). | `CONFLICTING` (schematic graphic typo) |
| **UG Table 7.2, p. 16 ("Section" column)** | Labels `U1` as `Camera` and `U4` as `Display`. | **Swapped labels.** `U1` = **Display** (`Sheet 2 / Fig A.2`), `U4` = **Camera** (`Sheet 5 / Fig A.5`). Confirmed by UG Fig A.1 (p. 22), Table 7.1 (p. 14), Fig 7.1 (p. 15), and M18 `U1` LCD `HELLO WORLD`. | `CONFLICTING` (UG typo) |
| **UG Fig 7.1, p. 15** | Uses `"UI"` instead of `"U1"`, duplicates the `J17` callout, and shows a red callout `"J28 – Short pins 1-2 to program SPI Flash"` on a diagram demonstrating direct `U1` CRAM programming. | `J28` must remain **open** for direct CRAM (§7.1 p. 14, §7.2 p. 17); `J28: 1–2` is strictly for SPI Flash. | `CONFLICTING` (ambiguous annotation) |
| **`M18_HARDWARE_INSPECTION_REPORT.md`, line 15** | *"SW5-2 (top) ON, SW5-1 (bottom) OFF"* | In `sw5_real.png` (vertical board orientation, USB on left), **`1` is top-left and `2` is bottom-left** (text rotated 90° CW; `ON` is on the right). `SW5-2=ON` (right) and `SW5-1=OFF` (left) remain accurate. | `CONFLICTING` (internal wording note) |

---

## Phase 2: Electrical Analysis

### 2.1 Switch Orientation Verification (Operator *"Downward = OFF"* Assumption)

| Switch | Physical Mounting | PCB Silkscreen & Schematic | `ON` Position | `OFF` Position | Operator *"Downward = OFF"* Valid? |
|---|---|---|---|---|---|
| **`SW2`** (Power) | Vertical slide switch (above USB `J5`, left edge) | Silkscreen shows `ON` above `OFF` vertically (`UG Fig 7.1` p. 15, operator photo). Schematic Sheet 12 / Fig A.12 (p. 33): SPDT — pin 2 = `LDO_CE_VDC` (`C33 0.1 µF`), pin 1 = `VSUPPLY` via `R145 1 kΩ`, pin 3 = `GND`. | **UP** (connects `LDO_CE_VDC` → `VSUPPLY` via `R145`) | **DOWN** (ties `LDO_CE_VDC` → `GND`) | **YES** (verified by `D9` `VCC3V3` LED & display power) |
| **`SW5`** (`Demo Select`) | **HORIZONTAL 2-pos DIP switch (rotated 90°!)** | `sw5_real.png` + `UG Fig 7.1` p. 15: **`1` (top) and `2` (bottom)** are printed on the **LEFT** (near `U30` / `R74` / `R78`); **`ON`** is printed vertically on the **RIGHT**. `UG Fig 7.1` (targeting `U1` = `OFF, OFF`) shows **both white actuators pushed LEFT**. Schematic Sheet 6 / Fig A.6 (p. 27): `SW5A` (`SW5-1`) → `demo_sel_0` (`R74 4.7 kΩ` pull-down); `SW5B` (`SW5-2`) → `demo_sel_1` (`R78 4.7 kΩ` pull-down); ON ties to `VSUPPLY`. | **RIGHT** (toward `ON` silkscreen) | **LEFT** (toward `1`/`2` and `U30` BLE antenna) | **NO — FALSE!** Left/Right, not Up/Down. Operator must re-verify `SW5` on all 3 boards! |
| **`SW9`** (BLE Isolate) | Vertical 6-pos DIP switch (below `U30`) | `sw9_crop.png` + `UG Fig 7.1` p. 15: **`ON`** printed at **TOP**, numbers **`1 2 3 4 5 6`** at **BOTTOM**. Schematic Sheet 6 / Fig A.6 (p. 27): series `SW_SPST_6` (`R45/R48/R67/R68/R75` all `DNI`). | **UP** (toward `ON`) | **DOWN** (toward `1–6`) | **YES** |

### 2.2 Complete Pin-Level Net Map

- **`J17` (`iCEA Control`, 2×5, Sheet 2 / Fig A.2 p. 23, `U1` Display, pin 1 at TOP):**
  - `1–2`: `CRSTb_A` (`U1-F3`) ↔ `CRSTb` (common/FTDI reset; releases `U1` to run or be programmed).
  - `3–4`: `SPARE_A2` ↔ `I2S_SD_mic7`.
  - `5–6`: NC.
  - `7–8`: `CDONE_A` (`U1-D3`) ↔ `CDONE` (`FT_CDONE` on `U9-24` via `R27 0Ω`).
  - `9–10`: `GND` ↔ `CRSTb_A` (holds `U1` in reset).
- **`J25` (`iCEA Control`, 2×6, Sheet 3 / Fig A.3 p. 24, `U2` Audio, pin 1 at BOTTOM):**
  - `1–2`: `CRSTb_B` (`U2-F3`) ↔ `CRSTb`.
  - `3–4`: `I2S_SD_mic1_mic2_onboard` ↔ `I2S_SD_mic1_mic2`.
  - `5–6`: `I2S_SD_mic1_mic2_card` ↔ `I2S_SD_mic1_mic2`.
  - `7–8`: `PDM_SD_mic1_mic2_onboard` ↔ `I2S_SD_mic1_mic2` (Rev C/D addition).
  - `9–10`: `CDONE_B` (`U2-D3`) ↔ `CDONE`.
  - `11–12`: `GND` ↔ `CRSTb_B` (holds `U2` in reset).
- **`J26` (`iCEA Control`, 2×5, Sheet 4 / Fig A.4 p. 25, `U3` Sensor/RGB, pin 1 at BOTTOM):**
  - `1–2`: `CRSTb_C` (`U3-F3`) ↔ `CRSTb`.
  - `3–4`: `VCC3V3HP` (`100 mA track`) ↔ `RGB_Anode` (`100 mA track`, feeds `D13` pin 1 Common Anode, Sheet 9; `R/G/B` driven by `U3` `B5/A5/C5` via `R205/R206 0Ω`, `R207/R208 DNI`).
  - `5–6`: Pin 5 = NC, Pin 6 = `VCC3V3_PMOD` (`100 mA track`, verified on Rev C Sheet 4 p. 4). Leave open.
  - `7–8`: `CDONE_C` (`U3-D3`) ↔ `CDONE` (optional FTDI `CDONE` sense; onboard green `D12` lights independently via `R69 2.2 kΩ` to `SPIVCCIO1_iCE_C`).
  - `9–10`: `GND` ↔ `CRSTb_C` (holds `U3` in reset).
- **`J27` (`iCEA Control`, 2×5, Sheet 5 / Fig A.5 p. 26, `U4` Camera, pin 1 at TOP):**
  - `1–2`: `CRSTb_D` (`U4-F3`) ↔ `CRSTb`.
  - `3–4`: `VSUPPLY` ↔ `VSUPPLY_CAM` (feeds `U44` `AP7346D-1528FS6-7` `1.5V/2.8V` camera LDO, Sheet 10).
  - `5–6`: NC.
  - `7–8`: `CDONE_D` (`U4-D3`) ↔ `CDONE`.
  - `9–10`: `GND` ↔ `CRSTb_D` (holds `U4` in reset).
- **`J19` (`A3A-04PA-2SV(71)`, 2×2, Sheet 6 / Fig A.6 p. 27):**
  - Pins: `1 = iCE_SO`, `2 = flsh_miso`, `3 = flsh_mosi`, `4 = iCE_SI`.
  - **Horizontal (`== PROG iCE`):** shunts `1–2` (`iCE_SO ↔ flsh_miso`) and `3–4` (`flsh_mosi ↔ iCE_SI`) → FT2232H slave SPI directly into selected iCE40 **volatile CRAM**.
  - **Vertical (`\|\| PROG FLASH`):** shunts `1–3` (`iCE_SO ↔ flsh_mosi` / `U37-5 SDI`) and `2–4` (`flsh_miso ↔ iCE_SI` / `U37-2 SDO`) → crosses lines so **FT2232H talks straight to `U37` (`M25P80`)** AND allows the selected iCE40 to master-boot from `U37` after `CRSTb` releases.
- **`J28` (`Common Control`, 2×5, Sheet 13 / Fig A.13 p. 34):**
  - `1–2`: `M25P80_CSn` (`U37-1 CS#`, pulled up to `VCC3V3` by `R4 10 kΩ`) ↔ `iCE_SS` (`U42 Da` & `FT_CS` `U9-19` via `R26 0Ω`).
  - `3–4`: `UART_TX ↔ UART_RX` (loopback).
  - `5–6`: `SWCLK ↔ SWDIO` (BLE SWD).
  - `7–8`: `GND ↔ CRSTb` (holds **all** linked FPGAs in reset).
  - `9–10`: `GND ↔ OSC_CLK_stndby#` (`R5 0Ω` → `U14-1 STDBY#`; pulled high by `R14 10 kΩ` → disables `27 MHz` oscillator).
- **`J23` (`Clock Source Sel`, 1×3, Sheet 13 / Fig A.13 p. 34):**
  - `1 = GND`, `2 = OSC_CLK` (shared to `U1–U4` ball `B3`, Sheets `{2,3,4,5,8,10,13}`), `3 = U14 OUT` (`ASFLMB-27.000MHZ-LC-T`).
  - `2–3` shorted = supplies `27.000 MHz` clock (**correct on all 3 boards**).
- **`SW5` (`SW_SPST_2`) & `U41`/`U42` (`DG409LDQ-T1-E3`, Sheet 6 / Fig A.6 p. 27):**
  - `U42` routes `iCE_SCK` (`Db`) + `iCE_SS` (`Da`); `U41` routes `iCE_SI` (`Db`) + `iCE_SO` (`Da`). Powered by `VSUPPLY`; `ENABLE` tied high (`R224 0Ω`, `R223 DNI`).
  - Truth table (`SW5-2, SW5-1` = `A1, A0`):
    - `OFF, OFF` (`0, 0`) → `S1` → **`U1` Display** (`_A`)
    - `OFF, ON` (`0, 1`) → `S2` → **`U2` Audio** (`_B`)
    - `ON, OFF` (`1, 0`) → `S3` → **`U3` Sensor/RGB** (`_C`)
    - `ON, ON` (`1, 1`) → `S4` → **`U4` Camera** (`_D`)
- **`SW9` (`SW_SPST_6`, Sheet 6 / Fig A.6 p. 27):**
  - Isolates `U30` (`SeeedBLE`) from `CRSTb` (`1–12`), `iCE_SS` (`2–11`), `iCE_SO` (`3–10`), `iCE_SI` (`4–9`), `iCE_SCK` (`5–8`), and `TP91–TP92` (`6–7`). Because `R45/R48/R67/R68/R75` are `DNI`, all-OFF disconnects BLE completely from SPI/reset. *(Note: `U30` `UART_RX`/`UART_TX` connect via `R40`/`R35 0Ω` and are not gated by `SW9`.)*
- **`SW2` (`PWR`, Sheet 12 / Fig A.12 p. 33):**
  - Enables `LDO_CE_VDC` → `U8` (`VCC3V3HP`), `U90` (`VCC3V3`, `VCC2V5`), `U10` (`VCC1V8`, `VCC1V2`), `U13` (`LED_3V0`, `LED_1V8` Sheet 7), and `U44` (`VCC1V5`/`VCC2V8` Sheet 10). Green `D9` confirms `VCC3V3`.
- **Shared-Net Contention Hazard (`Sheet 13 / Fig A.13 p. 34`):**
  - `LED1` (`D7` Red, `R58 470Ω`) connects via `0Ω` to **both** `SPARE_A1` (`U1-B1`, `R120`) **and** `SPARE_C1` (`U3-B1`, `R124`).
  - `LED2` (`D2` Green, `R57 470Ω`) connects via `0Ω` to **both** `SPARE_A2` (`U1-F2`, `R122`) **and** `SPARE_C2` (`U3-F2`, `R128`).
  - `PB1` (`SW6`) connects via `0Ω` to **both** `SPARE_A0` (`R121`) **and** `SPARE_C0` (`R123`).
  - `UART_TX`/`UART_RX` tie across `U1–U4` via `0Ω` series resistors (`R15/R19`, `R147/R148`, `R152/R153`, etc.).
  - Therefore, releasing multiple FPGAs from reset simultaneously (`J17=1-2` + `J25=1-2` + `J26=1-2` + `J27=1-2`) allows simultaneous execution and bus contention on shared nets.

### 2.3 Per-Board Deep-Dive Analysis

#### A. `MDP-01` (Intended SPI Flash — `mdp_spi_flash`, Discovery-Only)
- **`J19` vertical (`1–3`, `2–4`) + `J28=1-2`:** **CORRECT** for `U37` (`M25P80`) SPI Flash access. `M25P80_CSn` ties to `iCE_SS` (`FT_CS`), `flsh_mosi` drives `U37-5 SDI`, and `U37-2 SDO` drives `flsh_miso`.
- **`J17=1-2`, `J25=1-2`, `J26=1-2`, `J27=1-2` (all 4 released from reset) & `SW5=(OFF,OFF)`:**
  - During active FT2232H flash programming (`CRSTb` held low), all 4 FPGAs stay in reset, so no immediate electrical short occurs on SPI pins.
  - **Discrepancy / Risk:** Once `CRSTb` releases high (normal USB idle/boot), **all 4 FPGAs leave reset at once**, and `SW5=(OFF,OFF)` connects **`U1` (Display)** to `U37` (booting whatever image sits in `U37`). Also, `J26=3-4` is open (so `D13` RGB won't light even if a `U3` image were flashed).
  - **Note on `mdp_spi_flash` *(Updated by Follow-Up Addendum)*:** Operator subsequently selected **`U3` as the intended `U37` boot target** (do not modify jumpers without separate approval; SPI Flash programming remains disabled). For `U3` master boot from `U37`, set `SW5=(2=ON [RIGHT], 1=OFF [LEFT])`, hold `U1/U2/U4` in reset (`J17=9-10`, `J25=11-12`, `J27=9-10`), and install `J26=1-2` (`CRSTb_C`). Install **`J26=3-4`** (`VCC3V3HP → RGB_Anode`) **only if the `U3` SPI boot image drives the `D13` RGB LED** — it is not mandatory for every `U3` boot image.

#### B. `MDP-02` (Intended `U3` RGB + Discrete LEDs — `mdp_u3_rgb_led`)
- **`J26` `1-2` AND `3-4` simultaneously shorted:** **ELECTRICALLY SAFE.** Pins `1–2` (`CRSTb_C ↔ CRSTb`) and pins `3–4` (`VCC3V3HP ↔ RGB_Anode`) are completely independent header pairs on `J26` (Sheet 4 / Fig A.4 p. 25). Zero short circuit exists between them; `1–2` lets `iceprog -S` reset `U3`, and `3–4` powers `D13` pin 1 (`RGB_Anode`) when `D13` RGB is used. *(Optional: `J26=7-8` links `CDONE_C` to FTDI `CDONE`, not needed because green `D12` reads `CDONE_C` directly.)*
- **`SW5=(OFF,OFF)` — CRITICAL DISCREPANCY (M19.4 observed):** Selects `S1` = **`U1` (Display)**, **NOT `U3` (Sensor/RGB)**! Because `SW5` is mounted horizontally (`LEFT=OFF`, `RIGHT=ON`), checking it as a vertical switch can leave `SW5-2` `OFF` (left), causing `iceprog -S` to target **`U1`** instead of **`U3`**. *(Evidence note: during the earlier M18 `D13` SOS runs on `001:087–089`, `SW5` was **not** independently re-photographed or re-verified; `SW5-2=ON, SW5-1=OFF` was only directly photographed in the pre-M18 `REV D` inspection image `sw5_real.png`.)* On **`MDP-02`**, `SW5-2=ON` (RIGHT) and `SW5-1=OFF` (LEFT) must be physically confirmed before any `U3` verification run.
- **`J17=1-2`, `J25=1-2`, `J27=1-2`:** Releases `U1`, `U2`, and `U4` from reset instead of holding them in reset (`J17=9-10`, `J25=11-12`, `J27=9-10` per UG Table 7.2 & Sheet 2/3/5). While `U41`/`U42` routes SPI programming strictly to `SW5`'s selected FPGA (`U3`), leaving `U1` out of reset exposes `D7`/`D2`/`PB1` (`SPARE_A1/A2/A0` tied via `0Ω` to `SPARE_C1/C2/C0`) and `UART_*` to potential contention if `U1` boots or drives pins.

#### C. `MDP-03` (Intended `U1` Display / MIPI DSI — `mdp_u1_display`)
- **`J17=1-2`, `J25=11-12`, `J26=9-10`, `J27=9-10`, `J19` horizontal, `J28` open, `J23=2-3`, `SW2=ON`, `SW5=(OFF,OFF)`, `SW9=all OFF`:** **HISTORICALLY VERIFIED (pending visual `SW5` & USB-port checks).**
  - **Historical schematic & M18 verification evidence (`VERIFIED`):** The reported jumper layout matches Schematic Sheets 2–6 & 13, UG Table 7.1/7.2 (with `U1=Display` corrected), UG Fig 7.1, and the historical M18 `U1` `LH154Q01` `HELLO WORLD` run (`001:102`, `rc=0`).
  - **Current physical `SW5` visual confirmation (`UNKNOWN` / pending):** Because the operator assumed downward = `OFF`, both `SW5` white actuators have **not** yet been visually confirmed as pushed **LEFT** (away from `ON`, toward `1`/`2` and `U30`).
  - **Current USB-port correlation (`UNKNOWN` / pending):** Which current USB port (`1-10.1`, `1-8.1`, or `1-8.3`) maps to `MDP-03` has not yet been confirmed.

---

## Phase 3: Evidence Classification

| Finding | Classification | Basis |
|---|---|---|
| `SW2` UP=`ON`, DOWN=`OFF` | `VERIFIED` | `UG Fig 7.1` p. 15, operator photo, Schematic Sheet 12 (`LDO_CE_VDC`), `D9` lit. |
| `SW5` rotated 90° (`LEFT=OFF`, `RIGHT=ON`) | `VERIFIED` | `sw5_real.png` + `UG Fig 7.1` p. 15 (`OFF,OFF` shows both left) + Sheet 6 (`R74`/`R78`). |
| `SW9` UP=`ON`, DOWN=`OFF`; all OFF isolates `U30` SPI | `VERIFIED` | `sw9_crop.png` + `UG Fig 7.1` p. 15 + Sheet 6 (`R45/R48/R67/R68/R75 DNI`). |
| `J19` horizontal = `PROG iCE` (`1–2`, `3–4`), vertical = `PROG FLASH` (`1–3`, `2–4`) | `VERIFIED` (with `CONFLICTING` UG p. 19 text & Fig A.6 icon) | PCB silkscreen (`j19_crop.png`), pin-pair text on Sheet 6, UG §7.1–§7.3, M18 live CRAM runs. |
| `J28: 1–2` connects `M25P80_CSn ↔ iCE_SS`; open isolates `U37` | `VERIFIED` | Schematic Sheet 6 & Sheet 13, M18 Phase D `0xFF 0xFF 0xFF 0xFF` read-only probe. |
| `J23: 2–3` routes `27.000 MHz` `U14` → `OSC_CLK` (`B3`) | `VERIFIED` | Schematic Sheet 13 (`U14`), M18 `U3`/`U1` timing tests. |
| `J26` `1–2` and `3–4` are separate nets and safe simultaneously | `VERIFIED` | Schematic Sheet 4 / Fig A.4 (`CRSTb_C` vs `VCC3V3HP`/`RGB_Anode`) + M18 `D13` SOS test. |
| `J26` pin 6 = `VCC3V3_PMOD`, pin 5 = NC | `VERIFIED` | Rev C Schematic Sheet 4 p. 4 (`100 mA track`). |
| `U1` = Display, `U4` = Camera (not vice versa) | `VERIFIED` (with `CONFLICTING` UG Table 7.2 labels) | Schematic Sheets 2 & 5, Table 7.1, Fig 7.1, M18 `U1` LCD `HELLO WORLD`. |
| `MDP-01` `U37` SPI Flash programming & boot behavior | `DOCUMENTED` (untested in FPGA Nexus) | UG §7.3 (p. 18) & Sheet 6; zero SPI Flash writes performed. |
| `MDP-02` physical `SW5` lever positions (left vs right) | `UNKNOWN` (needs operator re-check) | Operator reported *"both OFF"* assuming downward = OFF. |
| `MDP-03` physical `SW5` lever positions (left vs right) | `UNKNOWN` (needs operator re-check) | Same orientation assumption; hardware previously ran `U1` LCD successfully. |
| Exact USB-port-to-physical-board mapping (`1-10.1`, `1-8.1`, `1-8.3`) | `UNKNOWN` | M19.3 showed empty `iSerial` on all three `0403:6010` devices. |

---

## Phase 4: Final Configuration Matrix

| Control | `MDP-01` Observed | `MDP-02` Observed | `MDP-03` Observed | Expected Position per Role | Electrical Function | Evidence Source | Verification Status |
|---|---|---|---|---|---|---|---|
| **`J17`** (`U1` Display, pin 1 top) | `1–2` | `1–2` | `1–2` | **MDP-01:** `9–10` (or `1–2` if `U1` is Flash boot target)<br>**MDP-02:** `9–10`<br>**MDP-03:** `1–2` | `1–2`: `CRSTb_A ↔ CRSTb`; `9–10`: `CRSTb_A ↔ GND` (reset hold) | Sheet 2 / Fig A.2 (p. 23), UG §7.1 / Table 7.2 | `VERIFIED` (MDP-03); `CONFLICTING` vs reset-hold best practice (MDP-01/02) |
| **`J19`** (`PROG` mux) | Both vertical (`PROG FLASH`) | Both horizontal (`PROG iCE`) | Both horizontal (`PROG iCE`) | **MDP-01:** Vertical<br>**MDP-02:** Horizontal<br>**MDP-03:** Horizontal | Vertical: `1–3`, `2–4` (Flash `U37` & master boot); Horizontal: `1–2`, `3–4` (direct CRAM) | `j19_crop.png`, Sheet 6 / Fig A.6 (p. 27), UG §7.1–§7.3 | `VERIFIED` (`CONFLICTING` typo in UG p. 19 & Fig A.6 icon) |
| **`J23`** (Clock sel) | `2–3` | `2–3` | `2–3` | **All:** `2–3` | `2–3`: `U14 27.000 MHz → OSC_CLK` (`B3`); `1–2`: `GND` | Sheet 13 / Fig A.13 (p. 34) | `VERIFIED` |
| **`J25`** (`U2` Audio, pin 1 bottom) | `1–2` | `1–2` | `11–12` | **MDP-01:** `11–12`<br>**MDP-02:** `11–12`<br>**MDP-03:** `11–12` | `1–2`: `CRSTb_B ↔ CRSTb`; `11–12`: `CRSTb_B ↔ GND` (reset hold) | Sheet 3 / Fig A.3 (p. 24), UG §7.1 / Table 7.2 | `VERIFIED` (MDP-03); discrepancy (MDP-01/02) |
| **`J26`** (`U3` Sensor/RGB, pin 1 bottom) | `1–2` | `1–2` **and** `3–4` | `9–10` | **MDP-01:** `1–2` (`3–4` only if `U3` image uses `D13` RGB)<br>**MDP-02:** `1–2` **and** `3–4` (for `D13` RGB)<br>**MDP-03:** `9–10` | `1–2`: `CRSTb_C ↔ CRSTb`; `3–4`: `VCC3V3HP ↔ RGB_Anode` (`D13`); `7–8`: `CDONE` (opt.); `9–10`: `CRSTb_C ↔ GND` | Sheet 4 / Fig A.4 (p. 25), Rev C Sheet 4 p. 4, M18 `D13` SOS | Electrical safety `VERIFIED`; `MDP-02` physical post-correction state **unverified**; `MDP-01` discrepancy |
| **`J27`** (`U4` Camera, pin 1 top) | `1–2` | `1–2` | `9–10` | **MDP-01:** `9–10`<br>**MDP-02:** `9–10` (`3–4` optional/unneeded)<br>**MDP-03:** `9–10` | `1–2`: `CRSTb_D ↔ CRSTb`; `3–4`: `VSUPPLY ↔ VSUPPLY_CAM`; `9–10`: `CRSTb_D ↔ GND` | Sheet 5 / Fig A.5 (p. 26), UG §7.1 / Table 7.2 | `VERIFIED` (MDP-03); discrepancy (MDP-01/02) |
| **`J28`** (Common Ctrl) | `1–2` | No jumpers (open) | No jumpers (open) | **MDP-01:** `1–2`<br>**MDP-02:** Open<br>**MDP-03:** Open | `1–2`: `M25P80_CSn ↔ iCE_SS` (`U37` CS#); open = `R4 10 kΩ` pull-up isolates `U37` | Sheet 13 / Fig A.13 (p. 34), Sheet 6, M18 Phase D | `VERIFIED` (MDP-02/03); `DOCUMENTED` (MDP-01) |
| **`SW2`** (Power) | `ON` | `ON` | `ON` | **All:** `ON` (UP) | Connects `LDO_CE_VDC` → `VSUPPLY` (`R145 1 kΩ`) enabling all rails (`D9` green) | Sheet 12 / Fig A.12 (p. 33), UG Fig 7.1 (p. 15) | `VERIFIED` |
| **`SW5`** (`Demo Select`, 2-pos) | `1=OFF, 2=OFF` | `1=OFF, 2=OFF` | `1=OFF, 2=OFF` | **MDP-01:** Depends on intended boot FPGA (current = `U1`)<br>**MDP-02:** **`2=ON (RIGHT), 1=OFF (LEFT)`**<br>**MDP-03:** `2=OFF (LEFT), 1=OFF (LEFT)` | `DG409` (`U41`/`U42`) SPI mux select: `(A1,A0)` = `00→U1`, `01→U2`, `10→U3`, `11→U4` | `sw5_real.png`, Sheet 6 / Fig A.6 (p. 27), UG Table 7.1 (p. 14) | `CONFLICTING` (MDP-02 wrong!) & `UNKNOWN` (orientation re-check all 3) |
| **`SW9`** (BLE Isolate, 6-pos) | `1–6 OFF` | `1–6 OFF` | `1–6 OFF` | **All:** `1–6 OFF` (DOWN) | Isolates `U30` BLE from `CRSTb`/SPI (`R45/R48/R67/R68/R75 DNI`) | `sw9_crop.png`, Sheet 6 / Fig A.6 (p. 27), UG Fig 7.1 | `VERIFIED` |

---

## Phase 5: Software Profile Audit *(Pre-Follow-Up Baseline — Superseded by M19.4 Follow-Up Addendum)*

> **Superseded notice:** This section records the **initial** read-only inspection of [common/mdp_configs.py](file:///home/sahiln/fpga-nexus/common/mdp_configs.py) (lines 1–111) before follow-up edits. Subsequent metadata updates were applied in the M19.4 Follow-Up (now 139 lines); no further edits to `common/mdp_configs.py` occurred in M19.6. See the Follow-Up Addendum below for current state and remaining code-metadata warnings (`W4`, `W5`, `W7`).

| Profile ID | Current Code State | Accuracy vs. This Audit | Recommended Future Update (Pending Approval) |
|---|---|---|---|
| **`mdp_spi_flash`** | `programming_enabled=False`, `supported_programming_methods=()`, `allowed_extensions=()`, `jumper_verification_status="physical_verification_required"` | **Accurate & safe.** Correctly keeps SPI Flash discovery-only and unprogrammable. | Clarify `jumper_summary` to note `SW5` chooses which FPGA master-boots from `U37` (`(OFF,OFF)` → `U1`) and unused FPGAs should be held in reset (`9–10` / `11–12`). |
| **`mdp_u3_rgb_led`** | `supported_targets=("u3",)`, `capabilities=("u3_cram", "discrete_leds_d7_d2", "rgb_led_d13")`, `supported_programming_methods=("iceprog_cram_s",)`, `programming_enabled=True` | **Mostly accurate**, with **one minor mismatch**: `jumper_summary` lists `J27=3-4 & 9-10` (inherited from the original Rev D photo where `J27=3-4` powered the unrelated camera LDO `U44`). `3–4` is unnecessary for `U3`. | (1) Clarify `J27=3-4` is optional/camera-only (`9-10` alone holds `U4` in reset). (2) Add explicit warning that **`SW5` is rotated 90° (`LEFT=OFF`, `RIGHT=ON`)**, not up/down. (3) Update discrepancy text to cite M19.4 (`J26=1-2 & 3-4` confirmed safe; `MDP-02` `SW5` and `J17/J25/J27` pending fix). |
| **`mdp_u1_display`** | `supported_targets=("u1",)`, `capabilities=("u1_cram", "mipi_dsi_lcd_lh154q01")`, `supported_programming_methods=("iceprog_cram_s",)`, `programming_enabled=True` | **Accurate.** Every jumper matches M19.4 and M18 `U1` LCD verification. | Add a brief note reminding operators that **`SW5` `OFF,OFF` = both sliders pushed LEFT** (toward `1`/`2` and `U30`). Keep `physical_verification_required` per unit until physical slot correlation is confirmed. |

All three profiles keep `electronic_jumper_sense=False` and `jumper_verification_status="physical_verification_required"`, accurately reflecting that USB provides zero live jumper feedback.

---

## Phase 6: Final Recommendations

### 1. Per-Board Correctness Verdict
- **`MDP-01` (SPI Flash):** Electrically usable for `U37` access during reset, **not** cleanly isolated for boot/idle. Keep **`mdp_spi_flash` discovery-only**.
- **`MDP-02` (`U3` RGB + LEDs):** **Not ready as reported** because `SW5=(OFF,OFF)` routes to `U1` instead of `U3`, and `J17/J25/J27` fail to hold `U1/U2/U4` in reset.
- **`MDP-03` (`U1` Display):** **Ready as reported** (pending visual confirmation that `SW5` is **LEFT**, not merely downward, and port-to-slot correlation).

### 2. Exact Discrepancies Found
1. **`MDP-02` `SW5`:** Reported `1=OFF, 2=OFF` (selects `U1`); `U3` requires **`SW5-2=ON` (RIGHT), `SW5-1=OFF` (LEFT)**.
2. **`MDP-02` `J17`, `J25`, `J27`:** All at `1–2` (leaving `U1`, `U2`, `U4` out of reset and exposing shared `LED1`/`LED2`/`PB1`/`UART_*` nets).
3. **`MDP-01` `J17`, `J25`, `J26`, `J27`:** All at `1–2` (all 4 FPGAs leave reset simultaneously after `CRSTb` release); `SW5=(OFF,OFF)` targets `U1` as Flash boot FPGA — confirm intent.
4. **Operator switch-direction assumption:** Invalid for horizontally mounted **`SW5`** (`LEFT=OFF`, `RIGHT=ON`).
5. **Minor `common/mdp_configs.py` note:** `mdp_u3_rgb_led` mentions `J27=3-4` (camera rail, not required for `U3`).

### 3. Recommended Jumper/Switch Changes (Do NOT Execute Until Approved)

| Board | Control | Observed → Recommended | Electrical Rationale |
|---|---|---|---|
| **MDP-01** | `J17`, `J25`, `J26`, `J27` | Confirm boot target (`U1` vs `U3` vs other). Hold the **3 non-target** FPGAs in reset (`9–10` for `U1/U3/U4`, `11–12` for `U2`). | Prevents all 4 FPGAs from running simultaneously on shared `LED1`/`LED2`/`PB1`/`UART_*` nets once `CRSTb` releases. |
| **MDP-01** | `SW5` | Leave `1=OFF (LEFT), 2=OFF (LEFT)` if `U1` is the intended boot FPGA; change to `2=ON (RIGHT), 1=OFF (LEFT)` if `U3` is intended. | Routes `U41`/`U42` SPI mux to the sole FPGA expected to master-boot from `U37`. |
| **MDP-02** | **`SW5`** | `1=OFF, 2=OFF` → **`1=OFF (LEFT), 2=ON (RIGHT)`** | Required so `U41`/`U42` selects `U3` (`S3`), not `U1` (`S1`). Without this, `iceprog -S` targets the wrong FPGA. |
| **MDP-02** | **`J17`** | `1–2` → **`9–10`** | Holds `U1` in reset (`CRSTb_A ↔ GND`), preventing contention on `SPARE_A1/A2/A0` (`D7`/`D2`/`PB1`) and `UART_*`. |
| **MDP-02** | **`J25`** | `1–2` → **`11–12`** | Holds `U2` in reset (`CRSTb_B ↔ GND`). |
| **MDP-02** | **`J27`** | `1–2` → **`9–10`** | Holds `U4` in reset (`CRSTb_D ↔ GND`). (`3–4` camera power rail is not needed.) |
| **MDP-02** | `J26` | **Keep `1–2` AND `3–4` shorted** | Both are separate pin pairs required for `U3` reset (`1–2`) and `D13` RGB anode power (`3–4`). |
| **MDP-03** | `SW5` | **Visual check only** (confirm both white sliders are **LEFT**, toward `1`/`2` & `U30`) | Confirms `U41`/`U42` stays on `S1` (`U1`). No other change needed. |

### 4. Physical Hardware Test Requirements
- **`MDP-01`:** No programming test yet; SPI Flash remains disabled pending a dedicated Flash adapter & verification milestone. Optional future read-only check after jumper cleanup requires separate approval.
- **`MDP-02`:** **YES — physical re-test required** after `SW5` and `J17/J25/J27` correction (confirm `U3` `D12` `DONE_C`, `D7`/`D2` discrete LEDs, and `D13` RGB LED respond via `iceprog -S`, while `U1` `D1` remains off).
- **`MDP-03`:** **Recommended** quick smoke check after visual `SW5` check + port-to-slot correlation (confirm `U1` `D1` `DONE_A` and `LH154Q01` LCD display `HELLO WORLD`, while `U3` `D12` stays off).

### 5. Final Recommended Configuration Matrix *(Initial M19.4 Snapshot — Superseded for `MDP-01` by Follow-Up Addendum)*

> **Superseded notice:** The `MDP-01` column below reflected a provisional `U1` boot reference **before** the operator decided `U3` is the intended `U37` boot target. Use the **Updated Three-Board Configuration Matrix** in the M19.4 Follow-Up Addendum below as the current reference.

| Control | `MDP-01` (SPI Flash, `U1` boot ref.) | `MDP-02` (`U3` RGB + LEDs) | `MDP-03` (`U1` Display) |
|---|---|---|---|
| `SW2` | `ON` (UP) | `ON` (UP) | `ON` (UP) |
| `SW5 (2, 1)` | `OFF (LEFT), OFF (LEFT)` *(or `ON, OFF` if `U3` boot)* | **`ON (RIGHT), OFF (LEFT)`** | `OFF (LEFT), OFF (LEFT)` |
| `SW9 (1–6)` | All `OFF` (DOWN) | All `OFF` (DOWN) | All `OFF` (DOWN) |
| `J19` | Both vertical (`PROG FLASH`) | Both horizontal (`PROG iCE`) | Both horizontal (`PROG iCE`) |
| `J28` | `1–2` shorted | Open (no shunts) | Open (no shunts) |
| `J23` | `2–3` (`27.000 MHz`) | `2–3` (`27.000 MHz`) | `2–3` (`27.000 MHz`) |
| `J17` (`U1`) | `1–2` *(if `U1` boot)* | `9–10` | `1–2` |
| `J25` (`U2`) | `11–12` | `11–12` | `11–12` |
| `J26` (`U3`) | `9–10` *(or `1–2` & `3–4` if `U3` boot)* | `1–2` **and** `3–4` | `9–10` |
| `J27` (`U4`) | `9–10` | `9–10` | `9–10` |

### 6. Coexistence & Power Safety
- All three configurations are **100% electrically independent across boards**: separate PCBs, separate FT2232H USB cables, no shared inter-board SPI, I2C, reset, or power rails.
- All three may remain connected simultaneously once USB power delivery supports **`3 × 500 mA` (`1.5 A`)** max negotiated current (use a powered hub if host root-hub budget causes disconnects or resets).
- Note that all three still share identical empty FTDI `iSerial` values; reliable port-swapping auto-identification still depends on the future EEPROM serial milestone (separate approval required; no EEPROM operation authorized here).

---

## Safety Compliance Verification *(Initial Read-Only Audit Pass — Pre-Follow-Up)*

> *Note:* The items below attest to the **initial M19.4 read-only audit pass**. Later, the M19.4 Follow-Up modified only `common/mdp_configs.py`, this report, and `docs/M18_LATTICE_ICE40UP5K_MDP_REPORT.md` (no hardware, DB, `slots.json`, service, or Git mutations); M19.6 modified documentation files and the M18 PDF only.

- Zero physical jumpers changed; zero DIP switches toggled; zero USB cables touched.
- Zero FPGA CRAM or SPI Flash programming executed.
- Zero EEPROM reads, writes, or erases performed.
- Zero edits to `common/mdp_configs.py`, application code, live databases, or `data/slots.json` *(during initial M19.4 audit pass)*.
- Zero service restarts; zero live slot assignments created.
- Zero Git commits, merges, or pushes (M18 commit `6207e52`, local `main`, `github-main`, and all checkpoints preserved).

**Status:** Audit complete — **M19.4 follow-up metadata/documentation and M19.6 warning cleanup applied** (see Addendum below). Physical hardware verification, live slot assignment, and service activation remain **pending operator approval**.

---

## M19.4 Follow-Up Addendum (2026-12-30)

### Operator Decisions Recorded

1. **`MDP-01` (`U37` Micron `M25P80`, 8 Mb — `ug.txt` line 150) intended boot target is `U3` (Sensor / RGB).** SPI Flash programming remains **disabled** (`programming_enabled=False`, `supported_programming_methods=()`, discovery-only).
2. **`MDP-02` physical jumper/switch corrections have been reported as applied by the operator.** These corrections are **operator-reported only** and have **NOT** been independently inspected or hardware-verified.
3. **`MDP-03` (`U1` Display / MIPI DSI `LH154Q01`)** preserves its existing schematic- and M18-verified configuration.
4. **`SW5` orientation documented consistently across metadata and reports:** `SW5` is horizontally mounted (rotated 90°): **`LEFT = OFF`** (toward `1`/`2` and `U30` BLE antenna), **`RIGHT = ON`** (toward `ON` silkscreen).
5. **Approved software scope:** Documentation and [common/mdp_configs.py](file:///home/sahiln/fpga-nexus/common/mdp_configs.py) metadata only. Zero hardware operations, DB edits, slot operations, service restarts, or Git mutations performed.

### Updated Three-Board Configuration Matrix (Follow-Up Status)

| Control | `MDP-01` — `U37` SPI Flash (boot target `U3`, discovery-only) | `MDP-02` — `U3` RGB + Discrete LEDs | `MDP-03` — `U1` Display / MIPI DSI |
|---|---|---|---|
| **Expected vs. Reported State** | M19.4 observed misaligned boot/reset jumpers; alignment to `U3` boot target **not yet reported/verified** | **Operator-reported corrected** (pending independent hardware verification) | **Historically verified** (schematic + M18 `U1` LCD); pending physical `SW5` LEFT check & current USB-port correlation |
| `SW2` (Power) | `ON` (UP) — *observed* | `ON` (UP) — *operator-reported* | `ON` (UP) — *verified* |
| `SW5 (2, 1)` (`LEFT=OFF`, `RIGHT=ON`) | Expected: **`2=ON [RIGHT], 1=OFF [LEFT]`** *(M19.4 observed `OFF,OFF` → `U1`)* | Expected / operator-reported: **`2=ON [RIGHT], 1=OFF [LEFT]`** *(unverified)* | Expected: **`2=OFF [LEFT], 1=OFF [LEFT]`** *(re-check LEFT)* |
| `SW9 (1–6)` (BLE Isolate) | All `OFF` (DOWN) — *observed* | All `OFF` (DOWN) — *operator-reported* | All `OFF` (DOWN) — *verified* |
| `J19` (`PROG` mux) | Both vertical (`PROG FLASH`: `1–3`, `2–4`) — *observed* | Both horizontal (`PROG iCE`: `1–2`, `3–4`) — *operator-reported* | Both horizontal (`PROG iCE`: `1–2`, `3–4`) — *verified* |
| `J28` (Common Ctrl) | `1–2` (`M25P80_CSn ↔ iCE_SS`) — *observed* | Open (no shunts) — *operator-reported* | Open (no shunts) — *verified* |
| `J23` (Clock sel) | `2–3` (`27.000 MHz`) — *observed* | `2–3` (`27.000 MHz`) — *operator-reported* | `2–3` (`27.000 MHz`) — *verified* |
| `J17` (`U1` Display) | Expected: **`9–10`** *(M19.4 observed `1–2`)* | Expected / operator-reported: **`9–10`** *(unverified)* | `1–2` (`CRSTb_A`) — *verified* |
| `J25` (`U2` Audio) | Expected: **`11–12`** *(M19.4 observed `1–2`)* | Expected / operator-reported: **`11–12`** *(unverified)* | `11–12` (reset hold) — *verified* |
| `J26` (`U3` Sensor/RGB) | Expected: **`1–2`** (`CRSTb_C`); **`3–4` only if `U3` boot image uses `D13` RGB** *(M19.4 observed `1–2` only)* | Expected / operator-reported: **`1–2` AND `3–4`** (safe; `3–4` powers `D13` RGB; **unverified**) | `9–10` (reset hold) — *verified* |
| `J27` (`U4` Camera) | Expected: **`9–10`** *(M19.4 observed `1–2`)* | Expected / operator-reported: **`9–10`** *(3–4 optional/unneeded; unverified)* | `9–10` (reset hold) — *verified* |
| **Programming in FPGA Nexus** | **DISABLED** (`programming_enabled=False`) | `iceprog_cram_s` (`-S`, volatile CRAM only) | `iceprog_cram_s` (`-S`, volatile CRAM only) |
| **Verification Status** | `physical_verification_required` (`operator_decided_boot_target_pending_alignment_and_verification`) | `physical_verification_required` (`operator_reported_corrections_pending_hw_verification`) | `physical_verification_required` (`schematic_and_m18_verified_pending_sw5_and_slot_check`) |

### Remaining Hardware Risks & Verification Requirements

- **`MDP-01` alignment risk & `J26` nuance:** If `MDP-01` still holds M19.4's observed `SW5=(OFF,OFF)` and `J17/J25/J26/J27=1-2`, all four FPGAs leave reset simultaneously when `CRSTb` releases (shared-net contention risk on `D7`/`D2`/`PB1`/`UART_*`) and `U1` — not `U3` — connects to `U37` (`Micron M25P80`). For `U3` master boot from `U37`, **`J26` `1–2`** provides the required `U3` reset connection (`CRSTb_C ↔ CRSTb`), while **`J26` `3–4`** connects `VCC3V3HP` to `RGB_Anode` and is **needed only when the `U3` boot image requires the `D13` RGB LED supply** (not mandatory for every `U3` SPI boot image).
- **`MDP-02` unverified corrections:** Operator-reported corrections (`SW5-2=ON [RIGHT]`, `J17=9-10`, `J25=11-12`, `J26=1-2 & 3-4`, `J27=9-10`) must be independently verified by a physical photo/inspection plus a volatile CRAM (`iceprog -S`) smoke test confirming `U3` (`D12` `DONE_C`, `D7`/`D2`, `D13`) responds and `U1` (`D1`) stays off.
- **`MDP-03` pending checks:** Historical schematic and M18 `U1` `LH154Q01` evidence is preserved, but current physical **`SW5` slider positions (`LEFT=OFF`)** and **USB-port-to-slot correlation** (`1-10.1`, `1-8.1`, `1-8.3`) are still pending physical inspection.
- **Shared empty FTDI `iSerial` & USB power:** All three `0403:6010` units still lack unique `iSerial` strings (port moves remain ambiguous until an approved EEPROM milestone). Total negotiated USB current reaches `3 × 500 mA` (`1.5 A`).
- **Unresolved manufacturer discrepancies (preserved explicitly, not silently reconciled):** `UG p. 19` bullet 1 (`J19` Vertical/Horizontal swap), Schematic Sheet 6 / `Fig A.6` (`J19` `==`/`||` icon rotation), `UG Table 7.2` p. 16 (`Camera`/`Display` label swap), `UG Fig 7.1` p. 15 (`"UI"` typo and `J28` Flash annotation on a CRAM diagram), and `M18_HARDWARE_INSPECTION_REPORT.md` line 15 (`SW5-2`/`SW5-1` top/bottom wording).
- **Live services, UI metadata & manual attestation (M19.5 Warning `W4`):** The new `common/mdp_configs.py` fields (`flash_device`, `intended_boot_target`, `sw5_orientation`, `config_verification_basis`) are **not currently rendered in `web/static/js/admin.js`** (only `jumper_verification_status` and `jumper_summary` display in the slot preview box), and live server/gateway PIDs (`573977`/`574012`) still serve pre-M19.4 metadata until an approved restart. Because **`electronic_jumper_sense=False`**, software **cannot** independently detect or verify physical jumper positions; `configuration_verified` remains purely manual admin attestation.
- **Remaining code-metadata wording items (unchanged in M19.6 documentation-only pass):**
  - **W5 (`common/mdp_configs.py:69`):** `mdp_spi_flash.jumper_summary` still writes `J26=1-2 & 3-4` without clarifying that `3-4` is only needed for `D13` RGB images (recommended future edit).
  - **W7 (`common/boards.py:235`):** `lattice_ice40up5k_mdp.jtag_hint` still reads `"ensure SW2 is ON, J19 horizontal (PROG iCE), J28 open, SW5=ON/OFF (U3), and USB is connected"` (missing `RIGHT/LEFT` orientation) and `display_name` still reads `"Lattice iCE40UP5K MDP (U3)"`. Recommended future scoped wording update: `"SW5-2=ON [RIGHT], SW5-1=OFF [LEFT] (U3)"` once `common/boards.py` edits are approved.
