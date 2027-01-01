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

from openpilot.common.hardware import COMMA_HARDWARE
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

VBLANK_MARGIN = 0.25 / PANEL_FPS  # s. a frame that starts this early still makes the vblank it is for


class GuiApplicationExt:
  _mouse: "MouseState"
  _width: int
  _scale: float
  _scaled_width: int
  _target_fps: int

  def __init__(self):
    self._show_mouse_coords = SHOW_MOUSE_COORDS
    self._wake_on_touch = False
    self._frame_start = 0.0
    self._same_picture = SamePicture()
    self._skip_same = False
    self._skipped = False
    self._vblank = 0.0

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
      self._mouse.touched.wait(max(0.0, self._frame_start + 1 / self._target_fps - VBLANK_MARGIN - time.monotonic()))
    self._mouse.touched.clear()  # before the events are read: one that comes after is not lost
    self._frame_start = time.monotonic()

  def _begin_frame(self) -> None:
    self._same_picture.set_enabled(self._skip_same)
    rl.begin_drawing()
    self._same_picture.start()

  def _end_frame(self) -> None:
    self._skipped = self._same_picture.finish()
    if not self._skipped:
      rl.end_drawing()
      self._vblank = time.monotonic()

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
