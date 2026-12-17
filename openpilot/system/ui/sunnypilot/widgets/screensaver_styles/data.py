"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The last drive as the screen saver shows it, stored in two params that are never backed up:
LastDriveStats (JSON totals) and LastDrivePath (the GPS trace, float32 lat/lon pairs).
The recorder in selfdrive/ui writes them; the last drive style reads them.
"""
import datetime
import math
from dataclasses import dataclass

import numpy as np

from openpilot.common.params import Params

MAX_PATH_POINTS = 500
STATS_VERSION = 1


@dataclass
class LastDrive:
  distance_m: float
  duration_s: float
  engaged_s: float
  ended_at: float  # unix seconds (wall clock: the device may have rebooted since); 0 when the clock wasn't synced
  path: np.ndarray | None = None  # N x 2 float32 lat, lon in degrees; None without a usable fix

  @property
  def engaged_frac(self) -> float:
    return min(1.0, self.engaged_s / self.duration_s) if self.duration_s > 0 else 0.0

  @property
  def avg_speed_ms(self) -> float:
    return self.distance_m / self.duration_s if self.duration_s > 0 else 0.0

  def ended_ago_s(self, now: float | None = None) -> float:
    now = now_wall() if now is None else now
    return max(0.0, now - self.ended_at)


def now_wall() -> float:
  return datetime.datetime.now(datetime.UTC).timestamp()


def pack_path(path: np.ndarray) -> bytes:
  return np.ascontiguousarray(path[-MAX_PATH_POINTS:], dtype='<f4').tobytes()


def unpack_path(data: bytes | None) -> np.ndarray | None:
  if not data or len(data) % 8:
    return None
  path = np.frombuffer(data, dtype='<f4').reshape(-1, 2)
  if len(path) < 2 or not np.isfinite(path).all():
    return None
  return path.astype(np.float32)


def load_last_drive(params: Params) -> LastDrive | None:
  stats = params.get("LastDriveStats")
  if not isinstance(stats, dict) or stats.get("version") != STATS_VERSION:
    return None
  try:
    values = [float(stats[k]) for k in ("distance_m", "duration_s", "engaged_s", "ended_at")]
  except (KeyError, TypeError, ValueError):
    return None
  # JSON reads NaN and Infinity: a hand-edited or restored file must not crash the saver's drawing
  if not all(math.isfinite(v) and v >= 0 for v in values) or values[1] <= 0:
    return None
  drive = LastDrive(*values)
  drive.path = unpack_path(params.get("LastDrivePath"))
  return drive


def save_last_drive(params: Params, drive: LastDrive, block: bool = False) -> None:
  """block=False queues the writes, so the UI thread never waits on flash"""
  if drive.path is not None and len(drive.path) >= 2:
    params.put("LastDrivePath", pack_path(drive.path), block=block)
  else:
    params.remove("LastDrivePath")
  params.put("LastDriveStats", {
    "version": STATS_VERSION,
    "distance_m": round(drive.distance_m, 1),
    "duration_s": round(drive.duration_s, 1),
    "engaged_s": round(drive.engaged_s, 1),
    "ended_at": round(drive.ended_at, 1),
  }, block=block)


def clear_last_drive(params: Params) -> None:
  params.remove("LastDriveStats")
  params.remove("LastDrivePath")
