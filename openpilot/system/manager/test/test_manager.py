#!/usr/bin/env python3

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openpilot.common.test import OpenpilotTestCase
from openpilot.common.params import Params
import openpilot.system.manager.manager as manager
from openpilot.system.manager.process_config import managed_processes, procs
from openpilot.common.hardware import HARDWARE
from openpilot.system.athena.registration import UNREGISTERED_DONGLE_ID

os.environ['FAKEUPLOAD'] = "1"


class TestManager(OpenpilotTestCase):
  def setup_method(self):
    HARDWARE.set_power_save(False)

    # ensure clean CarParams
    params = Params()
    params.clear_all()

  def teardown_method(self):
    manager.manager_cleanup()

  def test_duplicate_procs(self):
    assert len(procs) == len(managed_processes), "Duplicate process names"

  def test_set_params_with_default_value(self):
    params = Params()
    params.clear_all()

    os.environ['PREPAREONLY'] = '1'
    manager.main()
    for k in params.all_keys():
      default_value = params.get_default_value(k)
      if default_value is not None:
        assert params.get(k) == default_value
    assert params.get("OpenpilotEnabledToggle")
    assert params.get("RouteCount") == 0

  def _start(self, dongle_id: str, log_root: str) -> None:
    # stops at the first process start. LOG_ROOT keeps a real device's logs out of it
    Params().put("DongleId", dongle_id, block=True)
    os.environ["LOG_ROOT"] = log_root

    class Started(Exception):
      pass

    with mock.patch.object(manager, "ensure_running", side_effect=Started), self.assertRaises(Started):
      manager.manager_thread()

  def _files_left(self, dongle_id: str) -> set[str]:
    with tempfile.TemporaryDirectory() as root:
      seg = Path(root) / "00000001--0123456789--0"
      seg.mkdir()
      for f in ("rlog.zst", "rlog.lock", "qcamera.ts.lock"):
        (seg / f).touch()
      self._start(dongle_id, root)
      return set(os.listdir(seg))

  def test_stale_locks_cleared_when_unregistered(self):
    assert self._files_left(UNREGISTERED_DONGLE_ID) == {"rlog.zst"}

  def test_locks_left_to_uploader_when_registered(self):
    assert self._files_left("0123456789abcdef") == {"rlog.zst", "rlog.lock", "qcamera.ts.lock"}

  def test_unregistered_starts_without_log_root(self):
    with tempfile.TemporaryDirectory() as root:
      self._start(UNREGISTERED_DONGLE_ID, os.path.join(root, "missing"))


if __name__ == "__main__":
  unittest.main()
