"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Last drive: the drive that just ended. Its GPS trace draws itself from start to end, a red head with
a soft glow leaving a trail that cools to a dim grey line. On arrival the drive's figures fade in
beside the trace, in a column that never overlaps it. Then it holds, fades and redraws, and the whole
block drifts, so nothing stays lit in one place.

Without a usable trace (no GPS fix during the drive) the figures show alone, on a small card that
moves to a new spot every 30 s.
"""
import math

import numpy as np
import raylib_nb as rl

from openpilot.common.time_helpers import system_time_valid
from openpilot.system.ui.lib.application import FontWeight
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.common import (
  GREY, RED, TEXT, TEXT_DIM, WHITE, bar, blit_a8, color, draw_strip, drift, font, gaussian_sprite, is_big, label,
  label_width, measure, panel, smoothstep, strip_from_path, text, text_right)
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.data import LastDrive

# the trace's cycle, seconds
DRAW = 10.0
HOLD = 9.0
FADE = 2.5
GAP = 1.0
CYCLE = DRAW + HOLD + FADE + GAP

MIN_TRACE_M = 200.0  # a shorter trace is a parking lot, not a route: show the card

# the card without a trace
CARD_PERIOD = 30.0   # seconds in one spot
CARD_FADE = 1.4
CARD_DRIFT = 0.03    # drift while in one spot, fraction of the screen width
MAX_ALPHA = 0.88     # modest overall brightness


def project(latlon: np.ndarray) -> np.ndarray:
  """equirectangular to meters, y down (screen)"""
  lat0 = math.radians(float(np.mean(latlon[:, 0])))
  x = np.radians(latlon[:, 1].astype(np.float64)) * math.cos(lat0) * 6_371_000.0
  y = -np.radians(latlon[:, 0].astype(np.float64)) * 6_371_000.0
  return np.stack([x, y], axis=1)


def path_length(xy: np.ndarray) -> float:
  return float(np.linalg.norm(np.diff(xy, axis=0), axis=1).sum()) if len(xy) > 1 else 0.0


def resample(xy: np.ndarray, n: int) -> np.ndarray:
  """n points evenly spaced along the path"""
  seg = np.linalg.norm(np.diff(xy, axis=0), axis=1)
  s = np.concatenate([[0.0], np.cumsum(seg)])
  u = np.linspace(0.0, s[-1], n)
  return np.stack([np.interp(u, s, xy[:, 0]), np.interp(u, s, xy[:, 1])], axis=1)


def best_rotation(xy: np.ndarray, aw: float, ah: float) -> tuple[float, float]:
  """the rotation (radians) whose bounding box fits aw x ah at the largest scale, and that scale"""
  best = (0.0, 0.0)
  c = xy - xy.mean(0)
  for deg in range(0, 180, 3):
    a = math.radians(deg)
    r = c @ np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]])
    scale = min(aw / max(float(np.ptp(r[:, 0])), 1e-6), ah / max(float(np.ptp(r[:, 1])), 1e-6))
    if scale > best[1] * 1.02:  # prefer the smaller angle on near ties
      best = (a, scale)
  return best


def ago(seconds: float) -> str:
  m = int(seconds // 60)
  if m < 1:
    return "just now"
  if m < 60:
    return f"{m} min ago"
  h = m // 60
  if h >= 48:
    return f"{h // 24} days ago"
  return f"{h} h {m % 60} min ago" if m % 60 else f"{h} h ago"


def figures(drive: LastDrive, is_metric: bool) -> dict:
  if is_metric:
    dist, dunit, spd, spd_u = drive.distance_m / 1000.0, "km", drive.avg_speed_ms * 3.6, "km/h"
  else:
    dist, dunit, spd, spd_u = drive.distance_m / 1609.344, "mi", drive.avg_speed_ms * 2.236936, "mph"
  m = int(drive.duration_s // 60)
  dur, dur_u = (str(max(m, 1)), "min") if m < 60 else (f"{m // 60}:{m % 60:02d}", "h")
  return {"dist": f"{dist:.1f}" if dist < 100 else f"{dist:.0f}", "dunit": dunit, "dur": dur, "dur_u": dur_u,
          "spd": f"{spd:.0f}", "spd_u": spd_u, "eng": f"{round(drive.engaged_frac * 100)}%", "eng_f": drive.engaged_frac}


class LastDriveStyle:
  def __init__(self, drive: LastDrive, is_metric: bool):
    self._drive = drive
    self._f = figures(drive, is_metric)
    # ago at t = 0; the wall clock is read once, then t carries it. None: no trustworthy end time
    # (saved before the clock synced, or the clock isn't synced now), so the card leaves it out
    self._ago0 = drive.ended_ago_s() if drive.ended_at > 0 and system_time_valid() else None
    self._built = False
    self._trace = False

  def _ago(self, t: float) -> str:
    return "" if self._ago0 is None else ago(self._ago0 + t)

  # building

  def _build(self, rect: rl.Rectangle) -> None:
    self._built = True
    self._big = is_big()
    if self._drive.path is None:
      return
    xy = project(self._drive.path)
    if path_length(xy) < MIN_TRACE_M:
      return
    self._trace = True
    big = self._big
    xy = resample(xy, 600 if big else 400)

    self._col_w = 600.0 if big else 182.0
    self._col_h = self._column_height()
    gap = 90.0 if big else 20.0
    aw = rect.width * (0.80 if big else 0.90) - self._col_w - gap
    ah = rect.height * (0.72 if big else 0.80)
    ang, scale = best_rotation(xy, aw, ah)
    rot = np.array([[math.cos(ang), math.sin(ang)], [-math.sin(ang), math.cos(ang)]])
    r = (xy - xy.mean(0)) @ rot * scale
    r -= r.min(0)
    rw, rh = float(np.ptp(r[:, 0])), float(np.ptp(r[:, 1]))

    # the figures go on the side the drive ends, level with the destination where they fit
    block_h = max(rh, self._col_h)
    r[:, 1] += (block_h - rh) / 2
    ex, ey = r[-1]
    if ex >= rw / 2:
      self._col_x = rw + gap
    else:
      r[:, 0] += self._col_w + gap
      self._col_x = 0.0
    self._col_y = min(max(ey - self._col_h / 2, 0.0), block_h - self._col_h)
    self._pts = r.astype(np.float32)
    self._w, self._h = rw + gap + self._col_w, block_h

    seg = np.linalg.norm(np.diff(self._pts, axis=0), axis=1)
    self._s = np.concatenate([[0.0], np.cumsum(seg)]).astype(np.float32)
    self._len = float(self._s[-1])
    self._core_hw = 2.6 if big else 1.1
    self._glow_hw = 7.0 if big else 3.0
    self._head = gaussian_sprite(64, 0.2)
    self._head_size = 110 if big else 36
    self._dot_r = 7 if big else 3
    self._margin = 40 if big else 8

  def _column_height(self) -> float:
    if self._big:
      return 36 + 24 + measure(font(FontWeight.BOLD), "0", 150)[1] + 30 + 34 + 20 + 50 + measure(font(FontWeight.BOLD), "0", 52)[1] + 36
    return 18 + 6 + measure(font(FontWeight.BOLD), "0", 50)[1] + 8 + 3 * 24

  # drawing

  def draw(self, rect: rl.Rectangle, t: float) -> None:
    if not self._built:
      self._build(rect)
    if self._trace:
      self._draw_trace(rect, t)
    elif self._big:
      self._draw_card_big(rect, t)
    else:
      self._draw_card_small(rect, t)

  def _trail_colors(self, s: np.ndarray, head_s: float, fade: float, core: bool) -> np.ndarray:
    """hot red at the head, cooling to a dim grey line behind it"""
    heat = np.exp(-(head_s - s) / max(self._len, 1.0) / 0.06)
    rgb = np.array(GREY, np.float32)[None, :] * (1 - heat[:, None]) + np.array(RED, np.float32)[None, :] * heat[:, None]
    a = np.clip(((130 + 125 * heat) if core else (90 * heat)) * fade, 0, 255)
    rgb = np.clip(np.rint(rgb), 0, 255).astype(np.uint32)
    return np.repeat(rgb[:, 0] | rgb[:, 1] << 8 | rgb[:, 2] << 16 | np.rint(a).astype(np.uint32) << 24, 2)

  def _draw_trace(self, rect: rl.Rectangle, t: float) -> None:
    ct = t % CYCLE
    progress = smoothstep(ct / DRAW) if ct < DRAW else 1.0
    fade = 1.0 if ct < DRAW + HOLD else 1.0 - smoothstep((ct - DRAW - HOLD) / FADE)
    if fade <= 0.0:
      return
    # the cool-down runs on through the hold, so the finished route settles to the dim line
    head_s = progress * self._len + max(0.0, ct - DRAW) / HOLD * 0.5 * self._len
    ox, oy = drift(t, rect, self._w, self._h, self._margin)

    draw_s = progress * self._len
    k = max(1, min(int(np.searchsorted(self._s, draw_s, side="right")), len(self._pts) - 1))
    pts = self._pts[:k + 1].copy()
    ss = self._s[:k + 1].copy()
    if self._s[k] > self._s[k - 1]:  # the last point exactly at the head, so it moves smoothly
      f = min(max((draw_s - self._s[k - 1]) / (self._s[k] - self._s[k - 1]), 0.0), 1.0)
      pts[-1] = self._pts[k - 1] + (self._pts[k] - self._pts[k - 1]) * f
      ss[-1] = draw_s
    pts += (ox, oy)

    if len(pts) >= 2:
      hot = int(np.searchsorted(ss, head_s - 0.25 * self._len))  # the glow only where the trail is still hot
      if len(pts) - hot >= 2:
        draw_strip(strip_from_path(pts[hot:], self._glow_hw), self._trail_colors(ss[hot:], head_s, fade, core=False))
      draw_strip(strip_from_path(pts, self._core_hw), self._trail_colors(ss, head_s, fade, core=True))

    sx, sy = float(self._pts[0, 0] + ox), float(self._pts[0, 1] + oy)
    rl.draw_ring(rl.Vector2(sx, sy), self._dot_r * 0.55, self._dot_r, 0, 360, 24, color(WHITE, 0.55 * fade))

    hs = self._head_size
    if ct < DRAW:
      hx, hy = float(pts[-1, 0]), float(pts[-1, 1])
      blit_a8(self._head, hx - hs / 2, hy - hs / 2, hs, hs, color(RED, 0.75 * fade))
      blit_a8(self._head, hx - hs / 6, hy - hs / 6, hs / 3, hs / 3, color(WHITE, 0.9 * fade))
    else:
      a = smoothstep((ct - DRAW) / 0.8)
      ex, ey = float(self._pts[-1, 0] + ox), float(self._pts[-1, 1] + oy)
      hs *= 1.0 - 0.4 * a
      blit_a8(self._head, ex - hs / 2, ey - hs / 2, hs, hs, color(RED, (0.75 - 0.4 * a) * fade))
      rl.draw_circle(int(ex), int(ey), self._dot_r, color(RED, fade))

      # the figures fade in once the drive arrives, top to bottom
      def appear(delay: float) -> float:
        return smoothstep((ct - DRAW - delay) / 1.0) * fade * MAX_ALPHA
      self._draw_column(ox + self._col_x, oy + self._col_y, t, appear)

  def _draw_column(self, x: float, y: float, t: float, appear) -> None:
    f = self._f
    bold, med = font(FontWeight.BOLD), font(FontWeight.MEDIUM)
    w = self._col_w
    if self._big:
      a = appear(0.3)
      label("Last drive", x, y + 4, 26, a)
      text_right(med, self._ago(t), x + w, y, 30, TEXT_DIM, a)
      y += 36 + 24
      a = appear(0.5)
      _, nh = measure(bold, f["dist"], 150)
      nw = text(bold, f["dist"], x - 5, y, 150, TEXT, a)
      _, uh = measure(med, f["dunit"], 52)
      text(med, f["dunit"], x + nw + 12, y + nh - uh - nh * 0.1, 52, TEXT_DIM, a)
      y += nh + 30
      a = appear(0.8)
      label("Engaged", x, y + 4, 24, a)
      text_right(bold, f["eng"], x + w, y - 2, 32, TEXT, a)
      y += 34 + 6
      bar(x, y, w, 8, f["eng_f"], RED, a)
      y += 14 + 50
      a = appear(1.1)
      _, vh = measure(bold, "0", 52)
      for i, (v, u, lab) in enumerate(((f["dur"], f["dur_u"], "Time"), (f["spd"], f["spd_u"], "Avg speed"))):
        cx = x + i * w / 2
        vw = text(bold, v, cx, y, 52, TEXT, a)
        _, uh = measure(med, u, 28)
        text(med, u, cx + vw + 8, y + vh - uh - vh * 0.1, 28, TEXT_DIM, a)
        label(lab, cx, y + vh + 12, 22, a)
    else:
      a = appear(0.3)
      label("Last drive", x, y + 2, 12, a)
      text_right(med, self._ago(t), x + w, y, 14, TEXT_DIM, a)
      y += 18 + 6
      a = appear(0.5)
      _, nh = measure(bold, f["dist"], 50)
      nw = text(bold, f["dist"], x - 2, y, 50, TEXT, a)
      _, uh = measure(med, f["dunit"], 20)
      text(med, f["dunit"], x + nw + 6, y + nh - uh - nh * 0.1, 20, TEXT_DIM, a)
      y += nh + 8
      for i, (lab, v) in enumerate((("Time", f"{f['dur']} {f['dur_u']}"), ("Avg", f"{f['spd']} {f['spd_u']}"))):
        a = appear(0.8 + 0.15 * i)
        label(lab, x, y + 4, 11, a)
        text_right(bold, v, x + w, y, 17, TEXT, a)
        y += 24
      a = appear(1.1)
      lw = label("Engaged", x, y + 4, 11, a)
      vw = text_right(bold, f["eng"], x + w, y, 17, TEXT, a)
      bx = x + lw + 8
      bar(bx, y + 8, x + w - vw - 8 - bx, 4, f["eng_f"], RED, a)

  # the card, without a trace

  @staticmethod
  def _placement(t: float, rect: rl.Rectangle, w: float, h: float, margin: float) -> tuple[float, float, float]:
    """(x, y, alpha): one spot per CARD_PERIOD, spread by a low-discrepancy sequence so consecutive spots
    are far apart, drifting slowly while there and faded at both ends"""
    c = math.floor(t / CARD_PERIOD)
    phase = t / CARD_PERIOD - c
    fx = max(0.0, rect.width - w - 2 * margin)
    fy = max(0.0, rect.height - h - 2 * margin)
    dr = CARD_DRIFT * rect.width
    u = (0.15 + c * 0.6180339887) % 1.0
    v = (0.35 + c * 0.7548776662) % 1.0
    sign = 1.0 if c % 2 == 0 else -1.0
    x = rect.x + margin + u * max(0.0, fx - dr) + (dr if sign < 0 else 0.0) + sign * dr * phase
    y = rect.y + margin + v * fy + (phase - 0.5) * min(dr * 0.4, fy * 0.1)
    sec = phase * CARD_PERIOD
    return x, y, smoothstep(sec / CARD_FADE) * smoothstep((CARD_PERIOD - sec) / CARD_FADE) * MAX_ALPHA

  def _draw_card_big(self, rect: rl.Rectangle, t: float) -> None:
    f = self._f
    bold, med = font(FontWeight.BOLD), font(FontWeight.MEDIUM)
    pad, w = 64, 940
    _, num_h = measure(bold, f["dist"], 190)
    _, val_h = measure(bold, "0", 60)
    h = pad + 66 + num_h + 40 + 44 + 70 + val_h + 44 + pad
    x, y, a = self._placement(t, rect, w, h, margin=60)
    if a <= 0.004:
      return
    panel(x, y, w, h, 36, a)
    cy = y + pad
    label("Last drive", x + pad, cy + 4, 28, a)
    text_right(med, self._ago(t), x + w - pad, cy, 32, TEXT_DIM, a)
    cy += 66
    nw = text(bold, f["dist"], x + pad - 6, cy, 190, TEXT, a)
    _, uh = measure(med, f["dunit"], 64)
    text(med, f["dunit"], x + pad + nw + 14, cy + num_h - uh - num_h * 0.1, 64, TEXT_DIM, a)
    cy += num_h + 40
    label("Engaged", x + pad, cy + 2, 26, a)
    text_right(bold, f["eng"], x + w - pad, cy - 4, 34, TEXT, a)
    cy += 44
    bar(x + pad, cy, w - 2 * pad, 8, f["eng_f"], RED, a)
    cy += 70
    for i, (v, u, lab) in enumerate(((f["dur"], f["dur_u"], "Time"), (f["spd"], f["spd_u"], "Avg speed"))):
      cx = x + pad + i * (w - 2 * pad) / 2
      vw = text(bold, v, cx, cy, 60, TEXT, a)
      _, uh = measure(med, u, 32)
      text(med, u, cx + vw + 10, cy + val_h - uh - val_h * 0.1, 32, TEXT_DIM, a)
      label(lab, cx, cy + val_h + 14, 26, a)

  def _draw_card_small(self, rect: rl.Rectangle, t: float) -> None:
    f = self._f
    bold, med = font(FontWeight.BOLD), font(FontWeight.MEDIUM)
    w, h = 452, 132
    x, y, a = self._placement(t, rect, w, h, margin=14)
    if a <= 0.004:
      return
    label("Last drive", x, y + 2, 15, a)
    text_right(med, self._ago(t), x + w, y, 18, TEXT_DIM, a)
    _, num_h = measure(bold, f["dist"], 74)
    ny = y + 36
    nw = text(bold, f["dist"], x - 3, ny, 74, TEXT, a)
    _, uh = measure(med, f["dunit"], 30)
    text(med, f["dunit"], x + nw + 8, ny + num_h - uh - num_h * 0.1, 30, TEXT_DIM, a)
    rx, ry = x + w, ny + 4
    lx = rx - 196
    for lab, v in (("Time", f"{f['dur']} {f['dur_u']}"), ("Avg", f"{f['spd']} {f['spd_u']}")):
      text_right(bold, v, rx, ry, 22, TEXT, a)
      label(lab, lx, ry + 5, 13, a)
      ry += 32
    lw = label_width("Engaged", 13)
    label("Engaged", lx, ry + 5, 13, a)
    vw = text_right(bold, f["eng"], rx, ry, 22, TEXT, a)
    bx = lx + lw + 10
    bar(bx, ry + 10, rx - vw - 10 - bx, 5, f["eng_f"], RED, a)

