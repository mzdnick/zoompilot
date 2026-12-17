"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Records the drive the Last drive screen saver shows: distance, time, time engaged and a GPS
trace. It runs in the UI on every frame, only while that style is chosen; choosing another
style deletes what was stored, since the trace shows where the car is kept.
"""
import math
import time

import numpy as np

from openpilot.cereal import custom
from openpilot.common.params import Params
from openpilot.common.time_helpers import system_time_valid
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles import ScreenSaverStyle
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.data import LastDrive, MAX_PATH_POINTS, clear_last_drive, now_wall, \
  save_last_drive

MADSState = custom.ModularAssistiveDrivingSystem.ModularAssistiveDrivingSystemState

GPS_SERVICES = ("gpsLocationExternal", "gpsLocation")  # the external receiver first, as the developer UI reads them
MAX_GPS_ACCURACY_M = 20.0
POINT_DISTANCE_M = 25.0      # keep a fix this far from the last kept one
POINT_HEADING_DEG = 10.0     # or once the heading has turned this much
POINT_INTERVAL_S = 5.0       # or this long after the last one, while moving
MIN_TURN_DISTANCE_M = 3.0    # heading and time points still need some movement, so a stop adds nothing
MOVING_SPEED_MS = 1.0
COMPACT_AT = 2_000           # past this many points the buffer is simplified in place, down to
COMPACT_TO = 2 * MAX_PATH_POINTS  # this many, so a save never simplifies more than COMPACT_AT points

MAX_CS_DT_S = 0.5            # a gap in carState counts as this long at most
SNAPSHOT_INTERVAL_S = 60.0   # save while driving, so a power cut keeps most of the drive
MIN_DRIVE_S = 60.0           # shorter or shorter-distance drives (a key cycle in the driveway)
MIN_DRIVE_M = 200.0          # leave the last real drive in place
RDP_TOLERANCE_M = 5.0

M_PER_DEG_LAT = 110_540.0
M_PER_DEG_LON = 111_320.0


def local_meters(path: np.ndarray) -> np.ndarray:
  """lat, lon degrees to x, y meters around the first point (equirectangular)"""
  lat0 = math.radians(float(path[0, 0]))
  xy = np.empty((len(path), 2), np.float64)
  xy[:, 0] = (path[:, 1] - path[0, 1]) * M_PER_DEG_LON * math.cos(lat0)
  xy[:, 1] = (path[:, 0] - path[0, 0]) * M_PER_DEG_LAT
  return xy


def rdp_mask(xy: np.ndarray, tolerance: float) -> np.ndarray:
  """Ramer-Douglas-Peucker: which points of a polyline to keep, within tolerance meters"""
  n = len(xy)
  keep = np.zeros(n, bool)
  if n == 0:
    return keep
  keep[0] = keep[-1] = True
  stack = [(0, n - 1)]
  while stack:
    i, j = stack.pop()
    if j - i < 2:
      continue
    seg = xy[i + 1:j]
    a, b = xy[i], xy[j]
    d = b - a
    length = math.hypot(d[0], d[1])
    if length < 1e-9:
      dist = np.hypot(seg[:, 0] - a[0], seg[:, 1] - a[1])
    else:
      dist = np.abs(d[0] * (seg[:, 1] - a[1]) - d[1] * (seg[:, 0] - a[0])) / length
    k = int(np.argmax(dist))
    if dist[k] > tolerance:
      m = i + 1 + k
      keep[m] = True
      stack.append((i, m))
      stack.append((m, j))
  return keep


def simplify_path_tol(path: np.ndarray, max_points: int, tolerance: float) -> tuple[np.ndarray, float]:
  """the path in at most max_points, raising the tolerance until it fits; and the tolerance that did"""
  if len(path) <= 2:
    return path, tolerance
  xy = local_meters(path)
  while True:
    keep = rdp_mask(xy, tolerance)
    if keep.sum() <= max_points:
      return path[keep], tolerance
    tolerance *= 1.5


def simplify_path(path: np.ndarray, max_points: int = MAX_PATH_POINTS, tolerance: float = RDP_TOLERANCE_M) -> np.ndarray:
  return simplify_path_tol(path, max_points, tolerance)[0]


def is_engaged(sm) -> bool:
  """openpilot engaged, or MADS steering alone: what the UI's border shows as engaged or lateral only"""
  if sm['selfdriveState'].enabled:
    return True
  ss_sp = sm['selfdriveStateSP']
  mads = ss_sp.mads
  return bool(mads.available and mads.enabled and mads.state != MADSState.paused and not ss_sp.zoompilot.madsLateralHeld)


class LastDriveRecorder:
  def __init__(self, params: Params):
    self._params = params
    self._cleared = False
    self._reset()

  def _reset(self) -> None:
    self._driving = False
    self._start = 0.0
    self._last_snapshot = 0.0
    self._distance = 0.0
    self._engaged = 0.0
    self._last_cs_t: float | None = None
    self._v_ego = 0.0
    self._points: list[tuple[float, float]] = []
    # the tolerances that last fit: a later pass starts there, so it runs RDP about once, not from 5 m up
    self._compact_tol = RDP_TOLERANCE_M
    self._save_tol = RDP_TOLERANCE_M
    self._last_point: tuple[float, float, float, float] | None = None  # lat, lon, bearing, monotonic time

  def update(self, sm, started: bool, style: int) -> None:
    if style != ScreenSaverStyle.LAST_DRIVE:
      if self._driving or self._points:
        self._reset()
      if not self._cleared:
        clear_last_drive(self._params)
        self._cleared = True
      return
    self._cleared = False

    now = time.monotonic()
    if started and not self._driving:
      self._reset()
      self._driving = True
      self._start = self._last_snapshot = now
    elif not started:
      if self._driving:
        self._finish(now)
      return

    if sm.updated['carState']:
      t = sm.logMonoTime['carState'] * 1e-9
      self._v_ego = sm['carState'].vEgo
      if self._last_cs_t is not None:
        dt = min(max(t - self._last_cs_t, 0.0), MAX_CS_DT_S)
        self._distance += max(self._v_ego, 0.0) * dt
        if is_engaged(sm):
          self._engaged += dt
      self._last_cs_t = t

    self._update_gps(sm, now)

    if now - self._last_snapshot >= SNAPSHOT_INTERVAL_S:
      self._last_snapshot = now
      if self._qualifies(now):
        self._save(now)

  def _update_gps(self, sm, now: float) -> None:
    service = next((s for s in GPS_SERVICES if sm.alive[s] and sm.valid[s]), None)
    if service is None or not sm.updated[service]:
      return
    gps = sm[service]
    if not gps.hasFix or not (0.0 <= gps.horizontalAccuracy <= MAX_GPS_ACCURACY_M):
      return
    lat, lon, bearing = gps.latitude, gps.longitude, gps.bearingDeg
    if not (math.isfinite(lat) and math.isfinite(lon)) or (lat == 0.0 and lon == 0.0):
      return

    if self._last_point is not None:
      plat, plon, pbearing, pt = self._last_point
      dist = math.hypot((lon - plon) * M_PER_DEG_LON * math.cos(math.radians(lat)), (lat - plat) * M_PER_DEG_LAT)
      moving = max(gps.speed, self._v_ego) > MOVING_SPEED_MS
      turn = abs((bearing - pbearing + 180.0) % 360.0 - 180.0)
      if dist < POINT_DISTANCE_M:
        if dist < MIN_TURN_DISTANCE_M or not moving:
          return
        if turn <= POINT_HEADING_DEG and now - pt < POINT_INTERVAL_S:
          return

    self._points.append((lat, lon))
    self._last_point = (lat, lon, bearing, now)
    if len(self._points) > COMPACT_AT:
      # bounded work on the UI thread: a few ms once per ~COMPACT_AT - COMPACT_TO new points
      out, self._compact_tol = simplify_path_tol(np.array(self._points, np.float64), COMPACT_TO, self._compact_tol)
      self._points = [(float(a), float(b)) for a, b in out]

  def _qualifies(self, now: float) -> bool:
    return now - self._start >= MIN_DRIVE_S and self._distance >= MIN_DRIVE_M

  def _finish(self, now: float) -> None:
    if self._qualifies(now):
      self._save(now)
    self._reset()

  def _save(self, now: float) -> None:
    path = None
    if len(self._points) >= 2:
      out, self._save_tol = simplify_path_tol(np.array(self._points, np.float64), MAX_PATH_POINTS, self._save_tol)
      path = out.astype(np.float32)
    # before the clock has synced, its time would read as years ago: store no end time instead
    ended_at = now_wall() if system_time_valid() else 0.0
    save_last_drive(self._params, LastDrive(self._distance, now - self._start, self._engaged, ended_at, path))
