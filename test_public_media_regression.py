import json
import unittest
from downloader import extract_media

def page(data):
    return '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(data) + '</script>'

class PublicMediaTests(unittest.TestCase):
    def test_plain_url(self):
        url = "https://cdn.sc-cdn.net/video.mp4"
        self.assertEqual(extract_media(page({"mediaUrl": url})), [url])

    def test_wrapped_url(self):
        url = "https://cdn.sc-cdn.net/video.mp4"
        self.assertEqual(extract_media(page({"story": {"snapList": [{"snapUrls": {"mediaUrl": {"value": url}}}]}})), [url])

    def test_duplicate(self):
        url = "https://cdn.sc-cdn.net/video.mp4"
        self.assertEqual(extract_media(page({"mediaUrl": url, "videoUrl": {"value": url}})), [url])

    def test_foreign_host_rejected(self):
        self.assertEqual(extract_media(page({"mediaUrl": {"value": "https://evil.example/video.mp4"}})), [])

    def test_meta_fallback(self):
        url = "https://cdn.sc-cdn.net/video.mp4"
        self.assertEqual(extract_media(f'<meta property="og:video:secure_url" content="{url}">'), [url])

    def test_preview_not_media(self):
        self.assertEqual(extract_media('<meta property="og:image" content="https://cdn.sc-cdn.net/preview.jpg"><meta property>'), [])

    def test_spotlight_selects_requested_story(self):
        target = "https://cdn.sc-cdn.net/target.mp4"
        other = "https://cdn.sc-cdn.net/other.mp4"
        items = [
            {"story": {"storyId": {"value": "other"}}, "metadata": {"videoMetadata": {"contentUrl": other}}},
            {"story": {"storyId": {"value": "target"}}, "metadata": {"videoMetadata": {"contentUrl": target}}},
        ]
        html = page({"props": {"pageProps": {"spotlightFeed": {"spotlightStories": items}}}})
        self.assertEqual(extract_media(html, "target"), [target])
        self.assertEqual(extract_media(html, "missing"), [])

    def test_spotlight_rejects_foreign_content_url(self):
        item = {"story": {"storyId": {"value": "target"}}, "metadata": {"videoMetadata": {"contentUrl": "https://evil.example/clip.mp4"}}}
        html = page({"props": {"pageProps": {"spotlightFeed": {"spotlightStories": [item]}}}})
        self.assertEqual(extract_media(html, "target"), [])

    def test_flight_spotlight_exact_match(self):
        target = "https://cdn.sc-cdn.net/target.mp4"
        items = [{"story": {"storyId": {"value": "other"}}, "metadata": {"videoMetadata": {"contentUrl": "https://cdn.sc-cdn.net/other.mp4"}}}, {"story": {"storyId": {"value": "target"}}, "metadata": {"videoMetadata": {"contentUrl": target}}}]
        record = "a:" + json.dumps({"items": items}) + "\n"
        html = "".join("<script>self.__next_f.push(" + json.dumps([1, chunk]) + ")</script>" for chunk in (record[:41], record[41:]))
        self.assertEqual(extract_media(html, "target"), [target])
        self.assertEqual(extract_media(html, "missing"), [])

    def test_flight_public_story(self):
        url = "https://cdn.sc-cdn.net/story.mp4"
        record = "b:" + json.dumps({"story": {"snapList": [{"snapUrls": {"mediaUrl": {"value": url}}}]}}) + "\n"
        html = "<script>self.__next_f.push(" + json.dumps([1, record]) + ")</script>"
        self.assertEqual(extract_media(html), [url])

    def test_flight_unrelated_video_ignored(self):
        record = "b:" + json.dumps({"contentUrl": "https://cdn.sc-cdn.net/other.mp4"}) + "\n"
        html = "<script>self.__next_f.push(" + json.dumps([1, record]) + ")</script>"
        self.assertEqual(extract_media(html, "target"), [])

    def test_public_probe_redacts_page_data(self):
        from contextlib import contextmanager
        from unittest.mock import patch
        from downloader import diagnose_public_page
        secret = "private-test-marker"
        class FakeResponse:
            url = "https://www.snapchat.com/spotlight/" + secret
            headers = {"Content-Type": "text/html; charset=utf-8"}
            def iter_content(self, size):
                yield page({"storyId": secret, "videoMetadata": {"contentUrl": "https://cdn.sc-cdn.net/" + secret}}).encode()
        @contextmanager
        def fake_get(url):
            yield FakeResponse()
        with patch("downloader.get", fake_get), self.assertLogs(level="WARNING") as log:
            diagnose_public_page("https://snapchat.com/t/" + secret)
        output = " ".join(log.output)
        self.assertIn("route=spotlight", output)
        self.assertIn("videoMetadata", output)
        self.assertNotIn(secret, output)

    def test_flight_playback_props_match_only_target(self):
        target = "https://cdn.sc-cdn.net/target.mp4"
        items = [{"playback": {"kind": "spotlight", "video": {"id": "other", "videoUrl": "https://cdn.sc-cdn.net/other.mp4"}}}, {"playback": {"kind": "spotlight", "video": {"id": "target", "videoUrl": target}}}]
        # Mixed Flight component prefix is deliberately not valid line JSON.
        stream = "a:component:" + json.dumps(items) + "\n"
        html = "<script>self.__next_f.push(" + json.dumps([1, stream]) + ")</script>"
        self.assertEqual(extract_media(html, "target"), [target])
        self.assertEqual(extract_media(html, "missing"), [])

if __name__ == "__main__":
    unittest.main()
