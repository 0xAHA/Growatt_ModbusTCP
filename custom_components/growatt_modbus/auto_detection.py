"""
Auto-Detection System for Growatt Inverters

This module implements automatic inverter type detection similar to the
solax-modbus plugin's async_determineInverterType function.

It reads the inverter's serial number and model information to automatically
select the correct profile.
"""

import logging
from typing import NamedTuple, Optional, Tuple

from homeassistant.core import HomeAssistant

from .device_profiles import INVERTER_PROFILES, get_profile
from .growatt_modbus import GrowattModbus

_LOGGER = logging.getLogger(__name__)


def detect_profile_from_model_name(model_name: str) -> Optional[str]:
    """
    Match a model name string to a profile key.
    
    Args:
        model_name: Model name read from inverter (e.g., "MIN 10000TL-X")
    
    Returns:
        Profile key or None if no match
    """
    if not model_name:
        return None
    
    # Normalize model name for comparison
    model_upper = model_name.upper().replace("-", "").replace(" ", "")
    
    # Model name patterns to profile mappings
    patterns = {
        # MIC series - Micro inverters
        'MIC600': 'mic_600_3300tl_x',
        'MIC750': 'mic_600_3300tl_x',
        'MIC1000': 'mic_600_3300tl_x',
        'MIC1500': 'mic_600_3300tl_x',
        'MIC2000': 'mic_600_3300tl_x',
        'MIC2500': 'mic_600_3300tl_x',
        'MIC3000': 'mic_600_3300tl_x',
        'MIC3300': 'mic_600_3300tl_x',
        'MIC2500MTL': 'mic_2500_5500mtl_s',
        'MIC3000MTL': 'mic_2500_5500mtl_s',
        'MIC3500MTL': 'mic_2500_5500mtl_s',
        'MIC4000MTL': 'mic_2500_5500mtl_s',
        'MIC4200MTL': 'mic_2500_5500mtl_s',
        'MIC4200': 'mic_2500_5500mtl_s',
        'MIC5000MTL': 'mic_2500_5500mtl_s',
        'MIC5500MTL': 'mic_2500_5500mtl_s',
        
        # MIN series
        'MIN3000': 'min_3000_6000_tl_x',
        'MIN4000': 'min_3000_6000_tl_x',
        'MIN5000': 'min_3000_6000_tl_x',
        'MIN6000': 'min_3000_6000_tl_x',
        'MIN7000': 'min_7000_10000_tl_x',
        'MIN8000': 'min_7000_10000_tl_x',
        'MIN9000': 'min_7000_10000_tl_x',
        'MIN10000': 'min_7000_10000_tl_x',
        
        # TL-XH series
        'TLXH3000': 'tl_xh_3000_10000',
        'TLXH5000': 'tl_xh_3000_10000',
        'TLXH6000': 'tl_xh_3000_10000',
        'TLXH8000': 'tl_xh_3000_10000',
        'TLXH10000': 'tl_xh_3000_10000',
        'TLXHUS': 'tl_xh_us_3000_10000',
        
        # MID series
        'MID15000': 'mid_15000_25000tl3_x',
        'MID17000': 'mid_15000_25000tl3_x',
        'MID20000': 'mid_15000_25000tl3_x',
        'MID22000': 'mid_15000_25000tl3_x',
        'MID25000': 'mid_15000_25000tl3_x',

        # SPH series (single-phase hybrid)
        'SPH3000': 'sph_3000_6000',
        'SPH3600': 'sph_3000_6000',
        'SPH4000': 'sph_3000_6000',
        'SPH5000': 'sph_3000_6000',
        'SPH6000': 'sph_3000_6000',
        'SPH7000': 'sph_7000_10000',
        'SPH8000': 'sph_7000_10000',
        'SPH9000': 'sph_7000_10000',
        'SPH10000': 'sph_7000_10000',
        
        # SPH TL3 series (three-phase hybrid) - MUST CHECK BEFORE SPH
        'SPHTL3': 'sph_tl3_3000_10000',
        'SPH3000TL3': 'sph_tl3_3000_10000',
        'SPH4000TL3': 'sph_tl3_3000_10000',
        'SPH5000TL3': 'sph_tl3_3000_10000',
        'SPH6000TL3': 'sph_tl3_3000_10000',
        'SPH7000TL3': 'sph_tl3_3000_10000',
        'SPH8000TL3': 'sph_tl3_3000_10000',
        'SPH9000TL3': 'sph_tl3_3000_10000',
        'SPH10000TL3': 'sph_tl3_3000_10000',
        
        # MOD series
        'MOD6000': 'mod_6000_15000tl3_xh',
        'MOD8000': 'mod_6000_15000tl3_xh',
        'MOD10000': 'mod_6000_15000tl3_xh',
        'MOD12000': 'mod_6000_15000tl3_xh',
        'MOD15000': 'mod_6000_15000tl3_xh',

        # WIT series (three-phase hybrid residential)
        'WIT4000': 'wit_4000_15000tl3',
        'WIT5000': 'wit_4000_15000tl3',
        'WIT6000': 'wit_4000_15000tl3',
        'WIT8000': 'wit_4000_15000tl3',
        'WIT10000': 'wit_4000_15000tl3',
        'WIT12000': 'wit_4000_15000tl3',
        'WIT15000': 'wit_4000_15000tl3',

        # SPE series (single-phase hybrid, 8-12kW, SPF protocol)
        'SPE8000': 'spe_8000_12000_es',
        'SPE10000': 'spe_8000_12000_es',
        'SPE12000': 'spe_8000_12000_es',
        'SPE8K': 'spe_8000_12000_es',
        'SPE10K': 'spe_8000_12000_es',
        'SPE12K': 'spe_8000_12000_es',

    }
    
    # Try to find a match - check longer patterns first to match specific models
    for pattern, profile_key in sorted(patterns.items(), key=lambda x: len(x[0]), reverse=True):
        if pattern in model_upper:
            _LOGGER.info(f"Matched model '{model_name}' to profile '{profile_key}'")
            return profile_key
    
    _LOGGER.warning(f"No profile match found for model name: {model_name}")
    return None


async def async_read_serial_number(
    hass: HomeAssistant,
    client: GrowattModbus,
    device_id: int = 1
) -> Optional[str]:
    """
    Read inverter serial number from holding registers.
    
    Args:
        hass: HomeAssistant instance
        client: GrowattModbus client
        device_id: Modbus device ID (default 1)
    
    Returns:
        Serial number string or None
    """
    try:
        # Read 10 registers starting at address 23
        result = await hass.async_add_executor_job(
            client.read_holding_registers, 23, 10
        )

        if result is None:
            _LOGGER.debug("Error reading serial number: no response")
            return None

        # Convert registers to string
        serial_bytes = []
        for register in result:
            high_byte = (register >> 8) & 0xFF
            low_byte = register & 0xFF
            serial_bytes.extend([high_byte, low_byte])
        
        # Convert bytes to string and strip null characters
        serial_number = bytes(serial_bytes).decode('ascii', errors='ignore').strip('\x00').strip()
        
        if serial_number:
            _LOGGER.debug(f"Read serial number: {serial_number}")
            return serial_number
        
        return None
        
    except Exception as e:
        _LOGGER.debug(f"Exception reading serial number: {str(e)}")
        return None


async def async_read_model_name(
    hass: HomeAssistant,
    client: GrowattModbus,
    device_id: int = 1
) -> Optional[str]:
    """
    Read inverter model name from holding registers.
    
    Args:
        hass: HomeAssistant instance
        client: GrowattModbus client
        device_id: Modbus device ID (default 1)
    
    Returns:
        Model name string or None
    """
    try:
        # Read 5 registers starting at address 0
        result = await hass.async_add_executor_job(
            client.read_holding_registers, 0, 5
        )

        if result is None:
            _LOGGER.debug("Error reading model name: no response")
            return None

        # Convert registers to string
        model_bytes = []
        for register in result:
            high_byte = (register >> 8) & 0xFF
            low_byte = register & 0xFF
            model_bytes.extend([high_byte, low_byte])
        
        # Convert bytes to string and strip null characters
        model_name = bytes(model_bytes).decode('ascii', errors='ignore').strip('\x00').strip()
        
        if model_name:
            _LOGGER.debug(f"Read model name: {model_name}")
            return model_name
        
        return None
        
    except Exception as e:
        _LOGGER.debug(f"Exception reading model name: {str(e)}")
        return None


async def async_read_dtc_code_offgrid(
    hass: HomeAssistant,
    client: GrowattModbus,
    device_id: int = 1
) -> Optional[int]:
    """
    Read DTC (Device Type Code) from OffGrid protocol registers.

    OffGrid inverters (SPF series) use a different register layout than VPP 2.01.
    CRITICAL: Reading VPP registers (30000+, 31000+) causes POWER RESETS on SPF inverters!

    OffGrid DTC locations (Protocol v0.11):
    - Input register 44 (PRIMARY per Protocol v0.11)
    - Holding register 43 (FALLBACK)
    - Input register 34 (LEGACY - now used for ac_current in newer protocol)

    Args:
        hass: HomeAssistant instance
        client: GrowattModbus client
        device_id: Modbus device ID (default 1)

    Returns:
        DTC code (int) or None if read fails
    """
    # SPF OffGrid DTC codes (Protocol v0.11): only these values are valid at input 44.
    # V1.39 grid-tied inverters (MIN, SPH, etc.) use input 44 for TP (tracker/phase count),
    # which is non-zero but not a DTC — accepting it here would short-circuit before holding 43.
    _SPF_DTC_CODES = (3400, 3401, 3402, 3403)

    # Try input register 44 first (Protocol v0.11 standard — SPF only)
    try:
        result = await hass.async_add_executor_job(
            client.read_input_registers, 44, 1
        )

        if result is not None and len(result) > 0:
            dtc_code = result[0]
            if dtc_code and dtc_code in _SPF_DTC_CODES:
                _LOGGER.info(f"✓ OffGrid DTC Detection - Read DTC code: {dtc_code} from input register 44")
                return dtc_code
            elif dtc_code and dtc_code > 0:
                _LOGGER.debug(f"Input register 44 returned {dtc_code} — not an SPF DTC code (likely TP field), continuing to holding 43")

    except Exception as e:
        _LOGGER.debug(f"Could not read DTC from input register 44: {str(e)}")

    # Fallback to holding register 43
    try:
        result = await hass.async_add_executor_job(
            client.read_holding_registers, 43, 1
        )

        if result is not None:
            dtc_code = result[0]
            if dtc_code and dtc_code > 0:
                _LOGGER.info(f"✓ OffGrid DTC Detection - Read DTC code: {dtc_code} from holding register 43")
                return dtc_code

    except Exception as e:
        _LOGGER.debug(f"Could not read DTC from holding register 43: {str(e)}")

    # Legacy: Try input register 34 (backward compatibility - this register now used for ac_current)
    try:
        result = await hass.async_add_executor_job(
            client.read_input_registers, 34, 1
        )

        if result is not None and len(result) > 0:
            dtc_code = result[0]
            if dtc_code and dtc_code > 0 and dtc_code in (3400, 3401, 3402, 3403):  # Only accept valid SPF DTC codes
                _LOGGER.info(f"✓ OffGrid DTC Detection - Read DTC code: {dtc_code} from input register 34 (legacy)")
                return dtc_code

    except Exception as e:
        _LOGGER.debug(f"Could not read DTC from input register 34: {str(e)}")

    _LOGGER.debug("No OffGrid DTC found in registers 44, 43, or 34")
    return None


async def async_read_dtc_code(
    hass: HomeAssistant,
    client: GrowattModbus,
    device_id: int = 1
) -> Optional[int]:
    """
    Read DTC (Device Type Code) from VPP 2.01 holding register 30000.

    WARNING: This register causes POWER RESETS on OffGrid inverters (SPF series)!
    Use async_read_dtc_code_offgrid() first to safely detect OffGrid models.

    This is the standard DTC location for VPP 2.01 protocol inverters.

    Args:
        hass: HomeAssistant instance
        client: GrowattModbus client
        device_id: Modbus device ID (default 1)

    Returns:
        DTC code (int) or None if read fails
    """
    try:
        # Read DTC from holding register 30000
        result = await hass.async_add_executor_job(
            client.read_holding_registers, 30000, 1
        )

        if result is None:
            _LOGGER.warning("Failed to read DTC code from register 30000: no response")
            return None

        dtc_code = result[0]
        if dtc_code and dtc_code > 0:
            _LOGGER.info(f"✓ VPP DTC Detection - Read DTC code: {dtc_code} from holding register 30000")
            return dtc_code
        else:
            _LOGGER.warning(f"DTC code register 30000 returned 0 or invalid value: {dtc_code}")
            return None

    except Exception as e:
        _LOGGER.warning(f"Exception reading DTC code from register 30000: {str(e)}")
        return None


async def async_read_protocol_version(
    hass: HomeAssistant,
    client: GrowattModbus,
    device_id: int = 1
) -> Optional[int]:
    """
    Read VPP Protocol Version from holding register 30099.

    Returns:
        - 200: V2.00
        - 201: V2.01
        - 202: V2.02
        - 0 or None: Legacy protocol (V1.39/V3.05) - no V2.01 support

    Args:
        hass: HomeAssistant instance
        client: GrowattModbus client
        device_id: Modbus device ID (default 1)

    Returns:
        Protocol version code (int) or None if not readable
    """
    try:
        # Read protocol version from holding register 30099
        result = await hass.async_add_executor_job(
            client.read_holding_registers, 30099, 1
        )

        if result is None:
            _LOGGER.debug("Protocol version register 30099 not readable (legacy inverter)")
            return None

        protocol_version = result[0]

        if protocol_version == 0:
            _LOGGER.info(f"✓ Protocol version check - Register 30099 = 0 (Legacy protocol, no V2.01 support)")
            return 0
        elif protocol_version in (200, 201, 202):
            version_str = f"V{protocol_version // 100}.{protocol_version % 100:02d}"
            _LOGGER.info(f"✓ Protocol version check - Register 30099 = {protocol_version} (Protocol {version_str})")
            return protocol_version
        else:
            _LOGGER.warning(f"Unexpected protocol version value: {protocol_version}")
            return protocol_version

    except Exception as e:
        _LOGGER.debug(f"Exception reading protocol version from register 30099: {str(e)}")
        return None


# ============================================================================
# DTC REGISTRY — single source of truth for Device Type Code → profile
# ============================================================================
#
# Two separate facts live in each entry, and conflating them was a real bug.
#
#   The DTC is read from the device, so it identifies the *model* reliably.
#   Whether the profile we point that model at is *correct* is a different
#   question — and for most entries here it has never been checked against real
#   hardware. It came from Growatt's VPP 2.03 Table 3-1 model list alone.
#
# The scanner used to report "Very High" confidence for any DTC found in this
# map, describing it as "the most reliable method". That was true of the model
# name and untrue of the profile. #360 is what it looks like when they differ:
# an SPA model (no solar DC inputs at all) was mapped to an SPH profile, so the
# user got a full set of PV entities reading zero forever — reported as Very
# High confidence, with nothing to suggest the mapping had never been tested.
#
# `provenance` makes that distinction machine-readable so it can be surfaced
# rather than living in a comment nobody sees.
#
# This registry is also the ONLY copy. diagnostic.py used to keep a parallel
# _DTC_MAP with a "keep in sync" comment; by the time this was written the two
# had already drifted by nine entries.

CONFIRMED = "confirmed"
"""A real device reporting this DTC has been seen running this profile."""

ASSUMED = "assumed"
"""Mapping taken from Growatt's DTC table. Never verified against hardware."""


class DtcEntry(NamedTuple):
    """One DTC → profile mapping, with the evidence behind it."""

    model: str
    """Human-readable model name(s), as printed by the register scanner."""

    profile: str
    """Profile key to select."""

    provenance: str
    """CONFIRMED or ASSUMED — see the note above. Be pessimistic: mark ASSUMED
    unless there is a citable device report."""

    evidence: str
    """Where the confirmation came from, or what is missing without it."""

    alternatives: tuple[str, ...] = ()
    """Other profiles that are correct for some hardware sharing this DTC.

    Detection has to pick one, but an owner who selected one of these by hand is not on
    the wrong profile, and the profile re-check must not tell them they are. Each needs a
    real device on this DTC running it, the same bar as CONFIRMED."""


# Official DTC codes from Growatt VPP Protocol Table 3-1, current to V2.05 (2026-05-29, #481).
# Note: some legacy models expose the DTC register without supporting full V2.01.
DTC_REGISTRY: dict[int, DtcEntry] = {
    # -- Legacy protocol models — DTC at holding register 43, no VPP support --
    210: DtcEntry(
        'MIC 2500-5500MTL-S', 'mic_2500_5500mtl_s',
        CONFIRMED, 'Growatt 4200MTL-S, issue #304 (single-phase dual-string, firmware AH1.0)',
    ),
    2049: DtcEntry(
        'TL3-S 3000-15000', 'tl3_s_3000_15000',
        CONFIRMED, 'Growatt 9000TL3-S, issue #299 (three-phase grid-tied string, firmware DH1.0)',
    ),

    # -- SPH series --
    3501: DtcEntry(
        'SPH 3000-6000TL BL', 'sph_3000_6000_v201',
        CONFIRMED, 'SPH6000, issue #470 - PV total, grid export total, load energy and '
                   'SOC matched the Growatt portal',
    ),
    3502: DtcEntry(
        'SPH 3000-6000TL BL-UP', 'sph_3000_6000_v201',
        CONFIRMED, 'issue #337 — detection corrected to this profile and confirmed by reporter',
    ),
    3503: DtcEntry(
        'SPH 3000-6000TL HU', 'sph_3000_6000_v201',
        ASSUMED, 'no device report; sibling 3504 is confirmed and shares this map',
    ),
    3504: DtcEntry(
        'SPH 3000-6000TL HUB', 'sph_3000_6000_v201',
        CONFIRMED, 'SPH 5000 TL-HUB, issue #286',
    ),
    3601: DtcEntry(
        'SPH-TL3 4-10kW', 'sph_tl3_3000_10000_v201',
        CONFIRMED, 'SPH 10000TL3 BH-UP, issue #210 — sensors confirmed working',
    ),
    21100: DtcEntry(
        'SPH/SPM 8000-10000TL-HU (US)', 'sph_8000_10000_hu',
        CONFIRMED, 'SPH-10000-US UL2.21 register scan, PR #418 - reported as Unknown before this',
    ),
    21303: DtcEntry(
        'SPH/SPM 8000-10000TL-HU', 'sph_8000_10000_hu',
        CONFIRMED, 'register scan #303, firmware UL2.21',
    ),
    # Confirmed before any protocol listed it: neighbour of 21100/21303, same UL firmware
    # line, and the profile's PV, grid, battery and SOC readings matched ShinePhone within
    # a few percent on the reporter's unit. Before this it was "unknown" and range
    # detection fell through to MIN TL-XH. V2.05 Table 3-1 now lists it with three
    # regional variants (below).
    21304: DtcEntry(
        'SPM 3000-6000TL-HU', 'sph_8000_10000_hu',
        CONFIRMED, 'SPM 6000TL-HU, firmware UL2.61, compared against ShinePhone, issue #463',
    ),
    # Regional variants of 21304, listed beside it in V2.05 Table 3-1 and given the same
    # treatment there (31132 "independent intelligent load" is defined for 21304-21305 and
    # 21308-21309 together). Without an entry they fall through to range detection, which
    # sent 21304 to MIN TL-XH before it was mapped.
    21305: DtcEntry(
        'SPM 3000-6000TL-HU(BR)', 'sph_8000_10000_hu',
        ASSUMED, 'no device report; regional variant of 21304, which is confirmed on this profile',
    ),
    21308: DtcEntry(
        'SPM 3000-6000TL-HU(IT)', 'sph_8000_10000_hu',
        ASSUMED, 'no device report; regional variant of 21304, which is confirmed on this profile',
    ),
    21309: DtcEntry(
        'SPM 2500-6000TL-HU(EU)', 'sph_8000_10000_hu',
        ASSUMED, 'no device report; regional variant of 21304, which is confirmed on this profile',
    ),

    # -- SPA series — AC-coupled storage, NO solar DC inputs --
    #
    # SPA hardware has no MPPT inputs, so any SPH profile's PV sensor groups exist
    # and read zero permanently. 3725 is fixed (see below); the single-phase codes
    # are knowingly left pointing at an SPH profile, because the failure modes are
    # not symmetric:
    #
    #   wrong sensor set  -> phantom entities reading zero (cosmetic)
    #   wrong register range -> every entity unavailable (total failure)
    #
    # `spa_3000_6000_tl_bl` reads only 1000-1124. Pointing a variant at it that does
    # not serve that range trades a cosmetic fault for a total one, and #360 is a
    # first-hand account of what that looks like. The profile was field-built from a
    # single device (#249) whose own DTC was never captured, so there is no code below
    # it can be attached to on evidence. These stay ASSUMED and stay put until a scan
    # settles it; the profile remains selectable by hand from the dropdown.
    3701: DtcEntry(
        'SPA 1000-3000TL BL', 'sph_3000_6000_v201',
        ASSUMED, 'no device report; SPA mapped to an SPH profile — PV entities will be phantom (#360)',
    ),
    3715: DtcEntry(
        'SPA 3000-6000TL AU', 'sph_3000_6000_v201',
        ASSUMED, 'no device report; SPA mapped to an SPH profile — PV entities will be phantom (#360)',
    ),
    3716: DtcEntry(
        'SPA 3000-6000TL AUB', 'sph_3000_6000_v201',
        ASSUMED, 'no device report; SPA mapped to an SPH profile — PV entities will be phantom (#360)',
    ),
    # The one SPA code with hardware behind it. #360: the device reported 3725, failed
    # completely on the single-phase SPA profile, and ran correctly on the SPH-TL3
    # register map. spa_tl3_4000_10000_v201 reuses that exact map with the PV groups
    # dropped, so this mapping reads the same registers the device is known to answer.
    3725: DtcEntry(
        'SPA-TL3 4-10kW', 'spa_tl3_4000_10000_v201',
        CONFIRMED, 'DTC and register layout both confirmed on hardware (#360); profile shares the verified SPH-TL3 map without the phantom PV sensor groups',
    ),
    3735: DtcEntry(
        'SPA 3000TL BL-UP', 'sph_3000_6000_v201',
        ASSUMED, 'DTC confirmed (VPP-capable variant) but mapped to an SPH profile. spa_3000_6000_tl_bl was field-built from a "SPA 3000TL BL" (#249) — which per Table 3-1 is 3701 (SPA 1000-3000TL BL), not this BL-UP variant. Which of the two it belongs to needs a scan to settle',
    ),

    # -- SPF series — off-grid (034xx range from SPF protocol documentation) --
    # CRITICAL: these inverters RESET if VPP registers (30000+, 31000+) are read.
    3400: DtcEntry(
        'SPF 3000-6000 ES PLUS', 'spf_3000_6000_es_plus',
        ASSUMED, 'no device report on this DTC',
    ),
    3401: DtcEntry(
        'SPF 3000-6000 ES PLUS variant', 'spf_3000_6000_es_plus',
        ASSUMED, 'no device report on this DTC',
    ),
    3402: DtcEntry(
        'SPF 3000-6000 ES PLUS variant', 'spf_3000_6000_es_plus',
        ASSUMED, 'no device report on this DTC',
    ),
    3403: DtcEntry(
        'SPF 3000-6000 ES PLUS variant', 'spf_3000_6000_es_plus',
        ASSUMED, 'no device report on this DTC',
    ),
    # Not in the 034xx block, and read from holding 43 rather than input 44 — the
    # off-grid DTC read falls through to holding when input 44 is not one of the four
    # 034xx codes, which is what happened here. Nothing else needs to change for this
    # code to be picked up; it only has to be in this registry.
    20105: DtcEntry(
        'SPF 5000 ES', 'spf_3000_6000_es_plus',
        CONFIRMED, 'SPF 5000 ES, firmware 067.02/068.02, register scan and diagnostics on issue #444 — profile confirmed by the same reporter mapping 24 ShinePhone settings against it',
    ),

    # -- SPE series — single-phase hybrid (SPF protocol variant, 8-12kW) --
    64541: DtcEntry(
        'SPE 8000-12000 ES', 'spe_8000_12000_es',
        CONFIRMED, 'register scan, issue #212',
    ),

    # -- MIN-XH series --
    5100: DtcEntry(
        'MIN 2500-6000TL-XH/XH2/XHE/XA', 'tl_xh_3000_10000_v201',
        CONFIRMED, 'MIN 6000 TL-XH + APX battery + backup box, issue #71',
        # Two generations share 5100 and detection cannot tell them apart. XH2 serves only
        # the VPP ranges - the 3000 block the default profile reads is silent - confirmed on
        # two units by register scan (#361, #461). The MIN TL-XH profile is in use on a
        # MIN 4200TL-XH on this DTC (#400, #460).
        alternatives=('min_tl_xh2_3000_10000_v201', 'min_tl_xh_3000_10000_v201'),
    ),

    # -- MIC/MIN-X series --
    5200: DtcEntry(
        'MIC 600-3300TL-X/X2/X2(Pro); MIN 2500-6000TL-X/X2/X2(Pro)/X2(Pro.E)',
        'min_3000_6000_tl_x_v201',
        ASSUMED, 'this DTC covers BOTH families in Growatt Table 3-1, so it cannot '
                 'identify a model on its own — a runtime probe of registers 59-62 picks '
                 'MIC vs MIN. That probe misassigned a MIN 5000TL-X2 to the MIC profile '
                 '(#367) and was rebuilt; no confirmed MIC device report yet',
    ),
    5201: DtcEntry(
        'MIN 7-10KTL-X/X2/X2(E)', 'min_7000_10000_tl_x_v201',
        CONFIRMED, "maintainer's MIN 10000TL-X, scan on v1.1.6 — DTC 5201 read from legacy "
                   "holding 43. Note this unit has no VPP range (30000/30099 return Illegal "
                   "Function), so the V2.01 key below is downgraded to min_7000_10000_tl_x "
                   "by convert_to_legacy_profile(). It is the reference device most fixes "
                   "are verified against",
    ),

    # -- MOD/MID-XH series --
    5400: DtcEntry(
        'MOD 3-10KTL3-XH/BP; MID 11-30KTL3-XH; MID 8-15KTL3-XHL/JP', 'mod_6000_15000tl3_xh_v201',
        CONFIRMED, 'MID 30KTL3-XH issue #313; MID 25KTL3-XH issue #362',
    ),
    5401: DtcEntry(
        'MOD 3-15KTL3-HU; MID 33-50KTL3-HU', 'mod_6000_15000tl3_xh_v201',
        CONFIRMED, 'register scan #228',
    ),

    # -- MOD/MID/MAC-X series — grid-tied (no battery, no CT meter) --
    # These report VPP 2.01 registers (31100-31115 active). Grid-power registers
    # (3041-3044, 31112-31113) read zero on units with no CT at the grid connection
    # point, which is the common case — but NOT always. A MOD 5000TL3-X with an
    # external DTSU6666 meter fitted returned 31112/31113 = 65535/63424, which is
    # -2112 signed, or -211.2 W exporting, and it tracked load changes across the
    # zero crossing (#228). So the register is dead without a meter, not dead on the
    # family. If mapping it, declare it signed: read unsigned that value is
    # 429,496,518 W, which the 32-bit underflow guard withholds (#401) - so a careless
    # mapping makes grid power vanish precisely when exporting.
    # The MID models split cleanly across these two codes: 5001 is every MID, 5002 is
    # every MOD. The last two MID entries fall at the top of the following page in
    # Table 3-1 under a merged cell, so they read as belonging to 5002 unless you check
    # where the merge starts — maintainer confirmed against the PDF that it runs from
    # MID 17-25KTL3-X through MID 3-33KTL3-X3.
    5001: DtcEntry(
        'MID 17-25KTL3-X; MID 20-30KTL3-X2; MID 25-30KTL3-X2 Pro/X2 Pro.E; '
        'MID 33-50KTL3-X2/X2 Pro/X2 Pro.E; MID 30-40KTL3-X; '
        'MID 33-36KTL3-X(Pro.E); MID 3-33KTL3-X3',
        'mid_15000_25000tl3_x_v201',
        CONFIRMED, 'issue #242',
    ),
    5002: DtcEntry(
        'MOD 3-15KTL3-X; MOD 3-15KTL3-X2(Pro); MOD 12-20KTL3-X2; '
        'MOD 12-20KTL3-X2(E); MOD 3-33KTL3-X3',
        'mid_15000_25000tl3_x_v201',
        CONFIRMED, 'issue #228 - MOD 5000TL3-X scan, DTC 5002 read from register 30000',
    ),
    5003: DtcEntry(
        'MAC 30-70KTL3-X; MAC 15-36KTL3-XL; MAC 50-70KTL3-X2; MAC 30-36KTL3-XL2',
        'mid_15000_25000tl3_x_v201',
        ASSUMED, 'best-effort — no MAC profile exists; MID map used as the closest available',
    ),

    # -- MAX/MAX-X series — large commercial grid-tied string inverters --
    #
    # Table 3-1 note: "MIN-X & MOD/MID/MAC-X & MAX/MAX-X do not use the battery
    # and energy storage related registers." So these belong with the grid-tied
    # group above, and the MID map is the closest available — but no MAX device
    # has ever been seen by this integration, and no MAX profile exists.
    #
    # Mapping them at all is a judgement call: without an entry the DTC is
    # unknown and detection falls through to heuristics, which is not obviously
    # better. They are ASSUMED and will say so loudly in the log.
    5000: DtcEntry(
        'MAX 50-100KTL3 LV/MV', 'mid_15000_25000tl3_x_v201',
        ASSUMED, 'no device report; no MAX profile exists — MID map used as closest available',
    ),
    5500: DtcEntry(
        'MAX 175-253KTL3-X HV', 'mid_15000_25000tl3_x_v201',
        ASSUMED, 'no device report; no MAX profile exists — MID map used as closest available',
    ),
    5501: DtcEntry(
        'MAX 80-150KTL3-X LV/MV; MAX 100-150KYL3-X2 LV/MV', 'mid_15000_25000tl3_x_v201',
        ASSUMED, 'no device report; no MAX profile exists — MID map used as closest available',
    ),
    5502: DtcEntry(
        'MAX 320-350KTL3-X', 'mid_15000_25000tl3_x_v201',
        ASSUMED, 'no device report; no MAX profile exists — MID map used as closest available',
    ),

    # -- WIT/WIS series — register 988 can distinguish: 0=WIT, 1=WIS --
    5603: DtcEntry(
        'WIT 4-15K-HU; WIT 17-25K-HU', 'wit_4000_15000tl3',
        CONFIRMED, 'WIT 15KTL3, issue #335 (Protocol V2.03); WIT 4-15K-HU on V2.04, issue #481. '
                   'The 17-25K-HU shares the code from V2.05 and is unseen',
    ),
    # V2.05 Table 3-1 groups it with 5603 under "Residential backup ES inverter", not with
    # the commercial 29.9-50K-XHU (5601) despite the shared suffix, and its 4-25K range is
    # the 5603 range. Range detection is the alternative, and it has no WIT branch.
    5605: DtcEntry(
        'WIT 4-25K-XHU', 'wit_4000_15000tl3',
        ASSUMED, 'no device report; grouped with 5603 in V2.05 Table 3-1',
    ),
    5600: DtcEntry(
        'WIS 100K-AM; WIT 50-100K-H/HE/HU/A/AE/AU (incl. -US); '
        'WIT 28-55K-H/HE/HU/A/AE/AU-US L2',
        'wit_29900_50000tl3_xhu',
        ASSUMED, 'interim — uses the 50K-XHU profile (4 PV strings + 8000-range battery); VPP 31200+ returned Illegal Function on 100K-HU firmware in July 2026 and answers after a firmware update (#349)',
    ),
    5601: DtcEntry(
        'WIT 29.9-50K-XHU', 'wit_29900_50000tl3_xhu',
        CONFIRMED, 'WIT 30K register scan, issue #338 (4 MPPT, 3 battery channels)',
    ),
    # Listed up to V2.03, absent from V2.05 Table 3-1. Kept: an installed unit still
    # reports it.
    5800: DtcEntry(
        'WIS 210K', 'mid_15000_25000tl3_x_v201',
        ASSUMED, 'no device report; WIS mapped to a MID profile; not in V2.05 Table 3-1',
    ),
    5801: DtcEntry(
        'WIS 200-215K-AMA', 'mid_15000_25000tl3_x_v201',
        ASSUMED, 'no device report; WIS mapped to a MID profile',
    ),
    # New in V2.05. Mapped like WIS 100K-AM (5600), the other WIS "-AM" model and the same
    # commercial ES group, rather than like 5800/5801: the MID profile is a grid-tied PV
    # map with no battery, and a WIS is a storage inverter.
    5604: DtcEntry(
        'WIS 125K-AM', 'wit_29900_50000tl3_xhu',
        ASSUMED, 'no device report; mapped like WIS 100K-AM (5600)',
    ),
}


# TODO #249: SPA VPP register applicability notes (from Growatt VPP 2.01/2.03 docs):
#   30406 (Load Priority Discharge Cutoff SOC): Only DTC 3502, 3735, 3750, 3601
#   30208 (Export Limitation Protection Mode): NOT used by DTC 3725, 3601, 5601, 5800
#   30157 (EPS Offline Voltage): Different valid ranges per model —
#     consult Growatt documentation for per-model min/max before writing


def detect_profile_from_dtc(dtc_code: int) -> Optional[str]:
    """
    Match DTC (Device Type Code) to a profile.

    DTC Location by Protocol:
    - OffGrid Protocol (SPF): Input reg 34 or Holding reg 43
    - VPP 2.01 Protocol: Holding reg 30000

    DTC Codes by Protocol:

    ** OffGrid Protocol (SPF series) **
    - SPF 3000-6000 ES PLUS: 3400-3403
    CRITICAL: OffGrid inverters will RESET if VPP registers (30000+, 31000+) are accessed!

    ** VPP 2.01 Protocol **
    - SPH 3000-6000TL BL: 3502
    - SPA 3000-6000TL BL: 3735
    - SPA 4000-10000TL3 BH-UP: 3725
    - SPH 4000-10000TL3 BH-UP: 3601
    - MIN 2500-6000TL-XH/XH(P): 5100
    - MIC/MIN 2500-6000TL-X/X2: 5200
    - MIN 7000-10000TL-X/X2: 5201
    - MOD-XH/MID-XH: 5400
    - WIT 4-15kW: 5603
    - WIT 29.9-50K-XHU: 5601
    - WIS 210K: 5800

    Args:
        dtc_code: DTC code from OffGrid (reg 44/43/34) or VPP (reg 30000)

    Returns:
        Profile key or None if no match
    """
    # A register that answers 0 has told us nothing, and nothing is not a model.
    #
    # Both detection callers test `if dtc_code:` before calling, so an empty value only
    # reaches here from the once-per-session profile re-check, which passes the raw
    # register straight through. The result was "Unknown DTC code: 0 (not in supported
    # models)" at WARNING on every restart and reload - telling the owner of a perfectly
    # supported inverter that their model is unsupported, over a register that simply came
    # back empty. They could not clear it and reasonably read it as a fault (#449).
    #
    # Reading 0 is "Read OK" with no value (rule 3), never evidence about the hardware.
    # Detection logs its own accurate line when this happens, so nothing is lost here.
    if not dtc_code:
        _LOGGER.debug(
            "No device type code reported (register returned %s) - nothing to match", dtc_code
        )
        return None

    entry = DTC_REGISTRY.get(dtc_code)
    if entry:
        if entry.provenance == CONFIRMED:
            _LOGGER.info(
                "Matched DTC %s (%s) to profile '%s' — mapping confirmed: %s",
                dtc_code, entry.model, entry.profile, entry.evidence,
            )
        else:
            # Say so at WARNING. The model name is reliable; the profile behind it
            # has never been checked on this hardware, and a user chasing odd
            # entities deserves to find that in the log rather than assume
            # auto-detection settled it.
            _LOGGER.warning(
                "Matched DTC %s (%s) to profile '%s', but this mapping is UNCONFIRMED: %s. "
                "Sensors may be missing or present-but-meaningless. A register scan "
                "(Settings -> Tools -> Actions -> Growatt Modbus: Universal Register Scanner) "
                "attached to a GitHub issue is what turns this into a confirmed mapping.",
                dtc_code, entry.model, entry.profile, entry.evidence,
            )
        return entry.profile

    _LOGGER.warning(f"✗ DTC Detection - Unknown DTC code: {dtc_code} (not in supported models)")
    return None


def convert_to_legacy_profile(profile_key: str) -> str:
    """
    Convert V2.01 profile key to legacy equivalent when inverter doesn't support V2.01.

    This is needed for inverters that have DTC codes in register 30000 but return
    protocol version 0 from register 30099, indicating legacy protocol support only.

    Args:
        profile_key: V2.01 profile key (e.g., 'sph_3000_6000_v201')

    Returns:
        Legacy profile key (e.g., 'sph_3000_6000') or original if no conversion needed
    """
    # Mapping from V2.01 profiles to legacy equivalents
    v201_to_legacy = {
        'sph_3000_6000_v201': 'sph_3000_6000',
        'sph_7000_10000_v201': 'sph_7000_10000',
        'sph_tl3_3000_10000_v201': 'sph_tl3_3000_10000',
        'min_3000_6000_tl_x_v201': 'min_3000_6000_tl_x',
        'min_7000_10000_tl_x_v201': 'min_7000_10000_tl_x',
        'tl_xh_3000_10000_v201': 'tl_xh_3000_10000',
        'mic_600_3300tl_x_v201': 'mic_600_3300tl_x',
        'mod_6000_15000tl3_xh_v201': 'mod_6000_15000tl3_xh',
        'mid_15000_25000tl3_x_v201': 'mid_15000_25000tl3_x',
    }

    legacy_key = v201_to_legacy.get(profile_key, profile_key)

    if legacy_key != profile_key:
        _LOGGER.info(f"Converting V2.01 profile '{profile_key}' to legacy '{legacy_key}' (protocol version 0)")

    return legacy_key


async def async_detect_inverter_series(
    hass: HomeAssistant,
    client: GrowattModbus,
    device_id: int = 1
) -> Optional[str]:
    """
    Detect inverter series by probing different register ranges.
    
    Args:
        hass: HomeAssistant instance
        client: GrowattModbus client
        device_id: Modbus device ID
    
    Returns:
        Profile key or None
    """
    try:
        # Ensure client is connected
        if not await hass.async_add_executor_job(client.connect):
            _LOGGER.error("Failed to connect to inverter for detection")
            return None

        # CHECK MIC SERIES FIRST (uses 0-179 range, legacy V3.05 protocol)
        # MIC micro inverters use compact register range and should be detected before MIN
        # Test for PV1 voltage at register 3 (0-179 range indicator)
        mic_test = await hass.async_add_executor_job(
            client.read_input_registers, 3, 1
        )
        if mic_test is not None and len(mic_test) > 0:
            # Verify this is MIC not MIN by checking that 3000 range is NOT available
            # MIN uses 3000+, MIC uses 0-179
            min_range_test = await hass.async_add_executor_job(
                client.read_input_registers, 3003, 1
            )
            if min_range_test is None:
                # Has 0-179 range but NOT 3000 range.
                # Guard: MIC micro inverters have PV voltage < ~80V (raw < 800).
                # A raw value > 800 at reg 3 indicates a legacy string inverter
                # (e.g. MID DM1.0 firmware with 3-string, ~600V PV) that happens
                # to lack the 3000+ range — not a MIC micro inverter.
                if mic_test[0] > 800:
                    _LOGGER.info(
                        f"PV voltage {mic_test[0] * 0.1:.1f}V at reg 3 too high for MIC "
                        f"(raw={mic_test[0]}, threshold=800) — likely legacy string inverter. "
                        f"Defaulting to min_7000_10000_tl_x as closest approximation."
                    )
                    await hass.async_add_executor_job(client.disconnect)
                    return 'min_7000_10000_tl_x'
                _LOGGER.debug("Detected 0-179 range without 3000 range - MIC micro inverter")
                await hass.async_add_executor_job(client.disconnect)
                return 'mic_600_3300tl_x'

        # CHECK SPA SERIES (pure AC-coupled storage, no PV inputs) — BEFORE MIN
        # SPA responds to ALL register ranges with zeros (not exceptions), which fools the MIN
        # detection. The distinguishing test is battery voltage at reg 1013 (always populated
        # on SPA, ~530 raw = 53V) combined with no AC voltage at reg 38 (SPA never populates
        # the 0-124 base range). SPH-TL3 always has reg 38 > 0 (grid voltage, even at night).
        # SPH 3-6kW has battery at reg 13, not 1013, so reg 1013 = 0 on SPH 3-6kW.
        spa_battery_test = await hass.async_add_executor_job(
            client.read_input_registers, 1013, 1
        )
        if spa_battery_test is not None and len(spa_battery_test) > 0 and spa_battery_test[0] > 100:
            base_ac_test = await hass.async_add_executor_job(
                client.read_input_registers, 38, 1
            )
            if base_ac_test is None or len(base_ac_test) == 0 or base_ac_test[0] == 0:
                _LOGGER.info(
                    f"Detected SPA series: battery voltage at reg 1013 = {spa_battery_test[0] * 0.1:.1f}V "
                    f"(raw={spa_battery_test[0]}), no AC voltage in base range (reg 38 = 0)"
                )
                await hass.async_add_executor_job(client.disconnect)
                return 'spa_3000_6000_tl_bl'

        # CHECK MIN SERIES (uses 3000 range)
        # Test for PV1 at register 3003 to confirm MIN series
        min_test = await hass.async_add_executor_job(
            client.read_input_registers, 3003, 1
        )
        if min_test is not None:
            _LOGGER.debug("Detected 3000-range registers - MIN series inverter")

            # Check for battery in VPP range (31200+) to detect MIN TL-XH hybrid variant
            battery_test = await hass.async_add_executor_job(
                client.read_input_registers, 31217, 1  # Battery SOC in VPP range
            )
            if battery_test is not None and len(battery_test) > 0 and battery_test[0] > 0:
                _LOGGER.debug("Detected battery in 31200+ range - MIN TL-XH hybrid variant")
                await hass.async_add_executor_job(client.disconnect)
                return 'min_tl_xh_3000_10000_v201'

            # Test for PV3 at register 3011 (MIN 7-10k has 3 strings)
            pv3_test = await hass.async_add_executor_job(
                client.read_input_registers, 3011, 1
            )
            if pv3_test is not None:  # Register exists, even if value is 0
                _LOGGER.debug("Detected PV3 register - MIN 7000-10000TL-X")
                await hass.async_add_executor_job(client.disconnect)
                return 'min_7000_10000_tl_x'
            else:
                _LOGGER.debug("No PV3 register - MIN 3000-6000TL-X")
                await hass.async_add_executor_job(client.disconnect)
                return 'min_3000_6000_tl_x'
        
        # Test for battery registers at 3169 (SPH/TL-XH/MOD specific)
        result = await hass.async_add_executor_job(
            client.read_input_registers, 3169, 1
        )
        if result is not None:
            _LOGGER.debug("Detected battery voltage register returns value")
            
            # Check for 3-phase at register 42 (S-phase voltage)
            phase_s_test = await hass.async_add_executor_job(
                client.read_input_registers, 42, 1
            )
            # Check for 3-phase at register 46 (T-phase voltage)
            phase_t_test = await hass.async_add_executor_job(
                client.read_input_registers, 46, 1
            )
            
            if phase_s_test and phase_t_test:
                _LOGGER.debug("Detected 3-phase with battery register - SPH TL3 or MOD series")

                # Check for MOD-specific 31200 range (battery power per VPP Protocol V2.01)
                mod_test = await hass.async_add_executor_job(
                    client.read_input_registers, 31200, 1
                )
                if mod_test is not None:
                    _LOGGER.debug("Detected 31200 range (VPP Protocol) - MOD-XH hybrid")
                    await hass.async_add_executor_job(client.disconnect)
                    return 'mod_6000_15000tl3_xh'

                # Check for register 1000 range (SPH TL3 specific)
                storage_test = await hass.async_add_executor_job(
                    client.read_input_registers, 1000, 1
                )
                if storage_test is not None:
                    _LOGGER.debug("Detected storage range - SPH TL3 series")
                    await hass.async_add_executor_job(client.disconnect)
                    return 'sph_tl3_3000_10000'
                else:
                    _LOGGER.info("No distinctive registers found - defaulting to MOD-XH hybrid")
                    await hass.async_add_executor_job(client.disconnect)
                    return 'mod_6000_15000tl3_xh'
            else:
                _LOGGER.debug("Detected single-phase hybrid - SPH or TL-XH series")

                # Check for storage range 1000+ (SPH HU models)
                storage_test = await hass.async_add_executor_job(
                    client.read_input_registers, 1086, 1  # BMS SOC at 1086
                )
                if storage_test is not None:
                    _LOGGER.debug("Detected storage range with BMS - SPH/SPM 8000-10000TL-HU")
                    await hass.async_add_executor_job(client.disconnect)
                    return 'sph_8000_10000_hu'

                # Check for PV3 (7-10kW has 3 strings, 3-6kW has 2 strings)
                pv3_test = await hass.async_add_executor_job(
                    client.read_input_registers, 11, 1  # PV3 voltage
                )
                if pv3_test is not None and len(pv3_test) > 0 and pv3_test[0] > 0:
                    _LOGGER.debug("Detected PV3 string - SPH 7-10kW")
                    await hass.async_add_executor_job(client.disconnect)
                    return 'sph_7000_10000'
                else:
                    _LOGGER.debug("No PV3 string - SPH 3-6kW")
                    await hass.async_add_executor_job(client.disconnect)
                    return 'sph_3000_6000'
        
        # Test for 3-phase at register 38 (MID/MAX/MOD-X grid-tied)
        result = await hass.async_add_executor_job(
            client.read_input_registers, 38, 1
        )
        if result:
            # Check register 42 for second phase
            phase2 = await hass.async_add_executor_job(
                client.read_input_registers, 42, 1
            )
            if phase2:
                _LOGGER.debug("Detected 3-phase grid-tied inverter")

                # Check for 3000 range (MOD-X uses 3000 range, MID uses 0-124)
                mod_range_test = await hass.async_add_executor_job(
                    client.read_input_registers, 3003, 1
                )
                if mod_range_test is not None:
                    _LOGGER.debug("Detected 3000 range - MOD-X grid-tied (no battery)")
                    await hass.async_add_executor_job(client.disconnect)
                    return 'mod_6000_15000tl3_x'
                else:
                    _LOGGER.debug("No 3000 range - MID series")
                    await hass.async_add_executor_job(client.disconnect)
                    return 'mid_15000_25000tl3_x'
        
        # Default fallback
        _LOGGER.warning("Could not definitively detect inverter series, defaulting to MIN 3000-6000TL-X")
        await hass.async_add_executor_job(client.disconnect)
        return 'min_3000_6000_tl_x'
        
    except Exception as e:
        _LOGGER.error(f"Exception detecting inverter series: {str(e)}")
        try:
            await hass.async_add_executor_job(client.disconnect)
        except:
            pass
        return None

async def async_refine_dtc_detection(
    hass: HomeAssistant,
    client: GrowattModbus,
    dtc_code: int,
    initial_profile_key: str,
    device_id: int = 1
) -> str:
    """
    Refine DTC detection for models that share the same DTC code.

    Uses additional V2.01 register checks to differentiate (with legacy fallback):
    - SPH-TL3 4-10kW (DTC 3601): Check protocol version (30099); downgrade to base if 0
    - SPH 3-6kW vs 7-10kW (DTC 3502): Check PV3 presence (31018 or 11)
    - MOD vs MID (DTC 5400): Check battery SOC (31217) or voltage (3169)
    - MIC vs MIN (DTC 5200): Check MIN range (31010 or 3003)

    Since DTC exists, prefer V2.01 registers (30000+ range) first, then
    fallback to legacy registers for robustness.

    Args:
        hass: HomeAssistant instance
        client: GrowattModbus client
        dtc_code: DTC code from register 30000
        initial_profile_key: Initial profile from DTC mapping
        device_id: Modbus device ID

    Returns:
        Refined profile key
    """
    try:
        # DTC 3601: SPH-TL3 4-10kW — validate V2.01 protocol support via register 30099.
        # Some units report DTC 3601 but protocol version 0 (legacy register layout, no V2.01).
        # Reading 30099 here gives an early, data-validated downgrade before the protocol version
        # step in async_determine_inverter_type(), protecting against timing blips where 30099
        # transiently returns 201 at inverter startup then settles to 0.
        if dtc_code == 3601:
            try:
                result = await hass.async_add_executor_job(
                    client.read_holding_registers, 30099, 1
                )
                if result is not None and len(result) > 0 and result[0] == 0:
                    _LOGGER.info(
                        "DTC 3601 refinement: register 30099 = 0 (legacy protocol) "
                        "→ using base sph_tl3_3000_10000 instead of V201"
                    )
                    return 'sph_tl3_3000_10000'
                # Non-zero (e.g. 201): V2.01 confirmed, fall through to return initial_profile_key
            except Exception as e:
                _LOGGER.debug("DTC 3601 refinement: could not read register 30099: %s", e)
                # Don't downgrade on read error — let protocol version step in
                # async_determine_inverter_type() decide
            return initial_profile_key

        # DTC 3502: SPH 3-6kW vs 7-10kW vs 8-10kW HU
        # Priority: No PV3 → 3-6kW; PV3 + HU range → 8-10kW HU; PV3 only → 7-10kW
        # IMPORTANT: Check PV3 FIRST. Reg 1086 responds on ALL SPH models (returns battery SOC
        # on 3-6kW units), so the old order (1086 first) incorrectly matched 3-6kW as HU.
        if dtc_code == 3502:
            # Check V2.01 PV3 voltage register (31018).
            # Noise-floor threshold: require raw > 30 (3 V at ×0.1 scale) to reject floating
            # unconnected inputs, which return residual values of ~1 (0.1 V).
            _PV3_NOISE_FLOOR = 30
            pv3_present = False
            v201_pv3_readable = False
            result = await hass.async_add_executor_job(
                client.read_input_registers, 31018, 1  # V2.01 PV3 voltage
            )
            if result is not None and len(result) > 0:
                v201_pv3_readable = True  # V2.01 range responds — its answer is authoritative
                if result[0] > _PV3_NOISE_FLOOR:
                    pv3_present = True
                    _LOGGER.debug("DTC 3502 refinement: PV3 present in V2.01 range (31018=%d)", result[0])
                else:
                    _LOGGER.debug(
                        "DTC 3502 refinement: V2.01 PV3 register readable but below noise floor "
                        "(31018=%d, threshold=%d) — no PV3", result[0], _PV3_NOISE_FLOOR
                    )

            if not pv3_present and not v201_pv3_readable:
                # V2.01 range not available — fall back to legacy register 11 with noise-floor
                # threshold to reject floating inputs (which read ~1 raw on unconnected strings).
                result = await hass.async_add_executor_job(
                    client.read_input_registers, 11, 1  # Legacy PV3 voltage
                )
                if result is not None and len(result) > 0 and result[0] > _PV3_NOISE_FLOOR:
                    pv3_present = True
                    _LOGGER.debug("DTC 3502 refinement: PV3 present in legacy range (reg11=%d)", result[0])
                elif result is not None and len(result) > 0:
                    _LOGGER.debug(
                        "DTC 3502 refinement: legacy PV3 register below noise floor "
                        "(reg11=%d, threshold=%d) — no PV3", result[0], _PV3_NOISE_FLOOR
                    )

            if not pv3_present:
                # 2-string inverter — definitely NOT HU (which is 3-string)
                _LOGGER.info("No PV3 string (2PV) - SPH 3-6kW")
                return 'sph_3000_6000_v201'

            # PV3 confirmed → now distinguish 7-10kW from 8-10kW HU
            # HU has extended BMS storage range; reg 1086 is BMS-SOC on HU, absent on 7-10kW
            result = await hass.async_add_executor_job(
                client.read_input_registers, 1086, 1  # HU BMS SOC (absent on non-HU 7-10kW)
            )
            if result is not None:
                _LOGGER.info("Detected PV3 + storage range BMS (reg 1086) - SPH/SPM 8000-10000TL-HU")
                return 'sph_8000_10000_hu'

            _LOGGER.info("Detected PV3, no BMS storage range - SPH 7-10kW")
            return 'sph_7000_10000_v201'

        # DTC 5400: MOD-XH (hybrid) vs MOD-X (grid-tied) vs MID
        # Check V2.01 battery registers (MOD-XH has battery, MOD-X/MID don't)
        elif dtc_code == 5400:
            # Try V2.01 battery SOC register (31217)
            result = await hass.async_add_executor_job(
                client.read_input_registers, 31217, 1  # V2.01 Battery SOC
            )
            if result is not None and len(result) > 0 and result[0] > 0:
                _LOGGER.info("Detected V2.01 battery SOC register (31217) with valid value - MOD-XH hybrid")
                return 'mod_6000_15000tl3_xh_v201'

            # Fallback to legacy battery register (3169)
            result = await hass.async_add_executor_job(
                client.read_input_registers, 3169, 1  # Legacy battery voltage
            )
            if result is not None and len(result) > 0 and result[0] > 0:
                _LOGGER.info("Detected legacy battery voltage register (3169) with valid value - MOD-XH hybrid")
                return 'mod_6000_15000tl3_xh_v201'

            # Check for 3000+ range to distinguish MOD (grid-tied) from MID
            result = await hass.async_add_executor_job(
                client.read_input_registers, 3003, 1  # MOD uses 3000 range, MID uses 0-124
            )
            if result is not None:
                _LOGGER.info("No battery but 3000+ range detected - MOD-X grid-tied")
                return 'mod_6000_15000tl3_x'  # Grid-tied MOD without V2.01 suffix (uses legacy registers)
            else:
                _LOGGER.info("No battery, no 3000+ range - MID series")
                return 'mid_15000_25000tl3_x_v201'

        # DTC 5100: TL-XH standard (0-124 range) vs MIN TL-XH hybrid (3000+ range)
        # Check if inverter uses MIN series 3000+ range instead of standard TL-XH 0-124 range
        elif dtc_code == 5100:
            # Check for MIN range (3000+) - PV1 voltage at 3003
            result = await hass.async_add_executor_job(
                client.read_input_registers, 3003, 1  # MIN PV1 voltage
            )
            if result is not None and len(result) > 0:
                # This is MIN TL-XH variant using 3000+ range with battery in 31200+ range
                _LOGGER.info("Detected 3000+ range with DTC 5100 - MIN TL-XH hybrid variant")
                # Verify battery registers exist in VPP range (31200+)
                battery_test = await hass.async_add_executor_job(
                    client.read_input_registers, 31217, 1  # Battery SOC in VPP range
                )
                if battery_test is not None:
                    _LOGGER.info("Confirmed battery in 31200+ range - MIN TL-XH V2.01")
                    return 'min_tl_xh_3000_10000_v201'
                else:
                    _LOGGER.warning("No battery found in 31200+ range despite 3000+ base range")
                    return 'min_tl_xh_3000_10000_v201'  # Still use MIN TL-XH profile
            else:
                # Standard TL-XH using 0-124 range
                _LOGGER.info("No 3000+ range detected - Standard TL-XH with 0-124 range")
                return 'tl_xh_3000_10000_v201'

        # DTC 5200: MIC vs MIN - Use per-MPPT energy registers to differentiate
        # Hardware difference: MIC has per-MPPT energy tracking (registers 59-62), MIN doesn't
        # Some MIC models use MIN register layout (0-124 + 3000-3124) but retain MIC features
        elif dtc_code == 5200:
            _LOGGER.info("DTC 5200 detected - Testing registers 59-62 for MIC per-MPPT energy tracking")

            # Test MIC-specific per-MPPT energy registers (59-62).
            #
            # DTC 5200 covers BOTH families in Growatt's own table ("MIC 600-3300TL-X/X2;
            # MIN 2500-6000TL-X/X2"), so the code alone cannot separate them and this
            # probe has to. On a MIC these hold per-MPPT energy *today*; on a MIN the
            # same addresses hold something else.
            #
            # The previous version tested each pair as `high < 100 or (high == 0 and
            # low > 0)` and stopped at the first pass. That accepts any non-zero 16-bit
            # low word — up to 6553.5 kWh — as a plausible *daily* figure. A MIN 5000TL-X2
            # (#367) read [0, 2] at 59-60, matched on the first test, and was assigned the
            # MIC profile; its 61-62 held 1578.7 kWh (lifetime DC total, not a daily
            # figure) and was never examined because the check had already short-circuited.
            # The user lost 18 entities and saw a valid register rejected every poll by
            # ENERGY_GUARD for looking implausible as a daily total — which it was.
            #
            # Now: read both pairs, and require every one to be plausible as a daily
            # per-MPPT energy. A lifetime total or a garbage/system value fails the bound
            # even when a sibling register looks reasonable.
            MAX_PLAUSIBLE_DAILY_KWH = 200.0  # generous: 6 kW flat out for 24 h is ~144

            def _read_energy_pair(regs):
                """Return (combined_kwh, present). None kWh means unreadable."""
                if regs is None or len(regs) != 2:
                    return None, False
                combined = (regs[0] << 16) | regs[1]
                return combined * 0.1, True

            pair_59, _ = _read_energy_pair(await hass.async_add_executor_job(
                client.read_input_registers, 59, 2))
            pair_61, _ = _read_energy_pair(await hass.async_add_executor_job(
                client.read_input_registers, 61, 2))

            readable = [v for v in (pair_59, pair_61) if v is not None]
            # Zero is fine — an unused MPPT string reads 0 on a genuine MIC.
            implausible = [v for v in readable if v > MAX_PLAUSIBLE_DAILY_KWH]
            mic_registers_found = bool(readable) and not implausible and any(v > 0 for v in readable)

            _LOGGER.info(
                "MIC/MIN probe — reg 59-60 = %s kWh, reg 61-62 = %s kWh: %s",
                f"{pair_59:.1f}" if pair_59 is not None else "unreadable",
                f"{pair_61:.1f}" if pair_61 is not None else "unreadable",
                "plausible per-MPPT daily energy → MIC" if mic_registers_found
                else "not per-MPPT daily energy → MIN",
            )

            # If MIC per-MPPT registers found, this is a MIC inverter
            if mic_registers_found:
                # Check if it uses MIN register layout (3000+ range)
                result = await hass.async_add_executor_job(
                    client.read_input_registers, 3003, 1  # MIN PV1 voltage
                )
                if result is not None:
                    _LOGGER.info("MIC hardware detected with MIN register layout (hybrid) - MIC 2500-6000TL-X MIN range variant")
                    return 'mic_2500_6000tl_x_min_range'
                else:
                    _LOGGER.info("MIC hardware detected with standard 0-179 layout - MIC 600-3300TL-X")
                    return 'mic_600_3300tl_x_v201'

            # No MIC per-MPPT registers - this is a MIN inverter
            # Verify by checking 3000+ range (MIN register layout)
            result = await hass.async_add_executor_job(
                client.read_input_registers, 3003, 1  # MIN PV1 voltage
            )
            if result is not None:
                _LOGGER.info("No MIC per-MPPT registers, 3000+ range present - MIN 3000-6000TL-X series")
                return 'min_3000_6000_tl_x_v201'
            else:
                # Fallback: Try V2.01 MIN range (31010)
                result = await hass.async_add_executor_job(
                    client.read_input_registers, 31010, 1  # V2.01 MIN PV1 voltage
                )
                if result is not None:
                    _LOGGER.info("No MIC per-MPPT registers, V2.01 31000+ range present - MIN series")
                    return 'min_3000_6000_tl_x_v201'
                else:
                    # Shouldn't reach here with DTC 5200, but default to MIN
                    _LOGGER.warning("DTC 5200 but no clear register pattern - defaulting to MIN")
                    return 'min_3000_6000_tl_x_v201'

    except Exception as e:
        _LOGGER.debug(f"Error during DTC refinement: {e}")

    # Return initial profile if refinement fails or not applicable
    return initial_profile_key


async def async_determine_inverter_type(
    hass: HomeAssistant,
    client: GrowattModbus,
    device_id: int = 1
) -> Tuple[Optional[str], Optional[dict]]:
    """
    Automatically determine the inverter type and return appropriate profile.

    Process:
    1. Try OffGrid DTC (register 34/43) FIRST - prevents SPF power resets
    2. Try VPP DTC (register 30000) if OffGrid fails - standard method
    3. For ambiguous DTCs (shared codes), refine with additional register checks
    4. Verify protocol version (register 30099) - convert to legacy if version is 0
    5. Read model name from holding registers and match
    6. If no match, detect series by probing registers
    7. Return the appropriate profile

    CRITICAL: OffGrid inverters (SPF) will RESET if VPP registers (30000+, 31000+)
    are accessed! We detect OffGrid models first to prevent this.

    Protocol Version Check:
    - Register 30099 = 201: Full V2.01 support, use V2.01 profiles
    - Register 30099 = 0 or not readable: Legacy protocol only, use legacy profiles
    - This handles inverters with DTC codes but legacy firmware (e.g., SPH 3-6kW pre-UP)

    Args:
        hass: HomeAssistant instance
        client: GrowattModbus client
        device_id: Modbus device ID (default 1)

    Returns:
        Tuple of (profile_key, profile_dict) or (None, None) if detection fails
    """
    _LOGGER.info("Starting automatic inverter type detection")

    # Step 1: Try OffGrid DTC first (registers 34/43) - SAFE for all inverters
    # This prevents SPF inverters from power reset when reading VPP registers
    dtc_code = await async_read_dtc_code_offgrid(hass, client, device_id)

    if dtc_code:
        profile_key = detect_profile_from_dtc(dtc_code)

        if profile_key:
            # Check if this is an SPF (OffGrid) inverter
            if profile_key.startswith('spf_'):
                # SPF detected - skip VPP register probing to prevent resets
                profile = get_profile(profile_key)
                if profile:
                    _LOGGER.info(f"✓ Auto-detected OffGrid inverter from DTC code {dtc_code}: {profile['name']}")
                    _LOGGER.info("⚠ Skipping VPP register probing to prevent power reset on OffGrid inverter")
                    return profile_key, profile

            # Non-SPF OffGrid DTC or ambiguous - proceed with refinement
            profile_key = await async_refine_dtc_detection(hass, client, dtc_code, profile_key, device_id)

            profile = get_profile(profile_key)
            if profile:
                _LOGGER.info(f"✓ Auto-detected from OffGrid DTC code {dtc_code}: {profile['name']}")
                return profile_key, profile

    # Step 1.5: Quick check for legacy protocol before attempting VPP registers
    # This prevents long timeouts on MIC and other legacy inverters that don't support VPP
    # Try reading PV1 voltage at register 3 (exists in most legacy inverters)
    try:
        legacy_test = await hass.async_add_executor_job(
            client.read_input_registers, 3, 1
        )
        if legacy_test is not None and len(legacy_test) > 0:
            # Legacy registers responding - check if this is MIC (0-179 range without 3000 range)
            min_range_test = await hass.async_add_executor_job(
                client.read_input_registers, 3003, 1
            )
            if min_range_test is None:
                # Has 0-179 range but NOT 3000 range = MIC series
                # Skip VPP detection to avoid timeout
                _LOGGER.info("✓ Legacy register detection - MIC micro inverter detected (0-179 range only)")
                _LOGGER.info("⚠ Skipping VPP register probing to avoid timeout on legacy MIC protocol")
                profile_key = 'mic_600_3300tl_x'
                profile = get_profile(profile_key)
                if profile:
                    return profile_key, profile
    except Exception as e:
        _LOGGER.debug(f"Legacy register quick check failed: {e}")

    # Step 2: Try VPP 2.01 DTC (register 30000) if OffGrid and legacy detection failed
    # Safe now because SPF would have been detected in Step 1, and MIC in Step 1.5
    dtc_code = await async_read_dtc_code(hass, client, device_id)

    if dtc_code:
        profile_key = detect_profile_from_dtc(dtc_code)

        if profile_key:
            # Step 2.5: Refine DTC detection for ambiguous codes
            profile_key = await async_refine_dtc_detection(hass, client, dtc_code, profile_key, device_id)

            # Step 2.6: Verify protocol version support
            # Some inverters have DTC codes but don't support full V2.01 protocol
            # Check register 30099: 201 = V2.01, 0 = Legacy protocol
            protocol_version = await async_read_protocol_version(hass, client, device_id)

            if protocol_version == 0 or protocol_version is None:
                # Protocol version 0 or not readable = Legacy protocol only
                # Convert V2.01 profile to legacy equivalent
                profile_key = convert_to_legacy_profile(profile_key)
                _LOGGER.info(f"✓ Using legacy profile due to protocol version 0 or not readable")

            profile = get_profile(profile_key)
            if profile:
                _LOGGER.info(f"✓ Auto-detected from VPP DTC code {dtc_code}: {profile['name']}")
                return profile_key, profile

    # Step 2: Try to read model name
    model_name = await async_read_model_name(hass, client, device_id)

    if model_name:
        profile_key = detect_profile_from_model_name(model_name)

        if profile_key:
            profile = get_profile(profile_key)
            if profile:
                _LOGGER.info(f"✓ Auto-detected from model name: {profile['name']}")
                return profile_key, profile

    # Step 3: DTC and model name didn't work, try register probing
    _LOGGER.info("DTC and model name detection failed, trying register-based detection...")
    profile_key = await async_detect_inverter_series(hass, client, device_id)

    if profile_key:
        profile = get_profile(profile_key)
        if profile:
            _LOGGER.warning(
                f"⚠ Auto-detected by probing registers: {profile['name']}. "
                "Consider manually verifying the exact model for best accuracy."
            )
            return profile_key, profile
    
    # Step 4: Everything failed
    _LOGGER.error("❌ Could not auto-detect inverter type")
    return None, None
