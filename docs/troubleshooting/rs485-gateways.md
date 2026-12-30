# RS485-to-TCP Gateways

Most problems that look like integration bugs turn out to be the box between Home Assistant and the inverter. This page collects what has actually been measured on real hardware, with the issue numbers behind each claim.

> A gateway can look correctly configured, pass a casual test, and still be the thing that's broken. Some fail loudly. The dangerous ones fail quietly.

---

## Setup asks what your hardware is

From **v2.0.2**, the TCP setup form has a **Connection hardware** question, and the answer seeds four polling settings:

| Answer | Scan interval | Timeout | Request delay | Block size |
|---|---|---|---|---|
| Dedicated RS485 gateway or not sure | 60 s | 10 s | 250 ms | Auto |
| Growatt ShineWiFi-X / ShineLan or PUSR-class bridge | 120 s | 15 s | 500 ms | 25 registers |
| Growatt ShineWiLan-X2 | 120 s | 10 s | 250 ms | Auto |

Every setting it touches was already adjustable by hand. The question exists because there was no way to know *which* of them mattered before something broke — the defaults suit a dedicated gateway, and on a Growatt WiFi dongle they produce the transaction-ID cascade described below, a minute or two after setup ([#433](https://github.com/0xAHA/Growatt_ModbusTCP/issues/433)).

These are **starting points from field reports, not measured optima.** The evidence behind each row is in the sections that follow, and every value stays editable in **Configure**.

!!! note "Changing it later will not overwrite your own tuning"
    The same question appears in **Configure**. Changing the answer re-applies that hardware's timings — but only to the fields still sitting at their stored value. Anything you edit in the same save is kept as you set it, so a block size you arrived at over an evening survives answering a question about your adapter.

    Existing entries have no stored answer and show "Dedicated RS485 gateway or not sure". That is not a change, so saving does nothing to your settings.

---

## The one setting that matters most

Your gateway must do **Modbus TCP to RTU translation**, not transparent passthrough.

This integration uses `pymodbus`'s `ModbusTcpClient`, which speaks Modbus TCP with MBAP framing. A transparent passthrough forwards raw RTU bytes with no MBAP header, and the client cannot parse them. It will not work at all, no matter how good the hardware is.

That is a **mode setting**, not a hardware quality question. Check it before buying anything or blaming anything else.

### Buying a gateway: check the feature, not the firmware version

Two units from the same manufacturer, even with similar names, can be different product lines with separate firmware and separate behaviour. A version number that works for someone else tells you nothing about a different model.

The question that *is* answerable from a product page:

> Does it offer a genuine **Modbus TCP to RTU** mode with a configurable instruction timeout?

If yes, it will probably work. If it only does transparent passthrough, it cannot work with this integration at all — regardless of build quality, price, or how well it performs for other protocols.

---

## Field-tested hardware

### ✅ Waveshare RS485 TO POE ETH (B) — known good

Firmware V1.523, reported in [#367](https://github.com/0xAHA/Growatt_ModbusTCP/issues/367) on a MID 25KTL3-XH.

| Setting | Value |
|---|---|
| Protocol | `Modbus TCP to RTU` — **not** "None"/transparent |
| Instruction Timeout | 288 ms — must exceed the transmission time of your largest block |
| RS485 Conflict Gap | 20 ms |

Measured: zero short/misaligned reads, 89 sensors populated, two full register scans of 2300 registers across 17 ranges with no read errors, and **26 days of statistics from before the v1.3.7 guard existed with no corrupt values at all**. On this gateway there was never anything to catch.

**Two more settings if you see `Very short frame: 0x0` or null bytes**, contributed from a working install ([#356](https://github.com/0xAHA/Growatt_ModbusTCP/issues/356)):

| Setting | Value | Why |
|---|---|---|
| Multi-Client / Max Socket Client | **1** | The default allows up to 8. Several clients querying one RS485 bus at 9600 baud interleave on the wire and corrupt frames |
| Connection / TCP Idle Timeout | **30-60 s** | A dead session is dropped promptly, so a restarted Home Assistant is not refused while the gateway still holds the old socket |

The first matters more than it sounds. The bus is a single shared medium: a second client is not a second conversation but an interruption of the first, and the resulting fragment arrives as a valid-looking short read rather than as an error.

### ✅ Elfin EW11 / EW11A — known good

Running on the maintainer's own MIN 10000TL-X without issue, and the reference setup most fixes in this integration are verified against. An Elfin EW11 also produced the register readings behind [#326](https://github.com/0xAHA/Growatt_ModbusTCP/issues/326).

Set the work mode so it performs **Modbus TCP to RTU** conversion rather than plain transparent passthrough — see the section above for why that is the one setting that decides whether a gateway can work at all.

The port in the integration must match the EW11's socket port, which is not necessarily 502. On an SPH3600 the connection only worked on **8899** ([#499](https://github.com/0xAHA/Growatt_ModbusTCP/issues/499)), and that reporter's full EW11 settings are in their [setup write-up](https://github.com/Vict20/Growatt-SPH-on-HA-with-Predbat-and-Modbus-integration/blob/main/docs/ew11-setup.md).

One EW11A report ([#309](https://github.com/0xAHA/Growatt_ModbusTCP/issues/309)) showed all entities reading zero, but the same symptom followed the reporter onto a Waveshare adapter, so the gateway was not the cause. They resolved it with a Growatt WiLan-X2.

!!! tip "It can hang after its settings are changed — reboot it"
    Changing the EW11's Modbus or network settings can leave it running but refusing every connection. It stays visible on the network and its web interface may still load, yet nothing can open a Modbus session ([#368](https://github.com/0xAHA/Growatt_ModbusTCP/issues/368)).

    The distinguishing feature is that it survives everything done on the Home Assistant side. That reporter downgraded the integration, restored several backups, and built a second Home Assistant instance from scratch — the fault followed all of it, because none of those touch the gateway. **Rebooting the EW11 fixed it immediately.**

    Reboot the gateway before spending time on anything else whenever data stops arriving and nothing about your inverter has changed.

### ✅ Growatt ShineWiLan-X2 — works, within limits

Growatt's own dongle. It exposes a **local Modbus TCP server on port 502 while keeping its cloud connection**, so you get local data in Home Assistant and the ShinePhone app at the same time — no need to choose. It also buffers data and re-synchronises after a power cut, which no generic serial server does.

!!! warning "It must be the **-X2**"
    The earlier ShineWiLan has **no Modbus TCP server** and cannot be used with this integration at all. Confirmed by a user who swapped modules. If you are buying or asking Growatt for one, the `-X2` suffix is the whole difference.

**The one real limitation:** that local Modbus server is built for light polling, not sustained access from a full integration. A WIT owner saw the connection drop repeatedly under normal polling ([#308](https://github.com/0xAHA/Growatt_ModbusTCP/issues/308)), and WIT is the most register-hungry profile here.

If you see intermittent drops on an X2, raise **scan_interval** before suspecting anything else — 60 s or more, and longer again on WIT. A dedicated RS485 adapter is the answer if you want fast polling; the X2 is the answer if you want one device doing both jobs.

**Inverter clock an hour out.** On one SPM 6000TL-HU with no plant bound yet, the inverter's
clock went an hour behind local time within 40 minutes of being set, and time-of-use windows,
which fire against that clock, started an hour late. With the X2's internet access blocked at
the router and the clock then set on the display, it stayed within seconds for 24 hours and
the TOU window started on time. Whether the offset comes from Growatt's servers or from a time
server with a default time zone isn't known; the block stops both. Local Modbus TCP kept working. The cost is no
cloud or ShinePhone for that logger, and changing the clock yourself for summer time. The X2
has separate Wi-Fi and Ethernet MAC addresses, so block both. Router examples are in
[#537](https://github.com/0xAHA/Growatt_ModbusTCP/issues/537). Writing the clock from Home
Assistant on a schedule instead doesn't work: the X2 overwrites it, and each write uses an
EEPROM cycle.

Working setups reported in [#309](https://github.com/0xAHA/Growatt_ModbusTCP/issues/309) (after two third-party adapters were ruled out) and [#336](https://github.com/0xAHA/Growatt_ModbusTCP/issues/336) on MOD/MID XH.

### ⚠️ PUSR / ShineWiFi-class serial bridges — replay stale frames

Reported in [#360](https://github.com/0xAHA/Growatt_ModbusTCP/issues/360) and [#367](https://github.com/0xAHA/Growatt_ModbusTCP/issues/367).

These can return **a complete, valid response to an earlier request** when answering the current one. Measured at roughly **one poll in three**, with 30 of 31 mismatches returning exactly 125 registers regardless of what was asked for.

Since v1.3.7 the integration detects this and discards the frame, so the data is safe — but you will see `Short/misaligned read at N: got X of Y registers` warnings. If you are on an older version, this is the failure mode that published a serial-number fragment as 85,893,614.8 W of AC power.

A replayed frame of the *same* length is caught one layer lower instead, as a transaction ID mismatch — see [Are the transaction IDs exactly one behind?](#diagnosing-your-own-gateway) below. A ShineWiFi-X USB dongle produced that signature in [#433](https://github.com/0xAHA/Growatt_ModbusTCP/issues/433). Note these dongles also serve Growatt's cloud through the same RS485 master, so the integration is never the only thing asking questions.

Two settings materially improved a PUSR unit on #360:

| Setting | Change | Why |
|---|---|---|
| TCP timeout | disabled → **30 s** | With it disabled, dead sessions are never reaped and eventually every connection slot is held by a connection to nobody |
| UART AutoFrame | disabled → **100 ms** | Frame fragmentation causes the parser to lock onto the wrong byte offset and read a nonsense unit ID |

### ❌ Olimex ESP32-POE-ISO + `esphome_modbus_bridge` — unstable

Reported in [#367](https://github.com/0xAHA/Growatt_ModbusTCP/issues/367). Repeated dropouts, TCP host unreachable for two to three minutes at a time, recovering on its own with no pattern tied to load, time of day or PV production. RS485 bias resistors made no difference, which pointed at the network side rather than the serial side. Replaced with the Waveshare above.

---

## Diagnosing your own gateway

**Does nothing answer at all?** If every read times out, on every unit ID, from the
integration and from a standalone client alike, with no Modbus *exception* ever coming back,
nothing on that wire is answering. A wrong unit ID or unsupported register still gets a
reply, just a refusal. Look at the inverter's own side before the gateway:

- **Baud rate.** Growatt documents the RS485 port as 9600 *or* 38400 baud (VPP register
  30113). A gateway at the wrong speed produces exactly this silence.
- **Communication address**, on the inverter's display. It can be anything up to 247, not
  only 1.

A MID 30KTL3-XH on a correctly configured Waveshare, wired to COM pins 3/4, answered nothing
until both the gateway's baud rate and the inverter's address were changed to match
([#459](https://github.com/0xAHA/Growatt_ModbusTCP/issues/459)).

**Is it replaying stale frames?** Look for `Short/misaligned read` warnings. Note whether the count returned is *larger* than requested — a reply longer than the request cannot be a truncation, and points at a replayed earlier response.

**Are the transaction IDs exactly one behind?** A log full of

```text
ERROR: request ask for transaction_id=196 but got id=195, Skipping.
ERROR: request ask for transaction_id=198 but got id=197, Skipping.
```

is a different fault from the replayed frames above, and the distinguishing feature is that the gap is **always one**, never two or random. That is not corruption — it is a slow gateway answering a request twice:

1. A read goes out. The gateway takes longer to answer than the **Connection Timeout**.
2. pymodbus stops waiting and re-sends the request. It reuses the *same* transaction ID on a retry — the ID is assigned before the retry loop, not inside it.
3. The gateway, which was never dead, eventually answers **both** copies.
4. One answer satisfies the retry; the second is left in the receive buffer.
5. The next read asks for ID N+1, finds N waiting, and skips it.

Every answer in the stream now belongs to the previous question, so reads keep timing out, which causes more retries, which leaves more stale answers. It is self-sustaining: communication is normal for the first half-minute after the gateway is restarted and then never recovers on its own. Reported on a ShineWiFi-X in [#433](https://github.com/0xAHA/Growatt_ModbusTCP/issues/433), where a fresh socket showed the same signature at `2 / 1` — the counter restarts at 1 and the second transaction is already behind.

The root cause is response latency exceeding the timeout, so the fix is upstream of the mismatches: **take Max Register Block Size down** (a 125-register read is far less likely to be answered in time than five short ones), **raise Modbus Request Delay** to 500-1000 ms, and **raise Scan Interval**. Raising the Connection Timeout also stops the retry duplicating the request, but a genuinely wedged read then costs a minute before the poll gives up — try the other three first.

Quickest route: set **Connection hardware** to the Growatt dongle option in **Configure**, which applies all four in one step — see [Setup asks what your hardware is](#setup-asks-what-your-hardware-is).

!!! info "A gateway that hangs up is reconnected to immediately"
    Two failures look similar in a log and are not the same thing. A gateway that stops
    *answering* is usually busy, and opening another socket queues behind whatever is
    stalling it — so from the second consecutive failure the integration waits before
    reconnecting, 2 s doubling to 32 s.

    A gateway that **closes** the connection is different: there is nothing to queue behind,
    and the only way back is a new socket. From **v2.0.3** that case skips the wait entirely.

    Before v2.0.3 both were treated the same, which on a ShineWiFi-X that drops its end
    regularly meant a blip that used to be recovered mid-poll took the entities offline
    instead ([#433](https://github.com/0xAHA/Growatt_ModbusTCP/issues/433)). If you are on
    v1.10.0 through v2.0.2 and see `not reconnecting yet: ...s of the post-failure quiet
    window remain` in a debug log, that is this.

!!! warning "Smaller blocks do not always help this dongle"
    On the ShineWiFi-X in [#433](https://github.com/0xAHA/Growatt_ModbusTCP/issues/433) the preset above was **not** enough. With 25-register blocks the log filled with frames of **125 and 20 registers** answering requests for four to eight — sizes nothing in the poll asks for, so they are not truncations of our reads. 17 of 200 requests (8%) came back as somebody else's answer.

    That points at the dongle putting its own Modbus traffic on the same session, which no setting on this side controls. Since **v2.0.2-b7** a discarded frame is re-read once instead of costing the whole block, which recovers most of them — the data was never at risk, but the reads were being lost.

    If it still drops out after that, the durable fix is a dedicated RS485 adapter rather than the dongle's local server.

**Is latency per-request or per-register?** This decides whether a smaller block size helps or hurts. Read the same register range at several block sizes and compare total time:

- If time scales with the number of registers, smaller blocks help.
- If time is roughly **fixed per request**, smaller blocks are much worse.

On the PUSR unit in #367, 113 registers cost the same as 1 — every read landed in one of two clusters ~500 ms apart, which looks like an internal scheduling tick. Block size 1 would have meant ~113 requests of ~0.8 s each in place of a single 1.3 s read. **Block size 25 was kept.**

**Careful measuring latency from logs.** A 15-18 s figure reported on #367 turned out to be the integration's own failure cycle — a 10 s timeout plus reset and retry — not gateway latency. Measure with raw sockets and the integration disabled.

**Read the failure type before anything else.** A register scan records why each read failed, and the two common answers mean opposite things:

| In the scan's Status column | Meaning |
|---|---|
| `ConnectionException` on **every** row | The TCP socket never opened. Nothing about registers, block sizes or profiles applies — the gateway is unreachable or refusing connections |
| `ModbusIOException`, short reads, or a mix of successes and failures | The connection works and the conversation is failing. Now block size, pacing and gateway settings are worth tuning |

The first case is worth checking first because it is quick to confirm and rules out everything else. In [#368](https://github.com/0xAHA/Growatt_ModbusTCP/issues/368) all 2425 rows carried the same `ConnectionException`, which meant no amount of integration tuning could have helped — and the reporter had already downgraded, restored backups and rebuilt Home Assistant before that was spotted.

**A setting that will not stick, while sensors read fine.** Gateways and dataloggers commonly close a connection that has been idle for a while. Reads recover from that transparently — the next poll reconnects and retries — so the symptom is one-sided and easy to misread: sensors keep updating normally while a switch, number or select silently reverts. It shows up most often on the first change made after a quiet period. From v1.6.2 writes reset and retry on a dropped socket the same way reads always have ([#375](https://github.com/0xAHA/Growatt_ModbusTCP/issues/375)). On earlier versions, making the change a second time straight away usually works, because the connection is live by then.

**Tuning has a floor, and it is the wiring.** Block size, pacing and gateway settings can only make the best of the signal that arrives. If reads keep failing after you have taken block size down and the Modbus delay up, the problem is likely physical:

- **Termination.** RS485 wants a 120 Ω resistor at each end of the run — the two ends, not every device. Without it, signals reflect off the unterminated ends and corrupt the frames behind them. Most gateways have a jumper or DIP switch to enable an internal terminator.
- **Cable and routing.** Use a twisted pair for A/B, keep the run away from anything switching high current, and avoid star topologies — RS485 is a daisy chain.
- **Where the noise is.** An inverter's own power stage is an electrically hostile neighbour, and the gateway is usually mounted right next to it.

Reported in [#370](https://github.com/0xAHA/Growatt_ModbusTCP/issues/370): sustained transport errors every 2-3 minutes across two multi-hour sessions on a bus with no termination, wired directly alongside the inverter's power stage — with the integration already at block size 10 and a 1000 ms delay, which is as far as tuning goes.

Two symptoms point this way rather than at settings:

- **Failures that recur on a rough interval regardless of what you are doing** — the same rate whether polling normally, writing settings, or running a scan
- **Diagnostics showing `recoveries_this_poll` at its ceiling.** The integration allows two connection recoveries per poll. At the limit, whatever is read late in the cycle gets no retry at all, so the last blocks read look far worse than the link actually is

**Symptom survives a gateway swap?** Then the gateway is not the variable. One reporter saw every entity read zero on an EW11A, fitted a Waveshare, and got exactly the same result — which ruled out both adapters in a single step and pointed at the inverter side instead ([#309](https://github.com/0xAHA/Growatt_ModbusTCP/issues/309)). Swapping hardware is slow, but it is decisive in a way that reading logs often is not.

**Running a register scan?** Disable the integration entry first (**⋮ → Disable**, don't delete), wait ~30 s, then scan. The scanner opens a second connection, and on a sensitive gateway that contends with the poller. A scan taken while polling came back with 9 successful reads out of 1304 rows, every range reporting "no response" on a device that was working fine.

Then **select the entry under "Config entry" instead of typing host and port**, so the scan reuses the slave ID, Modbus delay and block size that already work on this gateway. Typing the connection by hand falls back to defaults — 125-register reads at 250 ms — which is exactly the request pattern the tuning existed to avoid, and it produces an equally empty scan for the opposite reason. Selecting a disabled entry is supported from v1.5.2; before that it silently forced the manual path.

---

## Does a persistent connection cause this?

No — and this was tested directly.

The integration holds one socket per host:port across polls. It was suspected of allowing a stale frame to linger in the buffer, but the clean Waveshare setup uses **the same shared connection and the same 60 s interval** with zero mismatches. A persistent socket is not the mechanism; it is what exposes a gateway that replays. Since v1.3.7 a detected mismatch also drains the receive buffer, so a misaligned stream does not persist into the next read.

| Gateway | Socket | Result |
|---|---|---|
| ShineWiFi-class | persistent | mismatch ~1 poll in 3 |
| ShineWiFi-class | fresh per read | 21/21 clean |
| Waveshare RS485 TO POE ETH (B) | persistent | clean |

---

## Two *integrations* on one adapter — only one of them will work

A USB RS485 adapter can be opened by **one program at a time**. If another Growatt
integration is installed and reading the same adapter, this one gets nothing: every read
times out, no sensor ever populates, and the symptom is identical to a wrong unit ID or bad
wiring.

Reported in [#432](https://github.com/0xAHA/Growatt_ModbusTCP/issues/432), where the same
adapter and unit ID were demonstrably working in another integration at the same time — which
is exactly what made it look like our problem.

**Disable or remove the other integration, then reload this entry.** Not just its entities —
the integration itself, so it releases the port.

The "no response since setup" repair notice lists this among the causes to check. It is not
the same thing as the section below, which is about several inverters inside *this*
integration sharing one bus.

---

## Two or more inverters on one adapter

If you run several inverters as separate integration entries over **one** USB-RS485 adapter or one gateway, they share a single physical bus. Only one master can be talking at a time.

The integration handles this for you, so there is nothing to configure:

- **TCP:** every entry on the same host:port shares one connection and one lock, so their reads queue rather than interleave.
- **Serial:** every entry on the same adapter shares one lock, even if the entries name it differently (`/dev/ttyUSBn`, `by-id` or `by-path`). Each entry still opens the port for itself. When it has finished it closes the port again, so the next entry can open it.

**Serial setups need v2.0.7-b9 or later for this.** Before that, each serial entry locked only itself. Polling usually got through because it retries. Actions such as **Sync Inverter Time** and **Get Register Data** don't retry, so they could fail for every entry but one with `Could not open the serial port` ([#501](https://github.com/0xAHA/Growatt_ModbusTCP/issues/501)). If you have two entries on one adapter and see that, update first.

**When one inverter goes offline, the others keep polling (v2.0.8 or later).** A serial poll
retries up to three times, but it now gives the bus back during the pause between tries,
and an inverter that already failed its last poll gets one try per cycle rather than
three. Before this, one inverter going to sleep at dusk could hold the bus for longer
than the 60 s the other entries wait. They then skipped polls with `Modbus bus busy ...
(lock timeout after 60s)` and went unavailable while still producing
([#501](https://github.com/0xAHA/Growatt_ModbusTCP/issues/501)). A single try can still
take several timeouts on a model that reads many register blocks, so keep the entry's
**timeout** short, a few seconds, on a shared adapter.

**A sleeping or waking inverter gives the bus up sooner (v2.0.9-b2 or later).** A poll
now ends at the first register block that gets no reply at all, if that block normally
answers and nothing else has answered in that poll, as when the inverter has gone to sleep.
While an inverter is waking up after being unreachable, a poll ends at the first silent
block whatever answered before it. One MOD TL3-X waking at dawn answered its live data and
then ignored its settings reads for over a minute, holding the bus for 91.5 s, and stayed
half-awake for about nine minutes after that
([#515](https://github.com/0xAHA/Growatt_ModbusTCP/issues/515)). From v2.0.9-b3 the waking
state lasts until a poll gets through with no silent block, or 15 minutes after the
inverter first answers, whichever comes first. The live data from a cut-short poll is still
published, and the rest is read on a later poll. A Modbus error reply counts as an answer,
so an inverter rejecting an address it does not have is not cut short. Writes are not part
of a poll: a write made while the other inverter is waking waits for the bus, then runs in
full.

From v2.0.9-b5, a write to the inverter that is itself still waking skips its optional
reads beforehand: the check that the value is already set and, on MOD, the read of
holding 2. On the same MOD TL3-X each of those timed out at 12 s before the write was sent.
The write and its read-back still run. Holding 2 uses the last value read since Home
Assistant started.

From v2.0.9-b6, the model, serial and firmware are read on the first poll
after waking ends, not while the inverter is still waking. Half-way through waking, the
same MOD TL3-X returned its firmware as `xx1.0`; read once awake it was `DL1.0`.

### WIT: every unit answers on address 1, whatever ShineTools says

Sharing a bus depends on each inverter having its own Modbus address. **On the WIT HU15 the
EMS/VPP RS485 address cannot be changed** - confirmed on firmware `3030` and `5050`, across
two units. Setting the EMS COM address to 2, and separately to 3, in ShineTools was accepted
and then read back as 1, and a standalone Modbus client found each unit answering only on 1
([#414](https://github.com/0xAHA/Growatt_ModbusTCP/issues/414)).

So **two such WITs on one shared RS485 bus collide**: both answer every request addressed to
1, and neither reads reliably. It looks like an intermittent fault between the two, and the
tell is that unplugging either inverter's RS485 line immediately steadies the other.
Separate TCP ports or separate IPs on the network side do not help if the RS485 side behind
them is one bus.

Give each unit an RS485 bus of its own - a separate adapter, or a separate channel on a
multi-channel gateway where that channel is genuinely its own bus rather than a shared one.
The only other route is Growatt's own parallel / master-slave arrangement. Growatt does not
publish firmware changelogs, so whether a later release honours the setting is unknown; test
it with a standalone client before relying on it.

### Two adapters: check they are actually two

The most common cheap USB-RS485 adapters use the **CH340** chip (USB vendor `1a86`), and CH340s ship **without a serial number**. That has two consequences if you own two of them:

- Their `/dev/serial/by-id/` names do not distinguish them — you may see one entry, or two that differ only by an index that can move.
- Their `/dev/ttyUSBn` numbers are assigned in enumeration order and **swap between reboots**.

So it is entirely possible to configure two entries that both point at the *same* adapter under different names, leaving the second adapter unused. On versions before v2.0.7-b9 the symptom is one entry working and the other failing with:

```
[Errno 11] Could not exclusively lock port /dev/ttyUSB3: Resource temporarily unavailable
```

From v2.0.7-b9 the entries recognise the shared port and take turns, so that error no longer appears. Instead, the inverter on the unused adapter never answers, and its entry stays unavailable. To check, run:

```bash
ls -l /dev/serial/by-id/ /dev/serial/by-path/
```

Both listings show what each name resolves to. If two entries land on the same `ttyUSBn`, that is the problem.

**For adapters without a serial number, prefer `/dev/serial/by-path/`.** It identifies the physical USB socket rather than the device, so it stays stable across reboots *and* distinguishes two identical adapters — which `by-id` cannot. Use `by-id` when the adapter does have a serial number (FTDI adapters usually do); it survives being moved to a different socket.

Two consequences worth knowing:

- **Polls queue, they do not overlap.** With several inverters the effective cycle is the sum of their polls. If a single poll takes 8 s, three inverters need an interval comfortably above 24 s.
- **A slow or failing inverter slows the others**, because they wait for the bus. If one entry is much worse than the rest, disable it and see whether the others recover — that isolates the problem device quickly.

Raising the scan interval is the main lever here, exactly as it is for a single unit.

---

## High CPU while the inverter is off

Reported in [#529](https://github.com/0xAHA/Growatt_ModbusTCP/issues/529): a MIN on a USB
RS485 adapter held a CPU core at 95-98% for hours after the inverter powered down at night.
Disabling the integration did not stop it; only a restart did.

The likely cause is noise. With the inverter off, nothing drives the A/B lines, and some
adapters read the floating bus as a steady stream of random bytes. The Modbus library
waited for a valid reply in that stream with no time limit.

From **v2.0.9-b6**, a serial read gives up after twice the configured timeout, or once more
bytes have arrived than any Modbus reply can hold. The read then fails like any other
timeout. The first time this happens, the log gets one warning:
`giving up on a reply ... usually noise on an idle RS485 bus`.

**Bias resistors** on the adapter hold an idle bus in a defined state, so a dead bus reads as
silence instead of noise. Some adapters have them built in or on a switch or jumper.

---

## Gaps in the graph are the fix, not the fault

Since **v1.6.6** a register that could not be read is published as **unavailable** for that poll, not as `0`.

If you upgraded from an older version, occasional short gaps in your solar or battery graphs are the same dropped frames you always had — they are simply no longer disguised. Before, a single failed block read produced a vertical drop to 0 W and back within one poll, with nothing logged as an error, because from Home Assistant's side the poll had succeeded.

Zero is not a neutral placeholder. It is a plausible measurement, it enters long-term statistics, and afterwards it cannot be told apart from a real one. A gap is unambiguous.

**A genuine zero is still recorded.** Night-time, standby and a truly idle string all still read 0.

### Telling the two apart

This matters when you are judging whether a change actually helped:

| What you see | What it means |
|---|---|
| Vertical drop to 0 and back, **one sample** | Pre-v1.6.6 behaviour — upgrade |
| **Gap**, one or two samples | A dropped frame. Normal on a serial bus; reduce by raising the scan interval |
| **Flat-bottomed dip** across several consecutive polls, with voltage and current still reporting plausible values | Not a comms fault. The inverter reported this — see below |

The third row is the one most often misread as a communication problem. If the reads had failed, every sensor in that block would be gapped together; values that are present, low, and consistent with each other came from the inverter.

To find out why the inverter backed off, overlay **Battery SOC**, **Battery Power**, **Load Power** and **Inverter Status** on the same window — on most profiles these are read in the same block as the PV registers, so they also confirm the read succeeded. A full battery with a low load is the common answer: the inverter has nowhere to send the energy and throttles the MPPT, which is correct behaviour.

Do not use the Growatt cloud app to cross-check a short dip. ShinePhone stores 5-minute averages, so a 30-second event is smoothed to roughly a 10% dent — it cannot confirm or rule out anything at that timescale. Your own recorder has far better resolution.

Occasional dropped frames are normal on RS485 and cannot be eliminated entirely. Raising the scan interval reduces how often they happen by reducing how many reads you make — the failure rate per read stays the same.

---

## Keeping the cloud app working

You do not necessarily have to choose. On both systems in #367 the inverter has a **`SYS COM` port separate from the USB port the ShineWiFi dongle occupies**, so a second RS485 master can run alongside the stock dongle. Home Assistant gets a local Modbus path, and the dongle keeps feeding Growatt's own app.

Note this is one local path and one cloud path — not two paths into Home Assistant. If you keep the dongle, be aware the Growatt cloud can overwrite local writes to control registers within seconds; the integration logs a `Write reversion detected` warning when it sees this.

### Sharing one port with a broker (community tool)

If your inverter has only one free port, [growatt-rtu-broker](https://github.com/l4m4re/growatt-rtu-broker)
by @l4m4re runs on a Raspberry Pi between the inverter and everything that talks to it: a
Shine dongle and one or more Home Assistant instances share a single RS485 link, each
connection optionally read-only. It also has a sniffer port that logs the traffic between
the dongle and the inverter, which shows exactly what the Growatt app and portal write.
It is experimental and third-party, and has not been tested with this integration by us
([#458](https://github.com/0xAHA/Growatt_ModbusTCP/issues/458)).
