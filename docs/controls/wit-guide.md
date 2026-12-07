# WIT Inverter Control Guide

## Understanding WIT Control Architecture

WIT (Wireless Inverter Technology) series inverters (4000-15000TL3) use a fundamentally different control model compared to SPH/SPF hybrid inverters. Understanding this difference is critical for stable battery management.

---

## Critical Difference: VPP Protocol vs Legacy Protocol

### SPH/SPF/MOD Models (Legacy Protocol)

- **Direct mode control**: Can set priority mode (Load First/Battery First/Grid First) via Modbus
- **Persistent settings**: Mode changes remain active until changed again
- **Simple control**: Write to register, mode changes immediately
- **Register range**: 1000+ (holding registers)

### WIT Models (VPP Protocol)

- **Time-limited overrides**: Control commands are temporary (duration-based)
- **Base mode**: Register 30476 (priority_mode) shows the TOU schedule default. It is writable over Modbus on at least some WIT models - see below.
- **VPP remote control**: Registers 201-202 and 30407-30409 for temporary overrides
- **Register range**: 30000+ (VPP protocol range)

---

## WIT Control Model Explained

### What You CAN Do

✅ **Read** the current priority mode (register 30476) - shows TOU schedule default, and write it on models that accept it
✅ **Override** battery behavior temporarily using VPP remote control
✅ **Set** charge/discharge power and duration (30407-30409)
✅ **Monitor** all battery/inverter parameters

### What You CANNOT Do

⚠️ **Change** the base priority mode via Modbus - 30476 accepts writes on some models and not others; see below
❌ **Permanently set** battery mode externally
❌ **Disable** TOU schedule via Modbus
❌ **Use** SPH-style persistent mode control

---

## Register 30476: Priority Mode (writability varies by model)

**Common Misconception**: This register can be written to change WIT operating mode.

**Reality**: register 30476 shows the base TOU mode. Whether it can be written **varies by
model**, and the integration's TOU Default Mode control writes it.

It was documented here as read-only, which was wrong: @jekmanis reported writing it
intensively for months on a WIT 8000TL3-HU
([#353](https://github.com/0xAHA/Growatt_ModbusTCP/issues/353)). Treat a write as
best-effort - it succeeds on some models and is rejected on others - and read it back to
confirm rather than assuming either way.

It shows:
- The **default mode** used outside configured TOU periods
- What mode the inverter will return to when remote overrides expire
- Current TOU period mode if a schedule is active

**Values**:
- 0 = Load First (default)
- 1 = Battery First
- 2 = Grid First

**To change this value**: the integration's **TOU Default Mode** control writes it. If your
model rejects the write, use the inverter display panel or the manufacturer app instead.

---

## VPP Remote Control Registers (Proper WIT Control)

### Control Authority (Register 30100)
**Purpose**: Master enable/disable for VPP remote control
**Values**: 0 = Disabled, 1 = Enabled
**Note**: Must be enabled before using remote power control

### Remote Power Control (Registers 30407-30409)

> **EEPROM-safe:** Registers 30407, 30408, and 30409 are explicitly marked **"Not storage"** in the VPP V2.03 spec — they bypass non-volatile memory entirely. High-frequency writes (e.g., updating charge/discharge power every minute based on spot prices or live consumption) do not risk wearing out the inverter's flash memory.
>
> **The other VPP registers are EEPROM — Growatt now says so.** The VPP V2.05 document
> states: *"All RW parameters are stored in EEPROM (retained in memory during power loss),
> except for those specifically marked as 'Not stored'. High-frequency writing is not
> supported for parameters stored in EEPROM."* In the VPP block only **30154, 30216, 30407,
> 30408 and 30409** are marked "Not stored". So **Control Authority (30100), AC Charge
> (30410), the time segments (30411-30471), the per-period priorities (30380-30399), the
> default mode (30476) and the SOC limits are all EEPROM**: set them when a session or
> schedule changes, never on a timer. The document gives no figure for "high-frequency";
> the only one is from Growatt support, who told a MOD user that 5–10 writes a day is fine
> ([#504](https://github.com/0xAHA/Growatt_ModbusTCP/issues/504)). The document covers the
> VPP range only; for the V1.39 ranges there is still nothing, so the same caution applies ([#392](https://github.com/0xAHA/Growatt_ModbusTCP/issues/392),
> [#481](https://github.com/0xAHA/Growatt_ModbusTCP/issues/481)).

#### Register 30407: Remote Power Control Enable
- 0 = Disabled
- 1 = Enabled (activates timed override)
- Resets to 0 on inverter reboot (built-in safety failsafe)

#### Register 30408: Charging Time (Duration)

- Range: 0–1440 minutes
- **0 = unlimited/continuous control** (no automatic timeout)
- 1–1440 = control active for this many minutes, then reverts
- Timer starts when register 30407 is set to 1

!!! warning "1440 is not \"always\""
    1440 is exactly 24 hours. When the window runs out the inverter falls back to
    self-consumption (Load First unless 30476 says otherwise) while 30100, 30407 and 30409
    all still read as set, and no fault or warning is raised — VPP V2.05, appendix 3.3.3.
    An automation that arms once with 1440 will look armed and silently stop being
    obeyed a day later. Use **0** for open-ended control
    ([#481](https://github.com/0xAHA/Growatt_ModbusTCP/issues/481)).

#### Register 30409: Charge/Discharge Power

- Range: -100 to +100 (signed integer, percentage of rated power)
- Negative values = Discharge battery / export to grid
- Positive values = Charge battery from grid/PV
- 0 = Suspend forced cycle (passthrough)

**The sign also sets the work priority.** Per VPP V2.05 (appendix 3.3.3), while remote control
is running a positive 30409 runs the inverter in Battery First and a negative one in **Grid
First**, whatever 30476 says. 30476 only applies once remote control ends. So a negative
setpoint discharges toward the grid. There is no remote-control mode for "battery covers the
house only": for that, leave remote control off and let 30476 = 0 (Load First) run. A WIT
100K-HU showed 31002 = 1 at +10 % and Grid First when negative
([#349](https://github.com/0xAHA/Growatt_ModbusTCP/issues/349)).

### Legacy VPP Registers (Registers 201-202)

#### Register 201: Active Power Rate
- Range: 0-100%
- Maximum power level for the operation

#### Register 202: Work Mode
- 0 = Standby
- 1 = Charge (from grid)
- 2 = Discharge (to grid)

---

## Timed vs Continuous Control

WIT remote control has two fundamentally different operating modes depending on register 30408:

| Mode | 30408 value | Behaviour |
| --- | --- | --- |
| **Timed** | 1–1440 min | Override active for exactly that many minutes, then inverter returns to base mode automatically |
| **Continuous** | 0 | Override stays active indefinitely — only cancelled by writing 30407=0 or an inverter reboot |

**Continuous mode (30408=0) is the right choice for:**

- Spot-price automations that adjust power in real time
- Energy management systems that control charge/discharge every minute
- Any scenario where you want HA to explicitly control the end of the session

**Timed mode (30408=1–1440) is the right choice for:**

- Simple time-bounded overrides ("charge for 2 hours")
- Set-and-forget operations that should self-cancel
- Cases where you want the inverter to recover on its own if HA goes offline

> **Safety note:** Register 30407 resets to 0 on inverter reboot or power cut. This is an intentional hardware failsafe — the inverter never stays in externally-commanded state across a restart. Design automations to re-enable remote control after an unexpected reboot if unattended operation is required.

---

## Write Order

Always write registers in this order to avoid momentary incorrect inverter state:

1. **30408** — set duration (or 0 for continuous)
2. **30409** — set charge/discharge power target
3. **30407** — enable remote control last

Enabling 30407 before setting 30409 puts the inverter under remote control with whatever power value was last in 30409 (which could be stale).

### The integration applies this sequence as one operation

If you use the **Mode (VPP)** select rather than writing registers yourself, the integration
performs the whole sequence — control authority, AC charge enable, the TOU period and its
count, remote enable and the power setpoint — holding the connection from the first write
to the last. A poll cannot land in the middle, so a mode change either applies completely
or fails without having started.

Before v1.6.2 a poll could interleave, leaving the inverter part-configured: authority
granted with no power setpoint, or a schedule with no period count.

What Charge and Discharge write, in order
([#481](https://github.com/0xAHA/Growatt_ModbusTCP/issues/481)):

| Step | Register | Charge | Discharge | What it does |
| --- | --- | --- | --- | --- |
| 1 | 30100 | 1 | 1 | Control authority |
| 2 | 30411 | 0 | 0 | Switches off the schedule, so a leftover Hold period cannot take over when 30407 is later cleared |
| 3 | 30410 | 1 | not written | AC charge enable, needed for charging from the grid |
| 4 | 30409 | +VPP Power Rate | -VPP Power Rate | The setpoint |
| 5 | 30407 | 1 | 1 | Remote control on, which selects the direct branch |

- **30408 is not written.** Whatever duration was last written applies. Write 0 yourself for
  a session with no expiry.
- **VPP Power Rate is a Home Assistant setting**, not an inverter register. It defaults to
  100 %. From v2.0.7-b9 it keeps its value across a restart; before that it returned to
  100 %.
- **The setpoint goes before 30407**, the same order as above. Before v2.0.7-b9 the select
  wrote 30407 first.
- **If you write the registers yourself,** 30100, 30407 and a positive or negative 30409 are
  the session, plus 30410 for grid charging. Adding the select step on top of your own writes
  overwrites your 30409 with VPP Power Rate. If it comes before your 30409 write, the inverter
  runs at VPP Power Rate until your write lands.

Two limits remain, and both matter when writing automations:

- **A write can wait for a poll to finish.** On a slow gateway a poll can occupy most of the
  interval, so a mode change issued during one queues behind it rather than failing.
- **Mode (VPP) follows the inverter's registers while remote control runs.** With Control
  Authority and Remote Power Control both on, it shows Charge or Discharge from the sign of
  30409, so it stays right across a restart or a change made outside Home Assistant. Otherwise
  it shows the last mode chosen from Home Assistant, or unknown if there is none. Before
  v2.0.7 it only remembered the last command and fell back to Hold after a restart, even with
  a charge running ([#481](https://github.com/0xAHA/Growatt_ModbusTCP/issues/481)). For
  automations, the sign of Remote Charge/Discharge Power (30409) is the direct check.
- **Unknown on Mode (VPP) is expected when no remote session is running.** A select can only
  show one of its options, and with nothing commanded there is no true one to show.
  Monitoring and automations should watch the read-only **VPP Control State** sensor
  instead, which always has a state while the registers are being read (see the
  [entity reference](entity-reference.md#wit-commercial-hybrid-inverters)).

---

## Proper WIT Control Patterns

> **Entity names:** Replace `INVERTER` in all entity IDs with your integration entry name.
> Find it at **Settings → Devices & Services → Growatt Modbus** — it appears as the card title
> (e.g. if named "Growatt", IDs become `select.growatt_control_authority`, etc.).

### Pattern 1: Temporary Grid Charging (2-hour window)

```yaml
action:
  # 1. Set duration (BEFORE enabling)
  - action: number.set_value
    target:
      entity_id: number.INVERTER_remote_power_control_charging_time
    data:
      value: 120  # 2 hours

  # 2. Set charge power
  - action: number.set_value
    target:
      entity_id: number.INVERTER_remote_charge_and_discharge_power
    data:
      value: 50  # +50% = charge from grid at half rate

  # 3. Enable last
  - action: select.select_option
    target:
      entity_id: select.INVERTER_remote_power_control_enable
    data:
      option: Enabled
```

After 2 hours the inverter returns to base mode automatically (TOU schedule or self-consumption).

### Pattern 2: Peak Shaving / Grid Export (timed)

```yaml
action:
  - action: number.set_value
    target:
      entity_id: number.INVERTER_remote_power_control_charging_time
    data:
      value: 180  # 3 hours

  - action: number.set_value
    target:
      entity_id: number.INVERTER_remote_charge_and_discharge_power
    data:
      value: -80  # -80% = discharge battery / export to grid

  - action: select.select_option
    target:
      entity_id: select.INVERTER_remote_power_control_enable
    data:
      option: Enabled
```

### Pattern 3: Simple Cancel

```yaml
action:
  - action: select.select_option
    target:
      entity_id: select.INVERTER_remote_power_control_enable
    data:
      option: Disabled
```

Inverter returns to base mode immediately. Use this for timed sessions. For continuous sessions (30408=0) use [Pattern 5](#pattern-5-proper-termination-sequence-continuous-sessions) instead.

### Pattern 4: Continuous Control Session (30408=0)

Use this when HA will explicitly manage the entire session — spot-price automation, dynamic load following, or any case where you want HA to control the end state.

```yaml
# --- START continuous session ---
action:
  # Duration = 0 means unlimited (no auto-expiry)
  - action: number.set_value
    target:
      entity_id: number.INVERTER_remote_power_control_charging_time
    data:
      value: 0

  # Initial power target
  - action: number.set_value
    target:
      entity_id: number.INVERTER_remote_charge_and_discharge_power
    data:
      value: -50  # -50% discharge

  - action: select.select_option
    target:
      entity_id: select.INVERTER_remote_power_control_enable
    data:
      option: Enabled
```

Once the session is active, **only update 30409** to change power. You do NOT need to re-touch 30407 or 30408:

```yaml
# --- MID-SESSION power update (every minute, spot price changed) ---
action:
  - action: number.set_value
    target:
      entity_id: number.INVERTER_remote_charge_and_discharge_power
    data:
      value: "{{ new_power_target | int }}"
  # remote_power_control_enable and charging_time are unchanged — session stays active
```

End a continuous session with [Pattern 5](#pattern-5-proper-termination-sequence-continuous-sessions).

### Pattern 5: Proper Termination Sequence (Continuous Sessions)

Simply disabling 30407 (`remote_power_control_enable`) is not sufficient for clean termination of a continuous session — the inverter may not immediately release forced battery state, causing stray power flows. The correct sequence is to revoke `control_authority` first, then disable remote control.

A 35-second delay between the two steps is required to prevent Modbus command collisions while the inverter processes the state change.

```yaml
# Triggered when: export session is done (SOC target reached, price changed, etc.)
action:
  - if:
      - condition: state
        entity_id: select.INVERTER_control_authority
        state: Enabled
    then:
      # Optional: set a helper to signal that a handover is in progress
      - action: input_boolean.turn_on
        target:
          entity_id: input_boolean.wit_session_active

      # 1. Revoke grid control authority — forces inverter back to local self-consumption mode
      - action: select.select_option
        target:
          entity_id: select.INVERTER_control_authority
        data:
          option: Disabled

      # 2. Wait for inverter to process the state change
      - delay: "00:00:35"

      # 3. Disable remote power control (register 30407 → 0)
      - action: select.select_option
        target:
          entity_id: select.INVERTER_remote_power_control_enable
        data:
          option: Disabled

      # Clear helper flag
      - action: input_boolean.turn_off
        target:
          entity_id: input_boolean.wit_session_active
```

> **WIT only.** This order is confirmed on a WIT 15KTL3. On a MID 25KTL3-XH, clearing 30100
> while 30407 stayed on left the inverter reporting Load First but exporting like Grid First
> until VPP was re-armed ([#480](https://github.com/0xAHA/Growatt_ModbusTCP/issues/480)). On
> MOD/MID, clear 30407 first, as the integration's own release does, and do not stop after
> clearing 30100 alone.

> **Watch the gap between the two steps.** For those 35 seconds, authority is off and remote
> control is still on. If the second write fails, the inverter stays in that state, and a
> watchdog that only checks Control Authority will not notice. Check for it directly:
> VPP Control State reads *Remote control on, authority off*. Clear 30407 if it persists.
> Credit: [@Wojak129](https://github.com/Wojak129)
> ([#481](https://github.com/0xAHA/Growatt_ModbusTCP/issues/481)).

> **Why two steps?** `control_authority` (register 30100) is the master VPP compliance switch. Disabling it immediately drops the inverter out of externally-commanded state and resumes local battery self-consumption logic — even before 30407 is cleared. Disabling 30407 afterwards cleanly resets the remote control registers. Skipping step 1 and only clearing 30407 can leave the inverter in a brief intermediate state with undefined battery behaviour. Credit: [@Wojak129](https://github.com/Wojak129) — confirmed on WIT 15KTL3 hardware.

### Pattern 6: Dynamic Spot-Price Automation

Full example — continuously adjusts charge/discharge every minute based on electricity price, with correct session start and termination. Registers 30407/30408/30409 are marked "Not storage" (EEPROM-safe) — per-minute writes carry no risk of flash wear.

```yaml
automation:
  - alias: "WIT Spot Price Battery Control"
    trigger:
      - platform: time_pattern
        minutes: "/1"  # Every minute
    condition:
      # Only run when control authority is enabled
      - condition: state
        entity_id: select.INVERTER_control_authority
        state: Enabled
    action:
      - variables:
          price: "{{ states('sensor.electricity_price') | float(0) }}"
          soc: "{{ states('sensor.INVERTER_battery_soc') | int(0) }}"

      - choose:
          # High price: discharge battery if SOC > cutoff
          - conditions:
              - condition: template
                value_template: "{{ price > 0.25 and soc > 20 }}"
            sequence:
              - action: number.set_value
                target:
                  entity_id: number.INVERTER_remote_charge_and_discharge_power
                data:
                  value: -80  # Discharge at 80%

          # Low price: charge battery if SOC < 95%
          - conditions:
              - condition: template
                value_template: "{{ price < 0.10 and soc < 95 }}"
            sequence:
              - action: number.set_value
                target:
                  entity_id: number.INVERTER_remote_charge_and_discharge_power
                data:
                  value: 80  # Charge at 80%

          # Mid price: hold (minimal positive value keeps register active without forcing charge)
          default:
            - action: number.set_value
              target:
                entity_id: number.INVERTER_remote_charge_and_discharge_power
              data:
                value: 1

      # Re-enable remote control if inverter rebooted (30407 resets to 0 on power cut)
      - action: select.select_option
        target:
          entity_id: select.INVERTER_remote_power_control_enable
        data:
          option: Enabled
```

To end the session call [Pattern 5](#pattern-5-proper-termination-sequence-continuous-sessions).

### Pattern 7: Checking SOC Cutoffs Before Commanding

The inverter enforces its own SOC limits (registers 30404/30405). Your automation can mirror these:

!!! note "30405 does not stop discharge in Load First"
    This pattern is for remote-control sessions. Outside them, a WIT 15K-HU set to
    Load First kept discharging with 30405 at 100 %. Raising holding register **952**
    (battery discharge stop SOC) above the current SOC stopped discharge at once, and
    30405 did not change with it
    ([#509](https://github.com/0xAHA/Growatt_ModbusTCP/issues/509)). The VPP document
    names 30405 the *online* discharge cut-off and has a separate load-priority one
    (30406). A MOD 8KTL3-XH with 30405 at 100 % also cycled between 98 and 100 %
    overnight rather than holding
    ([#504](https://github.com/0xAHA/Growatt_ModbusTCP/issues/504)). Whether PV surplus still charges the battery while 952 holds discharge
    back is not yet measured. Like 30405, 952 is a setting to change when a period
    starts and ends, not on a timer.

```yaml
variables:
  soc: "{{ states('sensor.INVERTER_battery_soc') | int(0) }}"
  charge_cutoff: "{{ states('number.INVERTER_vpp_charge_cutoff_soc') | int(100) }}"
  discharge_cutoff: "{{ states('number.INVERTER_vpp_discharge_cutoff_soc') | int(10) }}"
condition:
  - condition: template
    value_template: >
      {{ (power_target > 0 and soc < charge_cutoff) or
         (power_target < 0 and soc > discharge_cutoff) }}
```

---

## Export Limitation (VPP Registers 30200–30208)

WIT inverters support VPP export limitation, which is **percentage-based only** — there is no watts-based register in the VPP protocol.

| Register | Name | Notes |
| --- | --- | --- |
| 30200 | Export Limitation Enable | 0=disabled, 1=single machine enable |
| 30201 | Export Limitation power Rate | 0–100%, positive=export allowed, 0=no export |
| 30202 | Failure power Rate | If EMS comms fail (see 30203/30204), export drops to this % — default 0% |
| 30203 | EMS Failure Time | Seconds before failure rate applies (default 30s) |
| 30204 | EMS Failure Enable | Must also be enabled for failure rate to activate |
| 30206 | Change slope | Ramp rate: default 27 × 0.01%Pn/s |
| 30208 | Protection mode | **Not used by WIT/WIS** (per VPP V2.03 spec Note 2) |

> **Important:** The 5000W value often visible at legacy register 203 is a **grid compliance cap** set by the Growatt commissioning tool at installation — it acts as a hard ceiling below VPP control. VPP register 30201 at 100% combined with a 5000W legacy cap means actual export is limited to 5000W. This legacy cap is not writable via VPP Modbus and requires the Growatt service tool to change.

---

## VPP Standby Hazard

When `control_authority` (register 30100) is enabled but `remote_power_control` (register 30407) is **not** enabled, the inverter enters a standby state where local battery logic is suspended and load is drawn from the grid.

**Safe state combinations:**

| control_authority (30100) | remote_power_control (30407) | Result |
| --- | --- | --- |
| 0 | 0 | Normal local control (no VPP) |
| 1 | 1 | VPP active — battery follows register 30409 |
| **1** | **0** | **⚠️ VPP standby — inverter draws from grid, battery suspended** |

Always ensure remote power control is enabled when control authority is on, or disable both together.

### Off-grid on enabling Control Authority (WIT 100K-HU)

On a WIT 100K-HU (VPP V2.03), enabling Control Authority also switched on EPS off-grid
(30155 = 1). The inverter islanded: working state 31000 went from 5 to 7, the display showed
warning 300 (no utility grid), the grid contactors opened, and AC output fell to 0 whatever
30409 asked for. Writing **30155 = 0** with authority still on brought it back on-grid
([#349](https://github.com/0xAHA/Growatt_ModbusTCP/issues/349)). The off-grid setting also
stayed enabled after authority was turned off, so check it in ShineTools afterwards.

If your WIT loses grid output as soon as authority is enabled, read holding 30155. Only
one model has shown this so far.

**Discharge power on the same WIT 100K-HU.** Charge commands followed the setpoint, but a
negative setpoint ran the inverter in Grid First at full power, whatever 30409 asked for.
What did cap it was demand management: with its export limit set (holding 30301 enable,
30302 export limit, 0.1 kW), the discharge followed that limit instead
([#349](https://github.com/0xAHA/Growatt_ModbusTCP/issues/349)). If a discharge command on
your WIT ignores the percentage, that is the thing to try. It has not been checked on other
WIT models. The demand-management registers are stored in EEPROM, so set the limit when you
need it rather than adjusting it on a timer.

**Charge accepted but the battery barely charges.** On a second WIT 100K-HU, remote control
did nothing at all until a firmware update: 30099 read 0 and 30474 stayed at 0. After the
update, 30099 read 203 and 30474 followed the setpoint, but the battery still charged at only
150-300 W. The cause was holding **30215** (AC charge power max limitation, 0.1 kW), which
read **0**. The protocol gives its default as "no limit" without saying which value means
that, but Growatt support confirmed that 0 is a **0 kW** limit. With 30215 = 100 (10 kW), a
+5 % command charged at about 4.2 kW, with 30410 at either 1 or 2
([#349](https://github.com/0xAHA/Growatt_ModbusTCP/issues/349)). If 30474 follows your
setpoint but grid charging doesn't, read 30215. It is stored in EEPROM, so write it once
rather than from an automation.

**Charging stops at a fixed ceiling.** 30215 also caps charging when it isn't 0. On the same
100K, larger commands stopped at about 10 kW with 30215 = 100 (10.0 kW). With 30215 raised to
150, a +15 % command charged at 14.7 kW. Input 31210-31211 (the battery's maximum allowable
charge power) read 119.6 kW at the time, so the battery wasn't the limit. To charge faster,
raise both the command and 30215. Set 30215 once, to the highest rate you'll use.

**Firmware updates.** Both 100K owners above got remote control working only after a firmware
update. One updated from a USB drive with a package from their installer, who said it was
prepared for that unit. The other used Growatt's installer portal. That owner's updates through
the datalogger had kept failing for a year, and went through once nothing was polling the
datalogger ([#349](https://github.com/0xAHA/Growatt_ModbusTCP/issues/349)). That was
another tool, not this integration, but if you connect through the datalogger, **disable
the integration entry while an update runs** and enable it again afterwards. Get firmware
from your installer or Growatt support, not from another owner: packages can be specific to
the unit.

---

## Common Problems and Solutions

### Problem: Power Oscillation / Looping Behavior

**Symptoms**: Battery rapidly switches between charging and discharging

**Causes**:
1. Home Assistant automation writing to WIT controls too frequently
2. Multiple automations conflicting (TOU + manual control)
3. No rate limiting on control changes
4. Trying to write register 30476 on a model that rejects it

**Solutions**:
- ✅ Use v0.4.6+ which includes 30s rate limiting
- ✅ Consolidate control logic into single automation
- ✅ Use time-based overrides with appropriate durations
- ⚠️ Treat a write to 30476 as best-effort - some WIT models accept it, others reject it

### Problem: Control Changes Don't Persist

**Symptoms**: Battery mode changes but reverts quickly

**Cause**: This is expected WIT behavior - overrides are time-limited

**Solution**:
- ✅ Set appropriate duration in register 30408
- ✅ Don't expect permanent mode changes like SPH inverters
- ✅ Use longer durations for extended operations

### Problem: Conflicts Between TOU and Remote Control

**Symptoms**: Inverter doesn't follow remote commands during certain times

**Cause**: TOU schedule periods override remote control

**Solution**:
- ✅ Check TOU schedule configuration on inverter
- ✅ Schedule remote overrides outside TOU periods
- ✅ Or disable TOU schedule entirely (via inverter panel)

---

## Rate Limiting (v0.4.6+)

To prevent oscillation and instability, v0.4.6 introduces **30-second rate limiting** on WIT control writes:

**How it works**:
- Integration tracks last write time for each WIT control register
- If you try to write within 30 seconds of previous write, request is blocked
- Warning logged: "Rate limit: WIT control writes must be 30s apart"
- **The action fails with an error**, so an automation knows the value was not sent. Before
  v2.0.6-b10 it returned normally and the entity showed the new value
  ([#481](https://github.com/0xAHA/Growatt_ModbusTCP/issues/481))
- **Releasing control is never blocked.** Setting Control Authority (30100) or Remote Power
  Control (30407) back to Disabled goes through at once, however recently it was enabled

**Impact**:
- ✅ Prevents rapid automation loops
- ✅ Gives inverter time to respond to commands
- ✅ Reduces Modbus traffic and errors
- ⚠️ May delay rapid manual control changes (intentional)

**Bypass**: Wait 30 seconds between control changes (this is good practice anyway)

---

## Control Conflict Detection (v0.4.6+)

The integration now detects potential control conflicts:

**Checks**:
1. Multiple VPP remote control registers active simultaneously
2. TOU periods configured while remote control is active
3. Rapid control changes (rate limiting violations)

**Actions**:
- Warning logged to Home Assistant logs
- User notified via persistent notification (if enabled)
- No automatic remediation (user must resolve)

---

## Migration from SPH/SPF Control Logic

If you're used to SPH/SPF inverters and moving to WIT, here are key changes:

### SPH/SPF Approach (doesn't work on WIT):
```yaml
# DON'T DO THIS ON WIT
automation:
  - alias: "Set Battery First Mode"
    action:
      - action: number.set_value
        target:
          entity_id: select.growatt_priority_mode
        data:
          option: "Battery First"  # Won't persist on WIT!
```

### WIT Approach (correct):
```yaml
# DO THIS ON WIT
automation:
  - alias: "Discharge Battery for 3 Hours"
    action:
      # Set duration
      - action: number.set_value
        target:
          entity_id: number.growatt_remote_charging_time
        data:
          value: 180  # 3 hours

      # Set discharge power
      - action: number.set_value
        target:
          entity_id: number.growatt_remote_charge_discharge_power
        data:
          value: -80  # 80% discharge

      # Enable remote control
      - action: switch.turn_on
        target:
          entity_id: switch.growatt_remote_power_control
```

---

## Recommended WIT Control Setup

### 1. Enable VPP Control Authority (One-time setup)
```yaml
action: switch.turn_on
target:
  entity_id: switch.growatt_control_authority
```

### 2. Create Helper Input Numbers (for automation logic)
```yaml
# configuration.yaml
input_number:
  battery_override_duration:
    name: Battery Override Duration
    min: 0
    max: 1440
    step: 30
    unit_of_measurement: "min"

  battery_override_power:
    name: Battery Override Power
    min: -100
    max: 100
    step: 10
    unit_of_measurement: "%"
```

### 3. Create Automation Template
```yaml
automation:
  - alias: "WIT Battery Override"
    trigger:
      - platform: state
        entity_id: input_boolean.battery_override_active
        to: 'on'
    action:
      # Set duration from helper
      - action: number.set_value
        target:
          entity_id: number.growatt_remote_charging_time
        data:
          value: "{{ states('input_number.battery_override_duration') | int }}"

      # Set power from helper
      - action: number.set_value
        target:
          entity_id: number.growatt_remote_charge_discharge_power
        data:
          value: "{{ states('input_number.battery_override_power') | int }}"

      # Wait for rate limit (v0.4.6+)
      - delay:
          seconds: 2

      # Enable override
      - action: switch.turn_on
        target:
          entity_id: switch.growatt_remote_power_control
```

---

## Troubleshooting

### Enable Debug Logging
```yaml
# configuration.yaml
logger:
  default: info
  logs:
    custom_components.growatt_modbus: debug
```

### Check for Rate Limit Warnings
Look for: `[WIT CTRL] Rate limit: WIT control writes must be 30s apart`

### Verify Control Authority Status
Check entity: `switch.growatt_control_authority` (must be ON)

### Monitor Active Overrides
- `switch.growatt_remote_power_control` (shows if override active)
- `number.growatt_remote_charging_time` (shows remaining duration)
- `number.growatt_remote_charge_discharge_power` (shows current power setting)

---

## Summary

**Key Takeaways**:
1. WIT uses VPP protocol - time-limited overrides, not persistent mode changes
2. Register 30476 (priority_mode) is not writable on every WIT model
3. Use registers 30407-30409 for proper WIT control
4. Rate limiting (30s) prevents oscillation (v0.4.6+)
5. TOU schedule and remote control can conflict
6. Design automations for time-based operations, not permanent modes

**Best Practices**:
- ✅ Set appropriate duration for all overrides
- ✅ Wait 30+ seconds between control changes
- ✅ Use single automation for battery control (avoid conflicts)
- ✅ Monitor logs for rate limit warnings
- ✅ Test control changes during non-TOU periods first

---

## Further Reading

- [WIT Profile Documentation](https://github.com/0xAHA/Growatt_ModbusTCP/blob/main/custom_components/growatt_modbus/profiles/wit.py)
- [Supported Models](../hardware/models.md)
- [VPP Protocol Overview](../developer/protocol-database.md)
