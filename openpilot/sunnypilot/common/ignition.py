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

# After a panda reboot, ignitionCan reads off until the next ignition frame arrives while the
# bus is alive, which looks like key-off. Don't trust that for this long after the panda's uptime
# goes backwards; the CAN-gap hold applies instead.
PANDA_REBOOT_GRACE_S = 2.0

# Each process tracks the monotonic time it last observed CAN ignition.
_ignition_can_last_seen: float | None = None
# Summed bus 0 receive count across valid pandas, and when it last changed.
_bus_rx_total: int | None = None
_bus_rx_last_change: float | None = None
# Last uptime seen per panda, and when one last went backwards (a panda reboot).
_panda_uptimes: list[int] | None = None
_panda_reboot_at: float | None = None


def _bus_alive(valid, now: float) -> bool:
  global _bus_rx_total, _bus_rx_last_change
  total = sum(ps.canState0.totalRxCnt for ps in valid)
  if _bus_rx_total is not None and total != _bus_rx_total:
    _bus_rx_last_change = now
  _bus_rx_total = total
  return _bus_rx_last_change is not None and (now - _bus_rx_last_change) < BUS_ALIVE_WINDOW_S


def _panda_rebooted_recently(valid, now: float) -> bool:
  global _panda_uptimes, _panda_reboot_at
  uptimes = [ps.uptime for ps in valid]
  if _panda_uptimes is not None and len(uptimes) == len(_panda_uptimes) and \
     any(new < old for new, old in zip(uptimes, _panda_uptimes, strict=True)):
    _panda_reboot_at = now
  _panda_uptimes = uptimes
  return _panda_reboot_at is not None and (now - _panda_reboot_at) < PANDA_REBOOT_GRACE_S


def _reset() -> None:
  global _ignition_can_last_seen, _bus_rx_total, _bus_rx_last_change, _panda_uptimes, _panda_reboot_at
  _ignition_can_last_seen = None
  _bus_rx_total = None
  _bus_rx_last_change = None
  _panda_uptimes = None
  _panda_reboot_at = None


def get_ignition_state(panda_states, now: float | None = None) -> bool:
  global _ignition_can_last_seen
  if now is None:
    now = time.monotonic()

  valid = [ps for ps in panda_states if ps.pandaType != log.PandaState.PandaType.unknown]
  if not valid:
    _reset()
    return False

  bus_alive = _bus_alive(valid, now)
  rebooted = _panda_rebooted_recently(valid, now)

  if any(ps.ignitionCan for ps in valid):
    _ignition_can_last_seen = now
    return True

  if not any(ps.ignitionLine for ps in valid):
    return False

  # Line-only cars follow the ignition line.
  if _ignition_can_last_seen is None:
    return True

  # CAN ignition is off while frames are still arriving: the car reported key-off (Mazda 0x9E
  # leaves the run state while bus 0 keeps running). Go offroad on this sample. Waiting even one
  # more sample is too long: pt messages time out ~45 ms after key-off, canError fires, and with
  # MADS paused or engaged that shows TAKE CONTROL IMMEDIATELY before the UI leaves onroad.
  if bus_alive and not rebooted:
    return False

  # Bus quiet: a CAN gap, not a key-off. Ride it out on the line for the bounded hold window.
  return (now - _ignition_can_last_seen) < IGNITION_CAN_DROP_HOLD_S
