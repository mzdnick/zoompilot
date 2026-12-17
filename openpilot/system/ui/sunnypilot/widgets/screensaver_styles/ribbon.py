"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Ribbon of light: a deep red band, like a long-exposure light trail, flowing and turning over itself.

The band is a bundle of thin filaments spread across its width. Their spread follows cos(phase) along
the length, so where the band turns edge-on they pinch together and brighten, and past that it shows
its other face. On the mici a translucent sheet under the filaments gives the band body; the tici
leaves it out, since filling it costs most of a frame there.
"""
import math

import numpy as np

from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.common import RED, draw_strip, is_big, pack_array

N = 100            # points along the ribbon
FILAMENTS = 7      # thin threads across the band


def _join(strips: list[np.ndarray], colors: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
  """many triangle strips as one, joined by degenerate triangles, for a single rl.cpu.triangles call"""
  ps, cs = [], []
  for i, (p, c) in enumerate(zip(strips, colors, strict=True)):
    if i:
      ps += [ps[-1][-1:], p[:1]]
      cs += [cs[-1][-1:], c[:1]]
      if len(np.concatenate(ps)) % 2:  # keep the winding parity: strips start on even vertices
        ps.append(p[:1])
        cs.append(c[:1])
    ps.append(p)
    cs.append(c)
  return np.concatenate(ps), np.concatenate(cs)


class RibbonStyle:
  def __init__(self):
    self._s = np.linspace(0.0, 1.0, N, dtype=np.float32)
    # taper the ends to nothing, so the band fades in and out of the dark
    self._taper = np.clip(np.sin(np.pi * self._s), 0.0, 1.0) ** 0.8
    self._off = np.linspace(-1.0, 1.0, FILAMENTS, dtype=np.float32)[:, None]   # across the band
    self._fil_edge = (1.0 - 0.55 * np.abs(self._off))                           # band edges a bit dimmer
    self._sheet = not is_big()

  def _centerline(self, rect, t: float, seed: float) -> np.ndarray:
    s = self._s
    w, h = rect.width, rect.height
    # the band enters left and leaves right, its span breathing slowly
    x0 = 0.02 + 0.06 * math.sin(2 * math.pi * t / 43 + seed)
    x1 = 0.98 - 0.06 * math.sin(2 * math.pi * t / 51 + 1.3 * seed)
    x = x0 + (x1 - x0) * s + 0.07 * np.sin(2 * np.pi * (1.1 * s + t / 47) + seed)
    y = (0.5
         + 0.27 * np.sin(2 * np.pi * (0.75 * s + t / 37) + seed)
         + 0.11 * np.sin(2 * np.pi * (1.9 * s - t / 29) + 1.7 + seed)
         + 0.05 * np.sin(2 * np.pi * (3.3 * s + t / 19) + 0.4))
    return np.stack([rect.x + x * w, rect.y + y * h], axis=1).astype(np.float32)

  def _band(self, rect, t: float, seed: float, strength: float, width_frac: float) -> None:
    pts = self._centerline(rect, t, seed)
    scale = min(rect.width, rect.height)
    taper = self._taper
    half = width_frac * scale * (0.75 + 0.25 * np.sin(2 * np.pi * (0.6 * self._s + t / 33) + seed)) * taper

    # the turn: the band's apparent half-width is half * cos(phase)
    phase = 2 * np.pi * (1.15 * self._s + t / 31) + seed
    c = np.cos(phase).astype(np.float32)
    edge_on = 1.0 - np.abs(c)                # 1 where the band is seen edge-on
    face = 0.55 + 0.45 * np.sin(phase)       # one face lit, the other darker

    d = np.gradient(pts, axis=0)
    n = np.stack([-d[:, 1], d[:, 0]], axis=1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-6)
    n = n.astype(np.float32)

    def soft(center: np.ndarray, hw: np.ndarray, rgb, a_center: np.ndarray):
      """a band whose alpha falls from a_center on the line to 0 at +-hw: two strips meeting at the centre"""
      out = []
      zero = pack_array(rgb, np.zeros(N))
      mid = pack_array(rgb, a_center)
      for sgn in (1.0, -1.0):
        st = np.empty((2 * N, 2), np.float32)
        st[0::2] = center
        st[1::2] = center + sgn * n * hw[:, None]
        col = np.empty(2 * N, np.uint32)
        col[0::2] = mid
        col[1::2] = zero
        out.append((st, col))
      return out

    parts = []
    # 1. the body: a translucent sheet whose soft edges reach a little past the filaments, so it doubles
    # as the glow. Its colour runs from the deep red to the brighter red with the face that is turned to us
    body_hw = np.abs(half * c) + 0.025 * scale * taper + 1
    if self._sheet and strength >= 0.5:  # the faint companion is threads only
      parts += soft(pts, body_hw, RED, (36 + 60 * face + 30 * edge_on) * strength * taper)

    # 2. filaments across the width; they converge and brighten where the band is edge-on
    fil_hw = max(0.6, 0.0016 * scale)
    fp = pts[None] + n[None] * (half * c)[None, :, None] * self._off[:, :, None]       # F x N x 2
    a = strength * taper[None] * self._fil_edge * (70 + 120 * edge_on ** 2 + 40 * face)[None]
    rgb = (min(255, RED[0] + 40), RED[1] + 18, RED[2] + 18)
    for k in range(FILAMENTS):
      st = np.empty((2 * N, 2), np.float32)
      st[0::2] = fp[k] + n * fil_hw
      st[1::2] = fp[k] - n * fil_hw
      parts.append((st, np.repeat(pack_array(rgb, a[k]), 2)))

    # 3. a hot core thread along the centre, brightest edge-on
    st = np.empty((2 * N, 2), np.float32)
    st[0::2] = pts + n * fil_hw * 1.3
    st[1::2] = pts - n * fil_hw * 1.3
    parts.append((st, np.repeat(pack_array((255, 150, 140), strength * taper * (40 + 200 * edge_on ** 3)), 2)))

    draw_strip(*_join([p for p, _ in parts], [c for _, c in parts]))

  def draw(self, rect, t: float) -> None:
    # a fainter, thinner companion behind, out of phase
    self._band(rect, t * 0.85 + 13.0, 2.4, 0.38, 0.06)
    self._band(rect, t, 0.0, 1.0, 0.095)
