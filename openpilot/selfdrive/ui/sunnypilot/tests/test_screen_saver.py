"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import numpy as np
import pytest
import raylib_nb as rl

from openpilot.system.ui.sunnypilot.widgets import screen_saver
from openpilot.system.ui.sunnypilot.widgets.logo_ribbon import HUE_HOLD, HUE_TRAVEL, LogoRibbon, strip_at

SCREENS = pytest.mark.parametrize("size", [(536, 240), (2160, 1080)], ids=["mici", "tizi"])


def _run(picture: LogoRibbon, seconds: float, dt: float = 0.05, t: float = 0.0) -> float:
  for _ in range(round(seconds / dt)):
    t += dt
    picture.update(t, dt)
  return t


def _gap(picture: LogoRibbon, t: float) -> np.ndarray:
  """how far each tile's middle is from the ribbon, in screen heights; 0 under it"""
  strip = strip_at(picture.start + t, picture.s)
  k = 2.5 / (2.5 - strip.center[:, 2])
  middle = picture._tile_px()
  x, y = (middle[:, 0] - picture.width / 2) / picture.height, .5 - middle[:, 1] / picture.height
  x_ribbon, y_ribbon = strip.center[:, 0] * k, strip.center[:, 1] * k
  return np.maximum(np.abs(np.interp(x, x_ribbon, y_ribbon) - y) - np.interp(x, x_ribbon, np.abs(strip.across[:, 1])) / 2, 0)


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
      gap = _gap(picture, t)
      on = np.where(gap < .01, on + dt, 0)
      off = np.where(gap > .09, off + dt, 0)
      assert (picture.lit[on > 3] > .9).all()
      assert (picture.lit[off > 8] < .05).all()
      seen_lit |= on > 3
      seen_dark |= off > 8
    assert seen_lit.all() and seen_dark.all(), "five minutes should show every tile both ways"

  def test_lighting_does_not_depend_on_the_frame_rate(self):
    slow, fast = LogoRibbon(536, 240), LogoRibbon(536, 240)
    _run(slow, 20, dt=0.5)  # the longest step the saver takes
    _run(fast, 20, dt=1 / 60)
    np.testing.assert_allclose(slow.lit, fast.lit, atol=.05)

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
