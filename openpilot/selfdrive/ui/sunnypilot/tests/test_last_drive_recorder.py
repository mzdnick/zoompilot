"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import functools
import math
from collections import defaultdict
from unittest import mock

import numpy as np
import pytest

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.sunnypilot import last_drive_recorder as ldr
from openpilot.selfdrive.ui.sunnypilot.last_drive_recorder import LastDriveRecorder, MADSState, simplify_path
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles import ScreenSaverStyle
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.data import MAX_PATH_POINTS, LastDrive, load_last_drive, \
  save_last_drive

LAST = int(ScreenSaverStyle.LAST_DRIVE)
DT = 0.05  # the UI's 20 Hz
LAT0, LON0 = 45.50, -73.60
M_PER_DEG_LAT = 110_540.0


class FakeSM:
  """the parts of SubMaster the recorder reads"""

  def __init__(self):
    self.msgs = {s: getattr(messaging.new_message(s), s) for s in
                 ("carState", "selfdriveState", "selfdriveStateSP", "gpsLocationExternal", "gpsLocation")}
    self.updated: dict[str, bool] = defaultdict(bool)
    self.alive: dict[str, bool] = defaultdict(bool)
    self.valid: dict[str, bool] = defaultdict(bool)
    self.logMonoTime: dict[str, int] = defaultdict(int)

  def __getitem__(self, service):
    return self.msgs[service]


class Sim:
  """steps the recorder at 20 Hz with a controllable monotonic clock"""

  def __init__(self, recorder: LastDriveRecorder, style: int = LAST):
    self.rec = recorder
    self.sm = FakeSM()
    self.t = 1000.0
    self.style = style
    self.north_m = 0.0  # gps position along a straight road north
    self.gps_service: str | None = "gpsLocationExternal"
    self.gps_accuracy = 3.0
    self.gps_fix = True

  def step(self, started: bool, v: float = 0.0, engaged: bool = False, cs: bool = True) -> None:
    self.t += DT
    sm = self.sm
    for s in sm.msgs:
      sm.updated[s] = False
    if cs:
      sm.msgs["carState"].vEgo = v
      sm.logMonoTime["carState"] = int(self.t * 1e9)
      sm.updated["carState"] = True
    sm.msgs["selfdriveState"].enabled = engaged
    self.north_m += v * DT
    if self.gps_service is not None:
      g = sm.msgs[self.gps_service]
      g.hasFix = self.gps_fix
      g.horizontalAccuracy = self.gps_accuracy
      g.latitude = LAT0 + self.north_m / M_PER_DEG_LAT
      g.longitude = LON0
      g.bearingDeg = 0.0
      g.speed = v
      sm.alive[self.gps_service] = sm.valid[self.gps_service] = sm.updated[self.gps_service] = True
    with mock.patch.object(ldr.time, "monotonic", return_value=self.t):
      self.rec.update(sm, started, self.style)

  def drive(self, seconds: float, v: float, engaged: bool = False, started: bool = True) -> None:
    for _ in range(round(seconds / DT)):
      self.step(started, v, engaged)


@pytest.fixture(autouse=True)
def blocking_saves(monkeypatch):
  # the recorder queues its writes; the tests read straight back
  monkeypatch.setattr(ldr, "save_last_drive", functools.partial(save_last_drive, block=True))


class TestLastDriveRecorder(OpenpilotTestCase):
  def setup_method(self):
    self.params = Params()
    self.sim = Sim(LastDriveRecorder(self.params))

  def _stored(self) -> LastDrive | None:
    return load_last_drive(self.params)

  def test_distance_duration_engaged(self):
    self.sim.drive(60, 10.0, engaged=False)
    self.sim.drive(60, 20.0, engaged=True)
    self.sim.step(False)
    d = self._stored()
    assert d is not None
    assert d.distance_m == pytest.approx(60 * 10 + 60 * 20, rel=0.01)
    assert d.engaged_s == pytest.approx(60, abs=0.2)
    assert d.duration_s == pytest.approx(120, abs=0.2)

  def test_mads_lateral_counts_as_engaged(self):
    mads = self.sim.sm.msgs["selfdriveStateSP"].mads
    mads.available = mads.enabled = True
    mads.state = MADSState.enabled
    self.sim.drive(100, 10.0, engaged=False)
    self.sim.step(False)
    assert self._stored().engaged_frac == pytest.approx(1.0, abs=0.01)

  def test_mads_held_by_stock_lkas_is_not_engaged(self):
    ss_sp = self.sim.sm.msgs["selfdriveStateSP"]
    ss_sp.mads.available = ss_sp.mads.enabled = True
    ss_sp.zoompilot.madsLateralHeld = True
    self.sim.drive(100, 10.0, engaged=False)
    self.sim.step(False)
    assert self._stored().engaged_s == 0.0

  def test_carstate_gap_is_clamped(self):
    self.sim.drive(70, 10.0)
    self.sim.t += 30.0  # carState stalls for 30 s
    self.sim.drive(10, 10.0)
    self.sim.step(False)
    assert self._stored().distance_m == pytest.approx(800, abs=10)

  def test_short_drive_keeps_the_previous_one(self):
    save_last_drive(self.params, LastDrive(5000, 600, 300, 1.0), block=True)
    self.sim.drive(30, 10.0)  # 300 m but only 30 s
    self.sim.step(False)
    self.sim.drive(120, 1.0)  # 120 s but only 120 m
    self.sim.step(False)
    assert self._stored().distance_m == 5000

  def test_snapshot_while_driving(self):
    save_last_drive(self.params, LastDrive(5000, 600, 300, 1.0), block=True)
    self.sim.drive(59, 10.0)
    assert self._stored().distance_m == 5000, "no snapshot before the drive counts"
    self.sim.drive(65, 10.0)
    d = self._stored()
    assert d.distance_m == pytest.approx(1200, rel=0.05), "a snapshot after the drive counts"
    assert d.path is not None

  def test_other_style_clears_once_and_records_nothing(self):
    save_last_drive(self.params, LastDrive(5000, 600, 300, 1.0), block=True)
    self.sim.style = int(ScreenSaverStyle.ZOOMPILOT)
    self.sim.drive(120, 10.0)
    self.sim.step(False)
    assert self._stored() is None
    with mock.patch.object(ldr, "clear_last_drive") as clear:
      self.sim.drive(1, 10.0)
      clear.assert_not_called()
    self.sim.style = LAST
    self.sim.drive(120, 10.0)
    self.sim.step(False)
    assert self._stored() is not None

  def test_style_change_mid_drive_drops_it(self):
    self.sim.drive(100, 10.0)
    self.sim.style = int(ScreenSaverStyle.RIBBON)
    self.sim.step(True, 10.0)
    self.sim.style = LAST
    self.sim.drive(10, 10.0)
    self.sim.step(False)
    assert self._stored() is None, "the drive was dropped, and the 10 s after the change is too short to count"

  def test_gps_points_every_25m(self):
    self.sim.drive(100, 10.0)  # 1000 m north
    self.sim.step(False)
    path = self._stored().path
    assert path is not None
    # a straight line simplifies to its ends
    assert len(path) == 2
    assert (path[-1, 0] - path[0, 0]) * M_PER_DEG_LAT == pytest.approx(1000, abs=30)

  def test_gps_buffer_spacing(self):
    self.sim.drive(100, 10.0)
    pts = np.array(self.sim.rec._points)
    gaps = np.diff(pts[:, 0]) * M_PER_DEG_LAT
    assert len(pts) == pytest.approx(1000 / 25, abs=2)
    assert gaps.min() >= 24.9

  def test_gps_time_point_when_slow(self):
    self.sim.drive(70, 1.5)  # 1.5 m/s: 25 m takes ~17 s, the 5 s rule adds points (7.5 m apart)
    pts = self.sim.rec._points
    assert len(pts) == pytest.approx(70 / 5, abs=2)

  def test_gps_needs_fix_and_accuracy(self):
    self.sim.gps_accuracy = 50.0
    self.sim.drive(30, 10.0)
    self.sim.gps_accuracy = 3.0
    self.sim.gps_fix = False
    self.sim.drive(30, 10.0)
    assert self.sim.rec._points == []

  def test_gps_falls_back_to_internal(self):
    self.sim.gps_service = "gpsLocation"
    self.sim.drive(30, 10.0)
    assert len(self.sim.rec._points) > 5

  def test_gps_prefers_external(self):
    sm = self.sim.sm
    internal = sm.msgs["gpsLocation"]
    internal.hasFix, internal.horizontalAccuracy, internal.latitude, internal.longitude = True, 1.0, 10.0, 10.0
    sm.alive["gpsLocation"] = sm.valid["gpsLocation"] = True
    sm.updated["gpsLocation"] = True
    self.sim.drive(30, 10.0)
    assert all(abs(lat - LAT0) < 0.01 for lat, _ in self.sim.rec._points)

  def test_no_gps_saves_stats_without_path(self):
    self.sim.gps_service = None
    self.sim.drive(100, 10.0)
    self.sim.step(False)
    d = self._stored()
    assert d is not None and d.path is None

  def test_buffer_is_capped(self):
    rec = self.sim.rec
    with mock.patch.object(ldr, "COMPACT_AT", 100), mock.patch.object(ldr, "COMPACT_TO", 40):
      self.sim.drive(400, 10.0)  # ~160 points
    assert len(rec._points) <= 100
    lats = [p[0] for p in rec._points]
    assert lats == sorted(lats), "compaction keeps order"
    assert (lats[-1] - LAT0) * M_PER_DEG_LAT == pytest.approx(4000, abs=30), "and the latest point"


  def test_unsynced_clock_stores_no_end_time(self):
    with mock.patch.object(ldr, "system_time_valid", return_value=False):
      self.sim.drive(90, 10.0)
      self.sim.step(False)
    d = self._stored()
    assert d is not None and d.ended_at == 0.0, "a pre-sync clock would read as years ago"


class TestLoadLastDrive(OpenpilotTestCase):
  def test_rejects_corrupt_stats(self):
    params = Params()
    stats = {"version": 1, "distance_m": 1000.0, "duration_s": 600.0, "engaged_s": 300.0, "ended_at": 1.0}
    for bad in (float("nan"), float("inf"), -5.0, "x"):
      for key in ("distance_m", "duration_s", "engaged_s", "ended_at"):
        params.put("LastDriveStats", {**stats, key: bad}, block=True)
        assert load_last_drive(params) is None, (key, bad)
    params.put("LastDriveStats", stats, block=True)
    assert load_last_drive(params) is not None


class TestSimplifyPath:
  def test_zigzag_capped(self):
    n = 5000
    north = np.arange(n) * 25.0
    east = np.where(np.arange(n) % 2, 40.0, 0.0)  # a 40 m zigzag no tolerance under 20 m can drop
    path = np.stack([LAT0 + north / M_PER_DEG_LAT, LON0 + east / (111_320.0 * math.cos(math.radians(LAT0)))], axis=1)
    out = simplify_path(path)
    assert 2 <= len(out) <= MAX_PATH_POINTS
    assert (out[0] == path[0]).all() and (out[-1] == path[-1]).all()

  def test_keeps_corners(self):
    m = 1 / M_PER_DEG_LAT
    path = np.array([[LAT0 + i * 25 * m, LON0] for i in range(40)] +
                    [[LAT0 + 39 * 25 * m, LON0 + i * 25 * m * 1.4] for i in range(1, 40)])
    out = simplify_path(path)
    assert len(out) == 3
