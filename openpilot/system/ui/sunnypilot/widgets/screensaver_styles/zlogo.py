"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Breathing Z: the boot logo's eight tiles, dim at rest, slowly filling with their own colors and a
soft glow in stroke order, then emptying again. The logo wanders the screen for burn-in.
"""
import math

import numpy as np
import raylib_nb as rl

from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.common import blit_a8, blur_mask, drift, fill_convex, is_big, pack

# the boot logo's tiles (spinner_zoompilot_glow.png, 180 px cells): center, lit rgb, dim rgb, in stroke order
TILES = (
  ((61.0, 32.0), (221, 220, 217), (70, 70, 70)),
  ((100.0, 32.5), (43, 58, 83), (22, 22, 22)),
  ((139.0, 32.0), (160, 30, 44), (20, 20, 20)),
  ((106.0, 71.0), (89, 99, 105), (31, 31, 31)),
  ((73.0, 110.5), (88, 90, 92), (28, 28, 28)),
  ((40.0, 149.0), (57, 91, 130), (27, 27, 27)),
  ((79.0, 149.0), (53, 54, 58), (20, 20, 20)),
  ((118.0, 149.0), (127, 130, 134), (41, 41, 41)),
)
TILE_W, TILE_H, TILE_R, TILE_SKEW = 27.0, 37.0, 6.0, 8.0
LOGO_X0, LOGO_Y0, LOGO_W, LOGO_H = 22.0, 13.0, 136.0, 156.0  # logo bounds, atlas units

BREATH_PERIOD = 7.0  # s, one fill and empty
STAGGER = 0.22       # s between tiles, in stroke order
GLOW_PAD = 0.9       # the glow reaches this many tile heights past the tile


def tile_outline(n_corner: int = 6) -> np.ndarray:
  """a rounded parallelogram around (0, 0) in atlas units, clockwise from the top, top leaning right"""
  hw, hh, r = TILE_W / 2, TILE_H / 2, TILE_R
  pts = []
  for cx, cy, a0 in ((hw - r, -hh + r, -90), (hw - r, hh - r, 0), (-hw + r, hh - r, 90), (-hw + r, -hh + r, 180)):
    for i in range(n_corner + 1):
      a = math.radians(a0 + 90 * i / n_corner)
      pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
  p = np.array(pts, np.float32)
  p[:, 0] -= p[:, 1] * (TILE_SKEW / TILE_H)
  return p


def _shade(rgb, k: float) -> tuple[int, int, int]:
  return (int(min(255, rgb[0] * k)), int(min(255, rgb[1] * k)), int(min(255, rgb[2] * k)))


def _mix(a, b, f: float) -> tuple[int, int, int]:
  return (round(a[0] + (b[0] - a[0]) * f), round(a[1] + (b[1] - a[1]) * f), round(a[2] + (b[2] - a[2]) * f))


def tile_level(t: float, k: int) -> float:
  """0 dim .. 1 lit for tile k: a slow breath, each tile a little behind the one before it"""
  b = 0.5 - 0.5 * math.cos(2 * math.pi * (t - k * STAGGER) / BREATH_PERIOD)
  return b ** 1.8  # linger dim, swell briefly


class ZoompilotStyle:
  def __init__(self):
    self._outline = tile_outline()
    self._glow: np.ndarray | None = None

  def _build_glow(self) -> np.ndarray:
    # one px per atlas unit: the glow is soft, so it is built small and scaled up when drawn
    w, h = int(TILE_W + TILE_SKEW) + 2, int(TILE_H) + 2
    mask = fill_convex(self._outline + [w / 2, h / 2], w, h)
    return blur_mask(mask, sigma=TILE_H * 0.33, pad=int(GLOW_PAD * TILE_H))

  def draw(self, rect: rl.Rectangle, t: float) -> None:
    if self._glow is None:
      self._glow = self._build_glow()

    s = rect.height * (0.42 if is_big() else 0.62) / LOGO_H
    x0, y0 = drift(t, rect, LOGO_W * s, LOGO_H * s, margin=GLOW_PAD * TILE_H * s * 0.6)

    tiles = []
    for k, ((cx, cy), lit, dim) in enumerate(TILES):
      tiles.append((x0 + (cx - LOGO_X0) * s, y0 + (cy - LOGO_Y0) * s, lit, dim, tile_level(t, k)))

    # glows first, under every tile
    gh, gw = self._glow.shape
    gs = s  # glow px are atlas units
    for px, py, lit, _dim, lv in tiles:
      if lv < 0.02:
        continue
      glow_rgb = _shade(lit, 1.6) if sum(lit) < 300 else lit
      blit_a8(self._glow, px - gw * gs / 2, py - gh * gs / 2, gw * gs, gh * gs, rl.Color(*glow_rgb, int(150 * lv)))

    # tiles: the dim gradient blending to the lit color, as a fan with per-vertex colors
    ys = self._outline[:, 1]
    f = (ys - ys.min()) / (ys.max() - ys.min())
    for px, py, lit, dim, lv in tiles:
      body = _mix(dim, lit, lv)
      top, bot = _shade(body, 1.25), _shade(body, 0.78)
      cols = [pack(*_mix(top, bot, fi)) for fi in f]
      pts = self._outline * s + [px, py]
      fan = np.concatenate([[[px, py]], pts, pts[:1]]).astype(np.float32)
      ccol = np.array([pack(*_mix(top, bot, 0.5)), *cols, cols[0]], np.uint32)
      rl.cpu.target_raylib()
      rl.cpu.triangles(fan, ccol, rl.cpu.TRIANGLE_FAN)
