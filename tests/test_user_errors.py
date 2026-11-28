import unittest

from telegram_logic.helpers import format_user_error


class UserErrorMessageTests(unittest.TestCase):
    def test_wrapped_timeout_does_not_expose_connection_details_or_repeat_prefix(self):
        error = Exception(
            "Download failed: Download failed: HTTPSConnectionPool("
            "host='api.teraboxdl.site', port=443): Read timed out. (read timeout=30)"
        )

        self.assertEqual(
            format_user_error(error),
            "Download failed. The request timed out. Please try again.",
        )

    def test_generic_errors_never_expose_raw_details(self):
        for details in (
            "HTTPSConnectionPool(host='private.example', port=443): connection reset",
            "403 Forbidden: https://private.example/video?token=secret",
            "FileNotFoundError: /app/config/secrets.json",
            "Proxy error from 10.0.0.1:8080",
            '<html><body>Internal Server Error: password=secret</body></html>',
        ):
            with self.subTest(details=details):
                self.assertEqual(
                    format_user_error(Exception(details)),
                    "Download failed. Please try again later.",
                )

    def test_metadata_error_uses_safe_stage_description(self):
        self.assertEqual(
            format_user_error(Exception("failed https://private.example"), "metadata"),
            "Could not retrieve video information. Please try again later.",
        )

    def test_upload_error_uses_safe_stage_description(self):
        self.assertEqual(
            format_user_error(Exception("failed 10.0.0.1:443"), "upload"),
            "Upload failed. Please try again later.",
        )

    def test_empty_builtin_timeout_is_recognized(self):
        self.assertEqual(
            format_user_error(TimeoutError(), "upload"),
            "Upload failed. The request timed out. Please try again.",
        )

    def test_unknown_stage_is_not_reflected_in_reply(self):
        self.assertEqual(
            format_user_error(Exception("internal error"), "private.example:443"),
            "Request failed. Please try again later.",
        )


if __name__ == "__main__":
    unittest.main()
