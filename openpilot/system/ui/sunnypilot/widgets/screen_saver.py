"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import random
import time
from collections import deque
from pathlib import Path

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.sunnypilot.widgets.logo_ribbon import LogoRibbon
from openpilot.system.ui.widgets import Widget

FADE_IN = 1.5  # s from black to full brightness


class FrameTimes:
  """test branch only: how fast the screen saver runs, and what its time goes to. Averaged over a second"""
  STEPS = ("place", "light", "add", "join", "boxes", "shrink", "blurs", "share", "color", "faces", "screen")

  flip = 0.0  # showing the last frame, with any wait for the screen

  def __init__(self):
    if not hasattr(rl.end_drawing, "timed"):
      end = rl.end_drawing

      def end_drawing():
        start = time.perf_counter()
        end()
        FrameTimes.flip = time.perf_counter() - start
      end_drawing.timed = True  # type: ignore[attr-defined]
      rl.end_drawing = end_drawing
    self._frames: deque[tuple] = deque(maxlen=20)
    self._last, self._next, self._lines = 0.0, 0.0, ["measuring"]

  def add(self, start: float, moved: float, drawn: float, cpu: float, step_ms) -> None:
    if self._last:
      self._frames.append((start - self._last, moved - start, drawn - moved, self.flip, cpu, *step_ms[:len(self.STEPS)]))
    self._last = start
    if start < self._next or len(self._frames) < 5:
      return
    self._next = start + 1
    gap, move, draw, flip, cpu, *steps = (sum(v) / len(self._frames) for v in zip(*self._frames, strict=True))
    worst = max(f[0] for f in self._frames)
    speeds = []
    try:
      on = Path("/sys/devices/system/cpu/online").read_text().strip()
    except OSError:
      on = "?"
    for core in range(8):
      try:
        speeds.append(f"{int(Path(f'/sys/devices/system/cpu/cpu{core}/cpufreq/scaling_cur_freq').read_text()) / 1e6:.1f}")
      except (OSError, ValueError):
        speeds.append("-")
    self._lines = [
      f"{1 / gap:.1f} fps, worst frame {worst * 1e3:.0f} ms",
      f"move {move * 1e3:.1f}  c++ {sum(steps):.1f}  " +
      f"python {draw * 1e3 - sum(steps):.1f}  flip {flip * 1e3:.1f}  rest {(gap - move - draw - flip) * 1e3:.1f} ms",
      "  ".join(f"{n} {v:.1f}" for n, v in zip(self.STEPS, steps, strict=True)),
      f"cores on {on}, busy {cpu / draw:.1f}  GHz " + " ".join(speeds),
    ]

  def draw(self, rect: rl.Rectangle) -> None:
    size = 36 if rect.width > 1000 else 13
    for i, line in enumerate(self._lines):
      pos = rl.Vector2(rect.x + size, rect.y + rect.height - (len(self._lines) - i + .6) * size * 1.2)
      rl.draw_text_ex(gui_app.font(FontWeight.MEDIUM), line, pos, size, 0, rl.Color(255, 255, 255, 170))


class ScreenSaverSP(Widget):
  def __init__(self, params: Params | None = None):
    super().__init__()
    self.set_rect(rl.Rectangle(0, 0, gui_app.width, gui_app.height))
    self._params = params or Params()
    self._picture: LogoRibbon | None = None  # only held while showing
    self._last_draw = 0.0
    self._times = FrameTimes()
    self._start_time: float | None = None
    self._dismiss = False
    self._screensaver_timeout = 300

  @property
  def covers_screen(self) -> bool:
    return True

  @property
  def is_active(self) -> bool:
    return self._start_time is not None and not self._dismiss

  @property
  def was_dismissed(self) -> bool:
    return self._dismiss

  def initialize(self):
    self._screensaver_timeout = self._params.get("ScreenSaverTimeout", return_default=True)
    if self._start_time is None:
      self._start_time = time.monotonic()
    self._dismiss = False

  def hide_event(self):
    super().hide_event()
    self._dismiss = False
    self._start_time = None
    self._picture = None

  def _handle_mouse_release(self, mouse_pos):
    self._dismiss = True
    self._start_time = None
    gui_app.pop_widget()
    return super()._handle_mouse_release(mouse_pos)

  def _update_state(self):
    super()._update_state()
    if self._start_time and time.monotonic() - self._start_time > self._screensaver_timeout:
      self._dismiss = True
      self._start_time = None

  def _render(self, rect: rl.Rectangle):
    self.set_rect(rect)
    if self._start_time is None:  # done, and about to be closed
      rl.clear_background(rl.BLACK)
      return -1

    now = time.monotonic()
    if self._picture is None:
      # the ribbon never repeats, so each run starts somewhere else along its drift
      self._picture = LogoRibbon(int(rect.width), int(rect.height), random.uniform(0, 3600))
      self._start_time = self._last_draw = now
      self._times = FrameTimes()
    t = now - self._start_time
    started = time.perf_counter()
    self._picture.update(t, min(now - self._last_draw, 0.5))
    self._last_draw = now
    moved, cpu = time.perf_counter(), time.process_time()
    self._picture.draw(t)
    self._times.add(started, moved, time.perf_counter(), time.process_time() - cpu, self._picture.step_ms.tolist())
    self._times.draw(rect)

    if t < FADE_IN:
      rl.draw_rectangle_rec(rect, rl.Color(0, 0, 0, int(255 * (1 - t / FADE_IN))))
    return -1
