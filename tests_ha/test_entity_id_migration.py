"""An entity ID the user customised survives setup (#528).

The v0.6.7 migration runs on every setup. It must rename v0.6.6 double-prefix IDs and
nothing else.
"""
from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.growatt_modbus.const import DOMAIN

from .conftest import setup_entry


async def test_a_customised_entity_id_survives_setup_and_reload(
    hass: HomeAssistant, mock_entry, bypass_connection
):
    mock_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor", DOMAIN, f"{mock_entry.entry_id}_pv_total_power",
        suggested_object_id="my_solar_power", config_entry=mock_entry,
    )

    await setup_entry(hass, mock_entry)
    assert registry.async_get_entity_id(
        "sensor", DOMAIN, f"{mock_entry.entry_id}_pv_total_power"
    ) == "sensor.my_solar_power"

    assert await hass.config_entries.async_reload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get_entity_id(
        "sensor", DOMAIN, f"{mock_entry.entry_id}_pv_total_power"
    ) == "sensor.my_solar_power"


async def test_a_v066_entity_id_is_still_migrated(
    hass: HomeAssistant, mock_entry, bypass_connection
):
    mock_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "binary_sensor", DOMAIN, f"{mock_entry.entry_id}_inverter_online",
        suggested_object_id="growatt_test_growatt_test_inverter_online",
        config_entry=mock_entry,
    )

    await setup_entry(hass, mock_entry)
    assert registry.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{mock_entry.entry_id}_inverter_online"
    ) == "binary_sensor.growatt_test_inverter_online"
