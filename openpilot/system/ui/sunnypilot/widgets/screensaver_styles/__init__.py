"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from enum import IntEnum


class ScreenSaverStyle(IntEnum):
  """ScreenSaverStyle param values. Append only: the values are stored and backed up."""
  OFF = 0
  ZOOMPILOT = 1
  LAST_DRIVE = 2
  RIBBON = 3
  ZOOM = 4


def make_style(style: int, params):
  """the drawing for a ScreenSaverStyle value: an object with draw(rect, t). The last drive falls
  back to the logo until a drive has been recorded; OFF and unknown values draw the logo too, though
  the saver is never shown with OFF."""
  if style == ScreenSaverStyle.ZOOM:
    from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.zoom import ZoomStyle
    return ZoomStyle()
  if style == ScreenSaverStyle.RIBBON:
    from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.ribbon import RibbonStyle
    return RibbonStyle()
  if style == ScreenSaverStyle.LAST_DRIVE:
    from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.data import load_last_drive
    drive = load_last_drive(params)
    if drive is not None:
      from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.last_drive import LastDriveStyle
      return LastDriveStyle(drive, params.get_bool("IsMetric"))
  from openpilot.system.ui.sunnypilot.widgets.screensaver_styles.zlogo import ZoompilotStyle
  return ZoompilotStyle()
