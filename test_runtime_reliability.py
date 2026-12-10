import ast
import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from telegram.error import NetworkError
from test_public_media_regression import PublicMediaTests

class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_retry(self):
        import bot
        get = AsyncMock(side_effect=[NetworkError("temporary"), SimpleNamespace(status="member")])
        self.assertTrue(await bot.subscribed(SimpleNamespace(bot=SimpleNamespace(get_chat_member=get)), 123))
        self.assertEqual(get.await_count, 2)
    async def test_missing_chat(self):
        import bot
        self.assertFalse(bot.permitted(SimpleNamespace(effective_chat=None, effective_user=None)))
    def test_syntax(self):
        ast.parse(Path("bot.py").read_text())


# Live diagnostics on this unmerged branch only; no user links or credentials.
class LivePublicSpotlightProbe(unittest.TestCase):
    def test_public_spotlight(self):
        import tempfile
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        from urllib.parse import urlsplit
        from downloader import media_links, download, diagnose_public_page
        from pathlib import Path
        urls = (
            "https://www.snapchat.com/@snapchat/spotlight/W7_EDlXWTBiXAEEniNoMPwAAYZm5nZXZrdnBtAZk7KC81AZk7KC2lAAAAAw",
            "https://www.snapchat.com/spotlight/W7_EDlXWTBiXAEEniNoMPwAAYZm5nZXZrdnBtAZk7KC81AZk7KC2lAAAAAw",
        )
        successes = 0
        for index, url in enumerate(urls, 1):
            print("Public test case", index, flush=True)
            try:
                with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as response:
                    print("HTTP", response.status, "official host", urlsplit(response.geturl()).hostname in ("snapchat.com", "www.snapchat.com"), flush=True)
            except HTTPError as exc:
                print("HTTP failure status", exc.code, flush=True)
                continue
            except Exception as exc:
                print("HTTP failure", type(exc).__name__, flush=True)
                continue
            try:
                diagnose_public_page(url)
                links = media_links(url)
                with tempfile.TemporaryDirectory() as tmp:
                    path = download(links[0], Path(tmp), 1)
                    print("Public download bytes", path.stat().st_size, flush=True)
                    successes += 1
            except Exception as exc:
                print("Extraction failed", type(exc).__name__, flush=True)
        self.assertGreater(successes, 0, "No verified public download")
