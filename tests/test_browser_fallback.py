import unittest
from unittest.mock import patch
from contextlib import contextmanager
from downloader import media_links, public_player_links

class BrowserFallbackTests(unittest.TestCase):
    def test_player_rejects_untrusted_source(self):
        self.assertEqual(public_player_links('<video src="https://evil.example/a.mp4"></video>', 'https://snapchat.com/story/a'), [])

    def test_player_rejects_multiple_videos(self):
        html = '<video src="https://sc-cdn.net/a.mp4"></video><video src="https://sc-cdn.net/b.mp4"></video>'
        self.assertEqual(public_player_links(html, 'https://snapchat.com/story/a'), [])

    def test_fallback_called_after_static_failure(self):
        class Response:
            url = 'https://snapchat.com/story/a'
            def iter_content(self, size):
                yield b'<html></html>'
        @contextmanager
        def fake_get(url):
            yield Response()
        with patch('downloader.get', fake_get), patch('downloader.browser_media_links', return_value=['https://sc-cdn.net/a.mp4']) as browser:
            self.assertEqual(media_links('https://snapchat.com/t/a'), ['https://sc-cdn.net/a.mp4'])
            browser.assert_called_once_with('https://snapchat.com/t/a')
