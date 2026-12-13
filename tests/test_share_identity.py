import json
import unittest
from downloader import targeted_profile_video

GOOD = 'https://cf-st.sc-cdn.net/target.mp4'
OTHER = 'https://cf-st.sc-cdn.net/other.mp4'
SHARE = 'https://snapchat.com/t/example'
PROFILE = 'https://www.snapchat.com/@example'

def html(*nodes):
    return '<script type="application/ld+json">' + json.dumps(list(nodes)) + '</script>'

def video(url, media):
    return {'@type': 'VideoObject', 'url': url, 'contentUrl': media}

class ShareIdentityTests(unittest.TestCase):
    def test_exact_share_identity(self):
        page = html(video(SHARE, GOOD), video(PROFILE + '/other', OTHER))
        self.assertEqual(targeted_profile_video(page, PROFILE, SHARE), [GOOD])

    def test_no_guess_on_profile(self):
        self.assertEqual(targeted_profile_video(html(video(PROFILE, GOOD)), PROFILE, SHARE), [])

    def test_query_selector(self):
        page = html({'@type': 'VideoObject', 'identifier': 'abc', 'contentUrl': GOOD})
        self.assertEqual(targeted_profile_video(page, PROFILE + '?snapId=abc', SHARE), [GOOD])

    def test_conflicting_matches(self):
        self.assertEqual(targeted_profile_video(html(video(SHARE, GOOD), video(SHARE, OTHER)), PROFILE, SHARE), [])

    def test_untrusted_media(self):
        self.assertEqual(targeted_profile_video(html(video(SHARE, 'https://evil.example/a.mp4')), PROFILE, SHARE), [])

    def test_tracking_query_not_identity(self):
        page = html(video(PROFILE + '?snapId=abc', GOOD))
        self.assertEqual(targeted_profile_video(page, PROFILE + '?snapId=abc&utm_source=share', SHARE), [GOOD])
