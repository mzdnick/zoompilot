"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import numpy as np
import pytest
import raylib_nb as rl

from openpilot.system.ui.sunnypilot.widgets import screen_saver
from openpilot.system.ui.sunnypilot.widgets.logo_ribbon import CELLS, DEPTH, HUE_HOLD, HUE_TRAVEL, LogoRibbon, _shrink, strip_at

SCREENS = pytest.mark.parametrize("size", [(536, 240), (2160, 1080)], ids=["mici", "tizi"])


def _run(picture: LogoRibbon, seconds: float, dt: float = 0.05, t: float = 0.0) -> float:
  for _ in range(round(seconds / dt)):
    t += dt
    picture.update(t, dt)
  return t


def _gap(picture: LogoRibbon, t: float, reach: float = 0.0) -> np.ndarray:
  """how far the ribbon is above or below each tile's middle, in screen heights, and 0 over it. The nearest
  it comes within reach to either side"""
  strip = strip_at(picture.start + t, picture.s)
  k = 2.5 / (2.5 - strip.center[:, 2])
  middle = picture._tile_px()
  x, y = (middle[:, 0] - picture.width / 2) / picture.height, .5 - middle[:, 1] / picture.height
  x = x + np.linspace(-reach, reach, 9)[:, None]
  height = np.interp(x, strip.center[:, 0] * k, strip.center[:, 1] * k)
  half = np.interp(x, strip.center[:, 0] * k, np.abs(strip.across[:, 1])) / 2
  return np.maximum(np.abs(height - y) - half, 0).min(axis=0)


class TestLogoRibbon:
  @SCREENS
  def test_tiles_light_only_from_the_ribbon(self, size):
    """a tile the ribbon stays on is lit, and one it stays away from goes dark"""
    picture = LogoRibbon(*size)
    dt, t = 0.05, 0.0
    on, off, seen_lit, seen_dark = np.zeros(8), np.zeros(8), np.zeros(8, bool), np.zeros(8, bool)
    for _ in range(round(300 / dt)):
      t += dt
      picture.update(t, dt)
      on = np.where(_gap(picture, t) < .01, on + dt, 0)
      off = np.where(_gap(picture, t, reach=.1) > .15, off + dt, 0)  # a tile is about .16 across
      assert (picture.lit[on > 3][:, CELLS // 2, CELLS // 2] > .3).all()
      assert (picture.lit[off > 12] < .05).all()
      seen_lit |= on > 3
      seen_dark |= off > 12
    assert seen_lit.all() and seen_dark.all(), "five minutes should show every tile both ways"

  def test_light_soaks_in_from_the_side_touched(self):
    picture = LogoRibbon(536, 240)
    touch = np.zeros((8, CELLS, CELLS))
    touch[:, -2:] = 1  # the ribbon grazes the bottom

    def rows():
      return picture.lit[0].mean(axis=1)

    for _ in range(50):
      picture._soak(touch, .02)
    assert (np.diff(rows()) > 0).all() and rows()[-1] > 5 * rows()[0]
    for _ in range(150):
      picture._soak(touch * 0, .02)
    assert rows()[-1] < 3 * rows()[0], "it spreads through the tile once the ribbon has gone"
    for _ in range(600):
      picture._soak(touch * 0, .02)
    assert rows().max() < .02

  def test_lighting_does_not_depend_on_the_frame_rate(self):
    slow, fast = LogoRibbon(536, 240), LogoRibbon(536, 240)
    _run(slow, 20, dt=0.5)  # the longest step the saver takes
    _run(fast, 20, dt=1 / 60)
    np.testing.assert_allclose(slow.lit, fast.lit, atol=.05)
    np.testing.assert_allclose(slow.paint, fast.paint, atol=.08)
    np.testing.assert_allclose(slow.floats, fast.floats, atol=.02)

  def test_swing_does_not_depend_on_the_frame_rate(self):
    slow, fast = LogoRibbon(536, 240), LogoRibbon(536, 240)
    t, seen = 0.0, 0.0
    for _ in range(120):
      _run(slow, .5, dt=.5, t=t)
      t = _run(fast, .5, dt=1 / 60, t=t)
      np.testing.assert_allclose(slow.swing, fast.swing, atol=.15)
      seen = max(seen, np.abs(fast.swing).max())
    assert seen > .3, "the ribbon should have pushed something in a minute"

  @SCREENS
  def test_a_tile_stays_whole_however_it_is_pushed(self, size):
    """it fills the middle of its sprite and never reaches the sprite's edge, or shows up again out there"""
    picture = LogoRibbon(*size)
    picture.update(.05, .05)
    light = picture._draw_ribbon(.05)
    small = _shrink(light.total, 4)
    for push in [(0, 0), (1.5, 0), (9, 0), (-9, 0), (0, 9), (0, -9), (9, 9), (-9, 9), (9, -9), (-9, -9)]:
      picture.swing[:] = push
      cover = picture._paint_tiles(light, small, small, None, np.zeros(picture.w))[..., 3]
      h, w = cover.shape[1:]
      assert (cover[:, h // 2 - 5:h // 2 + 5, w // 2 - 5:w // 2 + 5] == 255).all()
      assert not cover[:, [0, -1]].any() and not cover[:, :, [0, -1]].any()

  @SCREENS
  def test_ribbon_passes_in_front_of_tiles_and_behind_them(self, size):
    picture = LogoRibbon(*size)
    t = _run(picture, 22)
    over = int(np.argmin(_gap(picture, t)))
    picture.sway[:] = 0

    def own_light(depth: float) -> float:
      """how much of a tile's own light shows, with it floating at this depth"""
      picture.floats[over] = depth
      light = picture._draw_ribbon(t + picture.start)
      left, top = picture.box_at[over]
      box = light.front[over * picture.box:(over + 1) * picture.box]
      n = picture.box // 4  # the middle of the box, which is all on the screen
      shares.append(box[n:-n, n:-n].sum() / light.total[top + n:top + 3 * n, left + n:left + 3 * n].sum())
      small = _shrink(light.total, 4)
      seen = []
      for lit in (0, 1):
        picture.lit[:] = lit
        tile = picture._paint_tiles(light, picture.near(small), picture.far(small), None, np.zeros(picture.w))[over]
        h, w = tile.shape[:2]
        seen.append(tile[h * 2 // 5:h * 3 // 5, w * 2 // 5:w * 3 // 5].astype(float))
        assert (seen[-1][..., 3] == 255).all(), "a tile is never see-through"
      return np.abs(seen[1] - seen[0]).mean()

    shares: list[float] = []
    painted = own_light(-2.0) / own_light(2.0)
    picture.paint[:] = 0
    bare = own_light(-2.0) / own_light(2.0)
    assert bare < .5, "the ribbon hides what is behind it"
    assert painted > .6, "but takes on the color of a painted tile"
    np.testing.assert_allclose(shares, [1, 0, 1, 0], atol=.02)

  def test_tiles_wander_through_the_ribbon(self):
    """every tile changes depth, smoothly and within reach, and some do it while they are lit"""
    picture = LogoRibbon(536, 240)
    t, last, seen, lit_travel = 0.0, picture.floats.copy(), [], np.zeros(8)
    for _ in range(2400):
      t = _run(picture, .05, t=t)
      moved = np.abs(picture.floats - last)
      assert moved.max() < .01 and np.abs(picture.floats).max() < DEPTH * 1.05
      lit_travel += moved * (picture.lit.mean(axis=(1, 2)) > .3)
      last = picture.floats.copy()
      seen.append(last)
    assert (np.ptp(seen, axis=0) > DEPTH).all()
    assert lit_travel.max() > DEPTH

  def test_tile_that_goes_dark_leaves_for_another_depth(self):
    picture = LogoRibbon(536, 240)
    picture._stays[:] = 100
    before = picture._float_to.copy()
    picture.lit[3] = 1
    picture._wander(.02)
    np.testing.assert_array_equal(picture._float_to, before)
    picture.lit[3] = 0
    picture._wander(.02)
    changed = np.abs(picture._float_to - before)
    assert changed[3] > .5 * DEPTH and not np.delete(changed, 3).any()

  def test_paint_slides_off_and_wells_back(self):
    picture = LogoRibbon(536, 240)
    touch = np.zeros((8, CELLS, CELLS))
    touch[0, :5] = 1  # the ribbon covers the top half of one tile
    for _ in range(1000):
      picture._carry(touch, .02)
    top = picture.paint[0, 2]
    assert (np.diff(top) > 0).all(), "clear where the ribbon comes in, painted where it leaves"
    assert top[0] < .3 and top[-1] > .8 and top.mean() > .6, "most of its color stays"
    np.testing.assert_allclose(picture.paint[0, 5:], 1)
    np.testing.assert_allclose(picture.paint[1:], 1)
    for _ in range(2000):
      picture._carry(touch * 0, .02)
    assert picture.paint.min() > .95

  def test_paint_never_jumps(self):
    """not even when the strip turns edge-on at a tile and shows its other side"""
    picture = LogoRibbon(536, 240)
    t, last = 0.0, None
    for _ in range(3000):
      t = _run(picture, .05, t=t)
      paint = picture._dye(picture.threads)
      if paint is not None and last is not None:
        assert np.abs(paint - last).max() < .25
      last = paint

  def test_ribbon_carries_off_paint(self):
    """only downstream of the tile it came from, only on the threads that ran through it, and it fades"""
    picture = LogoRibbon(536, 240)
    assert picture._dye(picture.threads) is None
    picture.dye[2] = 1
    picture.dye_at[2] = .4, 0, .15
    paint = picture._dye(picture.threads)
    assert paint is not None
    amount, red, green, blue = paint
    through = np.argmin(np.abs(picture.threads.u))
    along = amount[through]
    assert not along[picture.s < .38].any()
    after = along[picture.s > .44]
    assert after[0] > .6 and (np.diff(after) < 0).all() and after[-1] < .3 * after[0]
    assert red[through].max() > 5 * max(green[through].max(), blue[through].max())
    assert amount[np.abs(picture.threads.u) > .35].max() < .01

  @SCREENS
  def test_draws_anywhere_along_the_drift(self, gui, size):
    """the strip can turn any way it likes: no warnings, no blank or blown out picture"""
    with np.errstate(all="raise", under="ignore"):
      for start in range(0, 3600, 240 if size[0] > 1000 else 45):
        picture = LogoRibbon(*size, start)
        picture.update(0.05, 0.05)
        rl.begin_drawing()
        rl.clear_background(rl.BLACK)
        picture.draw(0.05)
        rl.end_drawing()
        seen = picture._picture.view(np.uint8).reshape(picture.h, picture.w, 4)[..., :3]
        assert 5 < seen.max(axis=2).mean() < 130

  def test_colors_move_on(self):
    picture = LogoRibbon(536, 240)
    t = _run(picture, HUE_HOLD - 1)
    assert picture.hue == 0 and not picture._hue_steps(picture.s).any()
    t = _run(picture, 1 + HUE_TRAVEL / 2, t=t)
    steps = picture._hue_steps(picture.s)
    assert steps[0] == steps.max() and steps[-1] == 0, "the next color enters from the left"
    _run(picture, HUE_TRAVEL / 2 + .2, t=t)
    assert picture.hue == 1 and not picture._hue_steps(picture.s).any()


class TestScreenSaver:
  @pytest.fixture
  def clock(self, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(screen_saver.time, "monotonic", lambda: now[0])
    return now

  @pytest.fixture
  def saver(self, gui, params, clock):
    params.put("ScreenSaverTimeout", 60, block=True)
    saver = screen_saver.ScreenSaverSP(params)
    saver.initialize()
    gui.push_widget(saver)
    yield saver
    if gui.get_active_widget() is saver:
      gui.pop_widget()

  @staticmethod
  def _frame(gui, saver) -> np.ndarray:
    rl.begin_drawing()
    saver.render(rl.Rectangle(0, 0, gui.width, gui.height))
    shown = rl.cpu.screen()[..., :3].copy()
    rl.end_drawing()
    return shown

  def test_fades_in_from_black(self, gui, saver, clock):
    brightness = []
    for _ in range(4):
      brightness.append(self._frame(gui, saver).mean())
      clock[0] += 0.5
    assert brightness[0] == 0
    assert brightness == sorted(brightness) and brightness[-1] > 5

  def test_ends_after_its_timeout(self, gui, saver, clock):
    self._frame(gui, saver)
    clock[0] += 59
    self._frame(gui, saver)
    assert saver.is_active and not saver.was_dismissed
    clock[0] += 2
    assert self._frame(gui, saver).max() == 0
    assert saver.was_dismissed and not saver.is_active

  def test_tap_closes_it(self, gui, saver):
    self._frame(gui, saver)
    saver._handle_mouse_release(None)
    assert gui.get_active_widget() is not saver
    assert saver._picture is None, "a hidden saver holds no picture"

  def test_nothing_is_drawn_under_it(self, saver):
    assert saver.covers_screen
