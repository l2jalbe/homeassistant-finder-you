"""Tests for the stable cloud session mode and the cloud stop fallback."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant import config_entries, data_entry_flow
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.finder_you.const import CONF_STABLE_SESSION, DOMAIN
from custom_components.finder_you.coordinator import FinderYouCoordinator

UUID = "b36d8cd3-9af0-41b0-8d50-17c8d77252b6"


def _coord(hass, stable: bool) -> FinderYouCoordinator:
    c = FinderYouCoordinator(hass, "a@b.c", "pw", stable_session=stable)
    c._plant_id = b"plant"
    c._enable_local_ble = False
    c.data = {UUID: None}
    return c


async def test_preemptive_rehandshake_disabled_in_stable(hass):
    c = _coord(hass, True)
    c._unverified_send_count = 99
    c._last_telemetry_change_ts = time.time() - 10_000
    assert c._should_preemptive_rehandshake() is False
    c2 = _coord(hass, False)
    c2._unverified_send_count = 99
    assert c2._should_preemptive_rehandshake() is True


async def test_poll_interval(hass):
    assert _coord(hass, True).update_interval.total_seconds() == 120
    assert _coord(hass, False).update_interval.total_seconds() == 30


async def test_timeout_keeps_session_in_stable(hass):
    c = _coord(hass, True)
    client = MagicMock()
    client.close = AsyncMock()
    c._client = client

    async def slow(_c):
        raise asyncio.TimeoutError()

    with pytest.raises(asyncio.TimeoutError):
        await c._run_or_reconnect(slow)
    assert c._client is client  # session kept
    client.close.assert_not_called()


async def test_timeout_drops_session_in_normal_mode(hass):
    c = _coord(hass, False)
    client = MagicMock()
    client.close = AsyncMock()
    c._client = client
    c._ensure_token = AsyncMock()
    calls = {"n": 0}

    async def fake_ensure():
        calls["n"] += 1
        if c._client is None:
            c._client = MagicMock()
        return c._client

    c._ensure_client = fake_ensure

    async def flaky(cl):
        if cl is client:
            raise asyncio.TimeoutError()
        return b"ok"

    assert await c._run_or_reconnect(flaky) == b"ok"
    client.close.assert_awaited()


async def test_send_command_no_inline_reclaim_in_stable(hass):
    c = _coord(hass, True)
    c._drop_client = AsyncMock()

    async def fake_send_and_verify(uuid, target, do_call, seq=None):
        c._unverified_send_count += 1  # simulate fast-path (no evidence)

    c._send_and_verify = fake_send_and_verify
    await c._send_command(UUID, 50, None)
    c._drop_client.assert_not_called()


async def test_reconnect_counter(hass):
    c = _coord(hass, True)
    c._ensure_token = AsyncMock()
    c._token = {"access_token": "x"}
    fake = MagicMock()
    fake.handshake = AsyncMock(return_value={})
    from custom_components.finder_you import coordinator as mod

    orig = mod.FinderHomeClient.connect
    mod.FinderHomeClient.connect = AsyncMock(return_value=fake)
    try:
        await c._ensure_client()
        assert c.reconnect_count == 0
        c._client = None
        await c._ensure_client()
        assert c.reconnect_count == 1
    finally:
        mod.FinderHomeClient.connect = orig


async def test_cloud_stop_sends_estimated_position(hass):
    c = _coord(hass, True)
    c._shutter_durations[UUID] = (20.0, 20.0)
    sent = {}

    async def fake_run(fn):
        cl = MagicMock()

        async def sop(plant, sid, pct):
            sent["pct"] = pct

        cl.set_open_percent = sop
        return await fn(cl)

    c._run_or_reconnect = fake_run
    now = time.time()
    # Closing from 100 -> 0, started 10.5 s ago, 20 s full travel => ~50 %
    c._shutter_start_pos[UUID] = 100
    c._pending_ble_shutter_target[UUID] = 0
    c._shutter_cmd_start_ts[UUID] = now - 10.5
    c._shutter_guard_until[UUID] = now + 30
    await c.async_stop_shutter(UUID)
    assert 45 <= sent["pct"] <= 55
    assert 45 <= c.data[UUID] <= 55


async def test_cloud_stop_unknown_start_full_close(hass):
    c = _coord(hass, True)
    c._shutter_durations[UUID] = (20.0, 20.0)
    sent = {}

    async def fake_run(fn):
        cl = MagicMock()

        async def sop(plant, sid, pct):
            sent["pct"] = pct

        cl.set_open_percent = sop
        return await fn(cl)

    c._run_or_reconnect = fake_run
    now = time.time()
    c._shutter_start_pos[UUID] = None  # unknown after HA restart
    c._pending_ble_shutter_target[UUID] = 0
    c._shutter_cmd_start_ts[UUID] = now - 5.5
    c._shutter_guard_until[UUID] = now + 30
    await c.async_stop_shutter(UUID)
    assert 70 <= sent["pct"] <= 80  # 100 -> 0, 5 s of 20 s => ~75 %


async def test_cloud_stop_unknown_position_does_nothing(hass):
    c = _coord(hass, True)
    c._run_or_reconnect = AsyncMock()
    await c.async_stop_shutter(UUID)
    c._run_or_reconnect.assert_not_called()


async def test_options_flow(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={"email": "a@b.c", "password": "x"}, options={})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == data_entry_flow.FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={CONF_STABLE_SESSION: True}
    )
    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_STABLE_SESSION] is True


async def test_diagnostic_sensors_share_gateway_device(hass):
    from custom_components.finder_you.sensor import (
        HandshakeAgeSensor,
        LastCommandAgeSensor,
        ReconnectCountSensor,
        TelemetryAgeSensor,
    )

    c = _coord(hass, True)
    sensors = [
        TelemetryAgeSensor(c),
        LastCommandAgeSensor(c),
        HandshakeAgeSensor(c),
        ReconnectCountSensor(c),
    ]
    ids = {frozenset(s.device_info["identifiers"]) for s in sensors}
    assert ids == {frozenset({(DOMAIN, "gateway_a@b.c")})}
    assert sensors[0].device_info["name"] == "Gateway Finder YOU"
    # unique_ids unchanged -> existing entity_ids are preserved
    assert [s.unique_id for s in sensors] == [
        "finder_you_gateway_telemetry_age",
        "finder_you_gateway_last_command_age",
        "finder_you_gateway_handshake_age",
        "finder_you_gateway_reconnect_count",
    ]


# --- Mesh relay status frames (real captures, 2026-11-07, shutter 05:61:06:00:F3:EB) ---

def _hx(s: str) -> list[int]:
    return [int(p, 16) for p in s.split()]


DIRECT = "05:61:06:00:F3:EB"
REPEATER = "05:61:03:20:F2:3E"
F_CLOSING = "06 00 F3 EB B1 64 10 00 41 EA 13"
F_STOP61 = "06 00 F3 EB B1 3D 00 00 42 01 13"
F_OPENING = "06 00 F3 EB B1 3D 01 00 42 12 13"
F_STOP100 = "06 00 F3 EB B1 64 00 00 42 37 13"


def _relay(frame: str) -> list[int]:
    b = _hx(frame)
    b[0] |= 0x40
    return b


def _router_with_shutter(hass):
    from custom_components.finder_you.api.plant import BleDirectDevice
    from custom_components.finder_you.topology import FinderTopologyRouter

    c = _coord(hass, True)
    c._ble_inventory = {
        UUID: BleDirectDevice(uuid=UUID, mac=DIRECT, family="13S2", key="00" * 16),
        "other": BleDirectDevice(uuid="other", mac=REPEATER, family="1YP2", key="00" * 16),
    }
    c.data = {UUID: 100}
    r = FinderTopologyRouter(hass, coordinator=c)
    return c, r


async def test_relay_frame_resolves_origin_and_updates_position(hass):
    c, r = _router_with_shutter(hass)
    # Only the RELAYED copy arrives (shutter out of direct range of the ESP32)
    r._process_finder_adv_bytes(REPEATER, -87, _relay(F_STOP61), "finder_ble_1", "finder_ble_1")
    assert c.data[UUID] == 61
    assert c.shutter_motion(UUID) is None


async def test_relay_and_direct_copies_are_deduplicated(hass):
    c, r = _router_with_shutter(hass)
    calls = []
    orig = c.handle_ble_device_state_update
    c.handle_ble_device_state_update = lambda *a, **k: (calls.append(k), orig(*a, **k))
    r._process_finder_adv_bytes(DIRECT, -69, _hx(F_STOP61), "n", "n")
    r._process_finder_adv_bytes(REPEATER, -87, _relay(F_STOP61), "n", "n")
    assert len(calls) == 1
    assert c.data[UUID] == 61


async def test_motion_flags_from_relay(hass):
    c, r = _router_with_shutter(hass)
    r._process_finder_adv_bytes(REPEATER, -79, _relay(F_CLOSING), "n", "n")
    assert c.shutter_motion(UUID) == "closing"
    r._process_finder_adv_bytes(REPEATER, -87, _relay(F_STOP61), "n", "n")
    assert c.shutter_motion(UUID) is None
    r._process_finder_adv_bytes(REPEATER, -81, _relay(F_OPENING), "n", "n")
    assert c.shutter_motion(UUID) == "opening"
    r._process_finder_adv_bytes(REPEATER, -88, _relay(F_STOP100), "n", "n")
    assert c.shutter_motion(UUID) is None
    assert c.data[UUID] == 100


async def test_unknown_relay_origin_still_ignored(hass):
    c, r = _router_with_shutter(hass)
    unknown = _relay("01 02 03 04 B1 10 00 00 42 01 13")
    r._process_finder_adv_bytes(REPEATER, -80, unknown, "n", "n")
    assert c.data[UUID] == 100


async def test_relayed_command_frame_ignored(hass):
    c, r = _router_with_shutter(hass)
    # 9-byte relayed frame (command) for the same origin -> not telemetry
    r._process_finder_adv_bytes(REPEATER, -80, _relay("06 00 F3 EB 05 AA BB CC DD"), "n", "n")
    assert c.data[UUID] == 100


async def test_motion_expires(hass):
    c, _ = _router_with_shutter(hass)
    c._shutter_durations[UUID] = (20.0, 20.0)
    c._shutter_motion[UUID] = ("closing", time.time() - 31)
    assert c.shutter_motion(UUID) is None


# --- v0.3.2: preferred ESP32 select (replaces the YAML routing map) ---------

from custom_components.finder_you.preferred_nodes import PreferredNodes  # noqa: E402


async def test_preferred_node_then_rssi(hass):
    c, r = _router_with_shutter(hass)
    r._esphome_nodes = {"finder_ble_1", "finder_ble_2"}
    r._discover_registered_nodes = lambda: None
    online = {"finder_ble_1", "finder_ble_2"}
    r.node_online = lambda n: n in online
    dev = c._ble_inventory[UUID]
    now = time.time()
    r._topology[DIRECT] = {
        "finder_ble_1": {"rssi": -65, "last_seen": now},
        "finder_ble_2": {"rssi": -80, "last_seen": now},
    }
    assert r.select_best_node(dev) == "finder_ble_1"  # auto -> best RSSI
    assert r.select_alternate_node(dev, exclude_node="finder_ble_1") == "finder_ble_2"
    c.preferred_nodes.set(UUID, "finder_ble_2")
    assert r.select_best_node(dev) == "finder_ble_2"  # forced
    assert r.select_alternate_node(dev, exclude_node="finder_ble_2") == "finder_ble_1"
    online.discard("finder_ble_2")  # forced node offline -> auto, choice kept
    assert r.select_best_node(dev) == "finder_ble_1"
    assert c.preferred_nodes.get(UUID) == "finder_ble_2"


async def test_legacy_yaml_imported_once_and_renamed(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    old = tmp_path / "finder_you_mappa_personalizzata.yaml"
    old.write_text(
        'tapparelle:\n  "Cucina finestra sx": finder-ble-2   # uuid b36d8cd3\n'
        '  "Lavanderia": auto\n  "1P Bagno": esp_sconosciuto\n'
    )
    p = PreferredNodes(hass)
    await p.async_load()
    shutters = [("Cucina finestra sx ", "b36d-a"), ("Lavanderia", "31ff-b"), ("1P Bagno", "f68d-c")]
    await p.async_import_legacy(shutters)
    assert p.get("b36d-a") == "finder_ble_2"
    assert p.get("31ff-b") is None
    assert p.get("f68d-c") == "esp_sconosciuto"  # kept; offline/unknown behaves as auto
    assert p.preferred_node("f68d-c", {"finder_ble_1"}) is None
    assert not old.exists()
    assert (tmp_path / "finder_you_mappa_personalizzata.yaml.importato").exists()
    # never recreated / re-imported
    p.set("b36d-a", None)
    await p.async_import_legacy(shutters)
    assert p.get("b36d-a") is None
    assert not old.exists()


async def test_preferred_select_options(hass):
    from custom_components.finder_you.select import PreferredNodeSelect

    c, r = _router_with_shutter(hass)
    c._topology_router = r
    online = {"finder_ble_1"}
    r._esphome_nodes = {"finder_ble_1", "finder_ble_2"}
    r._discover_registered_nodes = lambda: None
    r.node_online = lambda n: n in online
    c.preferred_nodes.remember_nodes({"finder_ble_1": "Finder BLE 1", "finder_ble_2": "Finder BLE Lavanderia"})
    sel = PreferredNodeSelect(c, _shutter(UUID, "Cucina finestra sx"))
    sel.hass = hass
    sel.async_write_ha_state = lambda: None
    assert sel.options == ["auto", "Finder BLE 1", "Finder BLE Lavanderia (non disponibile)"]
    assert sel.current_option == "auto"
    await sel.async_select_option("Finder BLE Lavanderia (non disponibile)")
    assert c.preferred_nodes.get(UUID) == "finder_ble_2"  # node id stored, not the name
    online.add("finder_ble_2")
    assert sel.current_option == "Finder BLE Lavanderia"
    c.preferred_nodes.remember_nodes({"finder_ble_2": "ESP Lavanderia"})  # renamed in HA
    assert sel.current_option == "ESP Lavanderia"
    await sel.async_select_option("auto")
    assert c.preferred_nodes.get(UUID) is None


async def test_esphome_node_resolution_is_exact(hass):
    from homeassistant.helpers import device_registry as dr

    _, r = _router_with_shutter(hass)
    r._esphome_nodes = {"finder_ble_1", "finder_ble_2"}
    reg = dr.async_get(hass)

    def esphome_dev(device_name, name, mac):
        e = MockConfigEntry(domain="esphome", data={"device_name": device_name})
        e.add_to_hass(hass)
        return reg.async_get_or_create(
            config_entry_id=e.entry_id, connections={(dr.CONNECTION_NETWORK_MAC, mac)}, name=name
        )

    d1 = esphome_dev("finder-ble-1", "Finder BLE 1", "aa:00:00:00:00:01")
    d2 = esphome_dev("finder-ble-2", "Finder BLE 2", "aa:00:00:00:00:02")
    proxy = esphome_dev("bluetooth-proxy-finder", "Finder proxy", "aa:00:00:00:00:03")
    assert r._resolve_esphome_node(None, d1.id) == "finder_ble_1"
    assert r._resolve_esphome_node(None, d2.id) == "finder_ble_2"  # was finder_ble_1 up to v0.3.1
    assert r._resolve_esphome_node(None, proxy.id) is None  # no single-word match
    # renamed by the user: still resolved through the ESPHome device_name
    reg.async_update_device(d2.id, name_by_user="Lavanderia ESP")
    r._dev_id_to_node.clear()
    assert r._resolve_esphome_node(None, d2.id) == "finder_ble_2"
    r._discover_registered_nodes = lambda: None
    assert r.node_labels() == {"finder_ble_1": "Finder BLE 1", "finder_ble_2": "Lavanderia ESP"}


async def test_no_author_specific_rules_left(hass):
    from custom_components.finder_you import topology

    src = open(topology.__file__).read()
    for token in ("bluetooth_proxy_sara", "esphome_web_cef3a0", "18264c", "NODE_ADJACENCY_MAP", "SOURCE_MAC_TO_NODE_MAP", "_get_affinity_node"):
        assert token not in src


# --- Group supervisor (strada B) - based on real captures 2026-11-08 ---------

from datetime import timedelta  # noqa: E402
from unittest.mock import patch as _patch  # noqa: E402

from homeassistant.util import dt as dt_util  # noqa: E402
from pytest_homeassistant_custom_component.common import async_fire_time_changed  # noqa: E402

from custom_components.finder_you.api.plant import Shutter  # noqa: E402

SALA_DX = "72a6279a-3ea3-418e-90d0-e821374c3fae"
SALA_SX = "1bd5ec9e-90d2-4d8d-abb3-498aedcefffc"
INGRESSO = "7c491637-4a7a-45f1-8528-33c4f550e373"
CMD_OPEN = "45 0B 00 00 09 59 1E A1 C7 E2 15 00 00 8A 17"   # code 09 (apri)
CMD_CLOSE = "49 0B 00 00 11 83 60 AC 54 E2 15 00 00 8A 17"  # code 11 (chiudi)


def _cmd(frame: str, seq: int) -> list[int]:
    b = _hx(frame)
    b[0] = seq * 4  # press counter: each press uses up to 4 values
    return b


def _shutter(uuid, name):
    import dataclasses
    fields = {f.name for f in dataclasses.fields(Shutter)}
    kw = {"uuid": uuid, "name": name}
    for f in fields - kw.keys():
        kw[f] = None
    return Shutter(**kw)


def _sup_coord(hass, tmp_path):
    c = _coord(hass, True)
    c._shutters = [_shutter(SALA_DX, "Sala finestra dx"), _shutter(SALA_SX, "Sala finestra sx"),
                   _shutter(INGRESSO, "Portafinestra ingresso")]
    c.data = {SALA_DX: 100, SALA_SX: 100, INGRESSO: 100}
    c.async_set_position = AsyncMock()
    return c, c.group_supervisor


async def _press(hass, sup, frame, seq, movers, direction):
    # real presses are seconds apart: forget motion from the previous press
    sup._motion_start = {u: (ts - 60, d) for u, (ts, d) in sup._motion_start.items()}
    sup._motion_now = {}
    sup.handle_command_frame(_cmd(frame, seq))
    sup.handle_command_frame(_cmd(frame, seq))  # duplicate copy from 2nd gateway
    t0 = sup._active["00008A17B"].ts
    for u in movers:
        sup._motion_start[u] = (t0 + 1.0, direction)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=4))
    await hass.async_block_till_done()


async def _teach(hass, sup, seq=1):
    for _ in range(2):
        await _press(hass, sup, CMD_CLOSE, seq, [SALA_DX, SALA_SX, INGRESSO], "close"); seq += 1
        await _press(hass, sup, CMD_OPEN, seq, [SALA_DX, SALA_SX, INGRESSO], "open"); seq += 1
    return seq


async def test_group_learning_from_motion(hass, tmp_path):
    c, sup = _sup_coord(hass, tmp_path)
    await _teach(hass, sup)
    assert sup.is_known("00008A17B")
    assert set(sup.members("00008A17B")) == {SALA_DX, SALA_SX, INGRESSO}
    assert sup.code_direction("00008A17B", 0x09) == "open"
    assert sup.code_direction("00008A17B", 0x11) == "close"
    c.async_set_position.assert_not_called()
    s = sup.summary()["00008A17B"]
    assert s["membri"] == ["Portafinestra ingresso", "Sala finestra dx", "Sala finestra sx"]
    assert s["codici"] == {"09": "apri", "11": "chiudi"}


async def test_group_correction_of_missing_member(hass, tmp_path):
    c, sup = _sup_coord(hass, tmp_path)
    seq = await _teach(hass, sup)
    c.data = {SALA_DX: 0, SALA_SX: 0, INGRESSO: 0}
    # the real case: 'apri' at mid-course, Sala finestra sx does not react
    await _press(hass, sup, CMD_OPEN, seq, [SALA_DX, INGRESSO], "open")
    c.async_set_position.assert_awaited_once_with(SALA_SX, 100)
    assert sup.corrections_total == 1


async def test_no_correction_when_nobody_moved(hass, tmp_path):
    c, sup = _sup_coord(hass, tmp_path)
    seq = await _teach(hass, sup)
    c.data = {SALA_DX: 100, SALA_SX: 100, INGRESSO: 100}
    await _press(hass, sup, CMD_OPEN, seq, [], "open")  # 'apri' with all already open
    c.async_set_position.assert_not_called()


async def test_no_correction_when_already_at_target(hass, tmp_path):
    c, sup = _sup_coord(hass, tmp_path)
    seq = await _teach(hass, sup)
    c.data = {SALA_DX: 0, SALA_SX: 100, INGRESSO: 0}
    await _press(hass, sup, CMD_OPEN, seq, [SALA_DX, INGRESSO], "open")
    c.async_set_position.assert_not_called()


async def test_unknown_code_never_corrected(hass, tmp_path):
    c, sup = _sup_coord(hass, tmp_path)
    seq = await _teach(hass, sup)
    c.data = {SALA_DX: 50, SALA_SX: 50, INGRESSO: 50}
    sup._groups["00008A17B"]["codes"] = {"11": {"close": 2}}  # "apri" not learned yet
    await _press(hass, sup, CMD_OPEN, seq, [SALA_DX, INGRESSO], "open")
    c.async_set_position.assert_not_called()


async def test_superseded_command_not_corrected(hass, tmp_path):
    c, sup = _sup_coord(hass, tmp_path)
    seq = await _teach(hass, sup)
    c.data = {SALA_DX: 0, SALA_SX: 0, INGRESSO: 0}
    sup._motion_start = {}
    sup.handle_command_frame(_cmd(CMD_OPEN, seq))
    t0 = sup._active["00008A17B"].ts
    sup._motion_start[SALA_DX] = (t0 + 0.8, "open")
    sup.handle_command_frame(_cmd(CMD_CLOSE, seq + 1))  # user presses again before 2.5 s
    sup._motion_start[SALA_DX] = (t0 + 1.2, "close")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=4))
    await hass.async_block_till_done()
    calls = [a.args for a in c.async_set_position.await_args_list]
    assert (SALA_SX, 100) not in calls  # the superseded 'apri' is never applied


async def test_correction_disabled_or_member_excluded(hass, tmp_path):
    c, sup = _sup_coord(hass, tmp_path)
    seq = await _teach(hass, sup)
    sup.set_correction_enabled("00008A17B", False)
    c.data = {SALA_DX: 0, SALA_SX: 0, INGRESSO: 0}
    await _press(hass, sup, CMD_OPEN, seq, [SALA_DX, INGRESSO], "open")
    c.async_set_position.assert_not_called()
    sup.set_correction_enabled("00008A17B", True)
    sup.set_member_included("00008A17B", SALA_SX, False)
    c.data = {SALA_DX: 0, SALA_SX: 0, INGRESSO: 0}
    await _press(hass, sup, CMD_OPEN, seq + 1, [SALA_DX, INGRESSO], "open")
    c.async_set_position.assert_not_called()
    sup.set_member_included("00008A17B", SALA_SX, True)
    c.data = {SALA_DX: 0, SALA_SX: 0, INGRESSO: 0}
    await _press(hass, sup, CMD_OPEN, seq + 2, [SALA_DX, INGRESSO], "open")
    c.async_set_position.assert_awaited_once_with(SALA_SX, 100)
    assert sup.corrections("00008A17B") == 1


async def test_ha_commanded_shutter_not_learned_nor_corrected(hass, tmp_path):
    c, sup = _sup_coord(hass, tmp_path)
    sup.note_ha_command(SALA_SX)
    await _press(hass, sup, CMD_CLOSE, 1, [SALA_DX, SALA_SX], "close")
    assert SALA_SX not in sup._groups["00008A17B"]["members"]


async def test_topology_forwards_command_frames(hass, tmp_path):
    c, r = _router_with_shutter(hass)
    c.group_supervisor.handle_command_frame = MagicMock()
    r._process_finder_adv_bytes(REPEATER, -90, _cmd(CMD_OPEN, 5), "n", "n")
    c.group_supervisor.handle_command_frame.assert_called_once()


async def test_member_still_moving_old_way_is_corrected(hass, tmp_path):
    """Real case: Sala sx was closing, missed 'apri' and kept closing."""
    c, sup = _sup_coord(hass, tmp_path)
    seq = await _teach(hass, sup)
    c.data = {SALA_DX: 60, SALA_SX: 60, INGRESSO: 60}
    sup._motion_start = {}
    sup._motion_now = {SALA_DX: "close", SALA_SX: "close", INGRESSO: "close"}
    sup.handle_command_frame(_cmd(CMD_OPEN, seq))
    # status frames after the command: two reverse, Sala sx keeps reporting "closing"
    sup.note_motion(SALA_DX, "opening")
    sup.note_motion(INGRESSO, "opening")
    sup.note_motion(SALA_SX, "closing")
    t0 = sup._active["00008A17B"].ts
    for u in (SALA_DX, INGRESSO):
        sup._motion_start[u] = (t0 + 1.0, "open")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=4))
    await hass.async_block_till_done()
    c.async_set_position.assert_awaited_once_with(SALA_SX, 100)


def test_note_motion_records_only_starts(hass):
    from custom_components.finder_you.group_supervisor import GroupSupervisor
    sup = GroupSupervisor(hass, MagicMock())
    sup.note_motion("u", "closing")
    t1 = sup._motion_start["u"][0]
    sup.note_motion("u", "closing")
    assert sup._motion_start["u"][0] == t1
    sup.note_motion("u", None)
    sup.note_motion("u", "closing")
    assert sup._motion_start["u"][0] >= t1



# --- v0.3.0: signal tracker, scenes device, group devices --------------------

from custom_components.finder_you.signal_tracker import SignalTracker  # noqa: E402


def test_signal_tracker_average_and_reception():
    t = SignalTracker()
    assert t.reception("u") is None and t.rssi("u") is None
    assert t.note_relay("u", "05:61:03:20:F2:3E", now=1000) is True
    assert t.reception("u", now=1000) == "solo_mesh"
    assert t.note_direct("u", "finder_ble_1", -70, now=1001) is True   # first value published at once
    assert t.rssi("u") == -70 and t.reception("u", now=1001) == "diretta"
    assert t.note_direct("u", "finder_ble_1", -80, now=1010) is False  # held (< 60 s)
    t.note_direct("u", "finder_ble_1", -90, now=1020)
    assert t.flush(now=1030) is False
    assert t.flush(now=1062) is True
    assert t.rssi("u") == -85
    attrs = t.attributes("u")
    assert attrs["esp32_migliore"] == "finder_ble_1" and attrs["rssi_per_esp32"] == {"finder_ble_1": -85}


def test_signal_tracker_per_esp32_averages():
    t = SignalTracker()
    t.note_direct("u", "finder_ble_1", -92, now=1000)
    t.note_direct("u", "finder_ble_2", -60, now=1001)
    t.note_direct("u", "finder_ble_1", -96, now=1002)
    t.note_direct("u", "finder_ble_2", -64, now=1003)
    t.flush(now=1070)
    assert t.rssi("u") == -62  # best ESP32, not the mix of both (-78)
    attrs = t.attributes("u")
    assert attrs["esp32_migliore"] == "finder_ble_2"
    assert attrs["rssi_per_esp32"] == {"finder_ble_1": -96, "finder_ble_2": -62}  # -92 was published at once
    assert t.reception("u", now=1070) == "diretta"


async def test_both_esp32_counted_despite_dedup(hass):
    c, r = _router_with_shutter(hass)
    r._process_finder_adv_bytes(DIRECT, -93, _hx(F_STOP100), "finder_ble_1", "finder_ble_1")
    r._process_finder_adv_bytes(DIRECT, -61, _hx(F_STOP100), "finder_ble_2", "finder_ble_2")
    c.signal_tracker.flush(now=time.time() + 120)
    assert c.signal_tracker.attributes(UUID)["rssi_per_esp32"] == {"finder_ble_1": -93, "finder_ble_2": -61}
    assert c.signal_tracker.rssi(UUID) == -61


async def test_topology_feeds_signal_tracker(hass):
    c, r = _router_with_shutter(hass)
    r._process_finder_adv_bytes(REPEATER, -88, _relay(F_STOP61), "finder_ble_1", "finder_ble_1")
    assert c.signal_tracker.reception(UUID) == "solo_mesh"
    r._process_finder_adv_bytes(DIRECT, -72, _hx(F_STOP100), "finder_ble_1", "finder_ble_1")
    assert c.signal_tracker.reception(UUID) == "diretta"
    assert c.signal_tracker.rssi(UUID) == -72


async def test_stale_scenario_devices_removed(hass):
    from homeassistant.helpers import device_registry as dr
    from custom_components.finder_you import _async_remove_stale_devices

    entry = MockConfigEntry(domain=DOMAIN, data={"email": "a@b.c", "password": "x"})
    entry.add_to_hass(hass)
    reg = dr.async_get(hass)
    old = reg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, "scenario_abc")}, name="Apri sala")
    shutter = reg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, SALA_SX)}, name="Sala finestra sx")
    _async_remove_stale_devices(hass, entry)
    assert reg.async_get(old.id) is None
    assert reg.async_get(shutter.id) is not None  # never touched


async def test_scene_entities_share_one_device(hass):
    from custom_components.finder_you.api.plant import Scenario
    from custom_components.finder_you.scene import FinderYouScene

    c = _coord(hass, True)
    a = FinderYouScene(c, Scenario(uuid="s1", name="Apri sala"))
    b = FinderYouScene(c, Scenario(uuid="s2", name="Chiudi Sala"))
    assert a.device_info["identifiers"] == b.device_info["identifiers"] == {(DOMAIN, "scenarios_a@b.c")}
    assert a.unique_id == "finder_you_scenario_s1"  # entity_ids preserved


async def test_group_entities_created_dynamically_and_forget(hass, tmp_path):
    from homeassistant.helpers import device_registry as dr
    from custom_components.finder_you.group_entities import (
        async_setup_group_entities, button_factory, sensor_factory, switch_factory,
    )

    c, sup = _sup_coord(hass, tmp_path)
    entry = MockConfigEntry(domain=DOMAIN, data={"email": "a@b.c", "password": "x"})
    entry.add_to_hass(hass)
    added = []
    for f in (switch_factory, sensor_factory, button_factory):
        async_setup_group_entities(hass, entry, c, lambda ents: added.extend(ents), f)
    assert added == []  # nothing learned yet
    await _teach(hass, sup)
    await hass.async_block_till_done()
    names = sorted(e.name for e in added)
    assert names == sorted([
        "Correzione automatica", "Includi Sala finestra dx", "Includi Sala finestra sx",
        "Includi Portafinestra ingresso", "Correzioni", "Osservazioni", "Dimentica gruppo",
    ])
    sw = next(e for e in added if e.name == "Includi Sala finestra sx")
    sw.hass = hass
    sw.async_write_ha_state = lambda: None
    await sw.async_turn_off()
    assert sup.member_included("00008A17B", SALA_SX) is False
    # forget -> device removed, entities re-created if learned again
    reg = dr.async_get(hass)
    reg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, "group_00008A17B")}, name="Gruppo Finder 00008A17B")
    btn = next(e for e in added if e.name == "Dimentica gruppo")
    await btn.async_press()
    await hass.async_block_till_done()
    assert reg.async_get_device(identifiers={(DOMAIN, "group_00008A17B")}) is None
    assert sup.known_groups() == []
    added.clear()
    await _teach(hass, sup, seq=20)
    await hass.async_block_till_done()
    assert len(added) == 7


async def test_group_label_uses_device_rename(hass, tmp_path):
    from homeassistant.helpers import device_registry as dr

    c, sup = _sup_coord(hass, tmp_path)
    entry = MockConfigEntry(domain=DOMAIN, data={"email": "a@b.c", "password": "x"})
    entry.add_to_hass(hass)
    reg = dr.async_get(hass)
    dev = reg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, "group_00008A17B")}, name="Gruppo Finder 00008A17B")
    assert sup.label("00008A17B") == "Gruppo Finder 00008A17B"
    reg.async_update_device(dev.id, name_by_user="Pulsante sala")
    assert sup.label("00008A17B") == "Pulsante sala"


async def test_full_entry_setup_smoke(hass, tmp_path):
    """Whole integration loads with all platforms (cloud mocked)."""
    from custom_components.finder_you.coordinator import FinderYouCoordinator

    entry = MockConfigEntry(domain=DOMAIN, data={"email": "a@b.c", "password": "x"},
                            options={CONF_STABLE_SESSION: True})
    entry.add_to_hass(hass)

    async def fake_update(self):
        self._shutters = [_shutter(SALA_SX, "Sala finestra sx")]
        return {SALA_SX: 100}

    with _patch.object(FinderYouCoordinator, "_async_update_data", fake_update):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    states = {s.entity_id: s.state for s in hass.states.async_all()}
    assert any(e.startswith("cover.") for e in states)
    assert "sensor.sala_finestra_sx_segnale_ble" in states
    assert any(e.startswith("sensor.sala_finestra_sx_") and ("reception" in e or "ricezione" in e) for e in states)
    assert hass.states.get("select.gruppo_finder_0b0000_aggiungi_tapparella") is None  # no groups yet
    assert any("cloud_reconnections" in e for e in states)
    assert await hass.config_entries.async_unload(entry.entry_id)


# --- v0.3.1: manual members, "debole" reception ------------------------------

CUCINA_DX = "8c159fa2-6305-452d-8805-12e03b66d278"


def _with_kitchen(c):
    c._shutters.append(_shutter(CUCINA_DX, "Cucina finestra dx"))
    c.data[CUCINA_DX] = 100


async def test_manual_member_is_corrected(hass, tmp_path):
    c, sup = _sup_coord(hass, tmp_path)
    _with_kitchen(c)
    seq = await _teach(hass, sup)  # Cucina dx never seen moving -> not learned
    assert CUCINA_DX not in sup.members("00008A17B")
    sup.add_manual_member("00008A17B", CUCINA_DX)
    assert CUCINA_DX in sup.members("00008A17B") and CUCINA_DX not in sup.learned_members("00008A17B")
    assert "Cucina finestra dx (manuale)" in sup.summary()["00008A17B"]["membri"]
    c.data = {SALA_DX: 0, SALA_SX: 0, INGRESSO: 0, CUCINA_DX: 0}
    await _press(hass, sup, CMD_OPEN, seq, [SALA_DX, SALA_SX, INGRESSO], "open")
    c.async_set_position.assert_awaited_once_with(CUCINA_DX, 100)


async def test_manual_member_alone_is_not_evidence(hass, tmp_path):
    c, sup = _sup_coord(hass, tmp_path)
    _with_kitchen(c)
    seq = await _teach(hass, sup)
    sup.add_manual_member("00008A17B", CUCINA_DX)
    c.data = {SALA_DX: 0, SALA_SX: 0, INGRESSO: 0, CUCINA_DX: 0}
    # only the manual member moves: not enough evidence that the group fired
    await _press(hass, sup, CMD_OPEN, seq, [CUCINA_DX], "open")
    c.async_set_position.assert_not_called()


async def test_remove_manual_member(hass, tmp_path):
    c, sup = _sup_coord(hass, tmp_path)
    _with_kitchen(c)
    await _teach(hass, sup)
    sup.add_manual_member("00008A17B", CUCINA_DX)
    sup.remove_manual_member("00008A17B", CUCINA_DX)
    assert CUCINA_DX not in sup.members("00008A17B")


async def test_select_entities_add_and_remove(hass, tmp_path):
    from custom_components.finder_you.group_entities import (
        GroupAddMemberSelect, GroupRemoveManualSelect, async_setup_group_entities, select_factory, switch_factory,
    )

    c, sup = _sup_coord(hass, tmp_path)
    _with_kitchen(c)
    entry = MockConfigEntry(domain=DOMAIN, data={"email": "a@b.c", "password": "x"})
    entry.add_to_hass(hass)
    switches, selects = [], []
    async_setup_group_entities(hass, entry, c, lambda e: switches.extend(e), switch_factory)
    async_setup_group_entities(hass, entry, c, lambda e: selects.extend(e), select_factory)
    await _teach(hass, sup)
    await hass.async_block_till_done()
    add = next(e for e in selects if isinstance(e, GroupAddMemberSelect))
    rem = next(e for e in selects if isinstance(e, GroupRemoveManualSelect))
    for e in (add, rem):
        e.hass = hass
        e.async_write_ha_state = lambda: None
    assert add.options == ["—", "Cucina finestra dx"]
    assert rem.options == ["—"]
    await add.async_select_option("Cucina finestra dx")
    await hass.async_block_till_done()
    assert any(e.name == "Includi Cucina finestra dx" for e in switches)
    assert add.options == ["—"] and rem.options == ["—", "Cucina finestra dx"]
    await rem.async_select_option("Cucina finestra dx")
    await hass.async_block_till_done()
    assert CUCINA_DX not in sup.members("00008A17B")
    n = len(switches)
    await add.async_select_option("Cucina finestra dx")  # can be added again
    await hass.async_block_till_done()
    assert len(switches) == n + 1


def test_reception_weak_state():
    t = SignalTracker()
    t.note_direct("u", "finder_ble_1", -95, now=1000)
    assert t.reception("u", now=1000) == "debole"
    t.note_direct("u", "finder_ble_1", -70, now=1070)
    assert t.reception("u", now=1070) == "diretta"
