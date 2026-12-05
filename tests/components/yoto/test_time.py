"""Tests for the Yoto time platform."""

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
from yoto_api import Alarm, YotoError

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN, SwitchService
from homeassistant.components.time import (
    DOMAIN as TIME_DOMAIN,
    TimeService,
    TimeServiceArgument,
)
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

ALARM_1_TIME_ENTITY_ID = "time.nursery_yoto_alarm_1_time"
ALARM_2_TIME_ENTITY_ID = "time.nursery_yoto_alarm_2_time"
ALARM_3_TIME_ENTITY_ID = "time.nursery_yoto_alarm_3_time"


async def _setup(hass: HomeAssistant, mock_config_entry: MockConfigEntry) -> None:
    """Set up the integration with only the time platform."""
    with patch("homeassistant.components.yoto.PLATFORMS", [Platform.TIME]):
        await setup_integration(hass, mock_config_entry)


@pytest.mark.usefixtures("mock_yoto_client")
async def test_all_entities(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Snapshot every Yoto time entity."""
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

    state = hass.states.get("time.nursery_yoto_day_mode_start")
    assert state is not None
    assert state.state != STATE_UNAVAILABLE

    alarm_state = hass.states.get(ALARM_1_TIME_ENTITY_ID)
    assert alarm_state is not None
    assert alarm_state.state != STATE_UNAVAILABLE


async def test_alarm_time_unavailable_when_time_missing(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Alarms with an unparsed time report unavailable on the time platform."""
    player = mock_yoto_client.players[PLAYER_ID]
    player.info.config.alarms[0].time = None

    await _setup(hass, mock_config_entry)

    state_1 = hass.states.get(ALARM_1_TIME_ENTITY_ID)
    assert state_1 is not None
    assert state_1.state == STATE_UNAVAILABLE
    state_2 = hass.states.get(ALARM_2_TIME_ENTITY_ID)
    assert state_2 is not None
    assert state_2.state == "09:00:00"


@pytest.mark.parametrize(
    ("entity_id", "expected_fields"),
    [
        pytest.param(
            "time.nursery_yoto_day_mode_start",
            {"day_time": time(8, 30)},
            id="day-mode-start",
        ),
        pytest.param(
            "time.nursery_yoto_night_mode_start",
            {"night_time": time(8, 30)},
            id="night-mode-start",
        ),
    ],
)
async def test_set_value(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    entity_id: str,
    expected_fields: dict[str, time],
) -> None:
    """Setting a time writes the matching player config field."""
    await _setup(hass, mock_config_entry)

    await hass.services.async_call(
        TIME_DOMAIN,
        TimeService.SET_VALUE,
        {
            TargetKey.ENTITY_ID: entity_id,
            TimeServiceArgument.TIME: time(8, 30),
        },
        blocking=True,
    )

    mock_yoto_client.set_player_config.assert_awaited_once_with(
        PLAYER_ID, **expected_fields
    )
    mock_yoto_client.update_player_info.assert_awaited_once_with(PLAYER_ID)


async def test_set_value_failure(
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
            TIME_DOMAIN,
            TimeService.SET_VALUE,
            {
                TargetKey.ENTITY_ID: "time.nursery_yoto_day_mode_start",
                TimeServiceArgument.TIME: time(7, 0),
            },
            blocking=True,
        )


async def test_alarm_set_value(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Setting an alarm time updates that alarm and preserves sibling alarms."""
    await _setup(hass, mock_config_entry)
    original_alarms = list(mock_yoto_client.players[PLAYER_ID].info.config.alarms)

    await hass.services.async_call(
        TIME_DOMAIN,
        TimeService.SET_VALUE,
        {
            TargetKey.ENTITY_ID: ALARM_1_TIME_ENTITY_ID,
            TimeServiceArgument.TIME: time(6, 45),
        },
        blocking=True,
    )

    mock_yoto_client.set_alarms.assert_awaited_once_with(
        PLAYER_ID,
        [replace(original_alarms[0], time=time(6, 45)), original_alarms[1]],
    )
    mock_yoto_client.update_player_info.assert_awaited_once_with(PLAYER_ID)
    updated_state = hass.states.get(ALARM_1_TIME_ENTITY_ID)
    assert updated_state is not None
    assert updated_state.state == "06:45:00"


async def test_alarm_set_value_failure(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A failed alarm time write raises a translated Home Assistant error."""
    await _setup(hass, mock_config_entry)
    mock_yoto_client.set_alarms.side_effect = YotoError("API timeout")

    with pytest.raises(
        HomeAssistantError, match="Failed to update Yoto player settings"
    ):
        await hass.services.async_call(
            TIME_DOMAIN,
            TimeService.SET_VALUE,
            {
                TargetKey.ENTITY_ID: ALARM_1_TIME_ENTITY_ID,
                TimeServiceArgument.TIME: time(6, 45),
            },
            blocking=True,
        )


async def test_alarm_set_value_missing_index(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Setting time on an alarm removed while queued raises HomeAssistantError."""
    await _setup(hass, mock_config_entry)
    first_call_started = asyncio.Event()
    release_first_call = asyncio.Event()

    async def _slow_set_config(*args: object, **kwargs: object) -> None:
        first_call_started.set()
        await release_first_call.wait()

    mock_yoto_client.set_player_config.side_effect = _slow_set_config

    first_task = hass.async_create_task(
        hass.services.async_call(
            TIME_DOMAIN,
            TimeService.SET_VALUE,
            {
                TargetKey.ENTITY_ID: "time.nursery_yoto_day_mode_start",
                TimeServiceArgument.TIME: time(7, 0),
            },
            blocking=True,
        )
    )
    await first_call_started.wait()

    second_task = hass.async_create_task(
        hass.services.async_call(
            TIME_DOMAIN,
            TimeService.SET_VALUE,
            {
                TargetKey.ENTITY_ID: ALARM_1_TIME_ENTITY_ID,
                TimeServiceArgument.TIME: time(6, 45),
            },
            blocking=True,
        )
    )
    await asyncio.sleep(0)
    mock_yoto_client.players[PLAYER_ID].info.config.alarms.clear()
    release_first_call.set()
    await first_task

    with pytest.raises(
        HomeAssistantError, match="Failed to update Yoto player settings"
    ):
        await second_task


async def test_dynamic_alarm_time_added_and_removed(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Alarm time entities are added and cleaned up dynamically on refresh."""
    await _setup(hass, mock_config_entry)

    assert hass.states.get(ALARM_1_TIME_ENTITY_ID) is not None
    assert hass.states.get(ALARM_2_TIME_ENTITY_ID) is not None
    assert hass.states.get(ALARM_3_TIME_ENTITY_ID) is None

    player = mock_yoto_client.players[PLAYER_ID]
    player.info.config.alarms.append(
        Alarm(
            days_enabled="1111111",
            time=time(8, 15),
            sound_id="card-alarm-3",
            volume=6,
            enabled=True,
        )
    )
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    state_3 = hass.states.get(ALARM_3_TIME_ENTITY_ID)
    assert state_3 is not None
    assert state_3.state == "08:15:00"

    del player.info.config.alarms[1:]
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get(ALARM_1_TIME_ENTITY_ID) is not None
    assert hass.states.get(ALARM_2_TIME_ENTITY_ID) is None
    assert hass.states.get(ALARM_3_TIME_ENTITY_ID) is None
    assert (
        entity_registry.async_get_entity_id(
            TIME_DOMAIN, DOMAIN, f"{PLAYER_ID}_alarm_2_time"
        )
        is None
    )


@pytest.mark.usefixtures("mock_yoto_client")
async def test_stale_alarm_time_removed_on_startup(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Orphaned alarm time entities from prior runs are cleaned up on startup."""
    mock_config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        TIME_DOMAIN,
        DOMAIN,
        f"{PLAYER_ID}_alarm_3_time",
        config_entry=mock_config_entry,
    )

    with patch("homeassistant.components.yoto.PLATFORMS", [Platform.TIME]):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert (
        entity_registry.async_get_entity_id(
            TIME_DOMAIN, DOMAIN, f"{PLAYER_ID}_alarm_1_time"
        )
        is not None
    )
    assert (
        entity_registry.async_get_entity_id(
            TIME_DOMAIN, DOMAIN, f"{PLAYER_ID}_alarm_3_time"
        )
        is None
    )


async def test_stale_alarm_time_preserved_until_info_loaded(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Cold-start /config failures do not wipe pre-existing alarm time entries."""
    mock_config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        TIME_DOMAIN,
        DOMAIN,
        f"{PLAYER_ID}_alarm_3_time",
        config_entry=mock_config_entry,
    )

    player = mock_yoto_client.players[PLAYER_ID]
    player.info_refreshed_at = None
    player.info.config.alarms = []

    with patch("homeassistant.components.yoto.PLATFORMS", [Platform.TIME]):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert (
        entity_registry.async_get_entity_id(
            TIME_DOMAIN, DOMAIN, f"{PLAYER_ID}_alarm_3_time"
        )
        is not None
    )

    player.info_refreshed_at = datetime(2026, 5, 8, 12, 5, tzinfo=UTC)
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert (
        entity_registry.async_get_entity_id(
            TIME_DOMAIN, DOMAIN, f"{PLAYER_ID}_alarm_3_time"
        )
        is None
    )


async def test_cross_platform_alarm_writes_serialized(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Concurrent switch and time writes on the same player do not clobber each other."""
    with patch(
        "homeassistant.components.yoto.PLATFORMS", [Platform.SWITCH, Platform.TIME]
    ):
        await setup_integration(hass, mock_config_entry)

    toggle_started = asyncio.Event()
    release_toggle = asyncio.Event()

    async def _slow_set_alarm_enabled(
        device_id: str, index: int, enabled: bool
    ) -> None:
        toggle_started.set()
        await release_toggle.wait()
        player = mock_yoto_client.players[device_id]
        updated = list(player.info.config.alarms)
        updated[index] = replace(updated[index], enabled=enabled)
        player.info.config.alarms = updated

    mock_yoto_client.set_alarm_enabled.side_effect = _slow_set_alarm_enabled

    switch_task = hass.async_create_task(
        hass.services.async_call(
            SWITCH_DOMAIN,
            SwitchService.TURN_OFF,
            {TargetKey.ENTITY_ID: "switch.nursery_yoto_alarm_1"},
            blocking=True,
        )
    )
    await toggle_started.wait()

    time_task = hass.async_create_task(
        hass.services.async_call(
            TIME_DOMAIN,
            TimeService.SET_VALUE,
            {
                TargetKey.ENTITY_ID: ALARM_1_TIME_ENTITY_ID,
                TimeServiceArgument.TIME: time(6, 45),
            },
            blocking=True,
        )
    )
    await asyncio.sleep(0)
    assert mock_yoto_client.set_alarms.await_count == 0

    release_toggle.set()
    await asyncio.gather(switch_task, time_task)

    alarm_0 = mock_yoto_client.players[PLAYER_ID].info.config.alarms[0]
    assert alarm_0.enabled is False
    assert alarm_0.time == time(6, 45)
    switch_state = hass.states.get("switch.nursery_yoto_alarm_1")
    assert switch_state is not None
    assert switch_state.state == STATE_OFF
    time_state = hass.states.get(ALARM_1_TIME_ENTITY_ID)
    assert time_state is not None
    assert time_state.state == "06:45:00"


async def test_server_reordering_on_same_time_alarms(
    hass: HomeAssistant,
    mock_yoto_client: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Server-side alarm sorting (including same-time tie-breaks) syncs immediately."""
    with patch(
        "homeassistant.components.yoto.PLATFORMS", [Platform.SWITCH, Platform.TIME]
    ):
        await setup_integration(hass, mock_config_entry)

    async def _refresh_sorted(device_id: str) -> None:
        player = mock_yoto_client.players[device_id]
        player.info.config.alarms.sort(
            key=lambda a: (a.time or time.min, a.days_enabled or "")
        )

    mock_yoto_client.update_player_info.side_effect = _refresh_sorted

    # Setting Alarm 2 ("0000011", disabled) to 07:30 ties Alarm 1 ("1111100", enabled);
    # Yoto's backend re-sorts "0000011" into slot 0 and "1111100" into slot 1.
    await hass.services.async_call(
        TIME_DOMAIN,
        TimeService.SET_VALUE,
        {
            TargetKey.ENTITY_ID: ALARM_2_TIME_ENTITY_ID,
            TimeServiceArgument.TIME: time(7, 30),
        },
        blocking=True,
    )

    switch_1 = hass.states.get("switch.nursery_yoto_alarm_1")
    switch_2 = hass.states.get("switch.nursery_yoto_alarm_2")
    assert switch_1 is not None and switch_1.state == STATE_OFF
    assert switch_2 is not None and switch_2.state == STATE_ON

    await hass.services.async_call(
        SWITCH_DOMAIN,
        SwitchService.TURN_ON,
        {TargetKey.ENTITY_ID: "switch.nursery_yoto_alarm_1"},
        blocking=True,
    )

    alarms = mock_yoto_client.players[PLAYER_ID].info.config.alarms
    assert alarms[0].days_enabled == "0000011" and alarms[0].enabled is True
    assert alarms[1].days_enabled == "1111100" and alarms[1].enabled is True
    switch_1 = hass.states.get("switch.nursery_yoto_alarm_1")
    assert switch_1 is not None and switch_1.state == STATE_ON
