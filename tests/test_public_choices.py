import unittest
import json
from downloader import profile_choices, PublicChoices

class PublicChoicesTests(unittest.TestCase):
    def test_choices(self):
        a = 'https://sc-cdn.net/a.mp4'
        b = 'https://sc-cdn.net/b.mp4'
        nodes = [{'@type':'VideoObject','contentUrl':u} for u in [a,a,b,'https://evil.example/a.mp4']]
        page = '<script type="application/ld+json">'+json.dumps(nodes)+'</script>'
        self.assertEqual(profile_choices(page), [a,b])
    def test_no_arbitrary_media(self):
        self.assertEqual(profile_choices('<script type="application/json">{"contentUrl":"https://sc-cdn.net/a.mp4"}</script>'), [])
    def test_choice_exception(self):
        self.assertEqual(PublicChoices(['a']).choices, ['a'])

    def test_identified_flight_video_record(self):
        nodes = [{'id':'public-video','videoUrl':{'value':'https://sc-cdn.net/a.mp4'}}, {'videoUrl':'https://sc-cdn.net/b.mp4'}]
        page = '<script type="application/json">'+json.dumps(nodes)+'</script>'
        self.assertEqual(profile_choices(page), ['https://sc-cdn.net/a.mp4'])
