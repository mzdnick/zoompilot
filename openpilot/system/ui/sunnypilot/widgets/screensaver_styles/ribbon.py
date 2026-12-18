"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Ribbon of light: a band like a long-exposure light trail, flowing and turning over itself, its colour
moving slowly through the logo's: red, white, blue, and back.

The band is a bundle of thin filaments spread across its width. Their spread follows cos(phase) along
the length, so where the band turns edge-on they pinch together and brighten, and past that it shows
its other face. A translucent sheet under the filaments gives the band body.
"""
import math

import numpy as np

from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.common import draw_strip

N = 240            # points along the ribbon
# the threads across the band, like the trails of separate lights: unevenly spaced, each its own
# brightness and width, a bright lead or two among them. (position across the band -1..1, brightness, width)
THREADS = np.array([(-1.00, 0.45, 0.8), (-0.82, 0.70, 1.0), (-0.55, 1.00, 1.35), (-0.41, 0.40, 0.8),
                    (-0.08, 0.80, 1.1), (0.17, 0.50, 0.9), (0.46, 0.95, 1.25), (0.63, 0.35, 0.75),
                    (0.86, 0.65, 1.0), (1.00, 0.40, 0.8)], np.float32)
FILAMENTS = len(THREADS)

# the logo's tiles, brightened for black, in the order the colour moves through them
PALETTE = np.array([(200, 32, 48), (214, 212, 208), (70, 120, 190)], np.float32)
COLOR_PERIOD = 36.0   # s for the colour to go round once
COLOR_SPAN = 0.45     # how much of the cycle the band shows end to end, so it is a gradient along it too
OFFSET_SMOOTH = 0.05  # how smoothly the threads' spread direction turns, as a fraction of the length


def _palette(u: np.ndarray) -> np.ndarray:
  """colours at cycle positions u (wrapping), eased between the palette's stops"""
  k = len(PALETTE)
  x = np.mod(u, 1.0) * k
  i = np.floor(x).astype(int) % k
  f = x - np.floor(x)
  f = f * f * (3 - 2 * f)
  return PALETTE[i] + (PALETTE[(i + 1) % k] - PALETTE[i]) * f[:, None]


def _unit_normals(pts: np.ndarray) -> np.ndarray:
  d = np.gradient(pts, axis=0)
  n = np.stack([-d[:, 1], d[:, 0]], axis=1)
  return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)


def _smooth(pts: np.ndarray, sigma: float) -> np.ndarray:
  """the path low-passed along its length (gaussian, sigma in points; ends held)"""
  if sigma <= 0:
    return pts
  r = int(3 * sigma)
  k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
  k /= k.sum()
  padded = np.pad(pts, ((r, r), (0, 0)), mode="edge")
  return np.stack([np.convolve(padded[:, i], k, mode="valid") for i in range(pts.shape[1])], axis=1)


def _offset_dirs(pts: np.ndarray) -> np.ndarray:
  """the direction the threads are spread along: the normal of the path smoothed, so it turns slowly. Along
  the path's own normal, a tight bend swings the outer threads wide round it, as if pinned at the centre;
  lights moving together keep their spacing, and their trails stay near-parallel through a bend."""
  return _unit_normals(_smooth(pts.astype(np.float64), OFFSET_SMOOTH * len(pts)))


def _bend_limit(pts: np.ndarray, dirs: np.ndarray, reach: np.ndarray) -> np.ndarray:
  """how far to pinch the band (0..1 per point) so no thread runs backwards: a thread at offset o along dirs
  moves at p' + o * dirs' and folds back on itself, drawn as spikes, where the turn of dirs outruns the path.
  Eased along the length (a running minimum, then a blur), so the band narrows into a bend and widens out."""
  d = np.gradient(pts.astype(np.float64), axis=0)
  speed = np.linalg.norm(d, axis=1)
  turn = np.gradient(dirs, axis=0)
  curvature = np.abs((turn * d).sum(axis=1)) / np.maximum(speed ** 2, 1e-9)
  g = np.clip(0.8 / np.maximum(curvature * reach, 1e-9), 0.0, 1.0)
  w = max(2, N // 10)  # ease over a tenth of the length: narrowing any faster bulges the band
  padded = np.pad(g, w, mode="edge")
  g = np.lib.stride_tricks.sliding_window_view(padded, 2 * w + 1).min(axis=1)
  k = np.hanning(2 * w + 3)[1:-1]
  return np.convolve(np.pad(g, w, mode="edge"), k / k.sum(), mode="valid")


def _pack(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
  """per-vertex colours (N x 3) with alphas (N), for rl.cpu.triangles"""
  c = np.clip(np.rint(rgb), 0, 255).astype(np.uint32)
  a = np.clip(np.rint(alpha), 0, 255).astype(np.uint32)
  return c[:, 0] | c[:, 1] << 8 | c[:, 2] << 16 | a << 24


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
    self._off = THREADS[:, 0:1]                                  # across the band
    self._gain = THREADS[:, 1:2] * (1.0 - 0.35 * np.abs(self._off))  # each thread's own brightness, edges dimmer
    self._width = THREADS[:, 2]
    # each thread's wander and shimmer: its own rates and phases, fixed so the look is designed, not random
    k = np.arange(FILAMENTS, dtype=np.float32)[:, None]
    self._wander_f = 0.6 + 0.37 * ((k * 7) % 5)        # cycles along the band
    self._wander_p = 2 * np.pi * ((k * 0.618) % 1.0)
    self._shimmer_f = 1.3 + 0.45 * ((k * 3) % 4)
    self._shimmer_v = 0.09 + 0.035 * ((k * 5) % 3)    # how fast its pulses travel, band lengths per second
    self._shimmer_p = 2 * np.pi * ((k * 0.382) % 1.0)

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

  def _geometry(self, rect, t: float, seed: float, width_frac: float):
    """the band's centre, the threads' spread direction, its signed apparent half width, the glow's reach
    past the threads, and the turn (cos of its phase, and its phase)"""
    pts = self._centerline(rect, t, seed)
    scale = min(rect.width, rect.height)
    taper = self._taper
    half = width_frac * scale * (0.75 + 0.25 * np.sin(2 * np.pi * (0.6 * self._s + t / 33) + seed)) * taper

    # the turn: the band's apparent half-width is half * cos(phase)
    phase = 2 * np.pi * (1.15 * self._s + t / 31) + seed
    c = np.cos(phase).astype(np.float32)

    # threads spread along a slowly turning direction, pinched where even that would fold them
    extra = 0.025 * scale * taper + 1
    n = _offset_dirs(pts)
    pinch = _bend_limit(pts, n, np.abs(half * c) + extra)
    hc = (half * c * pinch).astype(np.float32)
    return pts, n.astype(np.float32), hc, extra * pinch, c, phase

  def _band(self, rect, t: float, seed: float, strength: float, width_frac: float, hue_t: float) -> None:
    parts = self._band_parts(rect, t, seed, strength, width_frac, hue_t)
    draw_strip(*_join([p for p, _ in parts], [c for _, c in parts]))

  def _band_parts(self, rect, t: float, seed: float, strength: float, width_frac: float,
                  hue_t: float) -> list[tuple[np.ndarray, np.ndarray]]:
    """the band as triangle strips with per-vertex colours: each strip has 2 vertices per path point,
    in path order, so vertex v belongs to point v // 2"""
    pts, n, hc, extra, c, phase = self._geometry(rect, t, seed, width_frac)
    base = _palette(hue_t / COLOR_PERIOD + COLOR_SPAN * self._s)
    scale = min(rect.width, rect.height)
    taper = self._taper
    edge_on = 1.0 - np.abs(c)                # 1 where the band is seen edge-on
    face = 0.55 + 0.45 * np.sin(phase)       # one face lit, the other darker

    def soft(center: np.ndarray, hw: np.ndarray, rgb: np.ndarray, a_center: np.ndarray):
      """a band whose alpha falls from a_center on the line to 0 at +-hw: two strips meeting at the centre"""
      out = []
      zero = _pack(rgb, np.zeros(N))
      mid = _pack(rgb, a_center)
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
    body_hw = np.abs(hc) + extra
    if strength >= 0.5:  # the faint companion is threads only
      parts += soft(pts, body_hw, base, (36 + 60 * face + 30 * edge_on) * strength * taper)

    # 2. threads across the width; they converge and brighten where the band is edge-on. Each drifts a
    # little toward and away from its neighbours, and pulses of light run along it at its own pace
    fil_hw = max(0.6, 0.0016 * scale)
    s = self._s[None]
    off = self._off + 0.07 * np.sin(2 * np.pi * self._wander_f * s + self._wander_p + 0.6 * seed + t / 11.0)
    off = np.clip(off, -1.0, 1.0)
    fp = pts[None] + n[None] * hc[None, :, None] * off[:, :, None]       # F x N x 2
    shimmer = 0.62 + 0.38 * np.sin(2 * np.pi * self._shimmer_f * (s - self._shimmer_v * t) + self._shimmer_p + seed) ** 2
    a = strength * taper[None] * self._gain * shimmer * (80 + 130 * edge_on ** 2 + 45 * face)[None]
    rgb = np.minimum(base + (40, 18, 18), 255)
    for k in range(FILAMENTS):
      hw = fil_hw * self._width[k]
      st = np.empty((2 * N, 2), np.float32)
      st[0::2] = fp[k] + n * hw
      st[1::2] = fp[k] - n * hw
      parts.append((st, np.repeat(_pack(rgb, a[k]), 2)))

    # 3. a hot core thread along the centre, brightest edge-on
    st = np.empty((2 * N, 2), np.float32)
    st[0::2] = pts + n * fil_hw * 1.3
    st[1::2] = pts - n * fil_hw * 1.3
    hot = base + (255 - base) * 0.55  # the core runs hotter, toward white
    parts.append((st, np.repeat(_pack(hot, strength * taper * (40 + 200 * edge_on ** 3)), 2)))
    return parts

  def draw(self, rect, t: float) -> None:
    # a fainter, thinner companion behind, out of phase
    self._band(rect, t * 0.85 + 13.0, 2.4, 0.38, 0.06, t + COLOR_PERIOD / 3)
    self._band(rect, t, 0.0, 1.0, 0.095, t)
