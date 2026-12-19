"""Test the update boundary without requiring a running Home Assistant."""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import AsyncMock, patch


class UpdateFailed(Exception):
    """Stand-in for Home Assistant's update exception."""


ha_coordinator = ModuleType("homeassistant.helpers.update_coordinator")
ha_coordinator.DataUpdateCoordinator = object
ha_coordinator.UpdateFailed = UpdateFailed
SPEC = importlib.util.spec_from_file_location(
    "istore_coordinator",
    Path(__file__).resolve().parents[1]
    / "custom_components/istore_heatpump/coordinator.py",
)
coordinator_module = importlib.util.module_from_spec(SPEC)
with patch.dict(sys.modules, {ha_coordinator.__name__: ha_coordinator}):
    SPEC.loader.exec_module(coordinator_module)


class CoordinatorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.coordinator = coordinator_module.iStoreCoordinator.__new__(
            coordinator_module.iStoreCoordinator,
        )
        self.coordinator.api = AsyncMock()

    async def test_success_preserves_device_mapping(self):
        data = {"device": {"WH.TopTemp": 55}}
        self.coordinator.api.get_measurements.return_value = {"data": data}
        self.assertIs(await self.coordinator._async_update_data(), data)

    async def test_invalid_data_is_update_failure_not_key_error(self):
        for response in (None, {}, {"code": 401}, {"data": None}, {"data": []}):
            with self.subTest(response=response):
                self.coordinator.api.get_measurements.return_value = response
                with self.assertRaisesRegex(UpdateFailed, "missing valid data"):
                    await self.coordinator._async_update_data()

    async def test_recovery_error_is_update_failure_with_original_cause(self):
        error = RuntimeError("login failed")
        self.coordinator.api.get_measurements.side_effect = error
        with self.assertRaisesRegex(UpdateFailed, "login failed") as raised:
            await self.coordinator._async_update_data()
        self.assertIs(raised.exception.__cause__, error)
