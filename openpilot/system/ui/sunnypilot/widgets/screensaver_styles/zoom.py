"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Zoom: the ribbons of light with the word "zoom" in the dark. The letters are black glass: unseen until a
ribbon comes near, when their edges catch thin highlights in its colour (brightest where they face it at a
grazing angle) and their faces a faint reflection. Each ribbon runs in front of the word along part of its
length and behind it along the rest; where it goes into a letter, the surface flares. Every so often the
ribbons sweep in along the word's line and light it end to end, then wander off and leave it dark.

The CPU renderer can't draw text into a buffer or shade per pixel, so the word's shape is read back from
the screen once, and the lighting is worked out with numpy: the ribbon is drawn to the screen, the light
round the word is read off the framebuffer, and the lit letters are written back into it in place.
"""
import math
import random

import numpy as np
import raylib_nb as rl

from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.common import blit_a8, gaussian_sprite
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.ribbon import COLOR_PERIOD, COLOR_SPAN, N, RibbonStyle, _join, _palette

WORD = "zoom"
LIGHT_DS = 8           # the light round the word is gathered on a grid this many times coarser
SWEEP_PERIOD = 29.0    # s between the ribbons sweeping in along the word
DEPTH_PERIOD = 23.0    # s for the in-front / behind pattern to travel along a ribbon
KNEE = 190.0           # highlights above this roll off instead of clipping
AFTERGLOW = 0.25       # s: flares rise and fade over about this long instead of popping on and off


def _box_blur(img: np.ndarray, r: int, passes: int = 3) -> np.ndarray:
  """separable box blur (close to a gaussian after 3 passes), float32, H x W (x C)"""
  r = max(1, int(r))
  for axis in (0, 1):
    for _ in range(passes):
      pad = [(0, 0)] * img.ndim
      pad[axis] = (r + 1, r)
      cs = np.cumsum(np.pad(img, pad, mode="edge"), axis=axis, dtype=np.float32)
      hi = [slice(None)] * img.ndim
      lo = [slice(None)] * img.ndim
      hi[axis] = slice(2 * r + 1, None)
      lo[axis] = slice(0, -(2 * r + 1))
      img = (cs[tuple(hi)] - cs[tuple(lo)]) / (2 * r + 1)
  return img


def _interp_matrix(pos: np.ndarray, n: int) -> np.ndarray:
  """rows of linear-interpolation weights for sampling a length-n axis at fractional positions pos"""
  pos = np.clip(pos, 0, n - 1.001)
  i = pos.astype(int)
  f = (pos - i).astype(np.float32)
  m = np.zeros((len(pos), n), np.float32)
  rows = np.arange(len(pos))
  m[rows, i] = 1 - f
  m[rows, i + 1] = f
  return m


def _resample(img: np.ndarray, wy: np.ndarray, wx: np.ndarray) -> np.ndarray:
  """img (h, w, c) to (len(wy), len(wx), c): separable linear interpolation as two matrix products"""
  rows = np.tensordot(wy, img, axes=(1, 0))
  return np.ascontiguousarray(np.einsum("ywc,xw->yxc", rows, wx, optimize=True), np.float32)


def _tone(x: np.ndarray) -> np.ndarray:
  """linear up to KNEE, then a soft roll-off toward white: hot highlights bloom instead of clipping flat"""
  head = 255.0 - KNEE
  return np.where(x < KNEE, x, KNEE + head * (1.0 - np.exp(-(x - KNEE) / head)))


class ZoomStyle(RibbonStyle):
  def __init__(self):
    super().__init__()
    self._mask = None
    # the word stays still while the light moves; where it sits changes each time the saver starts (burn-in)
    rnd = random.Random()
    self._place = (rnd.uniform(-1.0, 1.0), rnd.uniform(-1.0, 1.0))
    self._word_y = 0.5  # the word's centre line, as a fraction of the height; set once the word is built
    # flares, smoothed over time: each frame adds a share of the flares it sees, and the shares fade, so a
    # flare swells in as a ribbon goes into a letter and cools as it moves on, leaving a brief hot trace
    self._embers: list[tuple[float, float, np.ndarray, float, float]] = []  # x, y, rgb, share, born
    self._last_t: float | None = None

  # --- the word -----------------------------------------------------------------------------------------
  def _build(self, rect) -> None:
    """the word's shape and everything derived from it, once. Text can't be drawn into a buffer here,
    so it is drawn on the screen, read back, and wiped before the frame is drawn"""
    big = gui_app.big_ui()
    W, H = int(rect.width), int(rect.height)
    font = gui_app.font(FontWeight.AUDIOWIDE)
    probe = measure_text_cached(font, WORD, 100)
    size = min(100 * W * (0.6 if big else 0.64) / probe.x, 100 * H * 0.9 / probe.y)
    rl.draw_rectangle(int(rect.x), int(rect.y), W, H, rl.BLACK)
    rl.draw_text_ex(font, WORD, rl.Vector2(rect.x, rect.y), size, 0, rl.WHITE)
    scr = rl.cpu.screen()[::-1]
    a = scr[int(rect.y):int(rect.y) + H, int(rect.x):int(rect.x) + W, 0].astype(np.float32) / 255
    rl.draw_rectangle(int(rect.x), int(rect.y), W, H, rl.BLACK)
    ys, xs = np.nonzero(a > 0.02)
    m = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    th = m.shape[0]
    mask = np.pad(m, int(0.04 * th) + 2)
    mh, mw = mask.shape
    self._mask = mask

    # where it sits: near the middle, nudged per start
    self._x0 = int(round((W - mw) / 2 + self._place[0] * 0.05 * W))
    self._y0 = int(round((H - mh) / 2 + self._place[1] * 0.07 * H))
    self._x0 = min(max(self._x0, 0), W - mw)
    self._y0 = min(max(self._y0, 0), H - mh)
    self._word_y = (self._y0 + mh / 2) / H

    # how deep inside a letter each pixel is, softly: flares fade in as a crossing goes into a letter
    self._inside = np.clip((_box_blur(mask, r=max(1, int(0.05 * th)), passes=2) - 0.3) / 0.5, 0.0, 1.0)

    # a thin bevel just inside the edges, which takes the highlights; the rest is face
    inner = _box_blur(mask, r=max(1, int((0.014 if big else 0.012) * th)), passes=2)
    edge = np.clip((mask - inner) * 3.0, 0.0, 1.0) ** 1.3 * mask
    face = mask * (1.0 - edge)
    # each edge's outward direction, averaged onto the coarse lighting grid
    soft = _box_blur(mask, r=max(1, int(0.04 * th)), passes=2)
    gy, gx = np.gradient(soft)
    k = self._k = 4 if big else 2
    hh, hw = -(-mh // k), -(-mw // k)
    o = np.zeros((hh * k, hw * k, 2), np.float32)
    o[:mh, :mw, 0] = -gx * edge
    o[:mh, :mw, 1] = -gy * edge
    o = o.reshape(hh, k, hw, k, 2).sum(axis=(1, 3))
    o /= np.maximum(np.linalg.norm(o, axis=-1, keepdims=True), 1e-6)
    self._ox, self._oy = np.ascontiguousarray(o[..., 0]), np.ascontiguousarray(o[..., 1])

    # the letters' pixels, gathered once: lighting and compositing touch only these
    yy, xx = np.nonzero(mask > 0.01)
    self._flat = yy * mw + xx
    self._cell = (yy // k) * hw + xx // k
    self._m = mask[yy, xx][:, None]
    self._e = edge[yy, xx][:, None]
    self._f = (face[yy, xx] * (0.22 if big else 0.14))[:, None]

    r = max(4, int(0.05 * H))
    self._flare = gaussian_sprite(2 * r + 1, 0.2)
    self._flare_core = gaussian_sprite(2 * r + 1, 0.07)

  # --- the light's path: every SWEEP_PERIOD it is drawn in along the word's line, then let go ----------
  @staticmethod
  def _sweep(t: float, seed: float) -> float:
    """0 .. 1: how far into a sweep along the word; brief and eased, then most of the cycle free"""
    return (0.5 + 0.5 * math.cos(2 * math.pi * (t / SWEEP_PERIOD + 0.37 * seed))) ** 3

  def _centerline(self, rect, t: float, seed: float) -> np.ndarray:
    pts = super()._centerline(rect, t, seed)
    pull = 1.0 - 0.88 * self._sweep(t, seed)
    line = rect.y + self._word_y * rect.height
    pts[:, 1] = line + (pts[:, 1] - line) * pull
    return pts

  def _depth(self, t: float, seed: float) -> np.ndarray:
    """per path point: > 0 in front of the word, < 0 behind it. In a sweep the ribbon goes mostly behind:
    the letters then stand black against its glow, rims lit, which reads best; it still pierces a letter
    here and there"""
    return np.sin(2 * np.pi * (0.7 * self._s - t / DEPTH_PERIOD) + 1.7 * seed + 0.5) - 0.75 * self._sweep(t, seed)

  # --- drawing ------------------------------------------------------------------------------------------
  def draw(self, rect, t: float) -> None:
    if self._mask is None:
      self._build(rect)
    H = int(rect.height)
    mask = self._mask
    mh, mw = mask.shape
    x0, y0 = self._x0, self._y0
    origin = np.array([x0, y0], np.float32)

    bands = [(t * 0.85 + 13.0, 2.4, 0.38, 0.06, t + COLOR_PERIOD / 3), (t, 0.0, 1.0, 0.095, t)]
    all_p, all_c, front_c, flares = [], [], [], []
    for tt, seed, strength, wf, hue_t in bands:
      depth = self._depth(tt, seed)
      front = np.repeat(depth > 0, 2)
      for p, c in self._band_parts(rect, tt, seed, strength, wf, hue_t):
        all_p.append(p)
        all_c.append(c)
        front_c.append(np.where(front, c, c & 0x00FFFFFF))
      # where the ribbon passes through the word's plane inside a letter, it flares on the surface
      pts = self._centerline(rect, tt, seed)
      base = _palette(hue_t / COLOR_PERIOD + COLOR_SPAN * self._s)
      for i in np.nonzero(np.signbit(depth[:-1]) != np.signbit(depth[1:]))[0]:
        f = depth[i] / (depth[i] - depth[i + 1])
        px, py = pts[i] + (pts[i + 1] - pts[i]) * f
        mx, my = int(px - rect.x) - x0, int(py - rect.y) - y0
        if not (0 <= my < mh and 0 <= mx < mw):
          continue
        # no popping: a flare fades in as the crossing goes deeper into a letter, and as it steepens (a
        # crossing that has just appeared is a grazing touch, with two crossings born together)
        steep = min(1.0, abs(depth[i + 1] - depth[i]) * N / 2.5)
        w = self._inside[my, mx] * steep * steep
        if w > 0.01:
          flares.append((px, py, base[i], strength * self._taper[i] * w, t))

    # 1. the whole ribbon, straight to the screen, as if the word weren't there
    strip, cols = _join(all_p, all_c)
    rl.cpu.target_raylib()
    rl.cpu.triangles(np.ascontiguousarray(strip), np.ascontiguousarray(cols), rl.cpu.TRIANGLE_STRIP)
    scr = rl.cpu.screen()[::-1]  # the framebuffer, top row first: read and written in place
    oy, ox = int(rect.y), int(rect.x)
    if scr.shape[0] < oy + H or scr.shape[1] < ox + int(rect.width):
      return  # not a plain full-size framebuffer: the ribbon alone

    # 2. what is in front of the word, in its box
    box = np.zeros((mh, mw, 4), np.uint8)
    box[..., 3] = 255
    rl.cpu.target(box, mw, mh, mw * 4)
    rl.cpu.triangles(np.ascontiguousarray(strip - origin), np.ascontiguousarray(_join(all_p, front_c)[1]), rl.cpu.TRIANGLE_STRIP)
    rl.cpu.target_raylib()

    # 3. the light round the word, read off the screen onto a coarse grid (every other pixel of each
    # cell is plenty for light that is blurred anyway): near falls off fast, mid shows where it comes from
    ds = LIGHT_DS
    r_near = max(1, int(0.012 * H / ds))
    r_mid = max(1, int(0.035 * H / ds))
    reach = 3 * r_mid + 2
    gy0 = max(0, y0 // ds - reach)
    gx0 = max(0, x0 // ds - reach)
    gy1 = min(H // ds, (y0 + mh) // ds + reach + 1)
    gx1 = min(int(rect.width) // ds, (x0 + mw) // ds + reach + 1)
    crop = scr[oy + gy0 * ds:oy + gy1 * ds, ox + gx0 * ds:ox + gx1 * ds, :3]
    acc = np.zeros((gy1 - gy0, gx1 - gx0, 3), np.uint16)
    for i in range(0, ds, 2):
      for j in range(0, ds, 2):
        acc += crop[i::ds, j::ds]
    small = acc.astype(np.float32) * (4.0 / (ds * ds))
    k = self._k
    hh, hw = -(-mh // k), -(-mw // k)
    wy = _interp_matrix((np.arange(hh) * k + (k - 1) / 2 + y0) / ds - 0.5 - gy0, gy1 - gy0)
    wx = _interp_matrix((np.arange(hw) * k + (k - 1) / 2 + x0) / ds - 0.5 - gx0, gx1 - gx0)
    near = _resample(_box_blur(small, r=r_near), wy, wx)
    mid = _resample(_box_blur(small, r=r_mid), wy, wx)

    # 4. black glass: edges facing the light at a grazing angle catch thin highlights in its colour; the
    # faces only a faint reflection of light that is close
    ly, lx = np.gradient(mid.mean(axis=-1))
    facing = np.clip((self._ox * lx + self._oy * ly) / np.maximum(np.hypot(lx, ly), 1e-3), 0.0, 1.0)
    spec = (near * 5.0 + mid * 2.4) * (0.06 + 2.2 * facing * facing)[..., None]
    lit = spec.reshape(-1, 3)[self._cell] * self._e
    lit += near.reshape(-1, 3)[self._cell] * self._f
    lit = _tone(lit)

    # 5. the word hides the ribbon behind it, shows its lit glass, and what is in front lies over it
    view = scr[oy + y0:oy + y0 + mh, ox + x0:ox + x0 + mw]
    region = np.ascontiguousarray(view).reshape(-1, 4)
    behind = region[self._flat, :3].astype(np.float32)
    lit += box.reshape(-1, 4)[self._flat, :3]
    lit -= behind
    lit *= self._m
    lit += behind
    region[self._flat, :3] = np.clip(lit, 0, 255).astype(np.uint8)
    view[...] = region.reshape(mh, mw, 4)

    # 6. flares where a ribbon goes into a letter, smoothed over time
    dt = 0.05 if self._last_t is None or not 0.0 < t - self._last_t < 0.5 else t - self._last_t
    self._last_t = t
    share = 1.0 - math.exp(-dt / AFTERGLOW)
    self._embers = [e for e in self._embers if 0.0 <= t - e[4] < 4 * AFTERGLOW]
    self._embers += [(px, py, rgb, a * share, born) for px, py, rgb, a, born in flares]
    n = self._flare.shape[0]
    for px, py, rgb, a, born in self._embers:
      a *= math.exp(-(t - born) / AFTERGLOW)
      if a < 0.02:
        continue
      glow = rl.Color(int(rgb[0]), int(rgb[1]), int(rgb[2]), int(min(255, 150 * a)))
      blit_a8(self._flare, px - n / 2, py - n / 2, n, n, glow)
      hot = rgb + (255 - rgb) * 0.7
      blit_a8(self._flare_core, px - n / 2, py - n / 2, n, n, rl.Color(int(hot[0]), int(hot[1]), int(hot[2]), int(min(255, 230 * a))))
