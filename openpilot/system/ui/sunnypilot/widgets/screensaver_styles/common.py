"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Shared pieces for the screen saver styles. A style is a class with draw(rect, t), t being seconds
since the screen saver started: motion is a function of t alone, so the 20 fps tici and the 60 fps
mici show the same thing. Styles build fonts, sprites and geometry lazily on their first draw.

The UI draws on the CPU: rl.cpu.triangles with per-vertex colors, a small a8 mask blitted with a
tint, draw_text_ex and draw_rectangle_rounded are cheap; long draw_line_ex lines and large fills are
not. The screens are OLED, so most pixels stay black and anything bright keeps moving.
"""
import math

import numpy as np
import raylib_nb as rl

from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached

# zoompilot palette, from the lit tiles of the boot logo
RED = (200, 32, 48)        # the logo's red tile, brightened for a black background
WHITE = (236, 236, 232)
GREY = (127, 130, 134)

TEXT = (236, 236, 232)
TEXT_DIM = (150, 152, 156)
LABEL = (112, 114, 118)
PANEL = (16, 16, 18)
PANEL_EDGE = (34, 34, 38)
TRACK = (40, 40, 44)


def is_big() -> bool:
  return gui_app.big_ui()


def pack(r: int, g: int, b: int, a: int = 255) -> int:
  return (int(r) & 255) | (int(g) & 255) << 8 | (int(b) & 255) << 16 | (int(a) & 255) << 24


def pack_array(rgb: tuple[int, int, int], alpha: np.ndarray) -> np.ndarray:
  """per-vertex colors of one hue with varying alpha, for rl.cpu.triangles"""
  a = np.clip(np.rint(alpha), 0, 255).astype(np.uint32)
  return (rgb[0] | rgb[1] << 8 | rgb[2] << 16) + (a << 24)


def color(rgb: tuple[int, int, int], a: float = 1.0) -> rl.Color:
  return rl.Color(int(rgb[0]), int(rgb[1]), int(rgb[2]), int(max(0.0, min(1.0, a)) * 255))


def smoothstep(x: float) -> float:
  x = max(0.0, min(1.0, x))
  return x * x * (3 - 2 * x)


def drift(t: float, rect: rl.Rectangle, w: float, h: float, margin: float = 0.0) -> tuple[float, float]:
  """top-left for a w x h block that wanders the free area slowly, for burn-in: two incommensurate
  periods, so it never retraces its path. A full sweep takes about a minute and a half."""
  fx = max(0.0, rect.width - w - 2 * margin)
  fy = max(0.0, rect.height - h - 2 * margin)
  u = 0.5 + 0.5 * math.sin(2 * math.pi * t / 97.0 + 0.7)
  v = 0.5 + 0.5 * math.sin(2 * math.pi * t / 71.0 + 2.1)
  return rect.x + margin + u * fx, rect.y + margin + v * fy


def strip_from_path(pts: np.ndarray, half_width: np.ndarray | float) -> np.ndarray:
  """a TRIANGLE_STRIP (2N x 2) around a polyline (N x 2), half_width per point or one for all"""
  pts = np.asarray(pts, np.float32)
  d = np.gradient(pts, axis=0)
  n = np.stack([-d[:, 1], d[:, 0]], axis=1)
  n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-6)
  hw = np.broadcast_to(np.asarray(half_width, np.float32), (len(pts),))[:, None]
  out = np.empty((len(pts) * 2, 2), np.float32)
  out[0::2] = pts + n * hw
  out[1::2] = pts - n * hw
  return out


def draw_strip(strip: np.ndarray, colors: np.ndarray) -> None:
  """colors: one uint32 per strip vertex"""
  if len(strip) < 3:
    return
  rl.cpu.target_raylib()
  rl.cpu.triangles(np.ascontiguousarray(strip, np.float32), np.ascontiguousarray(colors, np.uint32), rl.cpu.TRIANGLE_STRIP)


def gaussian_sprite(size: int, sigma_frac: float = 0.22) -> np.ndarray:
  """a soft round a8 glow, size x size"""
  ax = np.linspace(-0.5, 0.5, size)
  g = np.exp(-(ax[:, None] ** 2 + ax[None, :] ** 2) / (2 * sigma_frac ** 2))
  return np.ascontiguousarray(np.rint(255 * g), np.uint8)


def blur_mask(mask: np.ndarray, sigma: float, pad: int) -> np.ndarray:
  """a8 glow of an a8 mask: a separable gaussian, done once when a style is built"""
  m = np.pad(mask.astype(np.float32) / 255.0, pad)
  r = max(1, int(3 * sigma))
  k = np.exp(-np.arange(-r, r + 1) ** 2 / (2 * sigma ** 2))
  k /= k.sum()
  m = np.apply_along_axis(lambda v: np.convolve(v, k, mode="same"), 0, m)
  m = np.apply_along_axis(lambda v: np.convolve(v, k, mode="same"), 1, m)
  m /= max(float(m.max()), 1e-6)
  return np.ascontiguousarray(np.rint(255 * m), np.uint8)


def fill_convex(poly: np.ndarray, w: int, h: int, ss: int = 4) -> np.ndarray:
  """an antialiased a8 mask of a convex polygon (pixel coordinates, either winding), supersampled"""
  ys, xs = np.mgrid[0:h * ss, 0:w * ss]
  px, py = (xs + 0.5) / ss, (ys + 0.5) / ss
  inside_pos = np.ones(px.shape, bool)
  inside_neg = np.ones(px.shape, bool)
  for (x0, y0), (x1, y1) in zip(poly, np.roll(poly, -1, axis=0), strict=True):
    cross = (x1 - x0) * (py - y0) - (y1 - y0) * (px - x0)
    inside_pos &= cross >= 0
    inside_neg &= cross <= 0
  inside = (inside_pos | inside_neg).astype(np.float32)
  return np.rint(255 * inside.reshape(h, ss, w, ss).mean(axis=(1, 3))).astype(np.uint8)


def blit_a8(mask: np.ndarray, x: float, y: float, w: float, h: float, tint: rl.Color) -> None:
  """draw an a8 mask scaled into (x, y, w, h), tinted, bilinear"""
  mh, mw = mask.shape
  rl.cpu.target_raylib()
  rl.cpu.blit(mask, mw, mh, mw, True, rl.Rectangle(0, 0, mw, mh), rl.Rectangle(x, y, w, h),
              rl.Vector2(0, 0), 0.0, tint, True)


# text, in the card look: white and grey Inter, small letter-spaced caps labels

def font(weight: FontWeight) -> rl.Font:
  return gui_app.font(weight)


def measure(f: rl.Font, s: str, size: float, spacing: float = 0.0) -> tuple[float, float]:
  v = measure_text_cached(f, s, int(size), spacing)
  return v.x, v.y


def text(f: rl.Font, s: str, x: float, y: float, size: float, rgb, a: float, spacing: float = 0.0) -> float:
  """s with its top-left at (x, y); returns its width"""
  rl.draw_text_ex(f, s, rl.Vector2(round(x), round(y)), int(size), spacing, color(rgb, a))
  return measure(f, s, size, spacing)[0]


def text_right(f: rl.Font, s: str, right: float, y: float, size: float, rgb, a: float, spacing: float = 0.0) -> float:
  w = measure(f, s, size, spacing)[0]
  text(f, s, right - w, y, size, rgb, a, spacing)
  return w


def label(s: str, x: float, y: float, size: float, a: float) -> float:
  return text(font(FontWeight.SEMI_BOLD), s.upper(), x, y, size, LABEL, a, spacing=size * 0.12)


def label_width(s: str, size: float) -> float:
  return measure(font(FontWeight.SEMI_BOLD), s.upper(), size, size * 0.12)[0]


def panel(x: float, y: float, w: float, h: float, radius: float, a: float) -> None:
  r = min(1.0, 2 * radius / min(w, h))
  rl.draw_rectangle_rounded(rl.Rectangle(x - 2, y - 2, w + 4, h + 4), r, 12, color(PANEL_EDGE, a))
  rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, h), r, 12, color(PANEL, a))


def bar(x: float, y: float, w: float, h: float, frac: float, rgb, a: float) -> None:
  if w <= h:
    return
  rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, h), 1.0, 8, color(TRACK, a))
  fw = max(h, w * max(0.0, min(1.0, frac)))
  rl.draw_rectangle_rounded(rl.Rectangle(x, y, fw, h), 1.0, 8, color(rgb, a))
