import unittest

from telegram_logic.helpers import (
    extract_all_surls,
    extract_all_terabox_url,
    extract_all_terabox_url_exp,
    extract_surl,
    extract_surl_exp,
)


class TeraBoxWrapperLinkTests(unittest.TestCase):
    wrapper = "https://terasboxlink.com/al/1JyDDndXfbkq9ZYxpaaeuag"
    official = "https://www.terabox.com/s/1JyDDndXfbkq9ZYxpaaeuag"
    surl = "JyDDndXfbkq9ZYxpaaeuag"

    def test_experimental_modes_receive_official_url(self):
        self.assertEqual(extract_all_terabox_url_exp(self.wrapper), [self.official])
        self.assertEqual(extract_surl_exp(self.wrapper), self.surl)

    def test_standard_mode_accepts_wrapper(self):
        self.assertEqual(extract_all_terabox_url(self.wrapper), [self.official])
        self.assertEqual(extract_all_surls(self.wrapper), [self.surl])
        self.assertEqual(extract_surl(self.wrapper), self.surl)

    def test_extracts_wrapper_from_message_and_deduplicates_official_url(self):
        text = f"Download {self.wrapper}\n{self.official}\n{self.wrapper}"
        self.assertEqual(extract_all_terabox_url_exp(text), [self.official])
        self.assertEqual(extract_all_terabox_url(text), [self.official])
        self.assertEqual(extract_all_surls(text), [self.surl])

    def test_accepts_www_and_uppercase_domain(self):
        url = "https://www.TERASBOXLINK.COM/al/1JyDDndXfbkq9ZYxpaaeuag?utm_source=test"
        self.assertEqual(extract_all_terabox_url_exp(url), [self.official])

    def test_keeps_full_share_id_when_it_starts_with_two_ones(self):
        url = "https://terasboxlink.com/al/11example_ID"
        self.assertEqual(extract_all_terabox_url_exp(url), ["https://www.terabox.com/s/11example_ID"])
        self.assertEqual(extract_surl_exp(url), "1example_ID")

    def test_existing_mirror_urls_are_unchanged(self):
        url = "https://1024terabox.com/s/1example"
        self.assertEqual(extract_all_terabox_url_exp(url), [url])
        self.assertEqual(extract_all_terabox_url(url), [url])

    def test_does_not_accept_similar_domains_or_unrelated_paths(self):
        for url in (
            "https://terasboxlink.com.evil.example/al/1example",
            "https://notterasboxlink.com/al/1example",
            "https://terasboxlink.com/other/1example",
        ):
            with self.subTest(url=url):
                self.assertEqual(extract_all_terabox_url_exp(url), [])
                self.assertEqual(extract_all_surls(url), [])


if __name__ == "__main__":
    unittest.main()
