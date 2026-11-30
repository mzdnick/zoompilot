"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from types import SimpleNamespace

import pytest

from openpilot.cereal import log
from openpilot.sunnypilot.common import ignition
from openpilot.sunnypilot.common.ignition import get_ignition_state, IGNITION_CAN_DROP_HOLD_S, KEY_OFF_CONFIRM_S

PandaType = log.PandaState.PandaType


def ps(can=False, line=False, panda_type=PandaType.tres, rx=0):
  return SimpleNamespace(pandaType=panda_type, ignitionCan=can, ignitionLine=line,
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
    # bus 0 keeps receiving (~70 frames per 100 ms sample) and the line stays high for ~30 s
    rx = 0
    for i in range(10):
      rx += 230
      assert get_ignition_state([ps(can=True, line=True, rx=rx)], now=i * 0.1)
    rx += 104
    # confirm window, then off for good (the CAN alert would show at ~+1.1 s)
    assert get_ignition_state([ps(can=False, line=True, rx=rx)], now=1.0)
    for i in range(1, 50):
      rx += 70
      t = 1.0 + i * 0.1
      assert get_ignition_state([ps(can=False, line=True, rx=rx)], now=t) == (t - 1.0 < KEY_OFF_CONFIRM_S - 1e-9)
    assert KEY_OFF_CONFIRM_S < 0.8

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
    assert get_ignition_state([ps(can=False, line=True, rx=rx)], now=3.1)
    rx += 70
    assert not get_ignition_state([ps(can=False, line=True, rx=rx)], now=3.1 + KEY_OFF_CONFIRM_S + 0.01)

  def test_fast_polling_caller_still_sees_live_bus(self):
    # manager/ui may poll faster than pandaStates updates; repeated identical samples are not a gap
    assert get_ignition_state([ps(can=True, line=True, rx=100)], now=0.0)
    assert get_ignition_state([ps(can=True, line=True, rx=330)], now=0.1)
    assert get_ignition_state([ps(can=False, line=True, rx=430)], now=0.2)
    assert get_ignition_state([ps(can=False, line=True, rx=430)], now=0.22)
    assert get_ignition_state([ps(can=False, line=True, rx=530)], now=0.3)
    assert not get_ignition_state([ps(can=False, line=True, rx=630)], now=0.2 + KEY_OFF_CONFIRM_S)
    assert not get_ignition_state([ps(can=False, line=True, rx=630)], now=0.2 + KEY_OFF_CONFIRM_S + 0.05)

  def test_counter_wraps(self):
    assert get_ignition_state([ps(can=True, line=True, rx=2**32 - 10)], now=0.0)
    assert get_ignition_state([ps(can=True, line=True, rx=2**32 - 1)], now=0.1)
    assert get_ignition_state([ps(can=False, line=True, rx=60)], now=0.2)
    assert not get_ignition_state([ps(can=False, line=True, rx=130)], now=0.2 + KEY_OFF_CONFIRM_S)

  def test_single_bad_sample_with_bus_alive_rides_through(self):
    # e.g. a panda that rebooted mid-drive reports ignitionCan off until the next ignition frame
    assert get_ignition_state([ps(can=True, line=True, rx=5000)], now=0.0)
    assert get_ignition_state([ps(can=False, line=True, rx=40)], now=2.0)
    assert get_ignition_state([ps(can=True, line=True, rx=270)], now=2.1)
    # the confirm window restarts for the next off period
    assert get_ignition_state([ps(can=False, line=True, rx=500)], now=10.0)
    assert get_ignition_state([ps(can=False, line=True, rx=700)], now=10.0 + KEY_OFF_CONFIRM_S - 0.1)

  def test_default_clock(self):
    # the callers pass nothing; the monotonic default must work
    assert get_ignition_state([ps(can=True)])
    assert get_ignition_state([ps(line=True)])
