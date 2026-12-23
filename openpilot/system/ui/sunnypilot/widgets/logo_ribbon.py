"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The screen saver's picture: a ribbon of light drifting through the zoompilot logo, whose tiles glow in
their own paint where the ribbon touches them.

The ribbon is a strip in space that slowly turns, drawn as threads running along it. Every thread lays
down the same light per length, so where the strip turns edge-on its threads crowd together and the fold
glows by itself. Threads are added up in one map of light, which is blurred for the glow and turned into
colors last. Nothing steers the ribbon, and the tiles only answer to where it happens to be.

Lengths are in screen heights unless a name says px, with 0, 0 mid-screen, y up and z toward the viewer.
"""
import math
from typing import NamedTuple

import numpy as np
import raylib_nb as rl

# ***** ribbon *****
NODES = 280                       # points along the strip
STRIP_WIDTH = 0.56
CAMERA = 2.5                      # how far away the viewer is
SPAN = 3.3                        # length of the strip, which runs off both sides of the screen
BRIGHTNESS = 0.55
LIGHT_MAX = 5.0                   # light saturates toward this where a fold stacks every thread in one spot

# red, white, blue, steel: each the strip's color and the color of its brightest folds
HUES = np.array([[(1.0, .035, .055), (1.0, .62, .50)], [(.80, .78, .74), (1.0, .98, .94)],
                 [(.10, .34, .95), (.72, .86, 1.0)], [(.30, .42, .52), (.86, .93, 1.0)]])
HUE_HOLD, HUE_TRAVEL = 22.0, 16.0  # s a color stays, and s the next one takes to run along the strip
HUE_STEPS = 48                    # colors between the two while it does
LEVELS = 4096                     # entries in the light to color table

# ***** logo, in its own units: 328 x 442, tiles 100 square *****
TILES = np.array([(0, 0), (114, 0), (228, 0), (152, 114), (76, 228), (0, 342), (114, 342), (228, 342)], np.float32)
SLANT = 0.17633                   # tan 10 degrees
LOGO_CENTER = np.array((164, 221), np.float32)
LOGO_HEIGHT = 0.70                # of the screen
MARGIN = 12                       # room around a tile's sprite for it to lean into
# each tile's paint lit from within: through the body, and at the core. The dark paints are lifted so they still read
PAINT = np.array([
  [(.50, .48, .44), (.98, .95, .88)], [(.012, .050, .200), (.05, .17, .62)], [(.42, .006, .014), (1.0, .045, .06)],
  [(.075, .108, .135), (.26, .345, .41)], [(.105, .105, .110), (.34, .34, .35)], [(.028, .120, .330), (.13, .37, .84)],
  [(.028, .030, .040), (.105, .115, .15)], [(.215, .230, .250), (.58, .61, .65)]], np.float32)
# Light soaks into a tile where the ribbon is on it, spreads through the enamel and fades: a grid of cells per tile
CELLS = 10
WARM_RATE, COOL_RATE = 2.4, 0.38  # per s
SPREAD = 0.07                     # tile widths squared per s


def _smoothstep(a: float, b: float, x):
  k = np.clip((x - a) / (b - a), 0.0, 1.0)
  return k * k * (3 - 2 * k)


def _tone(light):
  """light, 0 up, to what the screen shows, 0 to 1"""
  return np.clip(((1 - np.exp(-1.25 * light)) ** (1 / 1.55) - 0.012) * 1.012, 0.0, 1.0)


def _hash(n):
  return np.modf(np.abs(np.sin(n * 127.1) * 43758.5453))[0]


class Strip(NamedTuple):
  """the strip at each node: a point at c across it (-0.5 to 0.5) is center + across * c + curl * (4c^2 - 0.35)"""
  center: np.ndarray
  across: np.ndarray
  curl: np.ndarray


def strip_at(t: float, s: np.ndarray) -> Strip:
  t += 40.0  # a start with a good shape
  x = (s - .5) * SPAN
  # center line and its direction
  c = np.stack([x + .08 * np.sin(1.7 * x + .06 * t + 1.3),
                .24 * np.sin(1.35 * x + .110 * t) + .15 * np.sin(2.3 * x - .083 * t + 1.3) + .05 * np.sin(4.1 * x + .13 * t),
                .36 * np.sin(1.05 * x - .071 * t + 2.1) + .12 * np.sin(2.05 * x + .097 * t)], axis=1)
  d = np.stack([1 + .136 * np.cos(1.7 * x + .06 * t + 1.3),
                .324 * np.cos(1.35 * x + .110 * t) + .345 * np.cos(2.3 * x - .083 * t + 1.3) + .205 * np.cos(4.1 * x + .13 * t),
                .378 * np.cos(1.05 * x - .071 * t + 2.1) + .246 * np.cos(2.05 * x + .097 * t)], axis=1)
  d /= np.linalg.norm(d, axis=1, keepdims=True)
  n = np.cross(d, (0.0, .3, 1.0))
  n /= np.linalg.norm(n, axis=1, keepdims=True)
  b = np.cross(d, n)
  # its turn, its width, and a shallow curl across it like cloth
  turn = (1.15 * np.sin(1.15 * x + .127 * t + 2.1) + .95 * np.sin(2.2 * x - .09 * t) + .045 * t + 1.3)[:, None]
  width = (STRIP_WIDTH * (.80 + .28 * np.sin(1.6 * x - .08 * t + 1.3)))[:, None]
  across = width * (np.cos(turn) * n + np.sin(turn) * b)
  curl = .34 * width * np.sin(1.3 * x + .1 * t)[:, None] * (np.cos(turn) * b - np.sin(turn) * n)
  return Strip(c, across, curl)


class Threads:
  """threads spread across the strip, each with its own shimmer. uneven: how much their brightness varies, 0 to 1"""
  def __init__(self, count: int, share: float, uneven: float, seed: int):
    i = np.arange(count) + seed
    self.count = count
    self.u = (np.arange(count) + .5) / count
    self.c = (self.u - .5)[:, None]
    edge = _smoothstep(0, .13, self.u) * _smoothstep(1, .87, self.u)
    self.gain = share / count * edge * (1 - uneven + uneven * (.15 + 1.7 * _hash(i) ** 3))
    self.uneven = uneven
    self.pace, self.drift, self.phase = 5 + 9 * _hash(i + 7), .12 + .25 * _hash(i + 3), 2 * np.pi * _hash(i + 1)

  def light(self, t: float, s: np.ndarray) -> np.ndarray:
    """each thread's light at each node, threads x nodes"""
    t += 40.0
    shimmer = .65 + .35 * self.uneven * np.sin(np.outer(self.pace, s) + (self.phase - self.drift * t)[:, None])
    run = .5 + .5 * _smoothstep(.1, 1, .5 + .5 * np.sin(7.5 * s - .34 * t)) + .55 * (.5 + .5 * np.sin(3.4 * s - .21 * t)) ** 10
    ends = _smoothstep(0, .1, s) * _smoothstep(1, .9, s)
    return self.gain[:, None] * shimmer * (run * ends)


class Blur:
  """a wide soft blur of the light map, on a copy 1/step its size"""
  def __init__(self, shape: tuple[int, int], sigma: float):
    self.ky, self.kx = (self._kernel(n, sigma) for n in shape)

  @staticmethod
  def _kernel(n: int, sigma: float) -> np.ndarray:
    r = np.arange(n)
    k = np.exp(-np.subtract.outer(r, r) ** 2 / (2 * sigma ** 2))
    k[k < 1e-4] = 0  # the tails are so small that multiplying by them is slow
    return (k / (sigma * math.sqrt(2 * math.pi))).astype(np.float32)

  def __call__(self, a: np.ndarray) -> np.ndarray:
    return self.ky @ a @ self.kx


def _shrink(a: np.ndarray, n: int) -> np.ndarray:
  h, w = a.shape
  return a.reshape(h // n, n, w).sum(axis=1).reshape(h // n, w // n, n).sum(axis=2) / (n * n)


def _soften(a: np.ndarray, k: float) -> np.ndarray:
  """each value gives k of itself to the one on either side, down and then across"""
  for _ in range(2):
    out = a * (1 - 2 * k)
    out[1:] += a[:-1] * k
    out[:-1] += a[1:] * k
    a = out.T
  return a


def _grow(a: np.ndarray, n: int) -> np.ndarray:
  """n times larger, evenly graded between the values"""
  for _ in range(2):  # rows, then columns by way of a transpose
    p = np.pad(a, ((1, 1), (0, 0)), mode="edge")
    out = np.empty((a.shape[0] * n, a.shape[1]), np.float32)
    for i in range(n):
      k = (i + .5) / n - .5
      out[i::n] = p[1:-1] * (1 - abs(k)) + (p[2:] if k > 0 else p[:-2]) * abs(k)
    a = out.T
  return a


class LogoRibbon:
  def __init__(self, width: int, height: int, seed_time: float = 0.0):
    self.width, self.height = width, height
    self.start = seed_time              # where in its endless drift the ribbon begins
    self.big = width > 1000
    # The light map. On the big screen it is drawn at half size, which its glow hides
    self.step = 2 if self.big else 1
    self.w, self.h = width // self.step, height // self.step
    self.s = np.linspace(0, 1, NODES)
    # loose threads, over a silk of fine ones packed too close to tell apart
    self.threads = Threads(46, .74 if self.big else .60, 1.0 if self.big else .75, 1407)
    self.silk = Threads(84 if self.big else 48, .40 if self.big else .54, .25, 40)

    self.near = Blur((self.h // 4, self.w // 4), .011 * self.w / 4)
    self.far = Blur((self.h // 4, self.w // 4), .040 * self.w / 4)
    rng = np.random.default_rng(1)
    self.dither = rng.random((self.h, self.w), np.float32)
    self._levels = np.empty((self.h, self.w), np.intp)
    self._picture = np.empty((self.h, self.w), np.uint32)

    # light to color, on a scale that spends its steps on the dark end
    self.scale = LEVELS / math.sqrt(LIGHT_MAX * 1.8)
    self.light = ((np.arange(LEVELS) + .5) / self.scale) ** 2
    self.tone8 = np.rint(255 * _tone(self.light)).astype(np.uint8)
    self.hue, self.hue_time = 0, 0.0
    self._make_colors()

    self._make_tiles()
    self.soaked = np.zeros((8, CELLS, CELLS))  # light taken in, rows down and columns across
    self.lit = np.zeros((8, CELLS, CELLS))     # what shows of it, a moment behind
    self._touch = np.zeros((8, CELLS, CELLS))
    self.tilt = np.zeros((8, 2))
    self.at = np.zeros(2)

  # ***** color *****

  def _make_colors(self) -> None:
    """tables from light to the screen's color, stepping from this hue to the next"""
    heat = _smoothstep(.35, 3.2, self.light)[:, None]
    mixed = []
    for k in np.linspace(0, 1, HUE_STEPS):
      strip, fold = self._hue_at(k)
      mixed.append((strip * (1 - heat) + fold * heat) * (1 + 1.1 * k * (1 - k)))  # brightest where they meet
    self.linear = (np.array(mixed) * self.light[:, None]).astype(np.float32)     # hue steps x levels x rgb
    rgb = np.rint(255 * _tone(self.linear)).astype(np.uint32)
    self.colors = (rgb[..., 0] | rgb[..., 1] << 8 | rgb[..., 2] << 16 | 255 << 24).reshape(-1)

  def _hue_at(self, k: float) -> np.ndarray:
    """this hue, k of the way to the next"""
    return HUES[self.hue] * (1 - k) + HUES[(self.hue + 1) % len(HUES)] * k

  def _hue_steps(self, s: np.ndarray) -> np.ndarray:
    """how far along to the next hue the strip is at s, in steps of the color tables"""
    front = (self.hue_time - HUE_HOLD) / HUE_TRAVEL * 1.5 - .25
    return _smoothstep(-.22, .22, front - s).astype(np.float32) * (HUE_STEPS - 1)

  # ***** ribbon *****

  def _draw_threads(self, threads: Threads, strip: Strip, t: float, step: int) -> np.ndarray:
    """the light of every thread, added up on a map 1/step the size of the light map"""
    w, h, c = self.w // step, self.h // step, threads.c
    bend = 4 * c * c - .35
    x, y, z = (strip.center[:, i] + strip.across[:, i] * c + strip.curl[:, i] * bend for i in range(3))
    k = h * CAMERA / (CAMERA - z)
    x, y = x * k + w / 2 - .5, h / 2 - .5 - y * k
    dx, dy = np.gradient(x, axis=1), np.gradient(y, axis=1)

    light = threads.light(t, self.s) * (.75 + .35 * z) * (1.35 * .4645 * BRIGHTNESS * STRIP_WIDTH * h)
    # packed threads fill the gaps between them, and shine a little more than their sum
    length = np.hypot(dx, dy)
    apart = np.abs(np.gradient(x, threads.u, axis=0) * dy - np.gradient(y, threads.u, axis=0) * dx) / length
    light *= np.minimum(STRIP_WIDTH * h / np.maximum(apart, 1e-3), 6.5) ** .12
    light *= 1 + .55 * threads.uneven * _smoothstep(.35, .95, threads.count / np.maximum(apart * step, 1e-3))

    # Walk each thread a column at a time, or in finer steps where it is steep
    cols, rows, amounts = [], [], []
    columns = np.arange(w)
    for i in range(len(x)):
      turns = np.flatnonzero(np.diff(np.signbit(dx[i]))) + 1      # it doubles back where the strip turns away
      for a, b in zip([0, *turns], [*turns, NODES], strict=True):
        if b - a < 2:
          continue
        run = slice(a, b) if x[i, b - 1] > x[i, a] else slice(b - 1, a - 1 if a else None, -1)
        px = x[i, run]
        lo, hi = max(0, math.ceil(px[0])), min(w, math.floor(px[-1]) + 1)
        if hi <= lo:
          continue
        cx = columns[lo:hi]
        cols.append(cx)
        rows.append(np.interp(cx, px, y[i, run]))
        amounts.append(np.interp(cx, px, light[i, run]))
    col, row, amount = np.concatenate(cols), np.concatenate(rows).astype(np.float32), np.concatenate(amounts).astype(np.float32)

    # each step covers the rows up to its neighbors' halfway points
    rise = np.zeros_like(row)
    joined = np.diff(col) == 1
    rise[:-1] = np.where(joined, np.diff(row), 0)
    rise[1:] = np.where(joined, np.where(rise[1:] == 0, np.diff(row), rise[1:]), rise[1:])
    amount *= np.sqrt(1 + rise * rise)
    parts = np.clip(np.ceil(np.abs(rise)), 1, 40).astype(np.int32)
    if (steep := parts > 1).any():
      n = parts[steep]
      ends = np.cumsum(n)
      j = np.arange(ends[-1]) - np.repeat(ends - n, n)
      n_ = np.repeat(n, n)
      col = np.concatenate([col[~steep], np.repeat(col[steep], n)])
      row = np.concatenate([row[~steep], np.repeat(row[steep], n) + np.repeat(rise[steep], n) * ((j + .5) / n_ - .5)]).astype(np.float32)
      amount = np.concatenate([amount[~steep], np.repeat(amount[steep], n) / n_]).astype(np.float32)

    seen = (row > 0) & (row < h - 1)
    col, row, amount = col[seen], row[seen], amount[seen]
    top = row.astype(np.int32)
    below = amount * (row - top)
    at = top * w + col
    size = w * h
    out = np.bincount(at, amount - below, size) + np.bincount(at + w, below, size)
    return out.astype(np.float32).reshape(h, w)

  # ***** logo *****

  def _make_tiles(self) -> None:
    """what never changes about a tile, on a grid a little larger than it"""
    self.unit = LOGO_HEIGHT * self.height / 442                                   # screen px per logo unit
    # Faces are smooth, so they are shaded on the light map's grid; edges are drawn at full size
    half = np.array((50 + SLANT * 50 + MARGIN, 50 + MARGIN))
    self.face_w, self.face_h = (int(2 * math.ceil(v * self.unit / self.step / 2)) for v in half * 2)

    def grid(step: int):  # logo units from the tile's middle, y down
      w, h = self.face_w * self.step // step, self.face_h * self.step // step
      return np.meshgrid((np.arange(w) + .5 - w / 2) * step / self.unit, (np.arange(h) + .5 - h / 2) * step / self.unit)

    ox, oy = grid(self.step)
    qx = ox + oy * SLANT

    def edge(x, y):  # distance out from the tile's edge
      ax, ay = np.abs(x) - 32, np.abs(y) - 32
      return np.hypot(np.maximum(ax, 0), np.maximum(ay, 0)) + np.minimum(np.maximum(ax, ay), 0) - 18

    def dome(x, y):
      return np.maximum((1 - x ** 4) * (1 - y ** 4), 0) ** .62

    d = edge(qx, oy)
    zx, zy, e = np.clip(qx / 50.5, -1, 1), np.clip(oy / 50.5, -1, 1), .012
    nx = -(dome(zx + e, zy) - dome(zx - e, zy)) / (2 * e) * .42
    ny = -(dome(zx, zy + e) - dome(zx, zy - e)) / (2 * e) * .42
    steep = np.hypot(nx, ny)
    level = np.minimum(1, 1.9 / np.maximum(steep, 1e-6))                          # the very edge would mirror far-off places
    nx, ny = nx * level, ny * level
    fx, fy = grid(1)
    self.cover = np.rint(255 * _smoothstep(.8, -.8, edge(fx + fy * SLANT, fy) * self.unit)).astype(np.uint16)
    # only the pixels a tile covers are worked on, and a rim around them for its edge to blend with
    self.inside = np.flatnonzero(d * self.unit < 2.5 * self.step)

    def pick(a):
      return a.reshape(-1)[self.inside].astype(np.float32)

    self.ox, self.oy, self.zx, self.zy, self.nx, self.ny = map(pick, (ox, oy, zx, zy, nx, ny))
    self.seam = pick(.30 + .70 * _smoothstep(0, -7, d))
    self.mirror = pick(.13 + 1.5 * _smoothstep(.15, 1.6, steep))
    # where each pixel falls among the cells
    u, v = (np.clip(pick(a) / 100 + .5, 0, 1) * CELLS - .5 for a in (qx, oy))
    u, v = np.clip(u, 0, CELLS - 1.001), np.clip(v, 0, CELLS - 1.001)
    col, row = u.astype(np.intp), v.astype(np.intp)
    self.cell, self.cell_u, self.cell_v = row * CELLS + col, u - col, v - row
    # the ribbon's light reaches a little way around the edge from behind
    self.wrap = pick(_smoothstep(-15, -1, d) ** 2)
    self.out_x, self.out_y = (pick(a / np.maximum(np.hypot(nx, ny), 1e-6)) for a in (nx, ny))
    lip = pick(_smoothstep(.55, 1.3, steep) * _smoothstep(2.6, 1.2, steep) * .30)
    # a soft window high on the left, wrapped around the shoulder, and a faint one opposite
    facing = np.stack([nx, -ny, np.ones_like(nx)]) / np.sqrt(nx * nx + ny * ny + 1)
    def window(v, sharp):
      return np.maximum(np.tensordot(np.array(v) / np.linalg.norm(v), facing, 1), 0) ** sharp
    gloss = pick(window((-.42, .70, .72), 34) * 1.5 + window((.60, -.55, .70), 20) * .30)
    self.body, self.core = PAINT[:, 0], PAINT[:, 1]
    self.shine = (gloss[None, :, None] * np.array((1., .97, .93)) * (.42 + .30 * self.core[:, None])).astype(np.float32)
    self.lip = (lip[None, :, None] * self.core[:, None]).astype(np.float32)
    self.faces = np.zeros((3, 8, self.face_h * self.face_w), np.uint8)
    self.sprites = np.zeros((8, *self.cover.shape, 4), np.uint8)
    self.sprites[..., 3] = self.cover

    self.middles = TILES + 50                                                     # of each tile, in logo units
    self.middles[:, 0] -= (self.middles[:, 1] - LOGO_CENTER[1]) * SLANT
    # The soft light a lit tile throws around it, and the shadow the tiles rest on the ribbon behind them, as masks
    reach, g = 150, 4 / self.unit                                                 # logo units, and per mask px
    r = np.arange(-reach, reach, g) + g / 2
    mx, my = np.meshgrid(r, r)
    out = np.maximum(edge(mx + my * SLANT, my), 0)
    glow = _tone(.115 * (.62 * np.exp(-out / 15) + .13 * np.exp(-out / 46))) * _smoothstep(reach, reach * .6, out + 50)
    self.halo = np.ascontiguousarray(np.rint(255 * np.minimum(glow * 1.6, 1)).astype(np.uint8))
    self.halo_px = len(r) * 4.0
    reach = 100
    self.shade_n = n = int(math.ceil(reach * self.unit / self.step))
    r = (np.arange(-n, n) + .5) * self.step / self.unit
    mx, my = np.meshgrid(r, r)
    self.shade = (.45 * np.exp(-np.maximum(edge(mx + my * SLANT, my - 3), 0) / 6)).astype(np.float32)

  def _place(self, t: float) -> None:
    """the logo wanders a little, so it never sits on the same pixels"""
    reach = (150, 40) if self.big else (40, 6)
    self.at[:] = (self.width / 2 + math.sin(.037 * t) * reach[0], self.height / 2 + math.sin(.029 * t + 1) * reach[1])

  def _tile_px(self) -> np.ndarray:
    return self.at + (self.middles - LOGO_CENTER) * self.unit

  def update(self, t: float, dt: float) -> None:
    """moves the colors on, and warms the tiles the ribbon is on"""
    self.hue_time += dt
    if self.hue_time > HUE_HOLD + HUE_TRAVEL:
      self.hue, self.hue_time = (self.hue + 1) % len(HUES), 0.0
      self._make_colors()

    self._place(t)
    strip = strip_at(self.start + t, self.s)
    k = CAMERA / (CAMERA - strip.center[:, 2])
    cx, cy = strip.center[:, 0] * k, strip.center[:, 1] * k
    middle = self._tile_px()
    x, y = (middle[:, 0] - self.width / 2) / self.height, .5 - middle[:, 1] / self.height
    above = np.interp(x, cx, cy) - y                                              # the ribbon's middle over the tile's
    slope = np.interp(x, cx, np.gradient(cy, cx))

    # the same for every cell
    across = (np.arange(CELLS) + .5) / CELLS - .5
    size = 100 * self.unit / self.height
    cell_y = y[:, None, None] - across[:, None] * size
    cell_x = x[:, None, None] + (across - across[:, None] * SLANT) * size
    half = np.interp(cell_x, cx, np.abs(strip.across[:, 1])) / 2
    gap = np.abs(np.interp(cell_x, cx, cy) - cell_y) - half
    touch = 1 - _smoothstep(-.02, .07, gap)
    touch *= np.clip(.90 + .022 / (half + .02), 0, 1.5)                          # a tight fold is brighter, and heats more
    for i in range(n := max(1, math.ceil(dt / .02))):                             # the same at any frame rate
      self._soak(self._touch + (touch - self._touch) * (i + .5) / n, dt / n)
    self._touch = touch
    # tiles lean toward the ribbon as it nears, and sit level again under it
    lean = 9.5 * above * np.exp(-40 * above * above) / np.hypot(1, slope)
    self.tilt += (np.stack([-lean * slope, -lean], axis=1) - self.tilt) * (1 - math.exp(-3 * dt))

  def _soak(self, touch: np.ndarray, dt: float) -> None:
    c = self.soaked
    p = np.pad(c, ((0, 0), (1, 1), (1, 1)), mode="edge")
    spread = p[:, 2:, 1:-1] + p[:, :-2, 1:-1] + p[:, 1:-1, 2:] + p[:, 1:-1, :-2] - 4 * c
    c += dt * (np.where(touch > c, WARM_RATE, COOL_RATE) * (touch - c) + SPREAD * CELLS ** 2 * spread)
    self.lit += (c - self.lit) * min(1, 3.5 * dt)

  def _shade_ribbon(self, light: np.ndarray) -> None:
    n = self.shade_n
    centers = np.rint(self._tile_px() / self.step).astype(int)
    x0, y0 = np.maximum(centers.min(axis=0) - n, 0)
    x1, y1 = np.minimum(centers.max(axis=0) + n, (self.w, self.h))
    shade = np.zeros((y1 - y0, x1 - x0), np.float32)
    for cx, cy in centers:
      a, b, c, d = max(cy - n, y0), min(cy + n, y1), max(cx - n, x0), min(cx + n, x1)
      part = shade[a - y0:b - y0, c - x0:d - x0]
      np.maximum(part, self.shade[a - cy + n:b - cy + n, c - cx + n:d - cx + n], out=part)
    light[y0:y1, x0:x1] *= 1 - shade

  def _paint_tiles(self, threads: np.ndarray, near: np.ndarray, far: np.ndarray, hues: np.ndarray) -> None:
    """each tile as a glossy black dome that mirrors the ribbon, lit from within by its own paint"""
    middle = (self._tile_px()[:, None] + self.tilt[:, None] * 7 * self.unit).astype(np.float32)
    tilt = self.tilt[:, None].astype(np.float32)
    nx, ny = self.nx - tilt[..., 0] * .42, self.ny - tilt[..., 1] * .42           # y down, like the screen
    hx, hy = self.ox * self.unit, self.oy * self.unit

    def look(a: np.ndarray, x, y, n: int) -> np.ndarray:
      """the map a, 1/n the size of the screen, at screen points x, y"""
      w, a = a.shape[1], np.ascontiguousarray(a)
      x, y = np.clip(x / n - .5, 0, w - 1.01), np.clip(y / n - .5, 0, a.shape[0] - 1.01)
      col, row = x.astype(np.intp), y.astype(np.intp)
      fx, i, a = x - col.astype(np.float32), row * w + col, a.reshape(-1)
      top, bottom = a.take(i), a.take(i + w)
      top += (a.take(i + 1) - top) * fx
      bottom += (a.take(i + w + 1) - bottom) * fx
      return top + (bottom - top) * (y - row.astype(np.float32))

    # what the dome faces: a mirror image of the ribbon, stretched far to the side at the shoulders
    away = 125 * self.unit
    mx, my = middle[..., 0] + hx + nx * away, middle[..., 1] - .75 * hy + ny * away
    q = 4 * self.step
    sharp = look(near, mx, my, q) + .95 * look(threads, mx, my, 2 * self.step)
    x, y = middle[..., 0] + hx, middle[..., 1] + hy
    away = 210 * self.unit
    wide = look(far, x + nx * away, y + ny * away, q) * 2.7 + look(far, x, y, q) * 1.1

    col = np.clip(self._tile_px()[:, 0] / self.step, 0, self.w - 1).astype(int)
    tint = self.linear[np.rint(hues[col]).astype(int), int(self.scale * .5)]                           # the ribbon's color by each tile
    tint = (tint / tint.max(axis=1, keepdims=True) * HUES[self.hue].max())[:, None].astype(np.float32)

    body, core = self.body[:, None], self.core[:, None]
    color = tint * (wide[..., None] * (body * .55 + .035) + (sharp * self.mirror)[..., None])
    color += body * .030
    reach = 9 * self.unit
    behind = look(near, x + self.out_x * reach, y + self.out_y * reach, q) * self.wrap
    color += (tint * (.45 + .55 * core / core.max(axis=2, keepdims=True))) * (1.5 * behind)[..., None]
    if (on := np.flatnonzero(self.lit.max(axis=(1, 2)) > .004)).size:
      zx, zy = self.zx + tilt[on, :, 0] * .55, self.zy + tilt[on, :, 1] * .55
      r2 = zx * zx + zy * zy
      deep = np.exp(-r2 * r2 * .62 - r2 * .42)[..., None]
      cells = self.lit[on].reshape(len(on), -1).astype(np.float32)
      top, bottom = cells[:, self.cell], cells[:, self.cell + CELLS]
      top += (cells[:, self.cell + 1] - top) * self.cell_u
      bottom += (cells[:, self.cell + CELLS + 1] - bottom) * self.cell_u
      lit = (top + (bottom - top) * self.cell_v)[..., None]
      glow = body[on] * .62 + (core[on] - body[on] * .62) * np.minimum((.45 + .75 * deep) * lit, 1.2)
      glow *= .42 + .74 * deep
      glow += self.lip[on]
      glow *= 1.35 * lit
      glow += self.shine[on] * (lit * lit)
      color[on] += glow
    color *= self.seam[:, None]
    np.sqrt(color, out=color)
    color *= self.scale
    level = np.minimum(color, LEVELS - 1, out=color).astype(np.intp)
    self.faces[:, :, self.inside] = self.tone8.take(level).transpose(2, 0, 1)
    full = self.faces.reshape(-1, self.face_w)
    if self.step > 1:
      full = _grow(full, self.step)
    self.sprites[..., :3] = (full.reshape(3, 8, *self.cover.shape).astype(np.uint16) * self.cover // 255).transpose(1, 2, 3, 0)

  # ***** the picture *****

  def draw(self, t: float) -> None:
    t += self.start
    strip = strip_at(t, self.s)
    threads = _soften(self._draw_threads(self.threads, strip, t, 1), .14 if self.big else .25)
    threads += _grow(_soften(self._draw_threads(self.silk, strip, t, 2), .25), 2)
    np.divide(threads, 1 + threads / LIGHT_MAX, out=threads)
    half = _shrink(threads, 2)
    small = _shrink(half, 2)
    near, far = self.near(small), self.far(small)
    total = _grow(.50 * near + .50 * far, 4)
    total += threads
    self._shade_ribbon(total)

    level = np.sqrt(total)
    level *= self.scale
    level += self.dither
    np.minimum(level, LEVELS - 1.001, out=level)
    s = (np.arange(self.w) + .5 - self.w / 2) / self.h / SPAN + .5
    hues = self._hue_steps(s)
    if hues.any():
      level += np.floor(hues + self.dither[::-1] * .999) * LEVELS                 # the steps blend into each other
    np.copyto(self._levels, level, casting="unsafe")
    picture = np.take(self.colors, self._levels, out=self._picture, mode="clip")

    rl.cpu.target_raylib()
    origin = rl.Vector2(0, 0)
    screen = rl.Rectangle(0, 0, self.width, self.height)
    rl.cpu.blit(picture.view(np.uint8), self.w, self.h, 4 * self.w, False, rl.Rectangle(0, 0, self.w, self.h), screen, origin, 0.0, rl.WHITE, self.step > 1)

    middle = self._tile_px()
    n, size = len(self.halo), self.halo_px
    across = ((np.arange(CELLS) + .5) / CELLS - .5) * 100 * self.unit
    for (x, y), cells, core in zip(middle, self.lit, self.core, strict=True):
      if (lit := cells.mean()) > .01:
        # from where the tile is warmest
        x += (cells.mean(axis=0) @ across - cells.mean(axis=1) @ across * SLANT) / (CELLS * lit)
        y += cells.mean(axis=1) @ across / (CELLS * lit)
        c = np.rint(255 * core / core.max()).astype(int)
        glow = int(255 * min(lit, 1) ** .645 * core.max() ** .645 / 1.6)
        rl.cpu.blit(self.halo, n, n, n, True, rl.Rectangle(0, 0, n, n), rl.Rectangle(x - size / 2, y - size / 2, size, size), origin, 0.0,
                    rl.Color(int(c[0]), int(c[1]), int(c[2]), glow), True)

    self._paint_tiles(half, near, far, hues)
    h, w = self.cover.shape
    for (x, y), sprite in zip(middle + self.tilt * 7 * self.unit, self.sprites, strict=True):
      rl.cpu.blit(sprite, w, h, 4 * w, False, rl.Rectangle(0, 0, w, h), rl.Rectangle(x - w / 2, y - h / 2, w, h), origin, 0.0, rl.WHITE, True)
