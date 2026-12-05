"""Tests for the Yoto switch platform."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, time
from unittest.mock import MagicMock, patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion
from yoto_api import Alarm, Device, PlayerConfig, PlayerInfo, YotoError, YotoPlayer

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN, SwitchService
from homeassistant.components.yoto.const import DOMAIN, SCAN_INTERVAL
from homeassistant.const import (
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    Platform,
    TargetKey,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from . import setup_integration
from .conftest import PLAYER_ID

pytestmark = pytest.mark.usefixtures("setup_credentials")

ALARM_1_ENTITY_ID = "switch.nursery_yoto_alarm_1"
ALARM_2_ENTITY_ID = "switch.nursery_yoto_alarm_2"
ALARM_3_ENTITY_ID = "switch.nursery_yoto_alarm_3"


async def _setup(hass: HomeAssistant, mock_config_entry: MockConfigEntry) -> None:
    """Set up the integration with only the switch platform."""
    with patch("homeassistant.components.yoto.PLATFORMS", [Platform.SWITCH]):
        await setup_integration(hass, mock_config_entry)


@pytest.mark.usefixtures("mock_yoto_client")
async def test_all_entities(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Snapshot every Yoto switch entity."""
    await _setup(hass, mock_config_entry)

    await snapshot_platform(hass, entity_registry, snapshot, mock_config_entry.entry_id)


async def test_available_when_offline(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Config is written over REST, so entities stay available when offline."""
    player = next(iter(mock_yoto_client.players.values()))
    player.is_online = False

    await _setup(hass, mock_config_entry)

    state = hass.states.get("switch.nursery_yoto_bluetooth_pairing")
    assert state is not None
    assert state.state != STATE_UNAVAILABLE

    alarm_state = hass.states.get(ALARM_1_ENTITY_ID)
    assert alarm_state is not None
    assert alarm_state.state != STATE_UNAVAILABLE


async def test_alarm_unavailable_when_time_missing(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Alarms with an unparsed time report unavailable to prevent corrupting writes."""
    player = mock_yoto_client.players[PLAYER_ID]
    player.info.config.alarms[0].time = None

    await _setup(hass, mock_config_entry)

    state_1 = hass.states.get(ALARM_1_ENTITY_ID)
    assert state_1 is not None
    assert state_1.state == STATE_UNAVAILABLE
    state_2 = hass.states.get(ALARM_2_ENTITY_ID)
    assert state_2 is not None
    assert state_2.state != STATE_UNAVAILABLE


async def test_auto_brightness_requires_light_sensor(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Auto-brightness switches only exist on devices with a light sensor."""
    player = next(iter(mock_yoto_client.players.values()))
    player.device = replace(player.device, device_family="v2")

    await _setup(hass, mock_config_entry)

    assert hass.states.get("switch.nursery_yoto_bluetooth_pairing") is not None
    assert hass.states.get("switch.nursery_yoto_day_mode_automatic_brightness") is None
    assert (
        hass.states.get("switch.nursery_yoto_night_mode_automatic_brightness") is None
    )


@pytest.mark.parametrize(
    ("entity_id", "expected_fields"),
    [
        pytest.param(
            "switch.nursery_yoto_bluetooth_pairing",
            {"bluetooth_enabled": True},
            id="bluetooth-pairing",
        ),
        pytest.param(
            "switch.nursery_yoto_maximum_headphone_volume",
            {"headphones_volume_limited": True},
            id="max-headphone-volume",
        ),
        pytest.param(
            "switch.nursery_yoto_day_mode_automatic_brightness",
            {"day_display_brightness_auto": True},
            id="day-auto-brightness",
        ),
        pytest.param(
            "switch.nursery_yoto_night_mode_automatic_brightness",
            {"night_display_brightness_auto": True},
            id="night-auto-brightness",
        ),
    ],
)
async def test_turn_on(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    entity_id: str,
    expected_fields: dict[str, bool],
) -> None:
    """Turning a switch on writes the matching player config field."""
    await _setup(hass, mock_config_entry)

    await hass.services.async_call(
        SWITCH_DOMAIN,
        SwitchService.TURN_ON,
        {TargetKey.ENTITY_ID: entity_id},
        blocking=True,
    )

    mock_yoto_client.set_player_config.assert_awaited_once_with(
        PLAYER_ID, **expected_fields
    )
    mock_yoto_client.update_player_info.assert_awaited_once_with(PLAYER_ID)


@pytest.mark.parametrize(
    ("entity_id", "expected_fields"),
    [
        pytest.param(
            "switch.nursery_yoto_bluetooth_pairing",
            {"bluetooth_enabled": False},
            id="bluetooth-pairing",
        ),
        pytest.param(
            "switch.nursery_yoto_maximum_headphone_volume",
            {"headphones_volume_limited": False},
            id="max-headphone-volume",
        ),
        pytest.param(
            "switch.nursery_yoto_day_mode_automatic_brightness",
            {"day_display_brightness_auto": False},
            id="day-auto-brightness",
        ),
        pytest.param(
            "switch.nursery_yoto_night_mode_automatic_brightness",
            {"night_display_brightness_auto": False},
            id="night-auto-brightness",
        ),
    ],
)
async def test_turn_off(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    entity_id: str,
    expected_fields: dict[str, bool],
) -> None:
    """Turning a switch off writes the matching player config field."""
    await _setup(hass, mock_config_entry)

    await hass.services.async_call(
        SWITCH_DOMAIN,
        SwitchService.TURN_OFF,
        {TargetKey.ENTITY_ID: entity_id},
        blocking=True,
    )

    mock_yoto_client.set_player_config.assert_awaited_once_with(
        PLAYER_ID, **expected_fields
    )
    mock_yoto_client.update_player_info.assert_awaited_once_with(PLAYER_ID)


async def test_turn_on_failure(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A failed config write raises a Home Assistant error."""
    await _setup(hass, mock_config_entry)
    mock_yoto_client.set_player_config.side_effect = YotoError("MQTT timeout")

    with pytest.raises(
        HomeAssistantError, match="Failed to update Yoto player settings"
    ):
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SwitchService.TURN_ON,
            {TargetKey.ENTITY_ID: "switch.nursery_yoto_bluetooth_pairing"},
            blocking=True,
        )


@pytest.mark.parametrize(
    ("service", "entity_id", "index", "expected_enabled", "expected_state"),
    [
        pytest.param(
            SwitchService.TURN_ON,
            ALARM_2_ENTITY_ID,
            1,
            True,
            STATE_ON,
            id="turn-on-alarm",
        ),
        pytest.param(
            SwitchService.TURN_OFF,
            ALARM_1_ENTITY_ID,
            0,
            False,
            STATE_OFF,
            id="turn-off-alarm",
        ),
        pytest.param(
            SwitchService.TOGGLE,
            ALARM_1_ENTITY_ID,
            0,
            False,
            STATE_OFF,
            id="toggle-on-to-off",
        ),
        pytest.param(
            SwitchService.TOGGLE,
            ALARM_2_ENTITY_ID,
            1,
            True,
            STATE_ON,
            id="toggle-off-to-on",
        ),
    ],
)
async def test_alarm_turn_on_off(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    service: SwitchService,
    entity_id: str,
    index: int,
    expected_enabled: bool,
    expected_state: str,
) -> None:
    """Toggling an alarm switch updates the alarm enabled flag and state."""
    await _setup(hass, mock_config_entry)

    await hass.services.async_call(
        SWITCH_DOMAIN,
        service,
        {TargetKey.ENTITY_ID: entity_id},
        blocking=True,
    )

    mock_yoto_client.set_alarm_enabled.assert_awaited_once_with(
        PLAYER_ID, index, expected_enabled
    )
    mock_yoto_client.update_player_info.assert_awaited_once_with(PLAYER_ID)
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == expected_state


async def test_alarm_toggle_missing_index(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Toggling an alarm removed while queued raises HomeAssistantError."""
    await _setup(hass, mock_config_entry)
    first_call_started = asyncio.Event()
    release_first_call = asyncio.Event()

    async def _slow_set_config(*args: object, **kwargs: object) -> None:
        first_call_started.set()
        await release_first_call.wait()

    mock_yoto_client.set_player_config.side_effect = _slow_set_config

    first_task = hass.async_create_task(
        hass.services.async_call(
            SWITCH_DOMAIN,
            SwitchService.TURN_ON,
            {TargetKey.ENTITY_ID: "switch.nursery_yoto_bluetooth_pairing"},
            blocking=True,
        )
    )
    await first_call_started.wait()

    second_task = hass.async_create_task(
        hass.services.async_call(
            SWITCH_DOMAIN,
            SwitchService.TOGGLE,
            {TargetKey.ENTITY_ID: ALARM_1_ENTITY_ID},
            blocking=True,
        )
    )
    await asyncio.sleep(0)
    mock_yoto_client.players.clear()
    release_first_call.set()
    await first_task

    with pytest.raises(
        HomeAssistantError, match="Failed to update Yoto player settings"
    ):
        await second_task


async def test_alarm_turn_on_failure(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A failed alarm toggle raises a translated Home Assistant error."""
    await _setup(hass, mock_config_entry)
    mock_yoto_client.set_alarm_enabled.side_effect = YotoError("API timeout")

    with pytest.raises(
        HomeAssistantError, match="Failed to update Yoto player settings"
    ):
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SwitchService.TURN_ON,
            {TargetKey.ENTITY_ID: ALARM_2_ENTITY_ID},
            blocking=True,
        )


async def test_dynamic_alarm_added_and_removed(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Alarms created or deleted in the Yoto app are synced dynamically."""
    await _setup(hass, mock_config_entry)
    assert hass.states.get(ALARM_1_ENTITY_ID) is not None
    assert hass.states.get(ALARM_2_ENTITY_ID) is not None
    assert hass.states.get(ALARM_3_ENTITY_ID) is None

    player = mock_yoto_client.players[PLAYER_ID]
    player.info.config.alarms.append(
        Alarm(
            days_enabled="1111111",
            time=time(8, 0),
            sound_id="card-alarm-3",
            volume=6,
            enabled=True,
        )
    )
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get(ALARM_3_ENTITY_ID) is not None

    del player.info.config.alarms[1:]
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get(ALARM_1_ENTITY_ID) is not None
    assert hass.states.get(ALARM_2_ENTITY_ID) is None
    assert hass.states.get(ALARM_3_ENTITY_ID) is None
    assert (
        entity_registry.async_get_entity_id(
            SWITCH_DOMAIN, DOMAIN, f"{PLAYER_ID}_alarm_2"
        )
        is None
    )
    assert (
        entity_registry.async_get_entity_id(
            SWITCH_DOMAIN, DOMAIN, f"{PLAYER_ID}_alarm_3"
        )
        is None
    )

    # Re-adding an alarm at a previously removed index restores the entity cleanly.
    player.info.config.alarms.append(
        Alarm(
            days_enabled="1111100",
            time=time(7, 15),
            sound_id="card-alarm-2-new",
            volume=5,
            enabled=True,
        )
    )
    second_player = YotoPlayer(
        device=Device(device_id="player-2", name="Bedroom Yoto", device_family="v3"),
        is_online=True,
        info_refreshed_at=datetime(2026, 5, 8, 12, 10, tzinfo=UTC),
    )
    second_player.info = PlayerInfo(
        config=PlayerConfig(
            alarms=[
                Alarm(
                    days_enabled="1111111",
                    time=time(6, 30),
                    sound_id="card-p2",
                    volume=7,
                    enabled=False,
                )
            ]
        )
    )
    mock_yoto_client.players["player-2"] = second_player
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    readded_state = hass.states.get(ALARM_2_ENTITY_ID)
    assert readded_state is not None
    assert readded_state.state == STATE_ON
    assert hass.states.get("switch.bedroom_yoto_alarm_1") is not None

    del mock_yoto_client.players["player-2"]
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get("switch.bedroom_yoto_alarm_1") is None


@pytest.mark.usefixtures("mock_yoto_client")
async def test_stale_alarm_removed_on_startup(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Orphaned alarm entities from prior runs are cleaned up on startup."""
    mock_config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        SWITCH_DOMAIN,
        DOMAIN,
        f"{PLAYER_ID}_alarm_3",
        config_entry=mock_config_entry,
    )
    for non_alarm_unique_id in (
        f"{PLAYER_ID}_alarm_0",
        f"{PLAYER_ID}_alarm_mode",
        "_alarm_1",
    ):
        entity_registry.async_get_or_create(
            SWITCH_DOMAIN,
            DOMAIN,
            non_alarm_unique_id,
            config_entry=mock_config_entry,
        )

    with patch("homeassistant.components.yoto.PLATFORMS", [Platform.SWITCH]):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert (
        entity_registry.async_get_entity_id(
            SWITCH_DOMAIN, DOMAIN, f"{PLAYER_ID}_alarm_1"
        )
        is not None
    )
    assert (
        entity_registry.async_get_entity_id(
            SWITCH_DOMAIN, DOMAIN, f"{PLAYER_ID}_alarm_3"
        )
        is None
    )
    for non_alarm_unique_id in (
        f"{PLAYER_ID}_alarm_0",
        f"{PLAYER_ID}_alarm_mode",
        "_alarm_1",
    ):
        assert (
            entity_registry.async_get_entity_id(
                SWITCH_DOMAIN, DOMAIN, non_alarm_unique_id
            )
            is not None
        )


async def test_stale_alarm_preserved_until_info_loaded(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Cold-start /config failures do not wipe pre-existing alarm registry entries."""
    mock_config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        SWITCH_DOMAIN,
        DOMAIN,
        f"{PLAYER_ID}_alarm_3",
        config_entry=mock_config_entry,
    )

    player = mock_yoto_client.players[PLAYER_ID]
    player.info_refreshed_at = None
    player.info.config.alarms = []

    with patch("homeassistant.components.yoto.PLATFORMS", [Platform.SWITCH]):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert (
        entity_registry.async_get_entity_id(
            SWITCH_DOMAIN, DOMAIN, f"{PLAYER_ID}_alarm_3"
        )
        is not None
    )

    player.info_refreshed_at = datetime(2026, 5, 8, 12, 5, tzinfo=UTC)
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert (
        entity_registry.async_get_entity_id(
            SWITCH_DOMAIN, DOMAIN, f"{PLAYER_ID}_alarm_3"
        )
        is None
    )
