"""Regression tests runnable with python -m unittest discover -s tests."""

import asyncio
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, MagicMock, patch


# Load the client without importing Home Assistant's integration entry point.
SPEC = importlib.util.spec_from_file_location(
    "istore_api",
    Path(__file__).resolve().parents[1]
    / "custom_components/istore_heatpump/api.py",
)
api_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(api_module)


class ApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = api_module.iStoreApi(
            "username", "password", "old-token", "site", "device", None,
        )
        self.data = {"code": 10000, "data": {"device": {"WH.TopTemp": 55}}}
        self.auth = AsyncMock(return_value={
            "access_token": "new-token",
            "parent_id": "site",
            "mdm_id": "device",
        })
        self.auth_patch = patch.object(api_module, "authenticate", self.auth)
        self.auth_patch.start()
        self.addCleanup(self.auth_patch.stop)
        self.requests = []

    def session(self, responses):
        session = MagicMock()
        session.__aenter__.return_value = session

        def post(url, **kwargs):
            self.requests.append((url, {**kwargs, "headers": dict(kwargs["headers"])}))
            status, body = responses.pop(0)
            response = MagicMock()
            response.status = status
            response.json = AsyncMock(return_value=body)
            if isinstance(body, Exception):
                response.json.side_effect = body
            response.__aenter__.return_value = response
            return response

        session.post.side_effect = post
        return patch.object(api_module.aiohttp, "ClientSession", return_value=session)

    async def test_success_does_not_reauthenticate(self):
        with self.session([(200, self.data)]):
            self.assertEqual(await self.api.get_measurements(), self.data)
        self.auth.assert_not_awaited()
        self.assertEqual(len(self.requests), 1)

    async def test_expired_session_retries_with_new_token(self):
        failures = [
            (401, ValueError("non-JSON unauthorized response")),
            (403, ValueError("non-JSON forbidden response")),
            (200, {"code": 401, "message": "Unauthorized"}),
            (200, {"code": "403", "message": "Forbidden"}),
            (200, {"code": 99999, "msg": "Session expired"}),
            (200, {"code": 10000}),
            (200, {"code": 10000, "data": None}),
            (200, []),
        ]
        for failure in failures:
            with self.subTest(failure=failure):
                self.api.access_token = "old-token"
                self.auth.reset_mock()
                self.requests.clear()
                with self.session([failure, (200, self.data)]):
                    self.assertEqual(await self.api.get_measurements(), self.data)
                self.auth.assert_awaited_once_with("username", "password")
                self.assertEqual(len(self.requests), 2)
                self.assertEqual(
                    [request[1]["headers"]["Authorization"] for request in self.requests],
                    ["Bearer old-token", "Bearer new-token"],
                )
                self.assertEqual(
                    self.requests[0][1]["data"], self.requests[1][1]["data"],
                )

    async def test_failed_retry_is_bounded_and_next_poll_can_recover(self):
        expired = {"code": 99999, "message": "Expired"}
        with self.session([(200, expired), (200, expired)]):
            with self.assertRaisesRegex(api_module.iStoreApiError, "code=99999"):
                await self.api.get_measurements()
        self.auth.assert_awaited_once()
        self.assertEqual(len(self.requests), 2)
        with self.session([(200, self.data)]):
            self.assertEqual(await self.api.get_measurements(), self.data)

    async def test_missing_data_after_retry_is_explicit_failure(self):
        with self.session([(200, {}), (200, {})]):
            with self.assertRaisesRegex(api_module.iStoreApiError, "missing valid data"):
                await self.api.get_measurements()
        self.auth.assert_awaited_once()

    async def test_failed_login_preserves_credentials_and_next_poll_recovers(self):
        self.auth.side_effect = RuntimeError("login failed")
        with self.session([(401, None)]):
            with self.assertRaisesRegex(RuntimeError, "login failed"):
                await self.api.get_measurements()
        self.assertEqual(self.api.access_token, "old-token")
        self.auth.side_effect = None
        with self.session([(401, None), (200, self.data)]):
            self.assertEqual(await self.api.get_measurements(), self.data)

    async def test_server_error_does_not_trigger_login(self):
        with self.session([(503, {"message": "Unavailable"})]):
            with self.assertRaisesRegex(api_module.iStoreApiError, "503"):
                await self.api.get_measurements()
        self.auth.assert_not_awaited()

    async def test_control_auth_failure_retries_json_payload(self):
        success = {"code": 0}
        with self.session([(200, {"code": 401}), (200, success)]):
            self.assertEqual(await self.api.set_points({"WH.OnOff": 1}), success)
        self.auth.assert_awaited_once()
        self.assertEqual(self.requests[0][1]["json"], self.requests[1][1]["json"])
        self.assertEqual(
            self.requests[1][1]["headers"]["Authorization"], "Bearer new-token",
        )

    async def test_control_without_data_is_not_replayed(self):
        with self.session([(200, {"code": 0})]):
            self.assertEqual(await self.api.set_points({"WH.OnOff": 1}), {"code": 0})
        self.auth.assert_not_awaited()
        with self.session([(200, {"code": 99999, "message": "Device offline"})]):
            with self.assertRaisesRegex(api_module.iStoreApiError, "Device offline"):
                await self.api.set_points({"WH.OnOff": 1})
        self.auth.assert_not_awaited()

    async def test_concurrent_expired_requests_share_login(self):
        async def login(username, password):
            await asyncio.sleep(0)
            return {
                "access_token": "new-token",
                "parent_id": "site",
                "mdm_id": "device",
            }

        self.auth.side_effect = login
        with self.session([(401, None), (401, None), (200, self.data), (200, self.data)]):
            results = await asyncio.gather(
                self.api.get_measurements(), self.api.get_measurements(),
            )
        self.assertEqual(results, [self.data, self.data])
        self.auth.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
