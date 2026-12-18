"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The screen saver styles drawn on the tici. Its own module: the big UI is chosen at import, so it
cannot share a window with the mici tests.
"""
import os

os.environ["BIG"] = "1"
os.environ.setdefault("SCALE", "0.5")  # a full-size 2160x1080 hidden window aborts on macOS


def test_styles_draw_on_the_big_ui(gui):
  from openpilot.selfdrive.ui.sunnypilot.tests.test_screensaver import a_drive, draw_frames
  from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.last_drive import LastDriveStyle
  from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.ribbon import RibbonStyle
  from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.zlogo import ZoompilotStyle

  assert gui.big_ui()
  draw_frames(ZoompilotStyle(), [0.0, 3.0])
  draw_frames(RibbonStyle(), [0.0, 9.0, 24.0])
  from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.zoom import ZoomStyle
  draw_frames(ZoomStyle(), [0.0, 14.5, 29.0])
  trace = LastDriveStyle(a_drive(), True)
  draw_frames(trace, [0.0, 12.0, 21.0])
  assert trace._trace
  draw_frames(LastDriveStyle(a_drive(path=False), True), [0.0, 15.0])
