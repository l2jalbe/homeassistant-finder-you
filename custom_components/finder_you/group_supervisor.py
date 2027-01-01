"""Group command supervisor: learn button/scenario groups and recover misses.

YESLY wall buttons and scenarios drive several shutters with ONE encrypted
15-byte mesh frame (EnOcean PTM 215B layout)::

    45 0B 00 00  09   59 1E A1 C7  E2 15 00 00 8A 17
    counter (LE) code MIC          sender address

The sender address is unique and fixed for each button; relays keep it. The
counter belongs to the button and grows with every frame, so no part of it
can identify the button (up to v0.3.6 bytes 1-3 were used as group id: it
changed every 256 frames and could become that of another button).

Code bits: 0x01 pressed (0 = released), 0x02/0x04 first pair of keys (A),
0x08/0x10 second pair (B). Wall modules send each press as 4 frames with
consecutive counters; battery-less buttons send one on press and one on
release. A group is one pair of keys of one button: "<address><A|B>".

We cannot decrypt it, but we can observe what happens next through the
plaintext status frames (motion byte). This module:

1. LEARNS, per group, which shutters start moving in the
   3.5 s after the command and in which direction, and maps each command
   code (byte 4) to "open"/"close" from the observed direction.
2. RECOVERS: on a later command of a known group with a known code, any
   learned member that has not started moving after CORRECTION_DELAY
   seconds - while at least one other member did move the expected way -
   and is not already at the target gets an individual set_position
   (local BLE first, cloud fallback) from the coordinator.

Safety rules: never for unknown codes, never if no member moved, never if
the shutter is already at the target, one correction per command, aborted
when a newer command of the same group arrives, shutters commanded by HA
around the same time are ignored. Per-group settings (name, on/off,
excluded shutters) are stored with the learned data in HA storage and
exposed as entities on one device per known group ("Gruppo Finder <id>"):
switch "Correzione automatica", one switch "Includi <tapparella>" per
member, sensors and a "Dimentica gruppo" button. See ROUTING.md.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

from .const import DOMAIN

if TYPE_CHECKING:
    from .coordinator import FinderYouCoordinator

_LOGGER = logging.getLogger(__name__)

SIGNAL_GROUPS_UPDATED = "finder_you_groups_updated"
STORAGE_KEY = "finder_you_groups"
STORAGE_VERSION = 1

COMMAND_FRAME_LEN = 15
PRESS_BURST_S = 1.5            # frames of one press arrive within this time
PRESS_FRAMES = 4               # max frames (consecutive counters) of one press
COUNTER_RESET_S = 600.0        # accept a lower counter only after this silence
MOTION_MIN_DELAY_S = 0.2       # motion earlier than this is not caused by the command
CORRECTION_DELAY_S = 2.5       # wait this long for members to start moving
LEARN_WINDOW_S = 3.5           # motion within this window counts for learning
HA_COMMAND_GUARD_S = 6.0       # shutters commanded by HA this close are ignored

MIN_GROUP_OBSERVATIONS = 2     # observations with movement before a group is "known"
MIN_MEMBER_COUNT = 2           # times a shutter must have moved with the group
MIN_MEMBER_RATIO = 0.5         # ... and in at least this share of observations
MIN_CODE_COUNT = 2             # consistent observations before a code is trusted
MIN_CODE_RATIO = 0.8

DIRECTION_TARGET = {"open": 100, "close": 0}


# One-time conversion of groups learned up to v0.3.6, whose id was a piece of
# the press counter: old group id -> button that used it (verified by pressing
# the buttons on 2027-01-01). Old groups not listed here are dropped and
# learned again with their real id.
LEGACY_GROUPS = {
    "0B0000": "00008A17B",
    "280000": "09007E88A",
    "290000": "09008308A",
}
DATA_FORMAT = 2


@dataclass(frozen=True)
class CommandFrame:
    """Decoded plaintext part of a 15-byte command frame."""

    sender: str  # last 4 bytes of the button address, hex
    button: str  # sender + pair of keys ("A"/"B")
    code: int  # code of the press (a release gets the code of its press)
    pressed: bool
    counter: int


def parse_command_frame(byte_list: list[int]) -> CommandFrame | None:
    """Decode a 15-byte YESLY command frame, None if it is not a key press."""
    if len(byte_list) != COMMAND_FRAME_LEN:
        return None
    raw = byte_list[4]
    if raw & 0x18:
        pair = "B"
    elif raw & 0x06:
        pair = "A"
    else:
        return None  # no key
    sender = "".join(f"{b:02X}" for b in byte_list[11:15])
    return CommandFrame(
        sender=sender,
        button=sender + pair,
        code=raw | 0x01,
        pressed=bool(raw & 0x01),
        counter=int.from_bytes(bytes(byte_list[0:4]), "little"),
    )


@dataclass
class _Observation:
    """One press of a button."""

    group_id: str
    code: int
    counter: int  # first frame received
    ts: float
    released: bool = False
    last_ts: float = 0.0  # last frame of the press
    superseded: bool = False
    corrected: set[str] = field(default_factory=set)
    unsubs: list = field(default_factory=list)


class GroupSupervisor:
    """Learns group membership and corrects shutters that missed a command."""

    def __init__(self, hass: HomeAssistant, coordinator: FinderYouCoordinator) -> None:
        self.hass = hass
        self._coordinator = coordinator
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        # group_id -> {"obs": int, "members": {uuid: n}, "codes": {"09": {"open": n, "close": n}}}
        self._groups: dict[str, dict[str, Any]] = {}
        # sender -> (highest counter received, time)
        self._last_counter: dict[str, tuple[int, float]] = {}
        self._active: dict[str, _Observation] = {}
        self._motion_start: dict[str, tuple[float, str]] = {}
        self._motion_now: dict[str, str | None] = {}
        self._ha_cmd_ts: dict[str, float] = {}
        self.corrections_total = 0

    # ---- persistence -------------------------------------------------------

    async def async_load(self) -> None:
        data = await self._store.async_load()
        if isinstance(data, dict):
            self._groups = data.get("groups", {}) or {}
            self.corrections_total = int(data.get("corrections_total", 0))
            if int(data.get("format", 1)) < DATA_FORMAT:
                self._convert_legacy_groups()
            _LOGGER.info("Loaded %d learned YESLY groups", len(self._groups))

    def _convert_legacy_groups(self) -> None:
        """Link the groups of v0.3.6 to their button, drop the unknown ones.

        Converted groups keep their old id as internal key, so that device,
        names, entities and settings stay as they are.
        """
        for gid in list(self._groups):
            button = LEGACY_GROUPS.get(gid)
            if button is None:
                self._groups.pop(gid)
                self._remove_device(gid)
                _LOGGER.info("Dropped group %s (old id, button unknown)", gid)
                continue
            g = self._groups[gid]
            g["button"] = button
            codes: dict[str, dict[str, int]] = {}
            for code_hex, counts in g.get("codes", {}).items():
                code = int(code_hex, 16)
                if not code & 0x1E:
                    continue  # no key
                merged = codes.setdefault(f"{code | 0x01:02X}", {})
                for direction, n in counts.items():
                    merged[direction] = merged.get(direction, 0) + int(n)
            g["codes"] = codes
            _LOGGER.info("Group %s linked to button %s", gid, button)
        self._save()

    def _group_for(self, button: str) -> str:
        """Group id of a button (converted groups have an older id)."""
        for gid, g in self._groups.items():
            if g.get("button") == button:
                return gid
        return button

    def button_id(self, group_id: str) -> str:
        """Address and pair of keys of the button of a group."""
        return self._groups.get(group_id, {}).get("button", group_id)

    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {
                "format": DATA_FORMAT,
                "groups": self._groups,
                "corrections_total": self.corrections_total,
            },
            10,
        )

    @callback
    def async_stop(self) -> None:
        for obs in self._active.values():
            self._cancel_timers(obs)
        self._active.clear()

    # ---- inputs ----------------------------------------------------------

    @callback
    def note_ha_command(self, uuid: str) -> None:
        """A shutter was commanded by HA (user, automation or correction)."""
        self._ha_cmd_ts[uuid] = time.time()

    @callback
    def note_motion(self, uuid: str, motion: str | None) -> None:
        """Motor state from a status frame ("opening"/"closing"/None=stopped).

        Only motion STARTS (or reversals) are recorded: a shutter that keeps
        moving the old way after missing a command must not look like it
        reacted to it.
        """
        direction = {"opening": "open", "closing": "close"}.get(motion or "")
        if direction is None:
            self._motion_now[uuid] = None
            return
        if self._motion_now.get(uuid) != direction:
            self._motion_now[uuid] = direction
            self._motion_start[uuid] = (time.time(), direction)

    @callback
    def handle_command_frame(self, byte_list: list[int]) -> None:
        frame = parse_command_frame(byte_list)
        if frame is None:
            return
        now = time.time()

        # The counter only grows: same or lower = copy relayed by the mesh
        # (even tens of seconds later), not a new press.
        last, last_ts = self._last_counter.get(frame.sender, (-1, 0.0))
        if frame.counter <= last and now - last_ts < COUNTER_RESET_S:
            return
        self._last_counter[frame.sender] = (frame.counter, now)

        group_id = self._group_for(frame.button)
        prev = self._active.get(group_id)
        if prev is not None and prev.code == frame.code:
            if not frame.pressed and frame.counter < prev.counter + PRESS_FRAMES and not prev.released:
                prev.released = True
                if now - prev.ts < PRESS_BURST_S:
                    self._schedule(prev, now)
                return
            if (
                frame.pressed
                and not prev.released
                and frame.counter < prev.counter + PRESS_FRAMES
                and now - prev.ts < PRESS_BURST_S
            ):
                self._schedule(prev, now)
                return

        if prev is not None:
            prev.superseded = True
        obs = _Observation(group_id, frame.code, frame.counter, now, released=not frame.pressed)
        self._active[group_id] = obs
        _LOGGER.debug(
            "Button %s pressed: group %s code %02X counter %d",
            frame.button,
            group_id,
            frame.code,
            frame.counter,
        )
        self._schedule(obs, now)

    @staticmethod
    def _cancel_timers(obs: _Observation) -> None:
        for unsub in obs.unsubs:
            unsub()
        obs.unsubs.clear()

    @callback
    def _schedule(self, obs: _Observation, now: float) -> None:
        """(Re)start the timers of a press, counted from its last frame."""
        obs.last_ts = now
        self._cancel_timers(obs)
        # HassJob runs plain lambdas in the executor: mark them as callbacks
        obs.unsubs = [
            async_call_later(self.hass, CORRECTION_DELAY_S, callback(lambda _t: self._async_correct(obs))),
            async_call_later(self.hass, LEARN_WINDOW_S, callback(lambda _t: self._async_learn(obs))),
        ]

    # ---- user settings (entities) -------------------------------------------

    def _settings(self, group_id: str) -> dict[str, Any]:
        g = self._groups.setdefault(group_id, {"obs": 0, "members": {}, "codes": {}})
        return g.setdefault("settings", {"enabled": True, "excluded": []})

    def correction_enabled(self, group_id: str) -> bool:
        return bool(self._groups.get(group_id, {}).get("settings", {}).get("enabled", True))

    def member_included(self, group_id: str, uuid: str) -> bool:
        return uuid not in self._groups.get(group_id, {}).get("settings", {}).get("excluded", [])

    @callback
    def set_correction_enabled(self, group_id: str, enabled: bool) -> None:
        self._settings(group_id)["enabled"] = bool(enabled)
        self._save()

    @callback
    def set_member_included(self, group_id: str, uuid: str, included: bool) -> None:
        excluded = self._settings(group_id)["excluded"]
        if included and uuid in excluded:
            excluded.remove(uuid)
        elif not included and uuid not in excluded:
            excluded.append(uuid)
        self._save()

    @callback
    def add_manual_member(self, group_id: str, uuid: str) -> None:
        """Add a shutter by hand: it stays a member even if never seen moving.

        Needed for shutters whose status frames the ESP32 rarely hears (or
        that always miss the group command): learning can never see them.
        """
        manual = self._settings(group_id).setdefault("manual", [])
        if uuid not in manual:
            manual.append(uuid)
            self._save()
            self._notify()

    @callback
    def remove_manual_member(self, group_id: str, uuid: str) -> None:
        manual = self._settings(group_id).setdefault("manual", [])
        if uuid in manual:
            manual.remove(uuid)
            self._save()
            self._notify()

    def corrections(self, group_id: str) -> int:
        return int(self._groups.get(group_id, {}).get("corrections", 0))

    def known_groups(self) -> list[str]:
        return [gid for gid in sorted(self._groups) if self.is_known(gid)]

    def label(self, group_id: str) -> str:
        """Group name as shown in HA (device name, user rename included)."""
        dev = dr.async_get(self.hass).async_get_device(identifiers={(DOMAIN, f"group_{group_id}")})
        if dev is not None:
            return dev.name_by_user or dev.name or group_id
        return group_id

    @callback
    def forget(self, group_id: str) -> None:
        """Drop everything learned about a group (and its device)."""
        self._groups.pop(group_id, None)
        obs = self._active.pop(group_id, None)
        if obs is not None:
            self._cancel_timers(obs)
        self._remove_device(group_id)
        self._save()
        self._notify()
        _LOGGER.info("Forgot group %s", group_id)

    def _remove_device(self, group_id: str) -> None:
        reg = dr.async_get(self.hass)
        dev = reg.async_get_device(identifiers={(DOMAIN, f"group_{group_id}")})
        if dev is not None:
            reg.async_remove_device(dev.id)

    @callback
    def _notify(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_GROUPS_UPDATED)

    # ---- learned model ---------------------------------------------------

    def _movers(self, obs: _Observation, until: float) -> dict[str, str]:
        out: dict[str, str] = {}
        for uuid, (ts, direction) in self._motion_start.items():
            if obs.ts + MOTION_MIN_DELAY_S <= ts <= until:
                if abs(self._ha_cmd_ts.get(uuid, 0) - obs.ts) < HA_COMMAND_GUARD_S and uuid not in obs.corrected:
                    continue  # moved because HA commanded it
                out[uuid] = direction
        return out

    def learned_members(self, group_id: str) -> list[str]:
        """Members learned from observed motion."""
        g = self._groups.get(group_id)
        if not g:
            return []
        obs = max(1, int(g.get("obs", 0)))
        return [
            u
            for u, n in g.get("members", {}).items()
            if n >= MIN_MEMBER_COUNT and n / obs >= MIN_MEMBER_RATIO
        ]

    def manual_members(self, group_id: str) -> list[str]:
        """Members added by hand (always members, see add_manual_member)."""
        return list(self._groups.get(group_id, {}).get("settings", {}).get("manual", []))

    def members(self, group_id: str) -> list[str]:
        """Learned + manual members."""
        out = self.learned_members(group_id)
        out += [u for u in self.manual_members(group_id) if u not in out]
        return out

    def code_direction(self, group_id: str, code: int) -> str | None:
        g = self._groups.get(group_id)
        if not g:
            return None
        counts = g.get("codes", {}).get(f"{code:02X}", {})
        total = sum(counts.values())
        if not total:
            return None
        direction, n = max(counts.items(), key=lambda kv: kv[1])
        if n >= MIN_CODE_COUNT and n / total >= MIN_CODE_RATIO:
            return direction
        return None

    def is_known(self, group_id: str) -> bool:
        g = self._groups.get(group_id)
        return (
            bool(g)
            and int(g.get("obs", 0)) >= MIN_GROUP_OBSERVATIONS
            and bool(self.learned_members(group_id))
        )

    def summary(self) -> dict[str, dict[str, Any]]:
        """Readable view for the routing map file."""
        names = {s.uuid: s.name.strip() for s in self._coordinator.shutters}
        out: dict[str, dict[str, Any]] = {}
        for gid, g in sorted(self._groups.items()):
            codes = {}
            for code_hex in sorted(g.get("codes", {})):
                d = self.code_direction(gid, int(code_hex, 16))
                codes[code_hex] = {"open": "apri", "close": "chiudi"}.get(d or "", "?")
            manual = set(self.manual_members(gid)) - set(self.learned_members(gid))
            out[gid] = {
                "membri": sorted(
                    names.get(u, u[:8]) + (" (manuale)" if u in manual else "") for u in self.members(gid)
                ),
                "codici": codes,
                "osservazioni": int(g.get("obs", 0)),
            }
        return out

    # ---- timers ------------------------------------------------------------

    @callback
    def _async_learn(self, obs: _Observation) -> None:
        movers = self._movers(obs, obs.last_ts + LEARN_WINDOW_S)
        for uuid in obs.corrected:
            movers.setdefault(uuid, "")  # corrected members stay members
        real = {u: d for u, d in movers.items() if d}
        if not real:
            return
        before = (self.is_known(obs.group_id), tuple(sorted(self.members(obs.group_id))))
        g = self._groups.setdefault(obs.group_id, {"obs": 0, "members": {}, "codes": {}})
        g["obs"] = int(g.get("obs", 0)) + 1
        for uuid in movers:
            g["members"][uuid] = int(g["members"].get(uuid, 0)) + 1
        dirs = list(real.values())
        majority = max(set(dirs), key=dirs.count)
        code_counts = g["codes"].setdefault(f"{obs.code:02X}", {})
        code_counts[majority] = int(code_counts.get(majority, 0)) + 1
        _LOGGER.info(
            "Learned group %s code %02X -> %s (%d shutter(s) moved, observation #%d)",
            obs.group_id,
            obs.code,
            majority,
            len(real),
            g["obs"],
        )
        self._save()
        after = (self.is_known(obs.group_id), tuple(sorted(self.members(obs.group_id))))
        if after != before:
            self._notify()
        else:
            self._coordinator.async_update_listeners()

    @callback
    def _async_correct(self, obs: _Observation) -> None:
        if obs.superseded or not self.is_known(obs.group_id):
            return
        if not self.correction_enabled(obs.group_id):
            return
        direction = self.code_direction(obs.group_id, obs.code)
        if direction not in DIRECTION_TARGET:
            return
        target = DIRECTION_TARGET[direction]
        movers = self._movers(obs, obs.last_ts + CORRECTION_DELAY_S + 0.5)
        learned = set(self.learned_members(obs.group_id))
        if not any(d == direction for u, d in movers.items() if u in learned):
            return  # no evidence the group command was executed: do nothing
        names = {s.uuid: s.name.strip() for s in self._coordinator.shutters}
        for uuid in self.members(obs.group_id):
            if movers.get(uuid) == direction or not self.member_included(obs.group_id, uuid):
                continue  # reacted the right way (a start the other way does not count)
            if time.time() - self._ha_cmd_ts.get(uuid, 0) < HA_COMMAND_GUARD_S:
                continue
            pos = (self._coordinator.data or {}).get(uuid)
            if isinstance(pos, (int, float)) and abs(pos - target) <= 2:
                continue  # already where the group wants it
            obs.corrected.add(uuid)
            self.corrections_total += 1
            g = self._groups[obs.group_id]
            g["corrections"] = int(g.get("corrections", 0)) + 1
            label = self.label(obs.group_id)
            _LOGGER.warning(
                "Group '%s' %s: %s did not react within %.1fs - sending individual command %d%%",
                label,
                "apri" if direction == "open" else "chiudi",
                names.get(uuid, uuid),
                CORRECTION_DELAY_S,
                target,
            )
            self.note_ha_command(uuid)
            self.hass.async_create_task(self._coordinator.async_set_position(uuid, target))
        if obs.corrected:
            self._save()
            self._coordinator.async_update_listeners()
