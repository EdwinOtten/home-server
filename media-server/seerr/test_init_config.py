import importlib.util
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    "seerr_init_config", Path(__file__).with_name("init-config.py")
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class ConfigureJellyfinTests(TestCase):
    @patch.dict("os.environ", {"JELLYFIN_API_KEY": "jellyfin-test-key"})
    @patch.object(MODULE, "request")
    def test_configures_jellyfin_external_url(self, request):
        MODULE.configure_jellyfin({"X-Api-Key": "test-key"})

        payload = request.call_args_list[0].kwargs["payload"]
        self.assertEqual(payload["externalUrl"], "http://192.168.1.25:8096")

    @patch.dict("os.environ", {"JELLYFIN_API_KEY": "jellyfin-test-key"})
    @patch.object(MODULE.time, "sleep")
    @patch.object(MODULE, "request")
    def test_retries_temporary_invalid_url_response(self, request, sleep):
        request.side_effect = [
            MODULE.HttpRequestError(
                "POST", "/api/v1/settings/jellyfin", 502, '{"message":"INVALID_URL"}'
            ),
            {},
            {},
            [],
        ]
        headers = {"X-Api-Key": "test-key"}

        MODULE.configure_jellyfin(headers)

        self.assertEqual(request.call_count, 4)
        sleep.assert_called_once_with(5)

    @patch.dict("os.environ", {"JELLYFIN_API_KEY": "jellyfin-test-key"})
    @patch.object(MODULE.time, "sleep")
    @patch.object(MODULE, "request")
    def test_retries_unauthorized_invalid_url_response(self, request, sleep):
        request.side_effect = [
            MODULE.HttpRequestError(
                "POST", "/api/v1/settings/jellyfin", 401, '{"message":"INVALID_URL"}'
            ),
            {},
            {},
            [],
        ]

        MODULE.configure_jellyfin({"X-Api-Key": "test-key"})

        self.assertEqual(request.call_count, 4)
        sleep.assert_called_once_with(5)

    @patch.dict("os.environ", {"JELLYFIN_API_KEY": "jellyfin-test-key"})
    @patch.object(MODULE.time, "sleep")
    @patch.object(MODULE, "request")
    def test_does_not_retry_other_http_errors(self, request, sleep):
        request.side_effect = MODULE.HttpRequestError(
            "POST", "/api/v1/settings/jellyfin", 502, '{"message":"CONNECTION_ERROR"}'
        )

        with self.assertRaises(MODULE.HttpRequestError):
            MODULE.configure_jellyfin({"X-Api-Key": "test-key"})

        request.assert_called_once()
        sleep.assert_not_called()


class DefaultPermissionsTests(TestCase):
    @patch.object(MODULE, "request")
    def test_enables_non_4k_requests_and_auto_approval(self, request):
        request.return_value = {"defaultPermissions": 0}
        headers = {"X-Api-Key": "test-key"}

        MODULE.configure_default_permissions(headers)

        request.assert_any_call("GET", "/api/v1/settings/main", headers=headers, expected=(200,))
        request.assert_any_call(
            "POST",
            "/api/v1/settings/main",
            payload={"defaultPermissions": 160},
            headers=headers,
            expected=(200,),
        )

    @patch.object(MODULE, "request")
    def test_preserves_existing_default_permissions(self, request):
        request.return_value = {"defaultPermissions": 160}

        MODULE.configure_default_permissions({"X-Api-Key": "test-key"})

        request.assert_called_once_with(
            "GET", "/api/v1/settings/main", headers={"X-Api-Key": "test-key"}, expected=(200,)
        )


if __name__ == "__main__":
    import unittest

    unittest.main()
