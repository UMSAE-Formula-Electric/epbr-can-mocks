# Run the mock inverter + BMS (Zelos notebook)

Starts the mock DTI HV-500 and EMUS G1 on `vcan0` in a **background thread**,
so the later cells can poke them while they keep running.

> Not yet verified in Zelos. Things to check: the agent's Python has this
> package installed (`pip install git+<this repo's URL>`), can open `vcan0`, and
> keeps the thread alive. If any of that fails, run `epbr-mocks` in a terminal
> instead and keep Zelos for viewing.

```python
import threading, can
from epbr_mocks import build_system, run

bus = can.Bus(interface="socketcan", channel="vcan0")
system = build_system(bus)
thread = threading.Thread(target=run, args=(system,), daemon=True)
thread.start()
print("mocks running:", thread.is_alive())
```

## Status

```python
s = system
print(f"HV {s.hv.state} bus={s.hv.voltage:.1f} V pack={s.hv.pack_voltage:.1f} V")
print(f"DTI enabled={s.dti.drive_enabled} fault={s.dti.fault} ac={s.dti.ac_current:.1f} A timeouts={s.dti.timeouts}")
print(f"EMUS prot=0x{s.emus.protection_byte0:02X} silent={s.emus.silent}")
```

## Scenario: precharge

```python
system.hv.set_state("precharge")   # watch DTI_InputVoltage climb in the Zelos plot
```

```python
system.hv.set_state("closed")
```

## Scenario: BMS fault

```python
system.emus.set_protection("cell_overvoltage", True)   # firmware should open the shutdown circuit
```

```python
system.emus.set_protection("cell_overvoltage", False)
```

## Scenario: BMS comms loss

```python
system.emus.silent = True     # firmware should detect missing BMS messages
```

```python
system.emus.silent = False
```

## Scenario: inverter fault

```python
system.dti.fault = 0x05       # controller overtemp; drive enable drops
```

```python
system.dti.fault = 0
```

## Stop

```python
system.stop(); thread.join(timeout=1); bus.shutdown()
```
