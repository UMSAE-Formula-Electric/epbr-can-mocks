# epbr-can-mocks

Software stand-ins for the two CAN devices the ePBR monoboard talks to on the
MAIN bus. One program on your laptop pretends to be both:

- **DTI HV-500 inverter** (from the DTI CAN Manual v2.4)
- **EMUS G1 BMS** (from the EMUS G1 CAN Protocol v2.0.20)

Point it at any CAN bus and the monoboard sees the same frames it would from
the real devices (same IDs, layouts and rates), and the fakes react to what the
monoboard sends.

```
              your laptop: epbr-mocks  (fake DTI + fake EMUS)
                               |
          --interface socketcan|          --interface pcan
             --channel vcan0   |      --channel PCAN_USBBUS1
                  |                              |
   SIL: firmware in Renode            HIL: real monoboard (MAIN CAN)
```

This repo is independent of the monoboard firmware. The monoboard repo (or the
HIL rig) installs it like any Python package.

## Install

```bash
# from a clone, for working on the mocks
pip install -e ".[dev]"

# from another project (monoboard SIL, HIL rig, Zelos agent)
pip install "git+https://github.com/UMSAE-Formula-Electric/epbr-can-mocks"
```

PCAN-USB on Windows also needs PEAK's driver installed. Linux has SocketCAN
built in (WSL needs a kernel with CAN/vcan enabled).

## Run

```bash
epbr-mocks --interface socketcan --channel vcan0                       # SIL (Linux/WSL)
epbr-mocks --interface pcan --channel PCAN_USBBUS1 --bitrate 500000    # HIL (Windows)
epbr-mocks --interface virtual --channel test                          # no hardware, try it out
```

It runs until you type `quit` (or Ctrl+C). Console commands while it runs:
`status`, `hv precharge`, `hv closed`, `hv open`, `dti fault 5`,
`dti silent on`, `emus prot cell_overvoltage on`, `emus silent on`,
`emus cellv 4.3`, `emus temp 60`, `quit`. Add `--no-console` to run it
headless (e.g. inside `tmux`).

## Flows

Pick the one that matches what you have.

| Flow | Bus | Where | Needs |
|---|---|---|---|
| A. Quick check | `virtual` | anywhere | Python only |
| B. Virtual bench (SIL) + Zelos | SocketCAN `vcan0` | WSL2 Ubuntu | WSL2 with vcan |
| C. HIL | PCAN-USB | Windows | PEAK driver, powered monoboard |

### A. Quick check (no hardware, ~1 minute)

```bash
pip install -e ".[dev]"
python -m pytest -q          # all tests should pass
python check_mocks.py        # runs the mocks 3 s with HV precharging, prints DTI/EMUS frames
```

The `virtual` bus only exists inside one Python process, so nothing else
(Zelos, candump) can see it. Use flow B for that.

### B. Virtual bench in WSL + Zelos (SIL)

```
┌──────────────────────── WSL2 (Ubuntu) ─────────────────────────┐
│  Terminal 1: epbr-mocks ──► vcan0 ◄── Zelos (CAN extension,    │
│  (fake DTI + fake EMUS,     virtual     decodes with           │
│   runs until you quit)      CAN bus     main_bus.dbc)          │
│                               ▲                                │
│  Terminal 2: candump vcan0 ───┘  (sanity check)                │
│  Later: monoboard firmware in Renode joins the same vcan0      │
└────────────────────────────────────────────────────────────────┘
```

**B0. One-time: get WSL2 working (Windows).** In an *Administrator*
PowerShell:

```powershell
wsl --install --no-distribution     # enables "Virtual Machine Platform"
# restart Windows, then in a normal PowerShell:
wsl --install -d Ubuntu-24.04       # asks you to create a Linux user
```

If the Ubuntu window opens and closes immediately, run `wsl --status` in
PowerShell to read the error. "No installed distributions" means run the
second command above. "Virtualization is not enabled" means run the first
command and restart. If that still fails, turn on Intel VT-x / AMD SVM in the BIOS.

**B1. Create `vcan0` (inside Ubuntu, after every WSL restart).**

```bash
sudo apt update && sudo apt install -y can-utils python3-venv   # one-time
sudo modprobe vcan
sudo ip link add dev vcan0 type vcan
sudo ip link set up vcan0
```

If `modprobe vcan` fails, the WSL kernel was built without vcan. Rebuild it
with CAN/vcan enabled:
https://macformula.github.io/racecar/tutorials/wsl-can

**B2. One-time: install the mocks (inside Ubuntu).** The Windows drive is at
`/mnt/c`:

```bash
cd /mnt/c/Users/<you>/Desktop/UMSAE2.0/epbr-can-mocks
python3 -m venv ~/mocks-venv && source ~/mocks-venv/bin/activate
pip install -e ".[dev]" && python -m pytest -q
```

**B3. Start the bench (Terminal 1, leave it running).**

```bash
source ~/mocks-venv/bin/activate
epbr-mocks --interface socketcan --channel vcan0
```

**B4. Check frames are on the bus (Terminal 2).**

```bash
candump vcan0                                        # raw frames: DTI every 20/100 ms, EMUS every 100 ms
python listener.py socketcan vcan0                   # or decoded (activate the venv first)
```

**B5. Watch it in Zelos.**

1. Install the Zelos app in Ubuntu (WSLg shows its window on the Windows
   desktop): download the `.deb` from https://zeloscloud.io/download, then
   `sudo apt install ./zelos-app_amd64.deb` and run `zelos-app`. Running it
   inside WSL means it can open `vcan0` directly.
2. Extensions → Marketplace → install the **CAN** extension.
3. Click the gear on the extension. Point it at SocketCAN `vcan0` and the DBC
   `src/epbr_mocks/dbc/main_bus.dbc`, then **Save & start**. The exact field
   names come from the extension's own settings form; Zelos's docs don't list them.
4. Connect to the local agent (`localhost:2300`). You should see the `DTI_*`
   and `EMUS_*` signals live.
5. Drive a scenario from Terminal 1 and watch it in Zelos. For example,
   `hv precharge` makes `DTI_InputVoltage` climb, and
   `emus prot cell_overvoltage on` sets the EMUS diagnostic flags.

Not verified yet: the Windows Zelos app connecting to an agent inside WSL,
and running the mocks from inside Zelos with `notebooks/run-mocks.md`. If
Zelos can't open `vcan0`, the bench still works. Use B4 to view traffic
until Zelos is sorted.

**B6. Stop.** Type `quit` in Terminal 1. To remove the bus:
`sudo ip link delete vcan0`.

### C. HIL (real monoboard, Windows + PCAN-USB)

1. Install PEAK's PCAN-USB driver and plug in the adapter.
2. Power the monoboard and wire it to the adapter on the MAIN bus. Another
   node must be on the bus to ACK frames, or the adapter goes into error.
3. In Windows, with the package installed (`pip install -e .`):

```bash
epbr-mocks --interface pcan --channel PCAN_USBBUS1 --bitrate 500000
```

Use the same console commands as flow B. To view traffic, point a CAN tool at
the same PCAN adapter, or at a second adapter on the bus.

## From Python (tests, notebooks, the HIL framework):

```python
import can
from epbr_mocks import build_system, run

bus = can.Bus(interface="socketcan", channel="vcan0")
system = build_system(bus)
# run(system) blocks; run it in a thread to keep poking it:
#   threading.Thread(target=run, args=(system,), daemon=True).start()
system.hv.set_state("precharge")
system.emus.set_protection("cell_overvoltage")
system.dti.fault = 0x05
```

`notebooks/run-mocks.md` is the same thing as a Zelos notebook (not yet verified in Zelos).

## Layout

```
src/epbr_mocks/
  base.py      MockDevice: DBC encode/decode, periodic sending
  hv.py        HV DC-bus model (open / precharge / closed)
  dti.py       MockDTI
  emus.py      MockEMUS
  system.py    one loop driving all devices on one bus
  cli.py       the `epbr-mocks` command + debug console
  dbc/main_bus.dbc   starter DBC (generated; DTI + EMUS only)
tools/gen_main_bus_dbc.py   generates the DBC (edit this, not the .dbc)
notebooks/run-mocks.md      Zelos notebook
tests/test_mocks.py         pytest, no hardware needed
check_mocks.py              flow A: run the mocks 3 s on a virtual bus and print frames
listener.py                 print decoded DTI/EMUS frames from any bus (e.g. socketcan vcan0)
```

## Test

```bash
python -m pytest -q      # 8 passed
```

## How the fakes behave

**Inverter (MockDTI)**
- Starts with drive disabled. `DTI_DriveEnable = 1` enables it (unless faulted).
- Three ways to ask for torque, like the real one. Each resets the timeout, and the
  last one received picks the mode:
  - `SetACCurrent` (0x01): target peak AC current, signed → current control.
  - `SetERPM` (0x03): target speed, signed → speed control. A simple speed loop drives
    ERPM to the target within the AC current limit.
  - `SetRelativeCurrent` (0x05): −100..100 % of the max AC current → current control.
    Out of range gives fault 0x09 (CAN command error) and 0 A until the next valid command.
  - Brake variants (0x02, 0x06) also set the target current.
- No command for `timeout_s` (default 1 s) drops drive enable (DTI manual 4.3.2).
- `DTI_InputVoltage` follows the HV bus model, so precharge is visible.
- `fault` = a DTI fault code forces drive off until cleared and re-enabled.

**BMS (MockEMUS)**
- Broadcasts overall params, diagnostic codes, voltages, temps and SOC every 100 ms.
- Answers zero-length request frames like the real EMUS.
- Faults: `set_protection(name)`, `silent = True`, or out-of-range `cell_v` / temps.

**HV bus (HVBus)**
- Precharge, AIRs and relays are wired I/O, not CAN, so the fakes can't see
  them. Something calls `hv.set_state(...)`: the console or a notebook for now;
  later a Renode GPIO hook (SIL) or the dummy-AIR feedback relays (HIL).

## Placeholders to confirm against the real devices

| What | Where | Placeholder |
|---|---|---|
| DTI node ID | `tools/gen_main_bus_dbc.py` | 0x01 |
| EMUS CAN base address | `tools/gen_main_bus_dbc.py` | 0x300 |
| Standard vs extended IDs | `tools/gen_main_bus_dbc.py` | standard |
| Broadcast rates | DBC cycle times | DTI 20/100 ms, EMUS 100 ms |
| DTI timeout | `MockDTI(timeout_s=)` | 1.0 s |
| DTI max AC current | `MockDTI(max_ac_current=)` | 200 Apk |
| Pack: cells, cell voltage | `MockEMUS(n_cells=, cell_v=)` | 96 x 3.90 V |
| Precharge RC time constant | `HVBus(precharge_tau_s=)` | 0.5 s |
| EMUS protection flag bits 8-23 | `EMUS_DiagnosticCodes` | only byte 0 decoded |

After changing IDs: `python tools/gen_main_bus_dbc.py`.

The DBC has **no monoboard messages yet**; the MAIN-bus message list is a
separate task. Long term the DBC should live somewhere all tools share (a team
DBC repo); this package can then load it with `--dbc path/to/main_bus.dbc`.

## Not modelled

Motor physics (speed and DC current are rough), DTI digital I/O and ERPM/position
control, EMUS individual-cell, configuration and contactor-control messages,
charger protocol, CAN bus errors.
