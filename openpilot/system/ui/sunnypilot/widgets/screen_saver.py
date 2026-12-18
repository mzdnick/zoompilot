"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import time

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.sunnypilot.widgets.screensaver_styles import ScreenSaverStyle, make_style
from openpilot.system.ui.widgets import Widget

FADE_IN = 1.5  # s from black to full brightness when the saver starts


class ScreenSaverSP(Widget):
  """Shown offroad, once the device would otherwise sleep, for ScreenSaverTimeout seconds. DeviceSP
  pushes and pops it; the style (ScreenSaverStyle) is chosen each time it starts."""

  def __init__(self, params: Params | None = None):
    super().__init__()
    self.set_rect(rl.Rectangle(0, 0, gui_app.width, gui_app.height))
    self._params = params or Params()
    self._start_time: float | None = None
    self._dismiss = False
    self._screensaver_timeout = 300
    self._style_id = ScreenSaverStyle.ZOOMPILOT
    self._style = None

  @property
  def covers_screen(self) -> bool:
    # the mici's nav stack draws the top two widgets: the home screen would render under the black
    return True

  @property
  def is_active(self) -> bool:
    return self._start_time is not None and not self._dismiss

  @property
  def was_dismissed(self) -> bool:
    return self._dismiss

  @property
  def expired(self) -> bool:
    """from the clock alone, so the countdown runs even when something covers the saver and it isn't drawn"""
    return self._start_time is not None and time.monotonic() - self._start_time > self._screensaver_timeout

  @property
  def style_id(self) -> int:
    return self._style_id

  def initialize(self):
    self._screensaver_timeout = self._params.get("ScreenSaverTimeout", return_default=True)
    if self._start_time is None:
      self._start_time = time.monotonic()
      self._style_id = self._params.get("ScreenSaverStyle", return_default=True)
      self._style = make_style(self._style_id, self._params)
    self._dismiss = False

  def hide_event(self):
    super().hide_event()
    self._dismiss = False
    self._start_time = None
    self._style = None  # the next start reads the style and the last drive afresh

  def _handle_mouse_release(self, mouse_pos):
    self._dismiss = True
    self._start_time = None
    if gui_app.get_active_widget() is self:
      gui_app.pop_widget()
    return super()._handle_mouse_release(mouse_pos)

  def _update_state(self):
    super()._update_state()
    if self.expired:
      self._dismiss = True

  def _render(self, rect: rl.Rectangle):
    rl.clear_background(rl.BLACK)
    if self._style is not None and self._start_time is not None:
      t = time.monotonic() - self._start_time
      self._style.draw(rect, t)
      # fade in from black, so the saver eases on rather than snapping to full brightness
      if t < FADE_IN:
        x = t / FADE_IN
        veil = 1.0 - x * x * (3 - 2 * x)
        rl.draw_rectangle(int(rect.x), int(rect.y), int(rect.width), int(rect.height), rl.Color(0, 0, 0, int(255 * veil)))
    return -1
