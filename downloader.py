"""Experimental extractor for public Snapchat web-page JSON. No login bypass."""
import json
import logging
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit, urljoin
import urllib.request
import urllib.error
from contextlib import contextmanager

PAGE_HOSTS = {'snapchat.com', 'www.snapchat.com', 't.snapchat.com'}
MEDIA_ROOTS = ('snapchat.com', 'sc-cdn.net', 'snap.com', 'snapkit.com')
MAX_BYTES = 45 * 1024 * 1024

class DownloadError(Exception):
    pass

def validate_url(url, media=False):
    p = urlsplit(url)
    host = (p.hostname or '').lower()
    allowed = any(host == root or host.endswith('.' + root) for root in MEDIA_ROOTS) if media else (host == 'snapchat.com' or host.endswith('.snapchat.com'))
    if p.scheme != 'https' or not allowed or p.username or p.password or p.port not in (None, 443):
        if media:
            raise DownloadError('رابط الوسائط يستخدم نطاقًا غير مدعوم: ' + (host or 'غير معروف'))
        if p.scheme in ('snapchat', 'snap'):
            raise DownloadError('الرابط يحوّل إلى تطبيق سناب. افتح القصة في المتصفح وانسخ رابط صفحة القصة العامة.')
        raise DownloadError('تحويل الرابط إلى نطاق غير مدعوم: ' + (host or 'غير معروف'))
    return url

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

class Response:
    def __init__(self, response):
        self.response = response
        self.headers = response.headers
        self.url = response.geturl()
    def iter_content(self, size):
        while chunk := self.response.read(size):
            yield chunk

@contextmanager
def get(url, media=False):
    opener = urllib.request.build_opener(NoRedirect())
    for _ in range(6):
        validate_url(url, media)
        request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        try:
            response = opener.open(request, timeout=30)
        except urllib.error.HTTPError as exc:
            if exc.code not in (301, 302, 303, 307, 308):
                exc.close()
                raise DownloadError('تعذر الوصول إلى الرابط العام.') from None
            location = exc.headers.get('Location')
            exc.close()
            if not location:
                raise DownloadError('تعذر فتح الرابط.')
            url = urljoin(url, location)
            continue
        try:
            yield Response(response)
        finally:
            response.close()
        return
    raise DownloadError('عدد تحويلات الرابط كبير.')

class Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.parts = []
        self.documents = []
        self.video_meta = []
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'meta' and (a.get('property') or '').lower() in ('og:video', 'og:video:url', 'og:video:secure_url'):
            if a.get('content'):
                self.video_meta.append(a['content'])
        if tag == 'script' and (a.get('id') == '__NEXT_DATA__' or a.get('type') == 'application/json'):
            self.active = True
            self.parts = []
    def handle_data(self, data):
        if self.active:
            self.parts.append(data)
    def handle_endtag(self, tag):
        if tag == 'script' and self.active:
            try:
                self.documents.append(json.loads(''.join(self.parts)))
            except ValueError:
                pass
            self.active = False

def extract_media(html, spotlight_id=None):
    parser = Scripts()
    parser.feed(html)
    found = []
    def add(candidate):
        if isinstance(candidate, dict):
            candidate = candidate.get('value')
        if isinstance(candidate, str):
            try:
                validate_url(candidate, media=True)
                if candidate not in found:
                    found.append(candidate)
            except (ValueError, DownloadError):
                pass

    if spotlight_id:
        # The feed may include other users' videos; match the requested story ID.
        for document in parser.documents:
            if not isinstance(document, dict):
                continue
            props = document.get('props') or {}
            page = props.get('pageProps') or {}
            feed = page.get('spotlightFeed') or {}
            for item in feed.get('spotlightStories') or []:
                if not isinstance(item, dict):
                    continue
                story = item.get('story') or {}
                sid = story.get('storyId')
                if isinstance(sid, dict):
                    sid = sid.get('value')
                if sid != spotlight_id:
                    continue
                metadata = item.get('metadata') or {}
                video = metadata.get('videoMetadata') or {}
                add(video.get('contentUrl'))
                for snap in story.get('snapList') or []:
                    if isinstance(snap, dict):
                        add(snap.get('mediaUrl'))
                        urls = snap.get('snapUrls') or {}
                        if isinstance(urls, dict):
                            add(urls.get('mediaUrl'))
        return found

    def visit(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key.lower() in ('mediaurl', 'videourl', 'imageurl'):
                    # Public story metadata may wrap a URL in a protobuf-style value.
                    candidate = value.get('value') if isinstance(value, dict) else value
                    if isinstance(candidate, str):
                        try:
                            validate_url(candidate, media=True)
                            if candidate not in found:
                                found.append(candidate)
                        except (ValueError, DownloadError):
                            pass
                else:
                    visit(value)
        elif isinstance(node, list):
            for child in node:
                visit(child)
    for document in parser.documents:
        visit(document)
    # Only use explicitly advertised public video metadata as a fallback.
    # Do not treat preview images as downloadable stories.
    if not found:
        for url in parser.video_meta:
            try:
                validate_url(url, media=True)
                if url not in found:
                    found.append(url)
            except (ValueError, DownloadError):
                pass
    return found

def media_links(url):
    with get(url) as r:
        chunks, size = [], 0
        for chunk in r.iter_content(65536):
            size += len(chunk)
            if size > 8 * 1024 * 1024:
                raise DownloadError('صفحة الرابط أكبر من الحد المسموح.')
            chunks.append(chunk)
        final_path = urlsplit(r.url).path
    match = re.search(r'/spotlight/([A-Za-z0-9_-]+)(?:/|$)', final_path)
    links = extract_media(b''.join(chunks).decode('utf-8', errors='replace'), match.group(1) if match else None)
    # Log only route category and counts, not share codes or signed media URLs.
    route = 'spotlight' if match else ('share' if final_path.startswith('/t/') else 'other')
    logging.log(logging.INFO if links else logging.WARNING, 'Snapchat extraction route=%s page_bytes=%d media_count=%d', route, size, len(links))
    if not links:
        if route == 'share':
            raise DownloadError('رابط المشاركة لم يعرض وسائط عامة على الويب. افتحه في المتصفح وانسخ رابط القصة أو Spotlight الكامل.')
        raise DownloadError('لم تعرض صفحة سناب وسائط عامة قابلة للتحميل. جرّب مقطعًا عامًا آخر.')
    return links[:20]

def download(url, directory, index):
    with get(url, media=True) as r:
        mime = r.headers.get('Content-Type', '').split(';')[0].lower()
        extensions = {'video/mp4': '.mp4', 'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp'}
        if mime not in extensions:
            raise DownloadError('صيغة الوسائط غير مدعومة أو تتطلب معالجة إضافية.')
        path = directory / (str(index) + extensions[mime])
        size = 0
        with path.open('wb') as f:
            for chunk in r.iter_content(65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise DownloadError('حجم هذا المقطع يتجاوز حد البوت: 45 ميجابايت.')
                f.write(chunk)
        if not size:
            raise DownloadError('ملف الوسائط فارغ.')
        return path
