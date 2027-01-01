"""Group supervisor: button identification, press counting, v0.3.6 conversion.

Frames marked "real" were recorded on 2027-01-01 from wall modules (kitchen,
ground floor) and a battery-less two-key button (living room).
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.finder_you import group_supervisor as gs

KITCHEN = ["k1", "k2", "k3"]
LIVING = ["door", "s1", "s2"]
GROUND = [*KITCHEN, *LIVING, "bath"]
K, G, S = "09007E88A", "09008308A", "00008A17B"


def raw(text: str) -> list[int]:
    return [int(b, 16) for b in text.split()]


def frame(sender: str, counter: int, code: int) -> list[int]:
    return [*counter.to_bytes(4, "little"), code, 1, 2, 3, 4, 0xE2, 0x15, *bytes.fromhex(sender)]


class Clock:
    def __init__(self) -> None:
        self.now = dt_util.utcnow().timestamp()

    def time(self) -> float:
        return self.now


@pytest.fixture
def env(hass, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(gs, "time", clock)
    coord = SimpleNamespace(
        shutters=[SimpleNamespace(uuid=u, name=u) for u in GROUND],
        data=dict.fromkeys(GROUND, 100),
        async_set_position=AsyncMock(),
        async_update_listeners=MagicMock(),
    )
    sup = gs.GroupSupervisor(hass, coord)
    sup._save = MagicMock()

    async def advance(seconds: float) -> None:
        clock.now += seconds
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds + 0.6), fire_all=False)
        await hass.async_block_till_done()

    def known(gid: str, members: list[str], **extra) -> None:
        sup._groups[gid] = {
            "obs": 10,
            "members": dict.fromkeys(members, 10),
            "codes": {"03": {"open": 5}, "05": {"close": 5}, "09": {"open": 5}, "11": {"close": 5}},
            **extra,
        }

    async def press(sender: str, counter: int, code: int, movers, motion="closing") -> None:
        """Wall module press: 4 frames, then the shutters start."""
        for i in range(4):
            sup.handle_command_frame(frame(sender, counter + i, code))
            clock.now += 0.15
        clock.now += 0.5
        for uuid in movers:
            sup.note_motion(uuid, None)
            sup.note_motion(uuid, motion)
        await advance(2.5)
        await advance(1.5)

    yield SimpleNamespace(sup=sup, coord=coord, clock=clock, advance=advance, known=known, press=press)
    sup.async_stop()


def moved(env) -> set[str]:
    return {c.args[0] for c in env.coord.async_set_position.call_args_list}


@pytest.mark.parametrize(
    ("text", "button", "code", "pressed", "counter"),
    [  # all real
        ("15 29 00 00 03 27 35 16 E0 E2 15 09 00 7E 88", K, 0x03, True, 0x2915),
        ("19 29 00 00 05 83 95 B0 87 E2 15 09 00 7E 88", K, 0x05, True, 0x2919),
        ("93 2A 00 00 03 C8 61 19 AC E2 15 09 00 83 08", G, 0x03, True, 0x2A93),
        ("97 2A 00 00 05 D8 2F 26 5B E2 15 09 00 83 08", G, 0x05, True, 0x2A97),
        ("8B 0B 00 00 09 BE 8E 5F E6 E2 15 00 00 8A 17", S, 0x09, True, 0x0B8B),
        ("8C 0B 00 00 08 94 0A 7B 16 E2 15 00 00 8A 17", S, 0x09, False, 0x0B8C),
        ("8D 0B 00 00 11 EC E0 BA B9 E2 15 00 00 8A 17", S, 0x11, True, 0x0B8D),
        ("8E 0B 00 00 10 1C D0 6E 01 E2 15 00 00 8A 17", S, 0x11, False, 0x0B8E),
    ],
)
def test_parse_real_frames(text, button, code, pressed, counter):
    f = gs.parse_command_frame(raw(text))
    assert (f.button, f.code, f.pressed, f.counter) == (button, code, pressed, counter)


def test_parse_rejects_other_frames():
    assert gs.parse_command_frame([0] * 11) is None
    assert gs.parse_command_frame(frame("09007E88", 1, 0x00)) is None


def test_four_key_button_is_two_groups():
    a = gs.parse_command_frame(frame("00008A17", 1, 0x03))
    b = gs.parse_command_frame(frame("00008A17", 2, 0x09))
    assert a.button != b.button and a.sender == b.sender


async def test_kitchen_never_moves_ground_floor_even_with_same_counter_page(env):
    """The fault of 2026-12-31: kitchen press corrected the entrance door."""
    env.known(K, KITCHEN)
    env.known(G, GROUND)
    await env.press("09008308", 0x2900, 0x05, GROUND)
    await env.press("09007E88", 0x2910, 0x05, KITCHEN)
    await env.press("09007E88", 0x2A00, 0x05, KITCHEN)  # counter page changed
    assert moved(env) == set()
    assert set(env.sup._groups) == {K, G}


async def test_member_that_missed_the_command_is_corrected_once(env):
    env.known(G, GROUND)
    await env.press("09008308", 0x2A97, 0x05, [u for u in GROUND if u != "door"])
    env.coord.async_set_position.assert_awaited_once_with("door", 0)


async def test_correction_with_shutters_already_in_position(env):
    """Most of the group is already closed: the one that missed is corrected."""
    env.known(G, GROUND)
    env.coord.data.update(dict.fromkeys([*KITCHEN, "s1", "s2"], 0))
    await env.press("09008308", 0x2A97, 0x05, ["bath"])
    env.coord.async_set_position.assert_awaited_once_with("door", 0)


async def test_one_press_is_one_observation_and_late_copies_are_ignored(env):
    await env.press("09007E88", 0x2915, 0x03, KITCHEN, "opening")
    assert env.sup._groups[K]["obs"] == 1
    env.clock.now += 20
    env.sup.note_motion("door", "opening")
    for c in (0x2918, 0x2916):  # relayed again by the mesh
        env.sup.handle_command_frame(frame("09007E88", c, 0x03))
    await env.advance(4)
    assert env.sup._groups[K]["obs"] == 1
    await env.press("09007E88", 0x2919, 0x05, KITCHEN)
    assert env.sup._groups[K]["obs"] == 2
    assert env.sup.is_known(K)


async def test_press_and_release_are_one_observation(env):
    env.sup.handle_command_frame(frame("00008A17", 0x0B8B, 0x09))
    env.clock.now += 0.4
    env.sup.handle_command_frame(frame("00008A17", 0x0B8C, 0x08))
    env.clock.now += 0.5
    for u in LIVING:
        env.sup.note_motion(u, "opening")
    await env.advance(2.5)
    await env.advance(1.5)
    assert env.sup._groups[S]["obs"] == 1
    assert env.sup._groups[S]["codes"] == {"09": {"open": 1}}


async def test_release_alone_counts_as_the_press(env):
    """Press frame lost, only the release is heard."""
    env.known(S, LIVING)
    env.sup.handle_command_frame(frame("00008A17", 0x0B8E, 0x10))
    env.clock.now += 0.5
    for u in ("s1", "s2"):
        env.sup.note_motion(u, "closing")
    await env.advance(2.6)
    assert moved(env) == {"door"}


async def test_second_quick_press_aborts_the_correction(env):
    """Same key again = stop: the first press must not be corrected."""
    env.known(G, GROUND)
    for i in range(4):
        env.sup.handle_command_frame(frame("09008308", 0x2A97 + i, 0x05))
    env.clock.now += 0.5
    for u in KITCHEN:
        env.sup.note_motion(u, "closing")
    env.clock.now += 0.3
    for i in range(4):
        env.sup.handle_command_frame(frame("09008308", 0x2A9B + i, 0x05))
    for u in KITCHEN:
        env.sup.note_motion(u, None)
    await env.advance(2.6)
    await env.advance(1.5)
    assert moved(env) == set()


async def test_conversion_keeps_settings_and_drops_old_groups(env, hass):
    env.known("280000", ["k1"], settings={"enabled": True, "excluded": [], "manual": ["k2", "k3"]})
    env.known("290000", GROUND, settings={"enabled": False, "excluded": ["bath"]}, corrections=12)
    env.known("0B0000", LIVING)
    env.sup._groups["0B0000"]["codes"] = {"08": {"open": 3}, "09": {"open": 4}, "10": {}, "11": {"close": 2}}
    env.sup._groups["280000"]["codes"]["00"] = {"open": 1}
    env.known("2A0000", GROUND)
    env.sup._groups["080000"] = {"obs": 1, "members": {}, "codes": {"00": {"open": 1}}}
    env.sup._store.async_load = AsyncMock(
        return_value={"groups": env.sup._groups, "corrections_total": 19}
    )
    await env.sup.async_load()

    assert set(env.sup._groups) == {"280000", "290000", "0B0000"}
    assert env.sup.button_id("290000") == G
    assert env.sup.members("280000") == KITCHEN
    assert not env.sup.correction_enabled("290000")
    assert not env.sup.member_included("290000", "bath")
    assert env.sup.corrections("290000") == 12
    assert env.sup.corrections_total == 19
    assert env.sup._groups["0B0000"]["codes"] == {"09": {"open": 7}, "11": {"close": 2}}
    assert "00" not in env.sup._groups["280000"]["codes"]

    await env.press("09007E88", 0x2920, 0x05, KITCHEN)
    assert env.sup._groups["280000"]["obs"] == 11
    assert env.sup._groups["290000"]["obs"] == 10
    assert moved(env) == set()


async def test_conversion_runs_only_once(env):
    env.sup._store.async_load = AsyncMock(
        return_value={"format": 2, "groups": {K: {"obs": 3, "members": {}, "codes": {}}}}
    )
    await env.sup.async_load()
    assert set(env.sup._groups) == {K}
