"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The screen saver on the mici UI: which style it shows, when it ends, and how DeviceSP pushes and
pops it. The tici's drawing is smoke-tested in test_screensaver_big.py.
"""
from types import SimpleNamespace

import numpy as np
import pytest
import raylib_nb as rl

from openpilot.system.ui.sunnypilot.widgets.screensaver_styles import ScreenSaverStyle, make_style
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.data import LastDrive, now_wall, save_last_drive
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.last_drive import LastDriveStyle, ago, figures
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.ribbon import RibbonStyle
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.zlogo import ZoompilotStyle, tile_level


def sample_path() -> np.ndarray:
  """about 3 km: east, then a bend north (lat, lon degrees)"""
  t = np.linspace(0.0, 1.0, 120)
  lat = 45.50 + 0.015 * np.clip(t * 2 - 1, 0, 1) ** 1.5
  lon = -73.60 + 0.025 * np.minimum(t * 2, 1)
  return np.stack([lat, lon], axis=1).astype(np.float32)


def a_drive(path=True) -> LastDrive:
  return LastDrive(3_100.0, 420.0, 300.0, now_wall() - 600, sample_path() if path else None)


def draw_frames(style, times) -> None:
  from openpilot.system.ui.lib.application import gui_app
  rect = rl.Rectangle(0, 0, gui_app.width, gui_app.height)
  for t in times:
    rl.begin_drawing()
    rl.clear_background(rl.BLACK)
    style.draw(rect, t)
    rl.end_drawing()


@pytest.fixture
def saver(params):
  from openpilot.system.ui.sunnypilot.widgets.screen_saver import ScreenSaverSP
  return ScreenSaverSP(params=params)


class TestStyleChoice:
  def test_each_value_draws_its_style(self, params):
    assert isinstance(make_style(ScreenSaverStyle.ZOOMPILOT, params), ZoompilotStyle)
    assert isinstance(make_style(ScreenSaverStyle.RIBBON, params), RibbonStyle)
    from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.zoom import ZoomStyle
    assert isinstance(make_style(ScreenSaverStyle.ZOOM, params), ZoomStyle)

  def test_last_drive_falls_back_to_the_logo_until_a_drive_is_recorded(self, params):
    params.remove("LastDriveStats")
    assert isinstance(make_style(ScreenSaverStyle.LAST_DRIVE, params), ZoompilotStyle)
    save_last_drive(params, a_drive(), block=True)
    assert isinstance(make_style(ScreenSaverStyle.LAST_DRIVE, params), LastDriveStyle)

  def test_unknown_value_draws_the_logo(self, params):
    assert isinstance(make_style(99, params), ZoompilotStyle)

  def test_saver_reads_the_style_each_time_it_starts(self, params, saver):
    params.put("ScreenSaverStyle", int(ScreenSaverStyle.RIBBON), block=True)
    saver.initialize()
    assert saver.style_id == ScreenSaverStyle.RIBBON
    assert isinstance(saver._style, RibbonStyle)
    params.put("ScreenSaverStyle", int(ScreenSaverStyle.ZOOMPILOT), block=True)
    saver.initialize()  # still running: keeps its style
    assert isinstance(saver._style, RibbonStyle)
    saver.hide_event()
    saver.initialize()
    assert isinstance(saver._style, ZoompilotStyle)
    params.put("ScreenSaverStyle", int(ScreenSaverStyle.ZOOM), block=True)
    saver.hide_event()
    saver.initialize()
    from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.zoom import ZoomStyle
    assert saver.style_id == ScreenSaverStyle.ZOOM and isinstance(saver._style, ZoomStyle)


class TestSaverTiming:
  def test_covers_the_screen(self, saver):
    assert saver.covers_screen, "the mici draws the top two widgets; the home screen must not render under it"

  def test_fades_in_from_black(self, params, saver, monkeypatch, gui):
    import openpilot.system.ui.sunnypilot.widgets.screen_saver as mod
    params.put("ScreenSaverStyle", int(ScreenSaverStyle.ZOOMPILOT), block=True)
    clock = [100.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: clock[0])
    veils = []
    monkeypatch.setattr(mod.rl, "draw_rectangle", lambda x, y, w, h, color: veils.append(color.a))
    saver.initialize()
    rect = rl.Rectangle(0, 0, gui.width, gui.height)
    for dt in (0.0, mod.FADE_IN / 2, mod.FADE_IN + 0.1):
      clock[0] = 100.0 + dt
      veils.clear()
      rl.begin_drawing()
      saver._render(rect)
      rl.end_drawing()
      if dt == 0.0:
        assert veils == [255], "starts black"
      elif dt < mod.FADE_IN:
        assert len(veils) == 1 and 60 < veils[0] < 200, "half way, half veiled"
      else:
        assert veils == [], "then nothing between the style and the screen"

  def test_expires_from_the_clock_without_being_drawn(self, params, saver, monkeypatch):
    import openpilot.system.ui.sunnypilot.widgets.screen_saver as mod
    now = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: now[0])
    params.put("ScreenSaverTimeout", 60, block=True)
    saver.initialize()
    assert saver.is_active and not saver.expired
    now[0] += 59.0
    assert not saver.expired
    now[0] += 2.0
    assert saver.expired, "no render ran, yet the countdown is over"
    saver.hide_event()
    assert not saver.expired and not saver.is_active


def plain_widget():
  """a widget that draws nothing (imported late: the widgets module wants the window first)"""
  from openpilot.system.ui.widgets import Widget

  class Plain(Widget):
    def _render(self, rect):
      pass
  return Plain()


class TestDeviceSP:
  @pytest.fixture
  def stack(self, gui):
    """the nav stack with a base widget under whatever a test pushes, emptied after"""
    base = plain_widget()
    gui.push_widget(base)
    yield gui
    while gui.get_active_widget() is not base and len(gui._nav_stack) > 1:
      gui.pop_widget()
    gui._nav_stack.remove(base)

  def state(self, params, saver, style=ScreenSaverStyle.ZOOMPILOT):
    return SimpleNamespace(screensaver=saver, screensaver_enabled=style != ScreenSaverStyle.OFF,
                           boot_offroad_mode=0, params=params)

  def test_off_never_shows_the_saver(self, params, saver, stack):
    from openpilot.selfdrive.ui.sunnypilot.ui_state import DeviceSP
    dev = DeviceSP()
    dev._set_awake(False, self.state(params, saver, ScreenSaverStyle.OFF))
    assert stack.get_active_widget() is not saver
    assert not dev._blocked_by_screensaver, "with the saver off the screen must be free to sleep"

  def test_shows_then_lets_the_screen_sleep_once_expired(self, params, saver, stack, monkeypatch):
    import openpilot.system.ui.sunnypilot.widgets.screen_saver as mod
    from openpilot.selfdrive.ui.sunnypilot.ui_state import DeviceSP
    now = [5000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: now[0])
    params.put("ScreenSaverTimeout", 60, block=True)
    dev, st = DeviceSP(), self.state(params, saver)

    dev._set_awake(False, st)
    assert stack.get_active_widget() is saver and dev._blocked_by_screensaver
    now[0] += 30.0
    dev._set_awake(False, st)
    assert dev._blocked_by_screensaver
    now[0] += 31.0
    dev._set_awake(False, st)
    assert not stack.widget_in_stack(saver) and not dev._blocked_by_screensaver

  def test_a_dialog_over_the_saver_cannot_keep_the_screen_on(self, params, saver, stack, monkeypatch):
    import openpilot.system.ui.sunnypilot.widgets.screen_saver as mod
    from openpilot.selfdrive.ui.sunnypilot.ui_state import DeviceSP
    now = [9000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: now[0])
    params.put("ScreenSaverTimeout", 60, block=True)
    dev, st = DeviceSP(), self.state(params, saver)

    dev._set_awake(False, st)
    dialog = plain_widget()
    stack.push_widget(dialog)  # covers the saver, so it is no longer drawn
    now[0] += 61.0
    dev._set_awake(False, st)
    assert not stack.widget_in_stack(saver), "the saver is taken out from under the dialog"
    assert stack.get_active_widget() is dialog
    assert not dev._blocked_by_screensaver

  def test_waking_dismisses_the_saver(self, params, saver, stack):
    from openpilot.selfdrive.ui.sunnypilot.ui_state import DeviceSP
    dev, st = DeviceSP(), self.state(params, saver)
    dev._set_awake(False, st)
    dev._set_awake(True, st)
    assert not stack.widget_in_stack(saver)


class TestLastDriveFigures:
  def test_units(self):
    d = LastDrive(42_700.0, 38 * 60 + 12, 0.87 * (38 * 60 + 12), 0.0)
    m, i = figures(d, True), figures(d, False)
    assert (m["dist"], m["dunit"], m["spd_u"], m["eng"]) == ("42.7", "km", "km/h", "87%")
    assert (i["dist"], i["dunit"], i["spd"], i["spd_u"]) == ("26.5", "mi", "42", "mph")
    assert (m["dur"], m["dur_u"]) == ("38", "min")
    assert figures(LastDrive(1.0, 2 * 3600 + 5 * 60, 0.0, 0.0), True)["dur"] == "2:05"

  def test_ago(self):
    assert ago(30) == "just now"
    assert ago(4 * 60 + 5) == "4 min ago"
    assert ago(3600 * 2) == "2 h ago"
    assert ago(3 * 86400) == "3 days ago"


class TestDrawing:
  """a few frames of each style on the mici: builds, draws through a whole cycle, no exceptions"""

  def test_zoompilot(self, gui):
    draw_frames(ZoompilotStyle(), [0.0, 2.0, 3.5, 100.0])

  def test_ribbon(self, gui):
    draw_frames(RibbonStyle(), [0.0, 7.0, 300.0])

  def test_zoom(self, gui):
    from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.zoom import SWEEP_PERIOD, ZoomStyle
    style = ZoomStyle()
    draw_frames(style, [0.0, 7.0, SWEEP_PERIOD / 2, SWEEP_PERIOD, 300.0])
    mh, mw = style._mask.shape
    assert 0 <= style._x0 <= gui.width - mw and 0 <= style._y0 <= gui.height - mh, "the word fits on the screen"
    placed = (style._x0, style._y0)
    draw_frames(style, [400.0])
    assert (style._x0, style._y0) == placed, "the word stays still; only the light moves"

  def test_zoom_flares_fade_in_and_out(self, gui, monkeypatch):
    """a flare never pops on or off between frames: the flares' total strength changes only gradually"""
    from openpilot.system.ui.sunnypilot.widgets.screensaver_styles import zoom
    seen = []
    monkeypatch.setattr(zoom, "blit_a8", lambda mask, x, y, w, h, tint: seen.append(tint.a))
    style = zoom.ZoomStyle()
    style._place = (0.0, 0.0)  # the word in the middle: the same flares every run
    rect = rl.Rectangle(0, 0, gui.width, gui.height)
    totals = []
    for i in range(8 * 20):  # the first 8 s, at 20 fps: the end of a sweep, ribbons piercing letters
      seen.clear()
      rl.begin_drawing()
      style.draw(rect, i / 20)
      rl.end_drawing()
      totals.append(sum(seen[0::2]))  # the glow of each flare (its hot core follows it)
    assert max(totals) > 20, "there are flares to check"
    assert np.abs(np.diff(totals)).max() < 60, "a flare popped on or off"

  def test_zoom_sweeps_go_behind_the_word(self, gui):
    """in a sweep the ribbon lies along the word, mostly behind it, so the letters stand out against it"""
    from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.zoom import SWEEP_PERIOD, ZoomStyle
    style = ZoomStyle()
    draw_frames(style, [0.0])
    rect = SimpleNamespace(x=0, y=0, width=gui.width, height=gui.height)
    line = style._word_y * gui.height
    def spread(t):
      return np.abs(style._centerline(rect, t, 0.0)[:, 1] - line).mean()
    def behind(t):
      return (style._depth(t, 0.0) < 0).mean()
    peak, free = SWEEP_PERIOD, SWEEP_PERIOD * 1.5
    assert spread(peak) < 0.3 * spread(free), "drawn in along the word's line"
    assert behind(peak) > 0.6 and 0.3 < behind(free) < 0.6, "mostly behind it in a sweep, about half otherwise"

  def test_ribbon_never_folds_in_a_tight_bend(self):
    """a thread that runs backwards where the band bends folds over itself, drawn as spikes; and the band
    may narrow into a bend only gradually, or it bulges beside it"""
    from types import SimpleNamespace
    style = RibbonStyle()
    for rect in (SimpleNamespace(x=0, y=0, width=536, height=240), SimpleNamespace(x=0, y=0, width=2160, height=1080)):
      for t in np.arange(0.0, 300.0, 0.5):
        for seed, width_frac in ((0.0, 0.095), (2.4, 0.06)):
          pts, dirs, hc, extra, _, _ = style._geometry(rect, t, seed, width_frac)
          tangent = np.gradient(pts.astype(np.float64), axis=0)
          for reach in (np.abs(hc), np.abs(hc) + extra):
            for side in (-1.0, 1.0):
              edge = np.gradient(pts + dirs * (side * reach)[:, None], axis=0)
              assert ((edge * tangent).sum(axis=1) > 0).all(), f"folds at t={t}"
          pinch = extra / (0.025 * min(rect.width, rect.height) * style._taper + 1)  # 1 = not narrowed
          assert np.abs(np.diff(pinch)).max() < 0.05, f"narrows abruptly at t={t}"

  def test_ribbon_colour_moves_through_the_logo(self):
    from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.ribbon import PALETTE, _palette
    k = len(PALETTE)
    stops = _palette(np.arange(k + 1) / k)
    assert np.allclose(stops[:k], PALETTE), "each palette colour is reached exactly"
    assert np.allclose(stops[k], PALETTE[0]), "and the cycle wraps back to the first"
    mid = _palette(np.array([0.5 / k]))[0]
    assert np.allclose(mid, (PALETTE[0] + PALETTE[1]) / 2), "halfway between two stops is their mix"

  def test_last_drive_with_trace(self, gui):
    style = LastDriveStyle(a_drive(), True)
    draw_frames(style, [0.0, 5.0, 10.5, 14.0, 20.0, 22.0, 45.0])
    assert style._trace
    # the figures sit beside the trace, never on it
    pts = style._pts
    cx0, cx1 = style._col_x, style._col_x + style._col_w
    assert not ((pts[:, 0] > cx0) & (pts[:, 0] < cx1)).any()

  def test_last_drive_without_gps_is_the_card(self, gui):
    style = LastDriveStyle(a_drive(path=False), False)
    draw_frames(style, [0.0, 15.0, 31.0])
    assert not style._trace

  def test_a_trace_too_short_to_be_a_route_is_the_card(self, gui):
    d = a_drive()
    d.path = d.path[:2]  # a few meters
    style = LastDriveStyle(d, True)
    draw_frames(style, [12.0])
    assert not style._trace


def test_tiles_breathe_in_stroke_order():
  # the first tile is ahead of the last on the way up
  t = 2.0
  assert tile_level(t, 0) > tile_level(t, 7)
  assert all(0.0 <= tile_level(x / 10, k) <= 1.0 for x in range(100) for k in range(8))
