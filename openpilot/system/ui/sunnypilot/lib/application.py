"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import os
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np
import raylib_nb as rl

from openpilot.common.hardware import COMMA_HARDWARE, HARDWARE
from openpilot.system.ui.sunnypilot.lib.same_picture import SamePicture

if TYPE_CHECKING:
  from openpilot.system.ui.lib.application import MouseState

SHOW_MOUSE_COORDS = os.getenv("SHOW_MOUSE_COORDS") == "1"
SUNNYPILOT_UI = os.getenv("SUNNYPILOT_UI", "1") == "1"
OFFSCREEN = os.getenv("OFFSCREEN") == "1"

PANEL_FPS = 60  # the panels' refresh rate
# the big UI's rate on every screen without a camera view. FPS still sets one rate for everything
MENU_FPS = int(os.getenv("UI_MENU_FPS", os.getenv("FPS", str(PANEL_FPS))))
MENU_IDLE = 3.0  # s after the last touch that the menus keep MENU_FPS, longer than a flicked list coasts

STILL_AFTER = 0.25  # s without a change that an idle menu counts as still
MOVING_FOR = 3.0  # s that an untouched menu moves at MENU_FPS. what goes on for longer, as a long value scrolling, is at stock's rate
RESTED_AFTER = 3.0  # s without a change before it may move at MENU_FPS again, longer than a long value rests between its rounds

# A frame for the comma 3X is rotated into one of two buffers, and copied from there to the panel from the next refresh on. One
# that isn't ready 1.2 ms before it waits for another refresh, but rl.end_drawing() returns at the first one all the same. The UI
# would then be one frame ahead, and every frame from there on drawn into the buffer that is being copied, which tears, until
# something makes it pause.
TWO_BUFFERS = HARDWARE.get_device_type() in ("tici", "tizi")
REFRESH_TIME = "/sys/class/drm/card0/sde-crtc-0/vsync_event"  # of the last one: VSYNC=ns
ROTATION = 0.0044  # s from rl.end_drawing() to a rotated frame, always the same
IN_TIME = 0.0016  # s that it has to be ready before the refresh, with some margin
# the display turns off 66 ms after a frame. one that comes meanwhile can take most of a refresh longer, a later one 2.4 ms
TURNING_OFF, OFF, WAKE = 0.055, 0.1, 0.0024  # s since the last frame, and s


class GuiApplicationExt:
  _mouse: "MouseState"
  _mouse_events: list
  _width: int
  _scale: float
  _scaled_width: int
  _target_fps: int
  _nav_stack: list
  _show_fps: bool
  _show_touches: bool
  _grid_size: int
  _dim_color: rl.Color

  def __init__(self):
    self._show_mouse_coords = SHOW_MOUSE_COORDS
    self._wake_on_touch = False
    self._frame_start = 0.0
    self._same_picture = SamePicture()
    self._skip_same = False
    self._skipped = False
    self._vblank = 0.0
    self._refresh_file = os.open(REFRESH_TIME, os.O_RDONLY) if TWO_BUFFERS and os.path.exists(REFRESH_TIME) else None
    self._rested_t = 0.0

  @staticmethod
  def sunnypilot_ui() -> bool:
    return SUNNYPILOT_UI

  def _draw_mouse_coordinates(self, font):
    mouse_pos = rl.get_mouse_position()
    coords_text = f"X:{int(mouse_pos.x)}, Y:{int(mouse_pos.y)}"

    green_color = rl.Color(0, 159, 47, 255)  # Match the green color of FPS counter

    # Calculate text width to position it at the right edge; estimate width based on text length
    # Each character is approximately 10-12 pixels wide at font size 20
    estimated_text_width = len(coords_text) * 11

    # Position text at the top right corner, 10px from the top
    screen_width = self._scaled_width if self._scale != 1.0 else self._width
    text_pos = rl.Vector2(screen_width - estimated_text_width - 10, 6)

    # Draw the text
    rl.draw_text_ex(font, coords_text, text_pos, 20, 0, green_color)

  def set_show_mouse_coords(self, show: bool):
    self._show_mouse_coords = show

  def set_target_fps(self, fps: int, wake_on_touch: bool = False) -> None:
    """Change the frame rate while running. A widget built after this animates at the new rate: its filters
    take their time step from target_fps when they are made.
    With wake_on_touch, a touch is drawn at once and not with the next frame that is due."""
    if fps == self._target_fps and wake_on_touch == self._wake_on_touch:
      return
    self._target_fps = fps
    self._wake_on_touch = wake_on_touch
    if not OFFSCREEN:
      # at the panel's rate the vblank paces the frames: a timer beside it drifts and drops some
      rl.set_target_fps(0 if COMMA_HARDWARE and (wake_on_touch or fps >= PANEL_FPS) else fps)

  def idle_fps(self, stock: int) -> int:
    """The rate for a menu that nobody touches: stock's while it stands still, and full from the frame after one that differs.
    Not for ever: what never stops moving would take more power than stock for as long as the screen is on."""
    if self._same_picture.unknown:  # the fps counter is on, say
      return stock
    now = time.monotonic()
    still_for = now - self._same_picture.changed_t
    if still_for >= RESTED_AFTER:
      self._rested_t = now
    return MENU_FPS if still_for < STILL_AFTER and now - self._rested_t < MOVING_FOR else stock

  def moving(self) -> None:
    """Something that isn't drawn, as the backlight, is changing with the frames."""
    self._same_picture.changed_t = time.monotonic()

  def skip_same_picture(self, skip: bool) -> None:
    """Whether frames that show the same as the last one are left out, from the next frame on."""
    self._skip_same = skip

  def clear_screen(self) -> None:
    """to black. The menus' own, faster one is not for the camera views or the comma four."""
    if self._skip_same:
      self._same_picture.clear()
    else:
      rl.clear_background(rl.BLACK)

  def warm_font(self, font: rl.Font) -> None:
    """Draw with a font before the first frame. Its first use takes 50 ms on a comma 3X: raylib goes through its whole
    picture of every character, and again for small sizes."""
    for size in (92, 50):
      rl.draw_text_ex(font, "0", rl.Vector2(0, 0), size, 0, rl.WHITE)

  def keep_background(self, name: str, x: float, draw: Callable[[], None]) -> None:
    """Before the first frame: a still background, from x to the right edge of the screen, for paste_background()."""
    rl.begin_drawing()  # never ended, as nothing is to be shown. on a Mac the pixels' scale is only set here
    rl.rl_push_matrix()
    rl.rl_scalef(self._scale, self._scale, 1.0)
    self._same_picture.keep(name, x / self._width, draw)
    rl.rl_pop_matrix()

  def paste_background(self, name: str) -> None:
    self._same_picture.paste(name)

  def part_done(self) -> None:
    """To call when what was drawn so far is a part of the screen that nothing else draws on: see SamePicture."""
    over = self._show_fps or self._show_touches or self._show_mouse_coords or self._grid_size or self._dim_color.a
    self._same_picture.part_done(alone=len(self._nav_stack) == 1 and not over)

  def _screen_off_wait(self, seconds: float) -> None:
    """until the next look at whether the screen is to come on. a touch turns it on at once, if it was the menus that went dark"""
    if not self._skip_same:
      time.sleep(seconds)
    elif not self._mouse_events:  # what they do is only seen to after this
      self._mouse.touched.wait(seconds)

  def _wait_for_touch(self) -> None:
    """The wait for the next frame, where the panel's vblank doesn't make it: after one that was left out, and in an idle
    menu, in place of raylib's wait, which nothing can cut short."""
    if not self._should_render:
      self._same_picture.forget()
    elif self._skipped and not OFFSCREEN:
      # as if it had waited for the vblank: in step with the last one that a frame did wait for
      period, now = 1 / self._target_fps, time.monotonic()
      self._mouse.touched.wait(period - (now - self._vblank) % period)
    elif COMMA_HARDWARE and self._wake_on_touch:
      self._mouse.touched.wait(max(0.0, self._frame_start + 1 / self._target_fps - time.monotonic()))
    self._mouse.touched.clear()  # before the events are read: one that comes after is not lost
    self._frame_start = time.monotonic() if self._should_render else 0.0  # the first picture once the screen is on is not waited for

  def _begin_frame(self) -> None:
    self._same_picture.set_enabled(self._skip_same)
    rl.begin_drawing()
    self._same_picture.start()

  def _end_frame(self) -> None:
    self._skipped = self._same_picture.finish()
    if not self._skipped:
      self._show_frame()

  def _last_refresh(self) -> float:
    """when it was. end_drawing() can return a little later, if the core was busy"""
    return int(os.pread(self._refresh_file, 64, 0).split(b"=")[1]) / 1e9

  def _show_frame(self) -> None:
    """rl.end_drawing(). A frame that came too late for the refresh is waited for, so that the next one doesn't tear it."""
    start = time.monotonic()
    rest = start - self._vblank
    rl.end_drawing()
    self._vblank = time.monotonic()
    if self._refresh_file is not None:
      in_time = self._last_refresh() - (start + ROTATION) >= IN_TIME + (WAKE if rest > OFF else 0)
      if not in_time or TURNING_OFF < rest <= OFF:
        time.sleep(1 / PANEL_FPS)

  def grayscale_texture(self, asset_path: str, width: int, height: int) -> rl.Texture:
    """texture(), in greyscale with its alpha kept: a control that is on but greyed out."""
    cache_key = f"grayscale:{asset_path}_{width}_{height}"
    if cache_key in self._textures:
      return self._textures[cache_key]

    from importlib.resources import as_file
    from openpilot.system.ui.lib.application import ASSETS_DIR
    with as_file(ASSETS_DIR.joinpath(asset_path)) as fspath:
      image = self._load_image_from_path(fspath.as_posix(), width, height)
    # raylib's ImageColorGrayscale weights, alpha kept
    assert image.format == rl.PixelFormat.PIXELFORMAT_UNCOMPRESSED_R8G8B8A8, f"{asset_path}: expected RGBA8"
    w, h = image.width, image.height
    rgba = np.frombuffer(image.to_bytes(w * h * 4), dtype=np.uint8).reshape(h, w, 4).copy()
    rgba[..., :3] = (rgba[..., :3] @ np.array([0.299, 0.587, 0.114]))[..., None].astype(np.uint8)
    texture = self._load_texture_from_image(image)
    rl.update_texture(texture, rgba)
    if self._scale != 1.0:
      texture.width, texture.height = width, height   # logical size, as texture() sets it

    self._textures[cache_key] = texture
    return texture
