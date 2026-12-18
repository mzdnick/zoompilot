"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import time

from openpilot.cereal import log

# Hold ignition through CAN gaps while the ignition line remains high. panda only drops
# ignitionCan after 3-4 s without the ignition frame, so a gap can only reach this code once the
# bus has been dead that long; the hold keeps the drive alive instead of tearing it down. It does
# not apply to Mazda's roughly 30-second ignition-line delay after key-off (see below).
IGNITION_CAN_DROP_HOLD_S = 5.0

# Bus 0 counts as alive if its panda receive counter moved this recently. pandaStates is 10 Hz,
# so a live bus moves it every sample; the window only has to cover callers polling faster.
BUS_ALIVE_WINDOW_S = 0.3

# ignitionCan off while bus 0 is alive must last this long to be a key-off. Anything that reads
# off for less than the ignition frame's period plus a pandaStates sample is not one: a panda that
# just rebooted, a bus coming back from a gap (both read off until the next ignition frame, Mazda's
# 0x9E at 10 Hz) or a single odd ignition frame, which panda keeps for a whole period. The car's
# own key-off keeps the window free of CAN faults (opendbc: Mazda reads 0x9E, canValid stays set),
# and the first fault left, panda's safety RX checks (controlsMismatch), comes ~0.9 s after.
KEY_OFF_CONFIRM_S = 0.25

# Each process tracks the monotonic time it last observed CAN ignition.
_ignition_can_last_seen: float | None = None
# Summed bus 0 receive count across valid pandas, and when it last changed.
_bus_rx_total: int | None = None
_bus_rx_last_change: float | None = None
# When ignitionCan went off with bus 0 alive, while that lasts.
_key_off_since: float | None = None


def _bus_alive(valid, now: float) -> bool:
  global _bus_rx_total, _bus_rx_last_change
  total = sum(ps.canState0.totalRxCnt for ps in valid)
  if _bus_rx_total is not None and total != _bus_rx_total:
    _bus_rx_last_change = now
  _bus_rx_total = total
  return _bus_rx_last_change is not None and (now - _bus_rx_last_change) < BUS_ALIVE_WINDOW_S


def _reset() -> None:
  global _ignition_can_last_seen, _bus_rx_total, _bus_rx_last_change, _key_off_since
  _ignition_can_last_seen = None
  _bus_rx_total = None
  _bus_rx_last_change = None
  _key_off_since = None


def get_ignition_state(panda_states, now: float | None = None) -> bool:
  global _ignition_can_last_seen, _key_off_since
  if now is None:
    now = time.monotonic()

  valid = [ps for ps in panda_states if ps.pandaType != log.PandaState.PandaType.unknown]
  if not valid:
    _reset()
    return False

  # tracked on every sample, so a caller's first sample after the drop already knows the bus
  bus_alive = _bus_alive(valid, now)

  if any(ps.ignitionCan for ps in valid):
    _ignition_can_last_seen = now
    _key_off_since = None
    return True

  if not any(ps.ignitionLine for ps in valid):
    _key_off_since = None
    return False

  # Line-only cars follow the ignition line.
  if _ignition_can_last_seen is None:
    return True

  # CAN ignition is off while frames are still arriving: the car reported key-off (Mazda 0x9E
  # leaves the run state while bus 0 keeps running), once it outlasts the confirm window.
  if bus_alive:
    if _key_off_since is None:
      _key_off_since = now
    return (now - _key_off_since) < KEY_OFF_CONFIRM_S
  _key_off_since = None

  # Bus quiet: a CAN gap, not a key-off. Ride it out on the line for the bounded hold window.
  return (now - _ignition_can_last_seen) < IGNITION_CAN_DROP_HOLD_S
