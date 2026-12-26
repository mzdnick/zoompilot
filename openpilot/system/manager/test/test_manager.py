#!/usr/bin/env python3

import os
import unittest
from pathlib import Path
from unittest import mock

from openpilot.common.test import OpenpilotTestCase
from openpilot.common.params import Params
import openpilot.system.manager.manager as manager
from openpilot.system.manager.process_config import managed_processes, procs
from openpilot.common.hardware import HARDWARE
from openpilot.common.hardware.hw import Paths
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

  def test_stale_locks_cleared_before_procs_start(self):
    # an unregistered device never runs the uploader, so manager has to do it
    params = Params()
    params.put("DongleId", UNREGISTERED_DONGLE_ID, block=True)
    seg = Path(Paths.log_root()) / "00000001--0123456789--0"
    seg.mkdir(parents=True)
    for f in ("rlog.zst", "rlog.lock", "qcamera.ts.lock"):
      (seg / f).touch()

    class Started(Exception):
      pass

    def ensure_running(*args, **kwargs):
      assert os.listdir(seg) == ["rlog.zst"]
      assert "uploader" in kwargs["not_run"]
      raise Started

    with mock.patch.object(manager, "ensure_running", ensure_running), self.assertRaises(Started):
      manager.manager_thread()


if __name__ == "__main__":
  unittest.main()
