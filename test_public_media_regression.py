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

if __name__ == "__main__":
    unittest.main()
