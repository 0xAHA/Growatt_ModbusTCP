# Actions Reference

The integration registers nine actions (Home Assistant used to call these "services"). They
appear in **Settings → Tools → Actions**, search for `growatt_modbus`, and every one of them
can be used in an automation or script.

Most take a `device_id`. The easiest way to get one is to build the call in Settings → Tools → Actions
with the UI picker, then switch to YAML mode with the toggle at the top right — Home
Assistant fills in the ID for you.

| Action | What it does |
|---|---|
| [`sync_inverter_time`](#sync-the-inverter-clock) | Set the inverter's clock from Home Assistant |
| [`read_register`](#read-a-register) | Read one register |
| [`get_register_data`](#read-a-block-of-registers) | Read a block of registers |
| [`write_register`](#write-a-register) | Write one register |
| [`write_registers`](#write-several-registers-at-once) | Write consecutive registers atomically |
| [`export_register_dump`](#scan-every-register) | Full register scan to CSV |
| [`detect_grid_orientation`](#detect-grid-ct-orientation) | Work out the grid CT sign convention |
| [`set_battery_mode`](#set-battery-mode-vpp) | VPP charge/discharge/hold (WIT, MOD, MIN TL-XH2), and release back to the inverter's own mode |
| [`sync_tou_schedule`](#write-a-time-of-use-schedule) | Push a full TOU schedule to the inverter (WIT) |
| [`set_tou_period`](#set-one-time-of-use-period) | Set one TOU period in a single write (MOD / MID TL3-XH, MIN TL-XH) |

---

## Sync the inverter clock

The inverter keeps its own real-time clock, and it drifts. Time period schedules run against
**the inverter's clock, not Home Assistant's** — so a window set for 13:00 starts whenever
the drifted clock reaches 13:00. One reported SPH was two minutes out.

```yaml
action: growatt_modbus.sync_inverter_time
data:
  device_id: 1a2b3c4d5e6f7890abcdef1234567890
```

There is also an **Inverter Clock Sync** button and an **Inverter Clock** sensor on the
inverter device, both disabled by default — see
[Entity Reference](entity-reference.md#keeping-the-inverters-clock-accurate). The button is
the same write with no options; the action is what you want for anything scheduled, because
of `min_drift_seconds` and the response below.

It returns what it found, so you can see the drift it corrected:

```yaml
written: true
inverter_time: "2026-08-25T09:28:03"
home_assistant_time: "2026-08-25T09:30:11"
drift_seconds: 128.0
```

### Scheduled

```yaml
automation:
  - alias: "Growatt — weekly clock sync"
    triggers:
      - trigger: time
        at: "03:30:00"
    conditions:
      - condition: time
        weekday: sun
    actions:
      - action: growatt_modbus.sync_inverter_time
        data:
          device_id: 1a2b3c4d5e6f7890abcdef1234567890
          min_drift_seconds: 10
```

`min_drift_seconds` skips the write when the inverter is already close enough. Leave it at
`0` for a manual one-off. These are holding registers and most likely have a finite write
endurance — see [#392](https://github.com/0xAHA/Growatt_ModbusTCP/issues/392).

!!! warning "Set it below your actual drift, or the automation never fires"

    A threshold larger than the drift accumulated between runs means the write is skipped
    **every time**, and the automation looks like it is working while doing nothing.

    One measured SPH drifts **2.5 seconds a day** — about 17 s a week. A weekly sync with
    `min_drift_seconds: 30` on that inverter would never write at all.

    Measure yours first: run the action manually a few days apart and read `drift_seconds`
    from the response. Then set the threshold well under what you expect to accumulate
    between runs, or leave it at `0` — a weekly sync costs one write a week either way.

**Weekly is plenty** for a clock drifting a couple of minutes a month. Hourly buys nothing
and spends writes.

### Does the Growatt cloud not do this for you?

No. Tested over two nights on a cloud-connected SPH with a ShineWiFi dongle attached
([#393](https://github.com/0xAHA/Growatt_ModbusTCP/issues/393)): the clock was deliberately
left five minutes slow and was **still five to six minutes slow the next morning**, twice.

The same test answered a more useful question in passing. Time period changes made locally
over Modbus **appeared correctly in the app and were not reverted** overnight. So the portal
reflects what is on the inverter rather than pushing its own copy back down — your local
schedule changes are safe from it.

### How accurate can it get?

About half a second, and no better — the registers hold whole seconds, so the write lands on
a second boundary whatever you do.

Measured on an SPH after the write-latency compensation was added in v1.8.9: **0.38 s, 1.01 s
and 1.13 s** residual immediately after a sync, against 1.4-3.3 s before it. What is left is
the quantisation, not the integration.

That is far below anything a schedule cares about. Time periods run to the minute.

### Acting on the drift

Because the action returns a value, you can react to it:

```yaml
actions:
  - action: growatt_modbus.sync_inverter_time
    data:
      device_id: 1a2b3c4d5e6f7890abcdef1234567890
    response_variable: clock
  - if:
      - condition: template
        value_template: "{{ clock.drift_seconds | abs > 300 }}"
    then:
      - action: notify.persistent_notification
        data:
          message: >-
            Growatt clock was {{ clock.drift_seconds | round }} s out.
            Schedules may have been firing at the wrong time.
```

### How the year is written

Worth knowing, because it is in neither protocol document and it is what made three earlier
builds fail.

**Register 45 takes a two-digit year and reports back four.** Write `26`, read `2026`. Send
the full year and the inverter rejects the write outright. This was established from a
published ESP32 implementation for an SPH5000 and an ESPHome forum finding, after both a MIN
TL-X and an SPH refused everything else that was tried.

**Confirmed on a MIN TL-X.** The write was accepted, and a subsequent reload of the
integration no longer raised the clock drift notification that had appeared on the restart
before it. That is the only model confirmed so far; if you run the action on anything else,
[#393](https://github.com/0xAHA/Growatt_ModbusTCP/issues/393) is the place to say so.

Two consequences for how the action behaves:

- Each field is written **individually**, not as a block. Both models above refused a
  multi-register write across this range, and the reference implementation notes that while
  settings registers on that hardware generally require FC `0x10`, the RTC block at 45-50 is
  an exception and does accept single writes.
- The **year is written first**. It is the field that fails when something is wrong, so a
  refusal leaves your clock untouched rather than half-set. An earlier build wrote it last,
  five fields landed, and the inverter reset its clock to the year 2000 rather than keep a
  date it considered inconsistent.

The action reads the clock back afterwards and logs a warning if it does not match.

!!! note "Off-grid (SPF/SPE) uses a different year encoding, not the button"

    The **Inverter Clock** sensor works on off-grid models the same as everywhere else. An
    SPF 5000 ES read against a known-good clock returned `45: 2026, 46: 9, 47: 14, 48: 8,
    49: 20, 50: 29` - the full four-digit year and the same field order as every other
    family, so drift is visible there like anywhere else.

    **Setting it now works too, and takes the opposite form.** Every other confirmed family
    writes the year as two digits and reads it back as four - write 26, read 2026. An
    SPF 3000-6000 ES PLUS, tested directly with a friend watching the front panel, does the
    reverse: writing `26` is accepted, briefly displayed, and then quietly reverted on its
    own; writing `2027` is accepted, displayed, and held. This action already writes
    whichever form your profile needs, so there is nothing to configure -
    [#443](https://github.com/0xAHA/Growatt_ModbusTCP/issues/443) has the full test if
    you want the detail.

    Confirmed on an SPF 3000-6000 ES PLUS. SPE shares the same off-grid clock block with no
    reason so far to expect it differs, but has not been tested directly - if yours behaves
    otherwise, #443 is the place to say so.

---

## Read a register

```yaml
action: growatt_modbus.read_register
data:
  device_id: 1a2b3c4d5e6f7890abcdef1234567890
  register: 1044
  register_type: holding   # or input (default)
```

!!! note "Input and holding are different registers"

    The same address means different things in each space. Holding 43 is the device type
    code; input 43 is phase 2 current. Always set `register_type` deliberately.

## Read a block of registers

```yaml
action: growatt_modbus.get_register_data
data:
  device_id: 1a2b3c4d5e6f7890abcdef1234567890
  register_type: input
  start_address: 0
  count: 50
```

## Write a register

```yaml
action: growatt_modbus.write_register
data:
  device_id: 1a2b3c4d5e6f7890abcdef1234567890
  register: 1044
  value: 2
```

## Write several registers at once

Consecutive registers in a single Modbus transaction. Use this where the inverter expects a
group to change together — time period start and end, for instance — so it never sees a
half-applied state.

```yaml
action: growatt_modbus.write_registers
data:
  device_id: 1a2b3c4d5e6f7890abcdef1234567890
  register: 1080
  values: [1320, 1439, 1]
```

## Scan every register

Writes a CSV covering every range the integration knows about, with the reason each read
failed as well as the values that succeeded. This is what to attach when raising an issue —
see [Diagnostic Actions](../troubleshooting/diagnostic-service.md).

```yaml
action: growatt_modbus.export_register_dump
data:
  connection_type: tcp
  host: 192.168.1.50
  port: 502
  slave_id: 1
  notify: true
  scan_full_vendor_blocks: true  # Include reserved/undocumented words in vendor blocks
```

If your gateway cannot serve large blocks — LoRa bridges especially — add `block_size: 1`.
The scanner retries a block once after a transport disconnect, then records the exception if
the reconnect also fails.
Since v1.7.1 the scanner detects that and drops to single reads on its own, but setting it
explicitly is faster.

Every scan reads holding and input 875–999 and 1125–1249, and WIT/WIS input 8000–8139.
For protocol discovery, `scan_full_vendor_blocks: true` adds the complete VPP blocks,
including reserved words.

Set `scan_firmware_discovered: true` to add the six read-only windows recovered from the
ZABA22 firmware dispatcher. They are explicitly opt-in candidates for live validation and
are labelled with their source in the exported metadata.

Both firmware options have been run on one MIN 6000TL-XH (firmware ZABA23) only. They are
untested on WIT, SPH, MOD and every other family.

Set `scan_firmware_diagnostics: true` separately to issue the exact-count FC03 diagnostic
requests and create the companion diagnostic CSV. Both options are disabled by default and
are skipped when `offgrid_mode: true`.

## Detect grid CT orientation

```yaml
action: growatt_modbus.detect_grid_orientation
data:
  device_id: 1a2b3c4d5e6f7890abcdef1234567890
```

## Set battery mode (VPP)

WIT and MOD models with VPP support, and MIN TL-XH2, where `charge` and `release` are
confirmed and `discharge` and `hold` are not yet tested
([#461](https://github.com/0xAHA/Growatt_ModbusTCP/issues/461)). See the
[WIT Inverter Guide](wit-guide.md).

```yaml
action: growatt_modbus.set_battery_mode
data:
  device_id: 1a2b3c4d5e6f7890abcdef1234567890
  mode: charge        # charge | discharge | hold | release
  power_percent: 50
```

**Use `release` when you are done.** Charge, discharge and hold all switch on VPP control
authority (register 30100) and leave it on. Authority with no active command does not
return the inverter to normal: on a MIN TL-XH it held the inverter in VPP standby with
Load First selected, so the battery barely discharged and the grid carried the house.
`release` clears the remote-power and schedule registers and then the authority, handing
control back to the inverter's own mode
([#460](https://github.com/0xAHA/Growatt_ModbusTCP/pull/460)). It needs only register
30100, so unlike the other modes it also works on MIN TL-XH.

**`hold` brings the battery close to idle, not always to zero.** How close depends on the
model ([#400](https://github.com/0xAHA/Growatt_ModbusTCP/issues/400)):

| Inverter | Battery power during `hold` |
|---|---|
| MOD 10KTL3-XH (DTC 5400) | about 140 W charging, at night with no PV |
| MOD 10KTL3-HU (DTC 5401, APX battery) | 2-3 W charging, with and without PV, at 54 % down to about 19 % SOC |

## Write a time-of-use schedule

Pushes a whole schedule so the inverter follows it even if Home Assistant is offline. Up to
20 periods, and **they must not overlap or touch** — end at `XX:59`, start the next at
`XX:00`. See [Battery & Scheduling](battery-scheduling.md).

!!! warning "This writes the VPP schedule only — it does not clear one set in the app"
    The action writes the VPP time-of-use block (registers 30411 and 30412 upward) on WIT
    inverters. A schedule created in **ShinePhone → Advanced Setting → TimeElectricity
    Price** lives somewhere this action does not reach, and **an all-day period written here
    will not override it**.

    A WIT owner spent an evening on this: a forgotten *Battery First 11:51-15:30, 100%*
    period was charging his battery from the grid at 14-16 kW, and neither Modbus writes nor
    two calls to this action stopped it. Deleting the period inside ShinePhone stopped it
    within one poll ([#448](https://github.com/0xAHA/Growatt_ModbusTCP/issues/448)).

    **If a schedule appears to be ignoring you, check the app first.**

```yaml
action: growatt_modbus.sync_tou_schedule
data:
  device_id: 1a2b3c4d5e6f7890abcdef1234567890
  default_mode: 0
  periods:
    - {start: 0,    end: 119,  power: 100}
    - {start: 120,  end: 1019, power: 1}
    - {start: 1020, end: 1259, power: -100}
```

---

## Set one time-of-use period

For MOD / MID TL3-XH and MIN TL-XH, whose nine TOU periods live in holding registers
3038-3059. The **TOU Period N** Start, End, Priority and Enable entities each make their
own write, so changing a whole period that way takes up to four. This action sets them
together in **one** write.

- Fields you leave out keep what the inverter holds, so `enabled: false` on its own just
  switches a period off.
- If the inverter already holds the requested values, **nothing is written**. An automation
  can call this every day without adding writes. Growatt does not say whether these
  registers are EEPROM-backed, so we avoid writes that change nothing.
- The period is read from the inverter first. If that read fails, nothing is written.
- Not available on firmware that reports VPP V2.05 or later, where these registers no
  longer accept changes (see [Battery & Scheduling](battery-scheduling.md#mod-gen4-tou-schedule-9-slots)).

```yaml
action: growatt_modbus.set_tou_period
data:
  device_id: 1a2b3c4d5e6f7890abcdef1234567890
  period: 1
  start: "18:00"
  end: "22:00"
  priority: battery   # load, battery or grid
  enabled: true
response_variable: tou
```

The response says whether a write was made (`written`) and gives the two register words
(`start_word`, `end_word`).
