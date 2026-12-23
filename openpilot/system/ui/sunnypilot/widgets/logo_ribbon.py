"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The screen saver's picture: a ribbon of light drifting through the zoompilot logo, whose tiles glow in
their own paint where the ribbon touches them. Each tile floats at a depth of its own and wanders, so the
ribbon runs in front of some, behind others, and now and then right through one. They swing when it brushes
past, and it carries off their paint: it leaves clear glass, lit in the ribbon's color, until more wells up.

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
MARGIN = 24                       # room around a tile's sprite for it to lean into
# each tile's paint lit from within: through the body, and at the core. The dark paints are lifted so they still read
PAINT = np.array([
  [(.50, .48, .44), (.98, .95, .88)], [(.012, .050, .200), (.05, .17, .62)], [(.42, .006, .014), (1.0, .045, .06)],
  [(.075, .108, .135), (.26, .345, .41)], [(.105, .105, .110), (.34, .34, .35)], [(.028, .120, .330), (.13, .37, .84)],
  [(.028, .030, .040), (.105, .115, .15)], [(.215, .230, .250), (.58, .61, .65)]], np.float32)
# Light soaks into a tile where the ribbon is on it, spreads through the enamel and fades: a grid of cells per tile
CELLS = 10
WARM_RATE, COOL_RATE = 2.4, 0.38  # per s
SPREAD = 0.07                     # tile widths squared per s

# ***** how they act on each other *****
DEPTH = 0.17                      # how far in front of the logo's middle a tile may float, or behind it
WANDER = 7.0, 16.0                # s before it leaves for another depth. One that goes dark leaves at once
WANDER_PACE = 0.9                 # how fast it gets there
CARRY = 0.08                      # tile widths per s that paint slides off under the ribbon
REFILL = 0.25                     # how fast more wells up, per s, so a tile keeps most of its color
OVER_TILE = 0.90                  # how far the ribbon takes on a lit tile's color where it passes in front
CLEAR_BODY, CLEAR_CORE = 0.03, 0.25  # a tile without paint, next to the ribbon's color
DYE_FADE = 3.2                    # how fast paint fades along the strip
# the paint the ribbon carries off from each tile
DYES = np.array([(1., .97, .90), (.10, .28, 1.), (1., .05, .07), (.45, .62, .76),
                 (.62, .62, .66), (.16, .50, 1.), (.34, .36, .50), (.80, .84, .90)], np.float32)

TABLE, TABLE_REACH = 512, 80      # a tile's surface is looked up on a grid this fine, this many logo units each way
# the windows its gloss reflects: direction, tightness, brightness
WINDOWS = [(np.array(v, np.float32) / np.linalg.norm(v).astype(np.float32), tight, bright)
           for v, tight, bright in (((-.42, .70, .72), 34, 1.5), ((.60, -.55, .70), 20, .30))]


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


class Light(NamedTuple):
  """the ribbon's light on maps the size of the light map"""
  total: np.ndarray    # all of it
  front: np.ndarray    # the part nearer than each tile, in a box around it. The eight boxes are stacked, top to bottom
  cut: np.ndarray      # the same, where it cuts through each tile's depth
  dyed: np.ndarray     # 5 x small map: all of it again, how much has taken on paint, and that part's red, green and blue


class LogoRibbon:
  def __init__(self, width: int, height: int, seed_time: float = 0.0):
    self.width, self.height = width, height
    self.start = seed_time              # where in its endless drift the ribbon begins
    self.big = width > 1000
    # The light map. On the big screen it is drawn at a third the size, which its glow hides
    self.step = 3 if self.big else 1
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
    self.at = np.zeros(2)
    self.depth = float(strip_at(self.start, np.array([.5])).center[0, 2])  # where the logo floats: it keeps to the ribbon's middle
    self.swing = np.zeros((8, 2))              # how far each tile has been pushed, across and up, and how fast it is going
    self._swing_speed = np.zeros((8, 2))
    self._push: np.ndarray | None = None
    self._last_height: np.ndarray | None = None
    self.dye = np.zeros(8)                     # how much paint the ribbon is taking from each tile
    self.dye_at = np.zeros((8, 3))             # and where: along the strip, across it, and how wide a band
    self.paint = np.ones((8, CELLS, CELLS))    # how much is left on it
    self._rngs = [np.random.default_rng((int(seed_time * 1000), i)) for i in range(8)]
    self.floats = np.array([r.uniform(-DEPTH, DEPTH) for r in self._rngs])  # each tile's depth, from the logo's middle
    self._float_speed, self._float_to = np.zeros(8), self.floats.copy()
    self._stays, self._was_lit = np.array([r.uniform(*WANDER) for r in self._rngs]), np.zeros(8, bool)

  # ***** color *****

  def _make_colors(self) -> None:
    """tables from light to the screen's color, stepping from this hue to the next"""
    heat = _smoothstep(.35, 3.2, self.light)[:, None]
    mixed = []
    for k in np.linspace(0, 1, HUE_STEPS):
      strip, fold = self._hue_at(k)
      mixed.append((strip * (1 - heat) + fold * heat) * (1 + 1.1 * k * (1 - k)))  # brightest where they meet
    self.linear = (np.array(mixed) * self.light[:, None]).astype(np.float32).reshape(-1, 3)  # hue steps * levels x rgb
    rgb = np.rint(255 * _tone(self.linear)).astype(np.uint32)
    self.colors = rgb[:, 0] | rgb[:, 1] << 8 | rgb[:, 2] << 16 | 255 << 24

  def _hue_at(self, k: float) -> np.ndarray:
    """this hue, k of the way to the next"""
    return HUES[self.hue] * (1 - k) + HUES[(self.hue + 1) % len(HUES)] * k

  def _hue_steps(self, s: np.ndarray) -> np.ndarray:
    """how far along to the next hue the strip is at s, in steps of the color tables"""
    front = (self.hue_time - HUE_HOLD) / HUE_TRAVEL * 1.5 - .25
    return _smoothstep(-.22, .22, front - s).astype(np.float32) * (HUE_STEPS - 1)

  # ***** ribbon *****

  def _dye(self, threads: Threads) -> np.ndarray | None:
    """the paint each thread carries at each node: how much, and its color times that. It is picked up at a tile and fades downstream"""
    if not (on := np.flatnonzero(self.dye > .01)).size:
      return None
    along = self.s - self.dye_at[on, :1]
    along = self.dye[on, None] * _smoothstep(-.012, .03, along) * np.exp(-DYE_FADE * np.maximum(along, 0))
    across = np.exp(-((threads.u - self.dye_at[on, 1:2]) / self.dye_at[on, 2:]) ** 4)
    each = across[:, :, None] * along[:, None]                                    # tiles x threads x nodes
    amount = each.sum(axis=0)
    color = np.tensordot(DYES[on].T, each, 1) / np.maximum(amount, 1e-4)
    amount = .88 * np.minimum(amount, 1)
    return np.concatenate([amount[None], color * amount * 1.3])

  def _draw_threads(self, threads: Threads, strip: Strip, t: float, step: int) -> Light:
    """the light of every thread, added up on maps 1/step the size of the light map"""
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

    # Walk each thread a column at a time, noting where along it that is
    cols, places = [], []
    columns, nodes = np.arange(w), np.arange(NODES, dtype=np.float64)
    for i in range(len(x)):
      turns = np.flatnonzero(np.diff(np.signbit(dx[i]))) + 1      # it doubles back where the strip turns away
      for a, b in zip([0, *turns], [*turns, NODES], strict=True):
        if b - a < 2:
          continue
        run = slice(a, b) if x[i, b - 1] > x[i, a] else slice(b - 1, a - 1 if a else None, -1)
        px = x[i, run]
        lo, hi = max(0, math.ceil(px[0])), min(w, math.floor(px[-1]) + 1)
        if hi > lo:
          cols.append(columns[lo:hi])
          places.append(i * NODES + np.interp(cols[-1], px, nodes[run]))
    col, place = np.concatenate(cols), np.concatenate(places)
    node = place.astype(np.intp)
    node -= node % NODES == NODES - 1                                             # the last node has none after it
    part = (place - node).astype(np.float32)

    def at_place(a: np.ndarray) -> np.ndarray:
      a = a.reshape(-1)
      return (a.take(node) * (1 - part) + a.take(node + 1) * part).astype(np.float32)

    row, amount = at_place(y), at_place(light)
    values = [at_place(z) - self.depth]
    if (dye := self._dye(threads)) is not None:
      values += [at_place(d) for d in dye]

    # Each step covers the rows up to its neighbors' halfway points, in finer steps where the thread is steep
    rise = np.zeros_like(row)
    joined = np.diff(col) == 1
    rise[:-1] = np.where(joined, np.diff(row), 0)
    rise[1:] = np.where(joined, np.where(rise[1:] == 0, np.diff(row), rise[1:]), rise[1:])
    amount *= np.sqrt(1 + rise * rise)
    parts = np.clip(np.ceil(np.abs(rise)), 1, 40).astype(np.int32)
    if (parts > 1).any():
      ends = np.cumsum(parts)
      j = np.arange(ends[-1]) - np.repeat(ends - parts, parts)
      n = np.repeat(parts, parts)
      row = (np.repeat(row, parts) + np.repeat(rise, parts) * ((j + .5) / n - .5)).astype(np.float32)
      amount = np.repeat(amount, parts) / n.astype(np.float32)
      col = np.repeat(col, parts)
      values = [np.repeat(v, parts) for v in values]

    seen = np.flatnonzero((row > 0) & (row < h - 1))
    col, row, amount = col[seen], row[seen], amount[seen]
    top = row.astype(np.intp)
    low = row - top.astype(np.float32)

    def add_up(at: np.ndarray, low: np.ndarray, amount: np.ndarray, w: int, h: int) -> np.ndarray:
      below = amount * low
      out = np.bincount(at, amount - below, w * h) + np.bincount(at + w, below, w * h)
      return out.astype(np.float32).reshape(h, w)

    # by depth, in a box around each tile
    n, ats, lows, lights, depths = self.box // step, [], [], [], []
    for i, (left, up) in enumerate(self.box_at // step):
      by_tile = np.flatnonzero((col >= left) & (col < left + n) & (top >= up) & (top < up + n - 1))
      ats.append((top[by_tile] - up + i * n) * n + col[by_tile] - left)
      lows.append(low[by_tile])
      lights.append(amount[by_tile])
      depths.append(values[0][seen][by_tile] - np.float32(self.floats[i]))
    at_box, low_there, there, depth = (np.concatenate(v) for v in (ats, lows, lights, depths))
    front = add_up(at_box, low_there, there * _smoothstep(-.03, .03, depth), n, 8 * n)
    cut = add_up(at_box, low_there, there * np.exp(-(depth / .016) ** 2), n, 8 * n)

    n = 4 // step
    dyed = np.zeros((5, self.h // 4, self.w // 4), np.float32)
    if dye is not None:
      at_small, small = row.astype(np.intp) // n * (w // n) + col // n, dyed[0].size
      for i in range(5):
        dyed[i] = np.bincount(at_small, amount * values[i][seen] if i else amount, small).reshape(dyed[0].shape) / (n * n)
    return Light(add_up(top * w + col, low, amount, w, h), front, cut, dyed)

  def _draw_ribbon(self, t: float) -> Light:
    strip = strip_at(t, self.s)
    loose, silk = self._draw_threads(self.threads, strip, t, 1), self._draw_threads(self.silk, strip, t, 2)
    k = .14 if self.big else .25

    def together(a: np.ndarray, b: np.ndarray) -> np.ndarray:
      return _soften(a, k) + _grow(_soften(b, .25), 2)

    total = together(loose.total, silk.total)
    fades = 1 / (1 + total / LIGHT_MAX)
    cols, rows = (np.clip(self.box_at[:, i, None] + np.arange(self.box), 0, n - 1) for i, n in enumerate((self.w, self.h)))
    in_boxes = fades[rows[:, :, None], cols[:, None]].reshape(-1, self.box)
    return Light(total * fades, together(loose.front, silk.front) * in_boxes, together(loose.cut, silk.cut) * in_boxes, loose.dyed + silk.dyed)

  def _paint_share(self, light: Light) -> np.ndarray | None:
    """how much of the light around each spot is dyed, and that part's color, on the small map"""
    if not light.dyed[1].any():
      return None
    everything, *dyed = (_soften(d, .25) + .3 * self.near(d) + .3 * self.far(d) for d in light.dyed)  # the glow around the ribbon is dyed like it
    return np.array(dyed) / (everything + 1e-4)

  # ***** logo *****

  def _make_tiles(self) -> None:
    """what never changes about a tile: its surface, looked up by place on it, however it is turned"""
    self.unit = LOGO_HEIGHT * self.height / 442                                   # screen px per logo unit

    def edge(x, y):  # distance out from the tile's edge
      ax, ay = np.abs(x) - 32, np.abs(y) - 32
      return np.hypot(np.maximum(ax, 0), np.maximum(ay, 0)) + np.minimum(np.maximum(ax, ay), 0) - 18

    def dome(x, y):
      return np.maximum((1 - x ** 4) * (1 - y ** 4), 0) ** .62

    r = (np.arange(TABLE) + .5) / TABLE * 2 * TABLE_REACH - TABLE_REACH           # logo units from the tile's middle, y down
    qx, qy = np.meshgrid(r, r)
    d = edge(qx, qy)
    zx, zy, e = np.clip(qx / 50.5, -1, 1), np.clip(qy / 50.5, -1, 1), .012
    nx = -(dome(zx + e, zy) - dome(zx - e, zy)) / (2 * e) * .42
    ny = -(dome(zx, zy + e) - dome(zx, zy - e)) / (2 * e) * .42
    steep = np.hypot(nx, ny)
    level = np.minimum(1, 1.9 / np.maximum(steep, 1e-6))                          # the very edge would mirror far-off places
    nx, ny = nx * level, ny * level
    out = np.maximum(np.hypot(nx, ny), 1e-6)

    def table(a):
      return a.astype(np.float32).reshape(-1)

    self.edge_at = table(d)
    self.nx, self.ny, self.out_x, self.out_y = map(table, (nx, ny, nx / out, ny / out))
    self.seam = table(.30 + .70 * _smoothstep(0, -7, d))
    self.mirror = table(.13 + 1.5 * _smoothstep(.15, 1.6, steep))
    self.wrap = table(_smoothstep(-15, -1, d) ** 2)                               # the ribbon's light reaches a little way around the edge
    self.lip = table(_smoothstep(.55, 1.3, steep) * _smoothstep(2.6, 1.2, steep) * .30)
    self.body, self.core = PAINT[:, 0], PAINT[:, 1]

    # Faces are smooth, so they are shaded on the light map's grid; edges are drawn at full size
    half = np.array((50 + SLANT * 50 + MARGIN, 50 + MARGIN))
    self.face_w, self.face_h = (int(2 * math.ceil(v * self.unit / self.step / 2)) for v in half * 2)

    def grid(step: int):  # logo units from the tile's middle
      w, h = self.face_w * self.step // step, self.face_h * self.step // step
      x, y = np.meshgrid((np.arange(w) + .5 - w / 2) * step / self.unit, (np.arange(h) + .5 - h / 2) * step / self.unit)
      return x.astype(np.float32), y.astype(np.float32)

    self.face_grid, self.full_grid = grid(self.step), grid(1)

    self.middles = TILES + 50 - LOGO_CENTER                                       # of each tile, in logo units
    self.middles[:, 0] -= self.middles[:, 1] * SLANT
    # The soft light a lit tile throws around it, and the shadow it rests on the ribbon behind it, as masks
    reach, g = 150, 4 / self.unit                                                 # logo units, and per mask px
    r = np.arange(-reach, reach, g) + g / 2
    mx, my = np.meshgrid(r, r)
    out = np.maximum(edge(mx + my * SLANT, my), 0)
    glow = _tone(.115 * (.62 * np.exp(-out / 15) + .13 * np.exp(-out / 46))) * _smoothstep(reach, reach * .6, out + 50)
    self.halo = np.ascontiguousarray(np.rint(255 * np.minimum(glow * 1.6, 1)).astype(np.uint8))
    self.halo_px = len(r) * 4.0
    reach = 100
    self.shade_n = n = int(math.ceil(reach * self.unit / self.step))
    # the box around each tile that is sorted by depth, wide enough for its shadow. In whole blocks of the maps a quarter its size
    self.box = 8 * math.ceil((n + 4) / 4)
    self.box_at = np.zeros((8, 2), int)
    self.near_box = Blur((self.box // 4, self.box // 4), .011 * self.w / 4)
    r = (np.arange(-n, n) + .5) * self.step / self.unit
    mx, my = np.meshgrid(r, r)
    self.shade = (.45 * np.exp(-np.maximum(edge(mx + my * SLANT, my - 3), 0) / 6)).astype(np.float32)

  def _place(self, t: float) -> None:
    """the logo wanders a little, so it never sits on the same pixels, and sways, so its two depths show"""
    reach = (150, 40) if self.big else (40, 6)
    self.at[:] = (self.width / 2 + math.sin(.037 * t) * reach[0], self.height / 2 + math.sin(.029 * t + 1) * reach[1])
    self.sway = np.array((.16 * math.sin(.23 * t), .10 * math.sin(.17 * t + 1)))
    self.box_at[:] = np.rint(self._tile_px() / self.step).astype(int) // 4 * 4 - self.box // 2

  def _turn(self) -> np.ndarray:
    """each tile's angle, across and up. However hard it is pushed, it never turns edge-on"""
    return .60 * np.tanh(1.35 * self.swing) + self.sway

  def _tile_px(self) -> np.ndarray:
    pushed = np.tanh(1.35 * self.swing) * (6, -8)
    return self.at + (self.middles + self.floats[:, None] * self.sway * (236, 127) + pushed) * self.unit

  def update(self, t: float, dt: float) -> None:
    """moves the colors on, and works out everything the ribbon does to the tiles"""
    self.hue_time += dt
    if self.hue_time > HUE_HOLD + HUE_TRAVEL:
      self.hue, self.hue_time = (self.hue + 1) % len(HUES), 0.0
      self._make_colors()

    self._place(t)
    strip = strip_at(self.start + t, self.s)
    k = CAMERA / (CAMERA - strip.center[:, 2])
    cx, cy, cz = strip.center[:, 0] * k, strip.center[:, 1] * k, strip.center[:, 2]
    up, back = strip.across[:, 1] * k, strip.across[:, 2]                         # its width as seen, and in depth
    middle = self._tile_px()
    x, y = (middle[:, 0] - self.width / 2) / self.height, .5 - middle[:, 1] / self.height
    self.depth += (np.interp((self.at[0] - self.width / 2) / self.height, cx, cz) - self.depth) * (1 - math.exp(-.8 * dt))

    # where it is over each cell of each tile, and in front or behind
    across = (np.arange(CELLS) + .5) / CELLS - .5
    size = 100 * self.unit / self.height
    cell_y = y[:, None, None] - across[:, None] * size
    cell_x = x[:, None, None] + (across - across[:, None] * SLANT) * size
    center, width = np.interp(cell_x, cx, cy), np.interp(cell_x, cx, up)
    half = np.abs(width) / 2
    touch = 1 - _smoothstep(-.02, .07, np.abs(center - cell_y) - half)
    touch *= np.clip(.90 + .022 / (half + .02), 0, 1.5)                           # a tight fold is brighter, and heats more
    part = np.clip((cell_y - center) / np.where(np.abs(width) < 1e-3, 1e-3, width), -.5, .5)
    away = np.interp(cell_x, cx, cz) + part * np.interp(cell_x, cx, back) - self.depth - self.floats[:, None, None]
    touch *= .35 + .65 * np.exp(-away ** 2 / .03)                                 # it warms a tile most at the tile's own depth

    # It leans on the side it touches, harder where it is moving
    height, tile = np.interp(x, cx, cy), 50 * self.unit / self.height
    above, half = height - y, np.abs(np.interp(x, cx, up)) / 2
    speed = 0 if self._last_height is None else (height - self._last_height) / max(dt, 1e-3)
    self._last_height = height
    near = np.exp(-(np.maximum(np.abs(above) - .6 * half, 0) / (1.1 * tile)) ** 2)
    slope = np.clip(np.interp(x, cx, np.gradient(cy, cx)), -1, 1)
    push = near[:, None] * np.stack([.55 * slope * np.where(np.arange(8) % 2, 1, -1), .55 * np.clip(above / tile, -1, 1) + np.clip(7 * speed, -.5, .5)], axis=1)

    pushed = push if self._push is None else self._push
    for i in range(n := max(1, math.ceil(dt / .02))):                             # the same at any frame rate
      part = (i + .5) / n
      now = self._touch + (touch - self._touch) * part
      self._soak(now, dt / n)
      self._carry(now, dt / n)
      self._wander(dt / n)
      self._swing_speed += (-11 * (self.swing - pushed - (push - pushed) * part) - 1.5 * self._swing_speed) * dt / n
      self.swing += self._swing_speed * dt / n
    self._touch, self._push = touch, push

    # the threads that run through each tile take on its paint
    hit = 1 - _smoothstep(0, .06, np.abs(above) - half)
    leaving = touch[:, :, -3:]                                                    # as much as still slides off at the far side
    hit *= (leaving * self.paint[:, :, -3:]).sum(axis=(1, 2)) / (leaving.sum(axis=(1, 2)) + .1)
    self.dye += (hit - self.dye) * (1 - np.exp(-dt * np.where(hit > self.dye, 1.2, .5)))
    width = np.interp(x, cx, up)
    part = above * width / (width ** 2 + .05 ** 2)                                # edge-on, every thread runs through it
    self.dye_at[:] = np.stack([np.interp(x, cx, self.s), .5 - part, np.minimum(1.2, .9 * tile / np.maximum(np.abs(width), 1e-3))], axis=1)

  def _soak(self, touch: np.ndarray, dt: float) -> None:
    c = self.soaked
    p = np.pad(c, ((0, 0), (1, 1), (1, 1)), mode="edge")
    spread = p[:, 2:, 1:-1] + p[:, :-2, 1:-1] + p[:, 1:-1, 2:] + p[:, 1:-1, :-2] - 4 * c
    c += dt * (np.where(touch > c, WARM_RATE, COOL_RATE) * (touch - c) + SPREAD * CELLS ** 2 * spread)
    self.lit += (c - self.lit) * min(1, 3.5 * dt)

  def _carry(self, touch: np.ndarray, dt: float) -> None:
    """the ribbon's light runs left to right, and takes the paint along"""
    p, touch = self.paint, np.minimum(touch, 1)
    before = np.pad(p[:, :, :-1], ((0, 0), (0, 0), (1, 0)))
    p += dt * (CARRY * CELLS * touch * (before - p) + REFILL * (1 - p))

  def _wander(self, dt: float) -> None:
    """every tile now and then leaves for another depth, through the ribbon if that is in the way"""
    lit = self.lit.mean(axis=(1, 2)) > np.where(self._was_lit, .04, .06)
    self._stays -= dt
    for i in np.flatnonzero((self._stays <= 0) | (self._was_lit & ~lit)):
      rng = self._rngs[i]
      self._float_to[i] = (self._float_to[i] + DEPTH * (1 + 2 * rng.uniform(.3, .7))) % (2 * DEPTH) - DEPTH  # never close to where it was
      self._stays[i] = rng.uniform(*WANDER)
    self._was_lit = lit
    self._float_speed += (WANDER_PACE ** 2 * (self._float_to - self.floats) - 2 * WANDER_PACE * self._float_speed) * dt
    self.floats += self._float_speed * dt

  def _shade_ribbon(self, total: np.ndarray, light: Light) -> None:
    """each tile's shadow falls on what is behind it, and not on what is in front"""
    n = self.shade_n
    fronts = light.front.reshape(8, self.box, self.box)
    for (cx, cy), (left, up), front in zip(np.rint(self._tile_px() / self.step).astype(int), self.box_at, fronts, strict=True):
      a, b, c, d = max(cy - n, 0), min(cy + n, self.h), max(cx - n, 0), min(cx + n, self.w)
      here = slice(a, b), slice(c, d)
      front = front[a - up:b - up, c - left:d - left]
      behind = 1 - np.minimum(front / np.maximum(light.total[here], 1e-3), 1)
      total[here] *= 1 - self.shade[a - cy + n:b - cy + n, c - cx + n:d - cx + n] * behind

  def _on_tile(self, grid: tuple[np.ndarray, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """where points around each tile's middle land on its face, which is turned and seen in perspective"""
    turn = self._turn().astype(np.float32)
    x, y = (g / np.cos(a)[:, None, None] for g, a in zip(grid, turn.T, strict=True))
    seen = np.clip(1 + (x * np.sin(turn[:, 0])[:, None, None] + y * np.sin(turn[:, 1])[:, None, None]) / 420, .8, 1.25)
    x, y = x * seen, y * seen
    return x + y * SLANT, y

  @staticmethod
  def _in_table(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    col, row = (np.clip((v + TABLE_REACH) * (TABLE / (2 * TABLE_REACH)), 0, TABLE - 1).astype(np.intp) for v in (x, y))
    return row * TABLE + col

  def _ribbon_colors(self, hues: np.ndarray) -> np.ndarray:
    """the ribbon's own color at each tile"""
    col = np.clip(self._tile_px()[:, 0] / self.step, 0, self.w - 1).astype(int)
    tint = self.linear[np.rint(hues[col]).astype(int) * LEVELS + int(self.scale * .5)]
    return (tint / tint.max(axis=1, keepdims=True) * HUES[self.hue].max()).astype(np.float32)

  def _paint_tiles(self, light: Light, near: np.ndarray, far: np.ndarray, share: np.ndarray | None, hues: np.ndarray) -> np.ndarray:
    """each tile as a glossy black dome that mirrors the ribbon, lit from within by its own paint. One sprite each"""
    x, y = self._on_tile(self.full_grid)
    cover = np.rint(255 * np.clip(.5 - self.edge_at.take(self._in_table(x, y)) * self.unit / 1.6, 0, 1)).astype(np.uint16)

    qx, qy = self._on_tile(self.face_grid)
    place = self._in_table(qx, qy)
    tile, spot = np.nonzero(self.edge_at.take(place).reshape(8, -1) * self.unit < 2.5 * self.step)  # what a tile covers, and a rim for its edge to blend with
    place, qx, qy = (a.reshape(8, -1)[tile, spot] for a in (place, qx, qy))
    middle, turn = self._tile_px().astype(np.float32)[tile], self._turn().astype(np.float32)[tile]
    hx, hy = (g.reshape(-1)[spot] * self.unit for g in self.face_grid)
    x, y = middle[:, 0] + hx, middle[:, 1] + hy
    nx, ny = self.nx.take(place) - 1.1 * turn[:, 0], self.ny.take(place) - 1.1 * turn[:, 1]                                   # y down, like the screen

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

    # the ribbon's color here, with any paint it carries
    q = 4 * self.step
    tint = self._ribbon_colors(hues)[tile]
    if share is not None:
      dyed = np.stack([look(s, x, y, q) for s in share], axis=1)
      tint = tint * (1 - np.minimum(dyed[:, :1], 1)) + dyed[:, 1:]

    # what each spot has soaked up, and the paint left on it. Bare glass takes the ribbon's color
    u, v = (np.clip(np.clip(a / 100 + .5, 0, 1) * CELLS - .5, 0, CELLS - 1.001) for a in (qx, qy))
    cu, cv = u.astype(np.intp), v.astype(np.intp)
    cell, u, v = tile * CELLS ** 2 + cv * CELLS + cu, u - cu.astype(np.float32), v - cv.astype(np.float32)

    def at_spot(cells: np.ndarray) -> np.ndarray:
      cells = cells.reshape(-1).astype(np.float32)
      top = cells.take(cell) * (1 - u) + cells.take(cell + 1) * u
      return (top + (cells.take(cell + CELLS) * (1 - u) + cells.take(cell + CELLS + 1) * u - top) * v)[:, None]

    lit, paint = at_spot(self.lit), at_spot(self.paint)
    body, core = (a[tile] * paint + tint * (clear * (1 - paint)) for a, clear in ((self.body, CLEAR_BODY), (self.core, CLEAR_CORE)))

    # what the dome faces: a mirror image of the ribbon, stretched far to the side at the shoulders
    away = 125 * self.unit
    mx, my = x + nx * away, middle[:, 1] - .75 * hy + ny * away
    sharp = look(near, mx, my, q) + .95 * look(_shrink(light.total, 2), mx, my, 2 * self.step)
    away = 210 * self.unit
    wide = look(far, x + nx * away, y + ny * away, q) * 2.7 + look(far, x, y, q) * 1.1
    pure = core / core.max(axis=1, keepdims=True)
    color = tint * (wide[:, None] * (body * .55 + .035) + (sharp * self.mirror.take(place))[:, None])
    color += body * .030
    reach = 9 * self.unit
    behind = look(near, x + self.out_x.take(place) * reach, y + self.out_y.take(place) * reach, q) * self.wrap.take(place)
    color += tint * (.45 + .55 * pure) * (1.5 * behind)[:, None]

    # lit from within, by what each spot has soaked up
    r2 = (qx * qx + qy * qy) / 50.5 ** 2
    deep = np.exp(-r2 * r2 * .62 - r2 * .42)[:, None]
    glow = body * .62 + (core - body * .62) * np.minimum((.45 + .75 * deep) * lit, 1.2)
    glow *= .42 + .74 * deep
    glow += core * self.lip.take(place)[:, None]
    color += glow * 1.35 * lit
    # a soft window high on the left, wrapped around the shoulder, and a faint one opposite
    facing = np.stack([nx, -ny, np.ones_like(nx)], axis=1) / np.sqrt(nx * nx + ny * ny + 1)[:, None]
    gloss = np.zeros_like(nx)
    for window, tight, bright in WINDOWS:
      gloss += np.maximum(facing @ window, 0) ** tight * bright
    color += (gloss[:, None] * np.array((1., .97, .93), np.float32)) * (lit * lit * (.42 + .30 * core) + .02)
    color *= self.seam.take(place)[:, None]

    # The part of the ribbon nearer than the tile hides it, but glows in its color while it is lit, and burns where it cuts through
    def by_depth(maps: np.ndarray, n: int) -> np.ndarray:
      return look(maps, x - corner[:, 0], y - corner[:, 1], n)

    def blurred(maps: np.ndarray) -> np.ndarray:
      return self.near_box(_shrink(maps, 4).reshape(8, self.box // 4, -1)).reshape(-1, self.box // 4)

    corner = ((self.box_at - [(0, i * self.box) for i in range(8)]) * self.step).astype(np.float32)[tile]
    soft_front, soft_cut = blurred(light.front), blurred(light.cut)
    front, soft = by_depth(light.front, self.step), by_depth(soft_front, q)
    color *= 1 - .80 * _smoothstep(.02, .30, .8 * soft + .5 * front)[:, None]
    hot = _smoothstep(.5, 3, front)[:, None]
    taken = OVER_TILE * np.minimum(1.6 * lit, 1) * paint
    over = tint * (1 - taken) + DYES[tile] * taken
    color += (over * (1 - hot) + np.array((1., .93, .88), np.float32) * hot) * front[:, None] + over * (.55 * soft)[:, None]
    color += (.63 * core + np.array((.55, .52, .50), np.float32)) * (1.6 * by_depth(light.cut, self.step))[:, None]
    color += core * (2.2 * by_depth(soft_cut, q))[:, None]

    np.sqrt(color, out=color)
    color *= self.scale
    level = np.minimum(color, LEVELS - 1, out=color).astype(np.intp)
    faces = np.zeros((3, 8, self.face_h * self.face_w), np.uint8)
    faces[:, tile, spot] = self.tone8.take(level).T
    full = faces.reshape(-1, self.face_w)
    if self.step > 1:
      full = _grow(full, self.step)
    # blits take colors already multiplied by their alpha
    return np.concatenate([full.reshape(3, *cover.shape).astype(np.uint16) * cover // 255, cover[None]]).astype(np.uint8).transpose(1, 2, 3, 0).copy()

  # ***** the picture *****

  def _color(self, total: np.ndarray, share: np.ndarray | None, hues: np.ndarray) -> np.ndarray:
    level = np.sqrt(total)
    level *= self.scale
    level += self.dither
    np.minimum(level, LEVELS - 1.001, out=level)
    if hues.any():
      level += np.floor(hues + self.dither[::-1] * .999) * LEVELS                 # the steps blend into each other
    np.copyto(self._levels, level, casting="unsafe")
    picture = np.take(self.colors, self._levels, out=self._picture, mode="clip")

    # from the first dyed column on, mix in the paint
    if share is not None and (on := np.flatnonzero(share[0].max(axis=0) > .002)).size:
      here = slice(None), slice(max(0, on[0] * 4 - 4), None)
      mine, *paint = (_grow(s, 4)[here] for s in share)
      light = total[here]
      hot = .6 * _smoothstep(.35, 3.2, light)
      plain, out = self._levels[here], np.zeros(light.shape, np.uint32)
      noise = self.dither[here]
      for i, p in enumerate(paint):
        value = self.linear[:, i].take(plain) * (1 - np.minimum(mine, 1)) + light * (p * (1 - hot) + mine * hot)
        level = np.minimum(np.sqrt(np.maximum(value, 0)) * self.scale + noise, LEVELS - 1)
        out |= self.tone8.take(level.astype(np.intp)).astype(np.uint32) << (8 * i)
      picture[here] = out | 255 << 24
    return picture

  def draw(self, t: float) -> None:
    light = self._draw_ribbon(t + self.start)
    small = _shrink(light.total, 4)
    near, far = self.near(small), self.far(small)
    total = _grow(.50 * near + .50 * far, 4)
    total += light.total
    self._shade_ribbon(total, light)
    share = self._paint_share(light)
    hues = self._hue_steps((np.arange(self.w) + .5 - self.w / 2) / self.h / SPAN + .5)
    picture = self._color(total, share, hues)

    rl.cpu.target_raylib()
    origin = rl.Vector2(0, 0)
    screen = rl.Rectangle(0, 0, self.width, self.height)
    rl.cpu.blit(picture.view(np.uint8), self.w, self.h, 4 * self.w, False, rl.Rectangle(0, 0, self.w, self.h), screen, origin, 0.0, rl.WHITE, self.step > 1)

    middle = self._tile_px()
    n, size = len(self.halo), self.halo_px
    across = ((np.arange(CELLS) + .5) / CELLS - .5) * 100 * self.unit
    left = self.paint.mean(axis=(1, 2))[:, None]
    cores = self.core * left + self._ribbon_colors(hues) * (CLEAR_CORE * (1 - left))
    for (x, y), cells, core in zip(middle, self.lit, cores, strict=True):
      if (lit := cells.mean()) > .01:
        # from where the tile is warmest
        x += (cells.mean(axis=0) @ across - cells.mean(axis=1) @ across * SLANT) / (CELLS * lit)
        y += cells.mean(axis=1) @ across / (CELLS * lit)
        c = np.rint(255 * core / core.max()).astype(int)
        glow = int(255 * min(lit, 1) ** .645 * core.max() ** .645 / 1.6)
        rl.cpu.blit(self.halo, n, n, n, True, rl.Rectangle(0, 0, n, n), rl.Rectangle(x - size / 2, y - size / 2, size, size), origin, 0.0,
                    rl.Color(int(c[0]), int(c[1]), int(c[2]), glow), True)

    sprites = self._paint_tiles(light, near, far, share, hues)
    h, w = sprites.shape[1:3]
    for i in np.argsort(self.floats):                                                # the far ones first
      x, y = middle[i]
      rl.cpu.blit(sprites[i], w, h, 4 * w, False, rl.Rectangle(0, 0, w, h), rl.Rectangle(x - w / 2, y - h / 2, w, h), origin, 0.0, rl.WHITE, True)
