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

class PublicChoices(DownloadError):
    def __init__(self, choices):
        super().__init__('اختر المقطع العام المطلوب من القائمة.')
        self.choices = choices

def profile_choices(html):
    parser = Scripts()
    parser.feed(html)
    stack = list(reversed(parser.documents + list(parser.flight_documents())))
    found = []
    def add(url):
        if isinstance(url, dict):
            url = url.get('value')
        if isinstance(url, str):
            try:
                validate_url(url, media=True)
                if url not in found and len(found) < 10:
                    found.append(url)
            except (ValueError, DownloadError):
                pass
    while stack and len(found) < 10:
        node = stack.pop()
        if isinstance(node, dict):
            if node.get('@type') == 'VideoObject':
                add(node.get('contentUrl'))
            if node.get('id') or node.get('storyId') or node.get('snapId'):
                for field in ('videoUrl', 'playbackUrl', 'videoSrc'):
                    add(node.get(field))
                metadata = node.get('videoMetadata')
                if isinstance(metadata, dict):
                    add(metadata.get('contentUrl'))
            if node.get('kind') == 'spotlight' and isinstance(node.get('video'), dict):
                add(node['video'].get('videoUrl'))
            stack.extend(reversed([v for v in node.values() if isinstance(v, (dict, list))]))
        elif isinstance(node, list):
            stack.extend(reversed(node))
    return found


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
        self.flight = []
        self.json_script = False
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'meta' and (a.get('property') or '').lower() in ('og:video', 'og:video:url', 'og:video:secure_url'):
            if a.get('content'):
                self.video_meta.append(a['content'])
        if tag == 'script':
            self.active = True
            self.json_script = a.get('id') == '__NEXT_DATA__' or a.get('type') in ('application/json', 'application/ld+json')
            self.parts = []
    def handle_data(self, data):
        if self.active:
            self.parts.append(data)
    def handle_endtag(self, tag):
        if tag == 'script' and self.active:
            script = ''.join(self.parts)
            if self.json_script:
                try:
                    self.documents.append(json.loads(script))
                except (ValueError, RecursionError):
                    pass
            else:
                # Next.js App Router embeds public Flight payloads in script calls.
                # Decode JSON literals only; never execute JavaScript.
                decoder = json.JSONDecoder()
                for match in re.finditer(r'(?:self\.)?__next_f\.push\(\s*', script):
                    try:
                        payload, _ = decoder.raw_decode(script, match.end())
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(payload, list) and len(payload) > 1 and payload[0] == 1 and isinstance(payload[1], str):
                        self.flight.append(payload[1])
            self.active = False

    def flight_documents(self):
        for line in ''.join(self.flight).splitlines():
            match = re.match(r'^[0-9a-fA-F]+:(?:[A-Z])?(?=[\[{])', line)
            if not match:
                continue
            try:
                yield json.loads(line[match.end():])
            except (ValueError, RecursionError):
                continue

def extract_media(html, spotlight_id=None):
    parser = Scripts()
    parser.feed(html)
    flight = list(parser.flight_documents())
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
        # Only extract records explicitly associated with the requested ID.
        def walk(node):
            if isinstance(node, dict):
                yield node
                for value in node.values():
                    yield from walk(value)
            elif isinstance(node, list):
                for value in node:
                    yield from walk(value)

        # App Router playback props can appear inside Flight records that
        # are not standalone JSON lines. Decode only the marked JSON object.
        stream = ''.join(parser.flight)
        decoder = json.JSONDecoder()
        for marker in re.finditer(r'"playback"\s*:\s*(?=\{)', stream):
            try:
                playback, _ = decoder.raw_decode(stream, marker.end())
            except (ValueError, RecursionError):
                continue
            if isinstance(playback, dict) and playback.get('kind') == 'spotlight':
                video = playback.get('video')
                if isinstance(video, dict) and video.get('id') == spotlight_id:
                    add(video.get('videoUrl'))

        for document in parser.documents + flight:
            for item in walk(document):
                if item.get('kind') == 'spotlight':
                    video = item.get('video')
                    if isinstance(video, dict) and video.get('id') == spotlight_id:
                        add(video.get('videoUrl'))
                story = item.get('story')
                if not isinstance(story, dict):
                    story = item
                sid = story.get('storyId')
                if isinstance(sid, dict):
                    sid = sid.get('value')
                if sid != spotlight_id:
                    continue
                metadata = item.get('metadata')
                if not isinstance(metadata, dict):
                    metadata = item
                video = metadata.get('videoMetadata')
                if isinstance(video, dict):
                    add(video.get('contentUrl'))
                add(story.get('mediaUrl'))
                snaps = story.get('snapList')
                if isinstance(snaps, list):
                    for snap in snaps:
                        if isinstance(snap, dict):
                            add(snap.get('mediaUrl'))
                            urls = snap.get('snapUrls')
                            if isinstance(urls, dict):
                                add(urls.get('mediaUrl'))
        # Public structured video metadata tied to the requested Spotlight ID.
        if not found:
            for document in parser.documents + flight:
                for item in walk(document):
                    identifier = item.get('id') or item.get('storyId') or item.get('identifier')
                    if isinstance(identifier, dict):
                        identifier = identifier.get('value')
                    if identifier != spotlight_id:
                        continue
                    for key in ('videoUrl', 'contentUrl', 'playbackUrl', 'mediaUrl', 'videoSrc', 'playableUrl'):
                        add(item.get(key))
                    for key in ('video', 'videoMetadata', 'metadata'):
                        child = item.get(key)
                        if isinstance(child, dict):
                            for field in ('videoUrl', 'contentUrl', 'playbackUrl', 'mediaUrl', 'videoSrc', 'playableUrl'):
                                add(child.get(field))
        if not found:
            logging.warning('Spotlight parse diagnostic json=%d flight_chunks=%d flight_records=%d', len(parser.documents), len(parser.flight), len(flight))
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
    # App Router story records: use only explicit story snap lists, not feed thumbnails.
    if not found:
        story_lists = []
        def visit_story(node):
            if isinstance(node, dict):
                story = node.get('story')
                if isinstance(story, dict) and isinstance(story.get('snapList'), list):
                    snaps = story['snapList']
                    if snaps and snaps not in story_lists:
                        story_lists.append(snaps)
                for value in node.values():
                    visit_story(value)
            elif isinstance(node, list):
                for value in node:
                    visit_story(value)
        for document in flight:
            visit_story(document)
        if len(story_lists) == 1:
            for snap in story_lists[0]:
                if isinstance(snap, dict):
                    add(snap.get('mediaUrl'))
                    urls = snap.get('snapUrls')
                    if isinstance(urls, dict):
                        add(urls.get('mediaUrl'))
    # Accept explicit story snap lists in standalone App Router records too.
    # Only a unique list is safe to use; never select an arbitrary feed item.
    if not found:
        lists = []
        stack = list(parser.documents) + flight
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                snaps = node.get('snapList')
                if isinstance(snaps, list) and snaps and snaps not in lists:
                    lists.append(snaps)
                stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
            elif isinstance(node, list):
                stack.extend(v for v in node if isinstance(v, (dict, list)))
        if len(lists) == 1:
            for snap in lists[0]:
                if not isinstance(snap, dict):
                    continue
                for field in ('mediaUrl', 'videoUrl', 'contentUrl', 'playbackUrl'):
                    add(snap.get(field))
                for field in ('snapUrls', 'videoMetadata'):
                    nested = snap.get(field)
                    if isinstance(nested, dict):
                        for key in ('mediaUrl', 'videoUrl', 'contentUrl', 'playbackUrl'):
                            add(nested.get(key))
    # Standard public JSON-LD video objects, not thumbnails or unrelated feed items.
    if not found:
        videos = []
        def visit_video_object(node):
            if isinstance(node, dict):
                if node.get('@type') == 'VideoObject' and node.get('contentUrl'):
                    videos.append(node['contentUrl'])
                for value in node.values():
                    visit_video_object(value)
            elif isinstance(node, list):
                for value in node:
                    visit_video_object(value)
        for document in parser.documents + flight:
            visit_video_object(document)
        if len(videos) == 1:
            add(videos[0])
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


def diagnose_public_page(url):
    """Report only structural indicators of a public response, never page contents."""
    def route(path):
        if path in ('', '/'):
            return 'home'
        if path.startswith('/spotlight/'):
            return 'spotlight'
        if path.startswith('/t/'):
            return 'short_share'
        if path.startswith('/@') or path.startswith('/add/'):
            return 'profile'
        if path.startswith(('/story/', '/stories/', '/s/')):
            return 'story'
        if path.startswith(('/login', '/accounts', '/auth')):
            return 'login'
        if path.startswith(('/download', '/app')):
            return 'app_landing'
        return 'other'
    with get(url) as response:
        body = bytearray()
        for chunk in response.iter_content(65536):
            body.extend(chunk)
            if len(body) > 8 * 1024 * 1024:
                raise DownloadError('diagnostic page exceeds limit')
        final = urlsplit(response.url)
        mime = (response.headers.get('Content-Type') or '').split(';')[0]
    html = body.decode('utf-8', errors='replace')
    parser = Scripts()
    parser.feed(html)
    parser.close()
    flight = list(parser.flight_documents())
    # Only fixed, predefined indicators; never log URLs, keys from user data,
    # page titles, identifiers, cookie values, or HTML itself.
    markers = ('__NEXT_DATA__', '__next_f', 'storyId', 'spotlightStories',
               'videoMetadata', 'contentUrl', 'mediaUrl', 'videoUrl',
               'snapList', 'snapUrls', 'VideoObject', 'og:video',
               'application/ld+json', 'playbackUrl', 'manifestUrl',
               'videoSrc', 'playableUrl', 'mp4', 'm3u8')
    counts = {key: html.lower().count(key.lower()) for key in markers}
    fields = ('storyId', 'spotlightStories', 'videoMetadata', 'contentUrl',
              'mediaUrl', 'videoUrl', 'snapList', 'snapUrls', 'playbackUrl',
              'manifestUrl', 'videoSrc', 'playableUrl')
    decoded = dict.fromkeys(fields, 0)
    stack = list(parser.documents) + flight
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for key, value in item.items():
                if key in decoded:
                    decoded[key] += 1
                if isinstance(value, (dict, list)):
                    stack.append(value)
        elif isinstance(item, list):
            stack.extend(value for value in item if isinstance(value, (dict, list)))
    logging.warning('Snap public probe route=%s mime=%s bytes=%d json=%d flight_chunks=%d flight_records=%d og_video=%d markers=%s decoded=%s',
                    route(final.path), 'html' if mime == 'text/html' else 'other',
                    len(body), len(parser.documents), len(parser.flight), len(flight),
                    len(parser.video_meta), counts, decoded)

def public_player_links(html, final_url):
    """Read explicit public player sources, never arbitrary CDN URLs."""
    class Player(HTMLParser):
        def __init__(self):
            super().__init__()
            self.videos = []
            self.current = None
        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if tag == 'video':
                self.current = []
                self.videos.append(self.current)
                if a.get('src'):
                    self.current.append(a['src'])
            elif tag == 'source' and self.current is not None and a.get('src'):
                if a.get('type', '').lower() in ('', 'video/mp4'):
                    self.current.append(a['src'])
        def handle_endtag(self, tag):
            if tag == 'video':
                self.current = None

    p = urlsplit(final_url)
    if not p.path.startswith(('/spotlight/', '/story/', '/stories/', '/s/', '/@')):
        return []
    parser = Player()
    parser.feed(html)
    if len(parser.videos) != 1:
        return []
    candidates = []
    for raw in parser.videos[0]:
        try:
            candidate = urljoin(final_url, raw)
            validate_url(candidate, media=True)
            if candidate not in candidates:
                candidates.append(candidate)
        except (ValueError, DownloadError):
            continue
    return candidates[:1]


def targeted_profile_video(html, final_url, original_url=None):
    """Match explicit public metadata against the share URL or selected page."""
    from urllib.parse import parse_qsl
    p = urlsplit(final_url)
    if not p.path.startswith(('/@', '/add/')):
        return []
    tracking = {'utm_source', 'utm_medium', 'utm_campaign', 'utm_content',
                'utm_term', 'share_id', 'locale', 'lang'}
    selectors = {'storyid', 'snapid', 'spotlightid', 'videoid', 'story_id',
                 'snap_id', 'spotlight_id', 'video_id'}
    def identity(url):
        validate_url(url)
        q = urlsplit(url)
        host = (q.hostname or '').lower()
        if host == 'www.snapchat.com':
            host = 'snapchat.com'
        return (host, q.path.rstrip('/'),
                tuple(sorted((k, v) for k, v in parse_qsl(q.query)
                             if k.lower() not in tracking)))
    target = identity(final_url)
    selected = len(p.path.strip('/').split('/')) > 1 or any(
        k.lower() in selectors for k, v in parse_qsl(p.query) if v)
    targets = {target} if selected else set()
    if original_url and urlsplit(original_url).path.startswith('/t/'):
        targets.add(identity(original_url))
    ids = {v for k, v in parse_qsl(p.query) if k.lower() in selectors and v}
    parser = Scripts()
    parser.feed(html)
    stack = parser.documents + list(parser.flight_documents())
    found = set()
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if node.get('@type') == 'VideoObject':
                pages = [node.get(k) for k in ('url', 'mainEntityOfPage',
                         'shareUrl', 'shareURL', 'identifier', '@id')]
                matched = False
                for page in pages:
                    if isinstance(page, dict):
                        page = page.get('@id') or page.get('value')
                    if not isinstance(page, str):
                        continue
                    try:
                        if page in ids or identity(urljoin(final_url, page)) in targets:
                            matched = True
                    except (ValueError, DownloadError):
                        continue
                media = node.get('contentUrl')
                if matched and isinstance(media, str):
                    try:
                        validate_url(media, media=True)
                        found.add(media)
                    except (ValueError, DownloadError):
                        pass
            stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
        elif isinstance(node, list):
            stack.extend(v for v in node if isinstance(v, (dict, list)))
    logging.warning('Snapchat profile selection explicit_target=%s selector_count=%d matched=%d',
                    selected, len(ids), len(found))
    return list(found) if len(found) == 1 else []


# Serialize browser work on the small Render worker.
import threading
_BROWSER_SLOT = threading.BoundedSemaphore(1)

def browser_media_links(url):
    """Render the public page in an isolated, unauthenticated browser."""
    from playwright.sync_api import sync_playwright
    validate_url(url)
    if not _BROWSER_SLOT.acquire(timeout=3):
        logging.warning('Snapchat browser busy')
        return []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=['--disable-dev-shm-usage'])
            try:
                context = browser.new_context(accept_downloads=False, service_workers='block')
                def gate(route):
                    req = route.request
                    try:
                        validate_url(req.url, media=not req.is_navigation_request())
                        if req.resource_type in ('font', 'image'):
                            route.abort()
                        else:
                            route.continue_()
                    except (ValueError, DownloadError):
                        route.abort()
                context.route('**/*', gate)
                page = context.new_page()
                observed = set()
                def observe(response):
                    try:
                        if response.status in (200, 206) and response.headers.get('content-type', '').split(';')[0].lower() == 'video/mp4':
                            validate_url(response.url, media=True)
                            if len(observed) < 20:
                                observed.add(response.url)
                    except (ValueError, DownloadError):
                        pass
                page.on('response', observe)
                response = page.goto(url, wait_until='domcontentloaded', timeout=15000)
                if response is None or response.status >= 400:
                    return []
                page.wait_for_timeout(3500)
                final_url = validate_url(page.url)
                html = page.content()
                if len(html) > 8 * 1024 * 1024:
                    return []
                match = re.search(r'/spotlight/([A-Za-z0-9_-]+)(?:/|$)', urlsplit(final_url).path)
                if match:
                    links = extract_media(html, match.group(1))
                else:
                    links = targeted_profile_video(html, final_url, url)
                    if not links and urlsplit(final_url).path.startswith(('/story/', '/stories/', '/s/')):
                        links = extract_media(html)
                if not links and urlsplit(final_url).path.startswith(('/spotlight/', '/story/', '/stories/', '/s/')):
                    links = public_player_links(html, final_url)
                # Network observation alone cannot identify a profile feed item.
                # Accept only the sole visible player source on a dedicated video page.
                if not links and observed and urlsplit(final_url).path.startswith(('/spotlight/', '/story/', '/stories/', '/s/')):
                    sources = page.locator('video').evaluate_all("(vs) => vs.map(v => v.currentSrc || v.src).filter(Boolean)")
                    if len(sources) == 1 and sources[0] in observed:
                        links = sources
                logging.warning('Snapchat browser rendered media_count=%d observed_mp4=%d', len(links), len(observed))
                if not links and urlsplit(final_url).path.startswith(('/@', '/add/')):
                    choices = profile_choices(html)
                    for candidate in sorted(observed):
                        if candidate not in choices:
                            choices.append(candidate)
                    if choices:
                        logging.warning('Snapchat rendered profile choices=%d', len(choices))
                        raise PublicChoices(choices[:10])
                return links[:20]
            finally:
                browser.close()
    except PublicChoices:
        raise
    except Exception as exc:
        logging.warning('Snapchat browser fallback failed type=%s', type(exc).__name__)
        return []
    finally:
        _BROWSER_SLOT.release()


def media_links(url):
    with get(url) as r:
        chunks, size = [], 0
        for chunk in r.iter_content(65536):
            size += len(chunk)
            if size > 8 * 1024 * 1024:
                raise DownloadError('صفحة الرابط أكبر من الحد المسموح.')
            chunks.append(chunk)
        final_url = r.url
        final_path = urlsplit(final_url).path
    match = re.search(r'/spotlight/([A-Za-z0-9_-]+)(?:/|$)', final_path)
    html = b''.join(chunks).decode('utf-8', errors='replace')
    links = extract_media(html, match.group(1) if match else None)
    if not links:
        links = targeted_profile_video(html, final_url, url)
        if links:
            logging.warning('Snapchat exact public profile video matched')
    if not links:
        links = public_player_links(html, final_url)
        if links:
            logging.warning('Snapchat explicit public player fallback matched')
    if not links:
        links = browser_media_links(url)
    # Log only route category and counts, not share codes or signed media URLs.
    route = 'spotlight' if match else ('share' if final_path.startswith('/t/') else 'other')
    logging.warning('Snapchat extraction route=%s page_bytes=%d media_count=%d', route, size, len(links))
    if not links:
        if final_path.startswith(('/@', '/add/')):
            choices = profile_choices(html)
            if choices:
                logging.warning('Snapchat public profile choices=%d', len(choices))
                raise PublicChoices(choices)
            raise DownloadError('وصل الرابط إلى صفحة حساب تضم مقاطع متعددة، ولم يحدد سناب الفيديو المطلوب بوضوح. افتح المقطع نفسه وانسخ رابط مشاركته المباشر.')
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
