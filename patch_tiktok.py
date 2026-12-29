#!/usr/bin/env python3
from pathlib import Path
import sys

path = Path('yt_dlp/extractor/tiktok.py')
text = path.read_text(encoding='utf-8')


def replace_once(content, old, new, label, code):
    if old not in content:
        print(f'ERROR: Could not locate {label}', file=sys.stderr)
        sys.exit(code)
    return content.replace(old, new, 1)


# 1. Shared helpers on TikTokBaseIE:
#    - persistent secUid cache
#    - auth cookie / custom User-Agent aware impersonation (yt-dlp#18045)
#    - slideshow image URL selection & extension normalization (.image -> jpg, prefer jpeg/jpg/png/webp over heic)
#    - app & web slideshow parsers preserving full author/timestamp metadata + secUid caching
helper_marker = '    def _solve_challenge_and_set_cookies(self, webpage):\n'
base_helpers = '''    _FALLBACK_APP_INFO = ['/musical_ly/35.1.3/2023501030/1233']
    _IMAGE_EXT_RANKS = {
        'jpeg': 0,
        'jpg': 0,
        'png': 0,
        'webp': 0,
        'avif': 1,
        'heic': 2,
        'heif': 2,
    }

    _FEED_ITEM_CACHE = {}
    _FEED_ITEM_CACHE_TTL = 6 * 3600
    _FEED_ITEM_CACHE_MAX = 5000

    def _cache_sec_uid(self, user_name, sec_uid):
        downloader = getattr(self, '_downloader', None)
        if not downloader or not getattr(downloader, 'cache', None):
            return
        if user_name and isinstance(sec_uid, str) and sec_uid.startswith('MS4wLjABAAAA'):
            downloader.cache.store('tiktok-secuid', user_name, sec_uid)
            self.write_debug(f'Cached TikTok secUid for @{user_name}')

    def _cache_feed_item(self, item):
        if not isinstance(item, dict):
            return
        vid = str_or_none(item.get('id'))
        if not vid:
            return
        cache = TikTokBaseIE._FEED_ITEM_CACHE
        now = time.monotonic()
        cache.pop(vid, None)
        cache[vid] = (now, item)
        while len(cache) > self._FEED_ITEM_CACHE_MAX:
            cache.pop(next(iter(cache)), None)

    def _load_cached_feed_item(self, video_id):
        vid = str_or_none(video_id)
        if not vid:
            return None
        cache = TikTokBaseIE._FEED_ITEM_CACHE
        entry = cache.get(vid)
        if not entry:
            return None
        cached_at, item = entry
        if time.monotonic() - cached_at > self._FEED_ITEM_CACHE_TTL:
            cache.pop(vid, None)
            return None
        return item

    @classmethod
    def _evict_cached_feed_item(cls, video_id):
        vid = str_or_none(video_id)
        if vid:
            cls._FEED_ITEM_CACHE.pop(vid, None)

    @staticmethod
    def _is_tiktok_url_expired(url, now=None, margin=60):
        if not url or not isinstance(url, str):
            return True
        try:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        except Exception:
            return False
        current = time.time() if now is None else now
        for key, values in query.items():
            if key.lower() not in ('x-expires', 'expire', 'expires'):
                continue
            for raw_val in values:
                try:
                    exp = int(raw_val)
                except (TypeError, ValueError):
                    continue
                if exp > 0 and exp <= current + margin:
                    return True
        return False

    def _has_auth_cookies(self):
        cookie_names = set(self._get_cookies('https://www.tiktok.com/'))
        return bool(cookie_names & {'sessionid', 'sessionid_ss', 'sid_tt'})

    def _has_custom_user_agent(self):
        from ..utils.networking import std_headers
        headers = self.get_param('http_headers') or {}
        default_ua = std_headers.get('User-Agent')
        for k, v in headers.items():
            if k.lower() == 'user-agent' and v:
                return v != default_ua
        return False

    def _auth_impersonate_arg(self, default=True):
        # TikTok cookies require the matching browser User-Agent (yt-dlp#18045).
        # Never force browser impersonation to clobber an explicit User-Agent.
        if self._has_custom_user_agent():
            self.write_debug('Respecting custom User-Agent; disabling forced TikTok impersonation')
            return None
        if self._has_auth_cookies():
            return True
        return default

    def _pick_slideshow_image_url_and_ext(self, candidates):
        best = None
        for idx, raw_url in enumerate(candidates):
            if not raw_url:
                continue
            url = self._proto_relative_url(raw_url)
            raw_ext = determine_ext(url, default_ext='').lower()
            rank = self._IMAGE_EXT_RANKS.get(raw_ext, 3)
            normalized_ext = raw_ext if raw_ext in self._IMAGE_EXT_RANKS else 'jpg'
            candidate = (rank, idx, url, normalized_ext)
            if best is None or candidate[:2] < best[:2]:
                best = candidate
                if rank == 0:
                    break
        if best is None:
            return None, 'jpg'
        return best[2], best[3]

    def _parse_aweme_slideshow_app(self, aweme_detail):
        aweme_id = str_or_none(aweme_detail.get('aweme_id'))
        image_post = aweme_detail.get('image_post_info') or {}
        images = image_post.get('images') or image_post.get('image_list') or aweme_detail.get('images') or []
        if not isinstance(images, list) or not images:
            return None

        author_info = traverse_obj(aweme_detail, ('author', {
            'uploader': ('unique_id', {str}),
            'uploader_id': ('uid', {str_or_none}),
            'channel': ('nickname', {str}),
            'channel_id': ('sec_uid', {str}),
        })) or {}
        self._cache_sec_uid(author_info.get('uploader'), author_info.get('channel_id'))

        description = aweme_detail.get('desc') or 'TikTok slideshow'
        timestamp = int_or_none(aweme_detail.get('create_time'))
        uploader = author_info.get('uploader')
        webpage_url = f'https://www.tiktok.com/@{uploader or "_"}/photo/{aweme_id}' if aweme_id else None
        common_meta = filter_dict({
            **author_info,
            'channel_url': format_field(author_info, 'channel_id', self._UPLOADER_URL_FORMAT, default=None),
            'uploader_url': format_field(
                author_info, ['uploader', 'uploader_id'], self._UPLOADER_URL_FORMAT, default=None),
            'timestamp': timestamp,
            'description': description,
            'webpage_url': webpage_url,
        })

        entries = []
        for index, image in enumerate(images, 1):
            if not isinstance(image, dict):
                continue
            candidates = (
                traverse_obj(image, ('download_url', 'url_list', ..., {url_or_none}))
                + traverse_obj(image, ('download_addr', 'url_list', ..., {url_or_none}))
                + traverse_obj(image, ('image_url', 'url_list', ..., {url_or_none}))
                + traverse_obj(image, ('display_image', 'url_list', ..., {url_or_none}))
                + traverse_obj(image, ('owner_watermark_image', 'url_list', ..., {url_or_none}))
                + traverse_obj(image, ('url_list', ..., {url_or_none}))
                + traverse_obj(image, ('download_url_list', ..., {url_or_none}))
            )
            image_url, ext = self._pick_slideshow_image_url_and_ext(candidates)
            if not image_url:
                continue
            entries.append({
                **common_meta,
                'id': f'{aweme_id}_{index:02d}',
                'title': f'{truncate_string(description, left=64)} [{index:02d}]',
                'formats': [{
                    'format_id': 'tiktok_image',
                    'url': image_url,
                    'ext': ext,
                    'vcodec': 'none',
                    'acodec': 'none',
                    'http_headers': {'Referer': self._WEBPAGE_HOST},
                }],
                'thumbnail': image_url,
            })

        if not entries:
            return None
        return self.playlist_result(
            entries, playlist_id=aweme_id,
            playlist_title=truncate_string(description, left=72),
            playlist_description=description,
            **{k: v for k, v in common_meta.items() if k != 'description'})

    def _parse_aweme_slideshow_web(self, aweme_detail, webpage_url, video_id):
        image_post = (
            aweme_detail.get('imagePost')
            or aweme_detail.get('imagePostInfo')
            or aweme_detail.get('image_post_info')
            or {}
        )
        images = (
            image_post.get('images')
            or image_post.get('imageList')
            or image_post.get('image_list')
            or aweme_detail.get('images')
            or []
        )
        if not isinstance(images, list) or not images:
            return None

        author_info = traverse_obj(aweme_detail, (('authorInfo', 'author', None), {
            'channel': ('nickname', {str}),
            'channel_id': (('authorSecId', 'secUid'), {str}),
            'uploader': (('uniqueId', 'author'), {str}),
            'uploader_id': (('authorId', 'uid', 'id'), {str_or_none}),
        }), get_all=False) or {}
        self._cache_sec_uid(author_info.get('uploader'), author_info.get('channel_id'))

        description = aweme_detail.get('desc') or aweme_detail.get('description') or 'TikTok slideshow'
        timestamp = int_or_none(aweme_detail.get('createTime') or aweme_detail.get('create_time'))
        common_meta = filter_dict({
            **author_info,
            'channel_url': format_field(author_info, 'channel_id', self._UPLOADER_URL_FORMAT, default=None),
            'uploader_url': format_field(
                author_info, ['uploader', 'uploader_id'], self._UPLOADER_URL_FORMAT, default=None),
            'timestamp': timestamp,
            'description': description,
            'webpage_url': webpage_url,
        })

        entries = []
        for index, image in enumerate(images, 1):
            if not isinstance(image, dict):
                continue
            candidates = (
                traverse_obj(image, ('downloadUrl', 'urlList', ..., {url_or_none}))
                + traverse_obj(image, ('downloadURL', 'urlList', ..., {url_or_none}))
                + traverse_obj(image, ('imageURL', 'urlList', ..., {url_or_none}))
                + traverse_obj(image, ('imageUrl', 'urlList', ..., {url_or_none}))
                + traverse_obj(image, ('displayImage', 'urlList', ..., {url_or_none}))
                + traverse_obj(image, ('ownerWatermarkImage', 'urlList', ..., {url_or_none}))
                + traverse_obj(image, ('download_url', 'url_list', ..., {url_or_none}))
                + traverse_obj(image, ('image_url', 'url_list', ..., {url_or_none}))
                + traverse_obj(image, ('display_image', 'url_list', ..., {url_or_none}))
                + traverse_obj(image, ('urlList', ..., {url_or_none}))
                + traverse_obj(image, ('url_list', ..., {url_or_none}))
            )
            image_url, ext = self._pick_slideshow_image_url_and_ext(candidates)
            if not image_url:
                continue
            entries.append({
                **common_meta,
                'id': f'{video_id}_{index:02d}',
                'title': f'{truncate_string(description, left=64)} [{index:02d}]',
                'formats': [{
                    'format_id': 'tiktok_image',
                    'url': image_url,
                    'ext': ext,
                    'vcodec': 'none',
                    'acodec': 'none',
                    'http_headers': {'Referer': webpage_url},
                }],
                'thumbnail': image_url,
            })

        if not entries:
            return None
        return self.playlist_result(
            entries, playlist_id=video_id,
            playlist_title=truncate_string(description, left=72),
            playlist_description=description,
            **{k: v for k, v in common_meta.items() if k != 'description'})

'''

if 'def _parse_aweme_slideshow_app(' not in text:
    text = replace_once(text, helper_marker, base_helpers + helper_marker, 'slideshow helper marker', 2)

# 2. Hook slideshow parser into _extract_aweme_app.
old_extract_app = '''        if not aweme_detail:
            raise ExtractorError('Unable to extract aweme detail info', video_id=aweme_id)
        return self._parse_aweme_video_app(aweme_detail)
'''
new_extract_app = '''        if not aweme_detail:
            raise ExtractorError('Unable to extract aweme detail info', video_id=aweme_id)

        slideshow = self._parse_aweme_slideshow_app(aweme_detail)
        if slideshow:
            return slideshow
        return self._parse_aweme_video_app(aweme_detail)
'''
if 'slideshow = self._parse_aweme_slideshow_app(aweme_detail)' not in text:
    text = replace_once(text, old_extract_app, new_extract_app, '_extract_aweme_app return block', 3)

# 3. Webpage helper: respect custom User-Agent + retry once on transient HTTP 403.
old_get_webpage = '''        def get_webpage(note='Downloading webpage'):
            res = self._download_webpage_handle(
                url, video_id, note, fatal=fatal, headers=headers, impersonate=True)
            if res is False:
                return False

            webpage, urlh = res
            self.write_debug(f'Webpage size: {len(webpage)} bytes')
            self.write_debug(f'Impersonation target: {urlh.extensions.get("impersonate")}')
'''
new_get_webpage = '''        def get_webpage(note='Downloading webpage'):
            impersonate = self._auth_impersonate_arg(default=True)
            res = None
            for web_attempt in range(2):
                try:
                    res = self._download_webpage_handle(
                        url, video_id, note, fatal=fatal, headers=headers, impersonate=impersonate)
                    break
                except ExtractorError as e:
                    status = getattr(e.cause, 'status', None)
                    if status != 403 or web_attempt:
                        raise
                    self.report_warning(
                        'TikTok returned HTTP 403; retrying webpage once after a short delay',
                        video_id=video_id)
                    time.sleep(random.uniform(2.0, 4.0))
                    headers.update(self._generate_blockbuster_headers())
            if res is False:
                return False

            webpage, urlh = res
            self.write_debug(f'Webpage size: {len(webpage)} bytes')
            self.write_debug(f'Impersonation target: {urlh.extensions.get("impersonate")}')
'''
if 'TikTok returned HTTP 403; retrying webpage once' not in text:
    text = replace_once(text, old_get_webpage, new_get_webpage, '_extract_web_data_and_status.get_webpage', 4)

# 3b. Support mobile reflow SSR key (webapp.reflow.video.detail) when a mobile UA is passed.
old_web_detail = '''        status = traverse_obj(universal_data, ('webapp.video-detail', 'statusCode', {int})) or 0
        video_data = traverse_obj(universal_data, ('webapp.video-detail', 'itemInfo', 'itemStruct', {dict}))
'''
new_web_detail = '''        detail_data = (
            traverse_obj(universal_data, ('webapp.video-detail', {dict}))
            or traverse_obj(universal_data, ('webapp.reflow.video.detail', {dict}))
            or {}
        )
        status = traverse_obj(detail_data, ('statusCode', {int})) or 0
        video_data = traverse_obj(detail_data, ('itemInfo', 'itemStruct', {dict}))
'''
if 'webapp.reflow.video.detail' not in text:
    text = replace_once(text, old_web_detail, new_web_detail, '_extract_web_data_and_status detail_data', 11)

# 4. Cache secUid in _parse_aweme_video_app.
old_app_author = '''        author_info = traverse_obj(aweme_detail, ('author', {
            'uploader': ('unique_id', {str}),
            'uploader_id': ('uid', {str_or_none}),
            'channel': ('nickname', {str}),
            'channel_id': ('sec_uid', {str}),
        }))
'''
new_app_author = old_app_author + '''        self._cache_sec_uid(author_info.get('uploader'), author_info.get('channel_id'))
'''
if "self._cache_sec_uid(author_info.get('uploader'), author_info.get('channel_id'))" not in text:
    text = replace_once(text, old_app_author, new_app_author, '_parse_aweme_video_app author_info', 5)

# 4b. Preserve playable www.tiktok.com/aweme/v1/play/ streams for user-feed fallback items
#     (whose webapp-prime URLs lack an SSR-bound tt_chain_token and return HTTP 403).
old_web_formats_return = '''        # Filter out broken formats, see https://github.com/yt-dlp/yt-dlp/issues/11034
        return [f for f in formats if urllib.parse.urlparse(f['url']).hostname != 'www.tiktok.com']
'''
new_web_formats_return = '''        if aweme_detail.get('_from_user_feed'):
            play_api_formats = []
            audio_formats = []
            for f in formats:
                fmt_url = f.get('url') or ''
                if self._is_tiktok_url_expired(fmt_url):
                    continue
                parsed_url = urllib.parse.urlparse(fmt_url)
                if parsed_url.hostname == 'www.tiktok.com' and '/aweme/v1/play' in parsed_url.path:
                    f.setdefault('http_headers', {})['Referer'] = self._WEBPAGE_HOST
                    play_api_formats.append(f)
                elif f.get('vcodec') == 'none':
                    audio_formats.append(f)
            if play_api_formats:
                return play_api_formats + audio_formats
            if aweme_detail.get('_from_feed_cache'):
                return []

        # Filter out broken formats, see https://github.com/yt-dlp/yt-dlp/issues/11034
        return [f for f in formats if urllib.parse.urlparse(f['url']).hostname != 'www.tiktok.com']
'''
if "_from_user_feed" not in text:
    text = replace_once(text, old_web_formats_return, new_web_formats_return, '_extract_web_formats return', 12)

# 5. Hook slideshow parser and secUid caching into _parse_aweme_video_web.
old_web_parse = '''    def _parse_aweme_video_web(self, aweme_detail, webpage_url, video_id, extract_flat=False):
        author_info = traverse_obj(aweme_detail, (('authorInfo', 'author', None), {
            'channel': ('nickname', {str}),
            'channel_id': (('authorSecId', 'secUid'), {str}),
            'uploader': (('uniqueId', 'author'), {str}),
            'uploader_id': (('authorId', 'uid', 'id'), {str_or_none}),
        }), get_all=False)
'''
new_web_parse = '''    def _parse_aweme_video_web(self, aweme_detail, webpage_url, video_id, extract_flat=False):
        if not extract_flat:
            slideshow = self._parse_aweme_slideshow_web(aweme_detail, webpage_url, video_id)
            if slideshow:
                return slideshow

        author_info = traverse_obj(aweme_detail, (('authorInfo', 'author', None), {
            'channel': ('nickname', {str}),
            'channel_id': (('authorSecId', 'secUid'), {str}),
            'uploader': (('uniqueId', 'author'), {str}),
            'uploader_id': (('authorId', 'uid', 'id'), {str_or_none}),
        }), get_all=False)
        self._cache_sec_uid(author_info.get('uploader'), author_info.get('channel_id'))
'''
if 'slideshow = self._parse_aweme_slideshow_web(aweme_detail, webpage_url, video_id)' not in text:
    text = replace_once(text, old_web_parse, new_web_parse, '_parse_aweme_video_web start block', 6)

# 6. Support /photo/<id> URLs in TikTokIE._VALID_URL (including share/photo and @user/photo).
old_valid_url = r"    _VALID_URL = r'https?://www\.tiktokv?\.com/(?:embed|(?:share|@(?P<user_id>[\w\.-]+)?)/video)/(?P<id>\d+)'"
new_valid_url = r"    _VALID_URL = r'https?://www\.tiktokv?\.com/(?:embed|(?:share|@(?P<user_id>[\w\.-]+)?)/(?P<post_type>video|photo))/(?P<id>\d+)'"
if '(?P<post_type>video|photo)' not in text:
    text = replace_once(text, old_valid_url, new_valid_url, 'TikTokIE._VALID_URL', 7)

# 7. TikTokIE: web-first by default, explicit app_info supported with fresh-device retry,
#    fallback to app API + user-feed lookup (with cached secUid and createTime cursor) only if web fails.
old_tiktok_real = '''    def _real_extract(self, url):
        video_id, user_id = self._match_valid_url(url).group('id', 'user_id')

        if self._KNOWN_APP_INFO:
            try:
                return self._extract_aweme_app(video_id)
            except ExtractorError as e:
                e.expected = True
                self.report_warning(f'{e}; trying with webpage')

        url = self._create_url(user_id, video_id)
        video_data, status = self._extract_web_data_and_status(url, video_id)

        if video_data and status == 0:
            return self._parse_aweme_video_web(video_data, url, video_id)
        elif status in (10216, 10222):
            # 10216: private post; 10222: private account
            self.raise_login_required(
                'You do not have permission to view this post. Log into an account that has access')
        elif status == 10204:
            raise ExtractorError('Your IP address is blocked from accessing this post', expected=True)
        raise ExtractorError(f'Video not available, status code {status}', video_id=video_id)
'''
new_tiktok_real = '''    def _extract_aweme_app_with_retry(self, video_id, fallback_app_info=False):
        saved_known = None
        if fallback_app_info and not self._KNOWN_APP_INFO:
            saved_known = self.__dict__.get('_KNOWN_APP_INFO')
            self.__dict__['_KNOWN_APP_INFO'] = list(self._FALLBACK_APP_INFO)
            self._APP_INFO_POOL = None
            self._APP_INFO = None
            self._APP_USER_AGENT = None
        try:
            for app_attempt in range(2):
                try:
                    return self._extract_aweme_app(video_id)
                except ExtractorError as e:
                    if app_attempt == 0 and not self._KNOWN_DEVICE_ID:
                        self.report_warning(f'{e}; retrying TikTok app API with a fresh device session')
                        self.__dict__.pop('_DEVICE_ID', None)
                        self._APP_INFO_POOL = None
                        self._APP_INFO = None
                        self._APP_USER_AGENT = None
                        time.sleep(random.uniform(1.0, 2.0))
                        continue
                    raise
        finally:
            if fallback_app_info and saved_known is None and '_KNOWN_APP_INFO' in self.__dict__:
                self.__dict__.pop('_KNOWN_APP_INFO', None)
                self._APP_INFO_POOL = None
                self._APP_INFO = None
                self._APP_USER_AGENT = None

    def _extract_aweme_from_user_feed(self, url, video_id):
        # Last-resort fallback for authenticated/private TikTok posts.
        try:
            path_parts = [p for p in urllib.parse.urlparse(url).path.split('/') if p]
            user_name = next((p[1:] for p in path_parts if p.startswith('@')), None)
            if not user_name or user_name == '_':
                return None

            user_ie = TikTokUserIE(self._downloader)
            has_auth = user_ie._has_auth_cookies()
            impersonate = user_ie._auth_impersonate_arg(default=None)

            sec_uid = self._downloader.cache.load('tiktok-secuid', user_name)
            if isinstance(sec_uid, str) and sec_uid.startswith('MS4wLjABAAAA'):
                self.write_debug(f'Using cached TikTok secUid for @{user_name}')
            else:
                sec_uid = None

            if not sec_uid and has_auth:
                profile_page = user_ie._download_webpage(
                    user_ie._UPLOADER_URL_FORMAT % user_name, user_name,
                    note='Resolving user ID from authenticated profile page',
                    errnote='Unable to resolve user ID from authenticated profile page',
                    fatal=False, headers=user_ie._generate_blockbuster_headers(),
                    impersonate=user_ie._auth_impersonate_arg(default=True)) or ''
                try:
                    universal = user_ie._get_universal_data(profile_page, user_name) or {}
                except Exception:
                    universal = {}
                sec_uid = traverse_obj(universal, ('webapp.user-detail', 'userInfo', 'user', 'secUid', {str}))
                if not sec_uid:
                    sec_uid = self._search_regex(
                        (r'"secUid"\\s*:\\s*"(MS4wLjABAAAA[^"\\\\]+)"',
                         r'"sec_uid"\\s*:\\s*"(MS4wLjABAAAA[^"\\\\]+)"',
                         r'\\bsecUid(?:%22|%3A|=)+(MS4wLjABAAAA[A-Za-z0-9_-]+)'),
                        profile_page, 'authenticated profile secUid',
                        default=None, fatal=False)

            if not sec_uid:
                sec_uid = user_ie._extract_sec_uid_from_embed(user_name)
            if not sec_uid:
                self.report_warning(
                    'Unable to resolve TikTok secUid for user-feed fallback. '
                    'Open/download any working post from this account once so its secUid can be cached',
                    video_id=video_id)
                return None

            self._cache_sec_uid(user_name, sec_uid)

            cursor = int(time.time() * 1E3)
            seen_cursors = set()
            for page in range(1, 101):
                if cursor in seen_cursors or cursor < 1472706000000:
                    break
                seen_cursors.add(cursor)
                if page > 1:
                    time.sleep(random.uniform(0.3, 0.8))
                response = user_ie._download_json(
                    user_ie._API_BASE_URL, user_name,
                    note=f'Looking up post in user feed (page {page})',
                    errnote='Unable to look up post in user feed',
                    fatal=False,
                    query=user_ie._build_web_query(sec_uid, cursor),
                    impersonate=impersonate) or {}

                items = list(traverse_obj(response, ('itemList', ..., {dict})))
                found_item = None
                for item in items:
                    self._cache_feed_item(item)
                    if found_item is None and str(item.get('id')) == str(video_id):
                        self.write_debug(f'Found {video_id} in TikTok user feed fallback on page {page}')
                        found_item = item
                if found_item is not None:
                    return found_item

                if not items or (not response.get('hasMorePrevious') and not response.get('hasMore')):
                    break

                old_cursor = cursor
                next_cursor = traverse_obj(
                    response, ('itemList', -1, 'createTime', {lambda x: int(x * 1E3)}))
                if not next_cursor or next_cursor == old_cursor:
                    cursor = old_cursor - 7 * 86_400_000
                else:
                    cursor = next_cursor
        except Exception as e:
            self.report_warning(f'TikTok user-feed fallback failed: {e}', video_id=video_id)
        return None

    def _real_extract(self, url):
        mobj = self._match_valid_url(url)
        video_id, user_id = mobj.group('id', 'user_id')
        has_auth_cookies = self._has_auth_cookies()

        # Respect explicit user-provided app_info/device_id when not using authenticated web cookies.
        if self._KNOWN_APP_INFO and not has_auth_cookies:
            try:
                return self._extract_aweme_app_with_retry(video_id)
            except ExtractorError as e:
                e.expected = True
                self.report_warning(f'{e}; trying with webpage')

        # Always fetch /video/<id> for SSR: TikTok omits webapp.video-detail on /photo/<id> pages.
        web_url = self._create_url(user_id, video_id)

        # Fast path: reuse full item metadata already collected during TikTokUserIE pagination
        # so multi-hundred-video profile downloads avoid redundant webpage/app/feed round-trips.
        cached_item = self._load_cached_feed_item(video_id)
        if cached_item:
            try:
                parsed = self._parse_aweme_video_web(
                    {**cached_item, '_from_user_feed': True, '_from_feed_cache': True}, web_url, video_id)
                cached_formats = parsed.get('formats') if isinstance(parsed, dict) else None
                cached_entries = parsed.get('entries') if isinstance(parsed, dict) else None
                has_playable_video = bool(
                    cached_formats and any(f.get('vcodec') != 'none' for f in cached_formats))
                has_fresh_slideshow = bool(
                    cached_entries and not any(
                        self._is_tiktok_url_expired((f or {}).get('url'))
                        for e in cached_entries
                        for f in (e.get('formats') or [])
                    ))
                if has_playable_video or has_fresh_slideshow:
                    self.write_debug(f'Using cached TikTok user-feed metadata for {video_id}')
                    return parsed
                self.write_debug(f'Cached TikTok user-feed metadata expired or unplayable for {video_id}; evicting')
                self._evict_cached_feed_item(video_id)
            except ExtractorError as cache_err:
                self.write_debug(f'Cached TikTok user-feed metadata unusable for {video_id}: {cache_err}')
                self._evict_cached_feed_item(video_id)

        web_error = None
        video_data, status = None, -1
        try:
            video_data, status = self._extract_web_data_and_status(web_url, video_id)
        except ExtractorError as err:
            web_error = err

        if not video_data and (web_error is not None or status in (0, -1)):
            reason = web_error.orig_msg if web_error is not None else f'Video not available, status code {status}'
            try:
                self.report_warning(
                    f'{reason}; web extraction failed, trying TikTok app API fallback',
                    video_id=video_id)
                return self._extract_aweme_app_with_retry(video_id, fallback_app_info=True)
            except ExtractorError as app_error:
                app_error.expected = True
                self.report_warning(
                    f'{app_error}; trying TikTok user-feed fallback', video_id=video_id)

            video_data = self._extract_aweme_from_user_feed(web_url, video_id)
            if video_data:
                video_data = {**video_data, '_from_user_feed': True}
                status = 0
            elif web_error is not None:
                raise web_error

        if video_data and status == 0:
            return self._parse_aweme_video_web(video_data, web_url, video_id)
        elif status in (10216, 10222):
            # 10216: private post; 10222: private account
            self.raise_login_required(
                'You do not have permission to view this post. Log into an account that has access')
        elif status == 10204:
            raise ExtractorError('Your IP address is blocked from accessing this post', expected=True)
        raise ExtractorError(f'Video not available, status code {status}', video_id=video_id)
'''
if 'def _extract_aweme_from_user_feed(' not in text:
    text = replace_once(text, old_tiktok_real, new_tiktok_real, 'TikTokIE._real_extract', 8)

# 8. TikTokUserIE._entries: cache secUid, auth-aware impersonation, inter-page pacing,
#    retry on empty JSON / HTTP 429 / transient transport errors, cache items, and preserve collected items on late 429.
old_user_entries = '''    def _entries(self, sec_uid, user_name, fail_early=False):
        display_id = user_name or sec_uid
        seen_ids = set()

        cursor = int(time.time() * 1E3)
        for page in itertools.count(1):
            for retry in self.RetryManager():
                response = self._download_json(
                    self._API_BASE_URL, display_id, f'Downloading page {page}',
                    query=self._build_web_query(sec_uid, cursor))

                # Avoid infinite loop caused by bad device_id
                # See: https://github.com/yt-dlp/yt-dlp/issues/14031
                current_batch = sorted(traverse_obj(response, ('itemList', ..., 'id', {str})))
                if current_batch and current_batch == sorted(seen_ids):
                    message = 'TikTok API keeps sending the same page'
                    if self._KNOWN_DEVICE_ID:
                        raise ExtractorError(
                            f'{message}. Try again with a different device_id', expected=True)
                    # The user didn't pass a device_id so we can reset it and retry
                    del self._DEVICE_ID
                    retry.error = ExtractorError(
                        f'{message}. Taking measures to avoid an infinite loop', expected=True)

            for video in traverse_obj(response, ('itemList', lambda _, v: v['id'])):
                video_id = video['id']
                if video_id in seen_ids:
                    continue
                seen_ids.add(video_id)
                webpage_url = self._create_url(display_id, video_id)
                yield self.url_result(
                    webpage_url, TikTokIE,
                    **self._parse_aweme_video_web(video, webpage_url, video_id, extract_flat=True))
'''
new_user_entries = '''    def _entries(self, sec_uid, user_name, fail_early=False):
        display_id = user_name or sec_uid
        self._cache_sec_uid(user_name, sec_uid)
        seen_ids = set()

        cursor = int(time.time() * 1E3)
        for page in itertools.count(1):
            if page > 1:
                time.sleep(random.uniform(1.0, 2.0))
            response = None
            try:
                for retry in self.RetryManager():
                    impersonate = self._auth_impersonate_arg(default=None)
                    try:
                        response = self._download_json(
                            self._API_BASE_URL, display_id, f'Downloading page {page}',
                            query=self._build_web_query(sec_uid, cursor),
                            impersonate=impersonate)
                    except ExtractorError as e:
                        cause = e.cause
                        cause_status = getattr(cause, 'status', None)
                        if isinstance(cause, json.JSONDecodeError) and cause.pos == 0:
                            retry.error = e
                            continue
                        if cause_status == 429:
                            if retry.attempt <= retry.retries:
                                wait_sec = min(15.0, 3.0 * retry.attempt + random.uniform(1.0, 2.5))
                                self.report_warning(
                                    f'TikTok returned HTTP 429 on page {page}; retrying after {wait_sec:.1f}s',
                                    video_id=display_id)
                                time.sleep(wait_sec)
                            retry.error = e
                            continue
                        is_transport_err = (
                            cause is not None and cause_status is None
                            and ('TransportError' in type(cause).__name__ or isinstance(cause, (TimeoutError, OSError))))
                        if is_transport_err:
                            if retry.attempt <= retry.retries:
                                wait_sec = min(10.0, 2.0 * retry.attempt)
                                self.report_warning(
                                    f'TikTok network error on page {page}; retrying after {wait_sec:.1f}s',
                                    video_id=display_id)
                                time.sleep(wait_sec)
                            retry.error = e
                            continue
                        raise

                    # Avoid infinite loop caused by bad device_id
                    # See: https://github.com/yt-dlp/yt-dlp/issues/14031
                    current_batch = sorted(traverse_obj(response, ('itemList', ..., 'id', {str})))
                    if current_batch and current_batch == sorted(seen_ids):
                        message = 'TikTok API keeps sending the same page'
                        if self._KNOWN_DEVICE_ID:
                            raise ExtractorError(
                                f'{message}. Try again with a different device_id', expected=True)
                        # The user didn't pass a device_id so we can reset it and retry
                        del self._DEVICE_ID
                        retry.error = ExtractorError(
                            f'{message}. Taking measures to avoid an infinite loop', expected=True)
            except ExtractorError as e:
                cause = e.cause
                cause_status = getattr(cause, 'status', None)
                is_transient = cause_status == 429 or (
                    cause is not None and cause_status is None
                    and ('TransportError' in type(cause).__name__ or isinstance(cause, (TimeoutError, OSError))))
                if is_transient and seen_ids:
                    self.report_warning(
                        f'TikTok pagination stopped on page {page} ({e.orig_msg}); '
                        f'keeping {len(seen_ids)} items collected so far',
                        video_id=display_id)
                    return
                raise

            for video in traverse_obj(response, ('itemList', lambda _, v: v['id'])):
                video_id = video['id']
                if video_id in seen_ids:
                    continue
                seen_ids.add(video_id)
                self._cache_feed_item(video)
                webpage_url = self._create_url(display_id, video_id)
                yield self.url_result(
                    webpage_url, TikTokIE,
                    **self._parse_aweme_video_web(video, webpage_url, video_id, extract_flat=True))
'''
if 'TikTok pagination stopped on page' not in text.split('class TikTokUserIE')[1].split('class TikTokBaseListIE')[0]:
    text = replace_once(text, old_user_entries, new_user_entries, 'TikTokUserIE._entries', 9)

# 9. TikTokUserIE._real_extract: reuse cached secUid for watched profiles + UA-safe impersonation + 403 retry.
old_user_real = '''    def _real_extract(self, url):
        user_name, sec_uid = self._match_id(url), None
        if re.fullmatch(r'MS4wLjABAAAA[\\w-]{64}', user_name):
            user_name, sec_uid = None, user_name
            fail_early = True
        else:
            webpage = self._download_webpage(
                self._UPLOADER_URL_FORMAT % user_name, user_name,
                'Downloading user webpage', 'Unable to download user webpage',
                impersonate=True, fatal=False, headers=self._generate_blockbuster_headers()) or ''
'''
new_user_real = '''    def _real_extract(self, url):
        user_name, sec_uid = self._match_id(url), None

        if not re.fullmatch(r'MS4wLjABAAAA[\\w-]{64}', user_name):
            cached_sec_uid = self._downloader.cache.load('tiktok-secuid', user_name)
            if isinstance(cached_sec_uid, str) and cached_sec_uid.startswith('MS4wLjABAAAA'):
                self.write_debug(f'Using cached TikTok secUid for watched profile @{user_name}')
                return self.playlist_result(
                    self._entries(cached_sec_uid, user_name, False), cached_sec_uid, user_name)

        if re.fullmatch(r'MS4wLjABAAAA[\\w-]{64}', user_name):
            user_name, sec_uid = None, user_name
            fail_early = True
        else:
            profile_headers = self._generate_blockbuster_headers()
            impersonate = self._auth_impersonate_arg(default=True)
            webpage = ''
            for profile_attempt in range(2):
                try:
                    webpage = self._download_webpage(
                        self._UPLOADER_URL_FORMAT % user_name, user_name,
                        'Downloading user webpage', 'Unable to download user webpage',
                        impersonate=impersonate, fatal=True, headers=profile_headers) or ''
                    break
                except ExtractorError as e:
                    status = getattr(e.cause, 'status', None)
                    if status == 403 and not profile_attempt:
                        self.report_warning(
                            'TikTok returned HTTP 403 for user webpage; retrying once after a short delay',
                            video_id=user_name)
                        time.sleep(random.uniform(2.0, 4.0))
                        profile_headers = self._generate_blockbuster_headers()
                        continue
                    self.report_warning(f'Unable to download user webpage: {e.orig_msg}', video_id=user_name)
                    webpage = ''
                    break
'''
if 'Using cached TikTok secUid for watched profile' not in text:
    text = replace_once(text, old_user_real, new_user_real, 'TikTokUserIE._real_extract', 10)

path.write_text(text, encoding='utf-8')
print(f'Patched {path}: /photo/ URLs, web-first extraction, slideshow metadata & image ext selection, secUid cache, and item_list retry')
