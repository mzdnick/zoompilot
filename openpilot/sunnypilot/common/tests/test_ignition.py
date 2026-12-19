"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from types import SimpleNamespace

import pytest

from openpilot.cereal import log
from openpilot.sunnypilot.common import ignition
from openpilot.sunnypilot.common.ignition import get_ignition_state, IGNITION_CAN_DROP_HOLD_S, PANDA_REBOOT_GRACE_S

PandaType = log.PandaState.PandaType


def ps(can=False, line=False, panda_type=PandaType.tres, rx=0, uptime=1000):
  return SimpleNamespace(pandaType=panda_type, ignitionCan=can, ignitionLine=line, uptime=uptime,
                         canState0=SimpleNamespace(totalRxCnt=rx))


@pytest.fixture(autouse=True)
def _fresh_state():
  ignition._reset()
  yield
  ignition._reset()


class TestIgnition:
  def test_can_on(self):
    assert get_ignition_state([ps(can=True)], now=0.0)
    assert get_ignition_state([ps(can=True, line=True)], now=1.0)

  def test_can_drop_with_line_high_holds_then_releases(self):
    assert get_ignition_state([ps(can=True, line=True)], now=10.0)
    for dt in (0.0, 1.0, IGNITION_CAN_DROP_HOLD_S - 0.1):
      assert get_ignition_state([ps(can=False, line=True)], now=10.0 + dt)
    assert not get_ignition_state([ps(can=False, line=True)], now=10.0 + IGNITION_CAN_DROP_HOLD_S)
    # Mazda: line stays high ~30 s after key-off, it must not bring ignition back
    assert not get_ignition_state([ps(can=False, line=True)], now=35.0)

  def test_can_drop_with_line_low_is_off_immediately(self):
    assert get_ignition_state([ps(can=True, line=True)], now=10.0)
    assert not get_ignition_state([ps(can=False, line=False)], now=10.0)

  def test_line_only_car_follows_the_line(self):
    assert get_ignition_state([ps(line=True)], now=0.0)
    assert get_ignition_state([ps(line=True)], now=100.0)
    assert not get_ignition_state([ps(line=False)], now=101.0)
    assert get_ignition_state([ps(line=True)], now=102.0)

  def test_no_valid_panda_is_off_and_resets(self):
    assert get_ignition_state([ps(can=True, line=True)], now=0.0)
    assert not get_ignition_state([ps(can=True, line=True, panda_type=PandaType.unknown)], now=0.5)
    assert not get_ignition_state([], now=0.6)
    assert ignition._ignition_can_last_seen is None
    # back to line-only semantics until CAN is seen again
    assert get_ignition_state([ps(line=True)], now=1.0)

  def test_can_recovery_inside_hold_window_restarts_it(self):
    assert get_ignition_state([ps(can=True, line=True)], now=0.0)
    assert get_ignition_state([ps(can=False, line=True)], now=3.0)
    assert get_ignition_state([ps(can=True, line=True)], now=4.0)
    # a new drop measures from the recovery, not the first drop
    assert get_ignition_state([ps(can=False, line=True)], now=4.0 + IGNITION_CAN_DROP_HOLD_S - 0.1)
    assert not get_ignition_state([ps(can=False, line=True)], now=4.0 + IGNITION_CAN_DROP_HOLD_S)

  def test_any_panda_counts(self):
    states = [ps(can=False, line=False), ps(can=True, line=False)]
    assert get_ignition_state(states, now=0.0)
    states = [ps(can=False, line=True), ps(can=False, line=False)]
    assert get_ignition_state(states, now=2.0)
    assert not get_ignition_state(states, now=2.0 + IGNITION_CAN_DROP_HOLD_S)

  def test_key_off_with_bus_alive_is_off_immediately(self):
    # Mazda key-off from route 0000001b--c6a21d79c0: 0x9E goes 6 -> 2, panda drops ignitionCan,
    # bus 0 keeps receiving (~70 frames per 100 ms sample) and the line stays high for ~30 s.
    # Offroad must land on the drop sample: canError fires ~45 ms later.
    rx = 0
    for i in range(10):
      rx += 230
      assert get_ignition_state([ps(can=True, line=True, rx=rx, uptime=500)], now=i * 0.1)
    rx += 104
    assert not get_ignition_state([ps(can=False, line=True, rx=rx, uptime=500)], now=1.0)
    for i in range(1, 50):
      rx += 70
      assert not get_ignition_state([ps(can=False, line=True, rx=rx, uptime=500 + i // 10)], now=1.0 + i * 0.1)

  def test_bus_gap_holds_while_counter_is_stalled(self):
    rx = 0
    for i in range(10):
      rx += 230
      assert get_ignition_state([ps(can=True, line=True, rx=rx)], now=i * 0.1)
    # bus dies at 1.0; panda drops ignitionCan 3-4 s later, counter frozen throughout
    for i in range(20):
      assert get_ignition_state([ps(can=True, line=True, rx=rx)], now=1.0 + i * 0.1)
    last_can = 2.9
    for dt in (0.1, 1.0, IGNITION_CAN_DROP_HOLD_S - 0.1):
      assert get_ignition_state([ps(can=False, line=True, rx=rx)], now=last_can + dt)
    assert not get_ignition_state([ps(can=False, line=True, rx=rx)], now=last_can + IGNITION_CAN_DROP_HOLD_S)

  def test_bus_returning_without_ignition_ends_the_hold(self):
    rx = 1000
    assert get_ignition_state([ps(can=True, line=True, rx=rx)], now=0.0)
    assert get_ignition_state([ps(can=False, line=True, rx=rx)], now=3.0)
    rx += 70
    assert not get_ignition_state([ps(can=False, line=True, rx=rx)], now=3.1)

  def test_fast_polling_caller_still_sees_live_bus(self):
    # manager/ui may poll faster than pandaStates updates; repeated identical samples are not a gap
    assert get_ignition_state([ps(can=True, line=True, rx=100)], now=0.0)
    assert get_ignition_state([ps(can=True, line=True, rx=330)], now=0.1)
    assert not get_ignition_state([ps(can=False, line=True, rx=430)], now=0.2)
    assert not get_ignition_state([ps(can=False, line=True, rx=430)], now=0.22)
    assert not get_ignition_state([ps(can=False, line=True, rx=430)], now=0.25)

  def test_counter_wraps(self):
    assert get_ignition_state([ps(can=True, line=True, rx=2**32 - 10)], now=0.0)
    assert get_ignition_state([ps(can=True, line=True, rx=2**32 - 1)], now=0.1)
    assert not get_ignition_state([ps(can=False, line=True, rx=60)], now=0.2)

  def test_panda_reboot_mid_drive_rides_through(self):
    # a rebooted panda reports ignitionCan off, uptime and rx count reset, until the next 0x9E
    assert get_ignition_state([ps(can=True, line=True, rx=5000, uptime=900)], now=0.0)
    assert get_ignition_state([ps(can=True, line=True, rx=5230, uptime=900)], now=0.1)
    assert get_ignition_state([ps(can=False, line=True, rx=40, uptime=0)], now=1.5)
    assert get_ignition_state([ps(can=False, line=True, rx=270, uptime=0)], now=1.6)
    assert get_ignition_state([ps(can=True, line=True, rx=500, uptime=0)], now=1.7)
    # once past the grace period, a key-off with the bus alive is off immediately again
    t = 1.7 + PANDA_REBOOT_GRACE_S
    assert get_ignition_state([ps(can=True, line=True, rx=9000, uptime=2)], now=t)
    assert not get_ignition_state([ps(can=False, line=True, rx=9100, uptime=2)], now=t + 0.1)

  def test_any_panda_rebooting_counts(self):
    two = lambda can, rx, up0, up1: [ps(can=can, line=True, rx=rx, uptime=up0), ps(line=True, rx=rx, uptime=up1)]
    assert get_ignition_state(two(True, 100, 900, 900), now=0.0)
    assert get_ignition_state(two(True, 330, 900, 900), now=0.1)
    assert get_ignition_state(two(False, 430, 900, 0), now=0.2)

  def test_default_clock(self):
    # the callers pass nothing; the monotonic default must work
    assert get_ignition_state([ps(can=True)])
    assert get_ignition_state([ps(line=True)])
