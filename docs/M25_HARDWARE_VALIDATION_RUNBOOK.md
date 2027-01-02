# M25.5 Hardware Validation Preparation Runbook (All 5 Families)

> [!CAUTION]
> **Preparation document only — NO hardware operations were performed in M25.**
> Execute each family strictly under operator supervision, one isolated board at a time, only after explicit approval.

## 0. Live Deployment & Database Backup Prerequisite

Before deploying commits after `f48106c` onto the live Gateway/Central Server host:
1. Schedule a maintenance window (stop gateway & server cleanly so `gateway_meta.last_clean_shutdown='1'`).
2. Create consistent online/offline backups using SQLite `.backup()` (never raw-copy an active `-wal` file alone):
   - `data/gateway.db` → `backups/gateway.db.<YYYYMMDD-HHMMSS>.bak` (`0600`)
   - `data/server/central.db` → `backups/central.db.<YYYYMMDD-HHMMSS>.bak` (`0600`)
   - `data/slots.json` → `backups/slots.json.<YYYYMMDD-HHMMSS>.bak` (`0600`)
3. Record SHA-256 checksums of all backup files and verify `chmod 0600`.
4. Run a migration dry-run against a **temporary copy** of each backup before starting the updated services.
5. Rollback plan: stop services, restore the timestamped `.bak` files (removing stale `-wal`/`-shm`), revert to commit `f48106c`, and restart.

## 1. Universal Passive-Discovery & Restart Drill

1. With `enforce_dirty_state=False` and all `7/7` baselines disabled:
   - Start gateway and server; confirm `/health` reports `reconciling=true` until settled, then `false`.
   - Confirm passive scans (`lsusb`/`udevadm`) run during recovery with zero `openFPGALoader --detect`, zero `mpremote exec`, zero `jtagconfig`, and zero `iceprog -t` on `MDP-01`.
2. **Server-only restart drill:** restart central server while gateway remains running with same `gateway_boot_id`; verify reconciliation completes without false `recovery_blocked` on previously clean boards.
3. **Gateway-only restart drill:** restart gateway (new `gateway_boot_id`); verify central invalidates clean state to `unknown_dirty` + `recovery_blocked=1`.
4. **Workflow A/B drill (offline board):** quarantine a test slot, resolve via Workflow A (`manual_maintenance` or `unknown_dirty` — confirm never `AVAILABLE`), submit Workflow B with checklist + evidence SHA-256, confirm self-approval returns `403 self_approval_forbidden`, and approve via a distinct admin account.

## 2. Per-Family Validation Checklists & Runbooks

| Board Family (Qty) | Pre-Check / Physical Inspection | Golden Artifact & SHA-256 Gate | Programming / Cleanup Command (Future Supervised) | Expected Result | Failure / Rollback |
|---|---|---|---|---|---|
| **PYNQ-Z2** (×1) | Label, `JP4=JTAG`, `usb_path` pin (`1234-tul` shared serial), microSD/PS Linux intact | Build & pin `pynq_z2_idle.bit` (SHA-256 + Xilinx header + `xc7z020` part check) | Volatile SRAM JTAG load (`openFPGALoader -b pynq_z2`) | `xc7z020` (`0x03727093`) detected; PL idle; PS/Linux untouched | Power-cycle / keep `QUARANTINED`; keep `pynq_z2_idle` disabled until PASS |
| **ECP5-5G Versa** (×4) | Label per board, unique FTDI serial/`usb_path`, `J50` (`ispClock` `0x00191043`), power OK | Build & pin `ecp5_versa_idle.bit` (no `REFRESH` command, LED/7-seg dark polarity verified) | Volatile SRAM only (`openFPGALoader -c ft2232 --misc-device 0x00191043,8,ispclock --index-chain 0`) | `LFE5UM5G-45` (`0x81112043`); LEDs & 7-seg dark; all 4 boards isolated | Power-cycle; verify `usb_mismatch`/`ambiguous_usb_device` quarantine |
| **iCE40UP5K-MDP** (×3) | `MDP-01`/`MDP01SPI` (passive discovery-only!), `MDP-02`/`MDP02RGB` (U3 CRAM), `MDP-03`/`MDP03DSP` (U1 CRAM); verify `SW2`, `SW5`, `SW9`, `J19`, `J28`, `J17/J25/J26/J27`, `J23` | `MDP-01`: archival backup `f2fd2fa7...050b` untouched; Strategy A erase sectors `0–1` (`131,072 B`), protected sectors `2–15` SHA `5055d2b9...db4`. `MDP-02`: `u3_idle_v1.bin` (CRC-16!). `MDP-03`: `u1_idle_v1.bin` (`LH154Q01` LP-11/Hi-Z check + CRC-16!) | `MDP-01`: confirm installed `iceprog -i 64 -e 131072` does strictly two `0xD8` erases & zero writes (never bulk erase!). `MDP-02/03`: `iceprog -I A -S` | `MDP-01`: `0x000000–0x01FFFF` all `0xFF`, protected SHA exact. `MDP-02/03`: D13/D7/D2/LCD dark idle | Stop immediately; restore `MDP-01` from archival `f2fd2fa7...050b` only with explicit approval |
| **Terasic DE10-Standard** (×4) | See [DE10_STANDARD_INTEGRATION.md](DE10_STANDARD_INTEGRATION.md): 12V DC OFF while wiring, `J13` USB-Blaster II, record `SW10` `MSEL[4:0]`, label `DE10-01..04`, udev rules `09fb:6810`/`6010` | Build & pin `de10_idle.sof` (magic `SOF\x00`, part `5CSXFC6D6F31C6`, SHA-256). No `.pof`/`.jic`/`.ekp`! | Read-only `jtagconfig` first (`@1 SOCVHPS 4BA00477`, `@2 5CSXFC6D6 02D020DD`), then `quartus_pgm -c "<unique_cable>" -o "p;de10_idle.sof@2"` | FPGA fabric idle; `SOCVHPS`, `EPCS128`, HPS SD untouched; 4-board isolation verified | Power-cycle (reloads factory boot image); board stays `enabled=False` until PASS |
| **Vicharak Shrike-lite** (×1) | Label, USB-C connected, MicroPython running (not BOOTSEL), `/dev/ttyACMx` path, check RP2040 unique serial | Audit `shrike.reset()`, `main.py`, LittleFS `:nexus_active.bin` before drafting `shrike_idle.bin` (46,408 B ForgeFPGA validator) | Stay `manual_maintenance` until firmware audit completes | Confirmed clean idle RP2040 + SLG47910V; zero OTP/UF2 modification | Reflash only under separate approved maintenance procedure |

## 3. Staged Rollout Gate & Operator Sign-Off

1. Enable **one** baseline (`auto_cleanup_supported=True`, `physical_validation_status=passed`) only **after** its physical test passes with signed evidence.
2. Add that board ID to `enforce_dirty_state_targets` first (keeping global `enforce_dirty_state=False`).
3. Flip global `enforce_dirty_state=True` only after all reservable boards are either physically validated or covered by active Workflow B checklists.

### Operator Sign-Off Template (Per Physical Board)

- **Board ID / Physical Label:** `________________`
- **Serial / Pinned `usb_path`:** `________________`
- **Date / UTC Timestamp:** `________________`
- **Checklist ID & Revision:** `________________`
- **Golden Artifact / Readback SHA-256:** `________________`
- **Result:** `PASS / FAIL (QUARANTINE)`
- **Operator ID & Signature:** `________________`
- **Independent Approver ID & Signature (`!= Operator`):** `________________`
