import unittest
from unittest.mock import Mock, patch

from teraboxDL import terabox_dl


class TeraBoxProxyMetadataTests(unittest.TestCase):
    def _metadata_from(self, proxy_response, provider_url="https://provider.test"):
        response = Mock(status_code=200)
        response.json.return_value = proxy_response

        with (
            patch.object(terabox_dl, "PROXY_URL", "https://proxy.test"),
            patch.object(terabox_dl, "THIRD_PARTY_TERABOXDL_URL", provider_url),
            patch.object(terabox_dl.random, "uniform", return_value=0),
            patch.object(terabox_dl.time, "sleep"),
            patch.object(terabox_dl.requests, "post", return_value=response) as post,
        ):
            result = terabox_dl._get_video_metadata("https://terabox.com/s/1example")
            self.proxy_payload = post.call_args.kwargs["json"]
            return result

    def test_accepts_direct_provider_response(self):
        payload = {"errno": 0, "list": [{"server_filename": "video.mp4"}]}

        self.assertEqual(self._metadata_from(payload), payload)
        self.assertEqual(self.proxy_payload["base_url"], "https://provider.test")
        self.assertIs(self.proxy_payload["retry_safe"], True)
        self.assertEqual(
            self.proxy_payload["verification"]["trigger"],
            {
                "status_code": 403,
                "field": "code",
                "equals": "CHALLENGE_REQUIRED",
            },
        )
        self.assertEqual(
            self.proxy_payload["verification"]["site_key"],
            terabox_dl.TERABOXDL_TURNSTILE_SITE_KEY,
        )
        self.assertEqual(self.proxy_payload["verification"]["blocked_urls"], [
            "*://*.doubleclick.net/*",
            "*://*.googlesyndication.com/*",
            "*://*.googleadservices.com/*",
            "*://*.adtrafficquality.google/*",
            "*://fundingchoicesmessages.google.com/*",
        ])

    def test_normalizes_www_provider_to_avoid_post_redirect(self):
        payload = {"errno": 0, "list": []}
        for provider_url in ("https://www.teraboxdl.site", "https://www.teraboxdl.site/"):
            with self.subTest(provider_url=provider_url):
                self.assertEqual(self._metadata_from(payload, provider_url), payload)
                self.assertEqual(self.proxy_payload["base_url"], "https://teraboxdl.site/")

    def test_does_not_override_solver_outbound_proxy_configuration(self):
        payload = {"errno": 0, "list": []}
        for _ in range(2):
            self._metadata_from(payload)
            self.assertNotIn("proxy", self.proxy_payload)

    def test_preserves_canonical_provider_url(self):
        payload = {"errno": 0, "list": []}
        self.assertEqual(self._metadata_from(payload, "https://teraboxdl.site/"), payload)
        self.assertEqual(self.proxy_payload["base_url"], "https://teraboxdl.site/")

    def test_accepts_legacy_nested_provider_response(self):
        payload = {"errno": 0, "list": [{"server_filename": "video.mp4"}]}
        proxy_response = {
            "time_taken": 1.2,
            "target_url_response": {"body": payload},
        }

        self.assertEqual(self._metadata_from(proxy_response), payload)

    def test_reports_proxy_failure_instead_of_stale_target_error(self):
        proxy_response = {
            "status": "error",
            "message": "Browser verification failed; see service logs for details.",
            "time_taken": "21 sec",
            "target_url_response": {
                "status_code": 403,
                "body": {"error": "Verification required", "code": "CHALLENGE_REQUIRED"},
            },
        }

        with self.assertRaisesRegex(RuntimeError, "Metadata proxy failed: Browser verification failed") as raised:
            self._metadata_from(proxy_response)
        self.assertNotIn("Verification required", str(raised.exception))

    def test_proxy_failure_without_message_has_a_useful_fallback(self):
        with self.assertRaisesRegex(RuntimeError, "The proxy could not complete the request"):
            self._metadata_from({"status": "error", "message": None})

    def test_successful_proxy_envelope_still_returns_metadata(self):
        payload = {"errno": 0, "list": [{"server_filename": "video.mp4"}]}
        self.assertEqual(self._metadata_from({
            "status": "ok", "message": "OK",
            "target_url_response": {"status_code": 200, "body": payload},
        }), payload)

    def test_reports_provider_errno(self):
        with patch.object(terabox_dl, "_get_video_metadata", return_value={"errno": 2, "errmsg": "invalid link"}):
            with self.assertRaisesRegex(Exception, r"errno=2.*invalid link"):
                terabox_dl.get_video_info("https://terabox.com/s/1example", is_hd=False)

    def test_reports_proxy_error_message(self):
        with patch.object(
            terabox_dl,
            "_get_video_metadata",
            return_value={"success": False, "error": "Verification required"},
        ):
            with self.assertRaisesRegex(Exception, "Verification required"):
                terabox_dl.get_video_info("https://terabox.com/s/1example", is_hd=False)


if __name__ == "__main__":
    unittest.main()
