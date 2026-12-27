#!/usr/bin/env python3
from pathlib import Path
import sys

path = Path('yt_dlp/extractor/redgifs.py')
text = path.read_text(encoding='utf-8')
changed = False

# 1. Imports for pacing, jitter, and RFC 7231 Retry-After HTTP-date parsing.
if 'import email.utils\n' not in text or 'import random\n' not in text or 'import time\n' not in text:
    old_imports = 'import functools\nimport urllib.parse\n'
    new_imports = (
        'import datetime\n'
        'import email.utils\n'
        'import functools\n'
        'import random\n'
        'import time\n'
        'import urllib.parse\n'
    )
    if old_imports not in text:
        print('ERROR: Could not locate RedGifs import block.', file=sys.stderr)
        sys.exit(2)
    text = text.replace(old_imports, new_imports, 1)
    changed = True

# 2. Thumbnails from API fields (both thumbnail + thumbnails list; no dead unsigned thumbs2 fallback).
old_return = """            'age_limit': 18,
            'formats': formats,
"""
new_return = """            'age_limit': 18,
            **self._extract_thumbnails(gif_data),
            'formats': formats,
"""

if '**self._extract_thumbnails(gif_data),' not in text:
    if old_return not in text:
        print('ERROR: Could not locate expected RedGifs return block.', file=sys.stderr)
        print('Upstream redgifs.py probably changed; update patch_redgifs.py.', file=sys.stderr)
        sys.exit(3)
    text = text.replace(old_return, new_return, 1)
    changed = True

# 3. Retry helper, _extract_thumbnails, 429-safe _fetch_oauth_token and _call_api.
old_auth_and_api = '''    def _fetch_oauth_token(self, video_id):
        # https://github.com/Redgifs/api/wiki/Temporary-tokens
        auth = self._download_json('https://api.redgifs.com/v2/auth/temporary',
                                   video_id, note='Fetching temporary token')
        if not auth.get('token'):
            raise ExtractorError('Unable to get temporary token')
        self._API_HEADERS['authorization'] = f'Bearer {auth["token"]}'

    def _call_api(self, ep, video_id, **kwargs):
        for first_attempt in True, False:
            if 'authorization' not in self._API_HEADERS:
                self._fetch_oauth_token(video_id)
            try:
                headers = dict(self._API_HEADERS)
                headers['x-customheader'] = f'https://www.redgifs.com/watch/{video_id}'
                data = self._download_json(
                    f'https://api.redgifs.com/v2/{ep}', video_id, headers=headers, **kwargs)
                break
            except ExtractorError as e:
                if first_attempt and isinstance(e.cause, HTTPError) and e.cause.status == 401:
                    del self._API_HEADERS['authorization']  # refresh the token
                    continue
                raise
'''

new_auth_and_api = '''    @staticmethod
    def _extract_thumbnails(gif_data):
        urls_dict = gif_data.get('urls') or {}
        candidates = (
            ('poster', urls_dict.get('poster')),
            ('thumbnail', urls_dict.get('thumbnail')),
            ('poster', gif_data.get('poster')),
            ('thumbnail', gif_data.get('thumbnail')),
            ('poster', gif_data.get('posterUrl')),
            ('thumbnail', gif_data.get('thumbnailUrl')),
            ('mobile_poster', gif_data.get('mobilePosterUrl')),
        )
        thumbnails = []
        seen = set()
        for thumb_id, url in candidates:
            if isinstance(url, str) and url and url not in seen:
                seen.add(url)
                thumbnails.append({'id': thumb_id, 'url': url})
        return {
            'thumbnail': thumbnails[0]['url'] if thumbnails else None,
            'thumbnails': thumbnails,
        }

    @staticmethod
    def _parse_retry_after(response):
        raw = None
        try:
            raw = response.headers.get('Retry-After')
        except AttributeError:
            return None
        if not raw:
            return None
        raw = str(raw).strip()
        try:
            return max(0.0, min(120.0, float(raw)))
        except ValueError:
            pass
        try:
            dt = email.utils.parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return max(0.0, min(120.0, dt.timestamp() - time.time()))
        except (TypeError, ValueError, OverflowError):
            return None

    def _sleep_for_429(self, response, retry_index, max_retries, context):
        retry_after = self._parse_retry_after(response)
        delay = retry_after if retry_after is not None else min(60.0, 5.0 * (2 ** retry_index))
        delay += random.uniform(0.5, 2.0)
        self.report_warning(
            f'RedGifs {context} rate limit (HTTP 429); retrying in {delay:.1f}s '
            f'({retry_index + 1}/{max_retries})')
        time.sleep(delay)

    def _fetch_oauth_token(self, video_id):
        # https://github.com/Redgifs/api/wiki/Temporary-tokens
        max_429_retries = 6
        rate_limit_retries = 0
        while True:
            try:
                auth = self._download_json(
                    'https://api.redgifs.com/v2/auth/temporary',
                    video_id, note='Fetching temporary token')
                break
            except ExtractorError as e:
                if (
                    isinstance(e.cause, HTTPError)
                    and e.cause.status == 429
                    and rate_limit_retries < max_429_retries
                ):
                    self._sleep_for_429(
                        e.cause.response, rate_limit_retries, max_429_retries, 'auth')
                    rate_limit_retries += 1
                    continue
                raise
        if not auth.get('token'):
            raise ExtractorError('Unable to get temporary token')
        self._API_HEADERS['authorization'] = f'Bearer {auth["token"]}'

    def _call_api(self, ep, video_id, **kwargs):
        auth_refreshed = False
        max_429_retries = 6
        rate_limit_retries = 0
        while True:
            if 'authorization' not in self._API_HEADERS:
                self._fetch_oauth_token(video_id)
            try:
                headers = dict(self._API_HEADERS)
                headers['x-customheader'] = f'https://www.redgifs.com/watch/{video_id}'
                data = self._download_json(
                    f'https://api.redgifs.com/v2/{ep}', video_id, headers=headers, **kwargs)
                break
            except ExtractorError as e:
                if isinstance(e.cause, HTTPError) and e.cause.status == 401 and not auth_refreshed:
                    self._API_HEADERS.pop('authorization', None)  # refresh the token once
                    auth_refreshed = True
                    continue
                if (
                    isinstance(e.cause, HTTPError)
                    and e.cause.status == 429
                    and rate_limit_retries < max_429_retries
                ):
                    self._sleep_for_429(
                        e.cause.response, rate_limit_retries, max_429_retries, 'API')
                    rate_limit_retries += 1
                    continue
                raise
'''

if 'def _sleep_for_429(' not in text:
    if old_auth_and_api not in text:
        print('ERROR: Could not locate RedGifs _fetch_oauth_token/_call_api block.', file=sys.stderr)
        print('Upstream redgifs.py probably changed; update patch_redgifs.py.', file=sys.stderr)
        sys.exit(4)
    text = text.replace(old_auth_and_api, new_auth_and_api, 1)
    changed = True

# 4. Polite page-to-page pacing for large playlists (unless user already configured sleep_interval_requests).
old_fetch_page = '''    def _fetch_page(self, ep, video_id, query, page):
        query['page'] = page + 1
        data = self._call_api(
            ep, video_id, query=query, note=f'Downloading JSON metadata page {page + 1}')

        for entry in data['gifs']:
            yield self._parse_gif_data(entry)
'''

new_fetch_page = '''    def _fetch_page(self, ep, video_id, query, page):
        query['page'] = page + 1
        # Pace large playlists proactively when --sleep-requests is not set.
        if page and not (self.get_param('sleep_interval_requests') or 0):
            delay = random.uniform(1.0, 2.0)
            self.write_debug(f'RedGifs playlist pacing: sleeping {delay:.1f}s before page {page + 1}')
            time.sleep(delay)
        data = self._call_api(
            ep, video_id, query=query, note=f'Downloading JSON metadata page {page + 1}')

        for entry in data['gifs']:
            yield self._parse_gif_data(entry)
'''

if 'RedGifs playlist pacing:' not in text:
    if old_fetch_page not in text:
        print('ERROR: Could not locate RedGifs _fetch_page block.', file=sys.stderr)
        sys.exit(5)
    text = text.replace(old_fetch_page, new_fetch_page, 1)
    changed = True

# 5. Match v3.redgifs.com in addition to www.redgifs.com / redgifs.com.
for old_re, new_re, label in (
    (
        r"_VALID_URL = r'https?://(?:(?:www\.)?redgifs\.com/(?:watch|ifr)/|thumbs2\.redgifs\.com/)(?P<id>[^-/?#\.]+)'",
        r"_VALID_URL = r'https?://(?:(?:(?:www|v3)\.)?redgifs\.com/(?:watch|ifr)/|thumbs2\.redgifs\.com/)(?P<id>[^-/?#\.]+)'",
        'RedGifsIE._VALID_URL',
    ),
    (
        r"_VALID_URL = r'https?://(?:www\.)?redgifs\.com/browse\?(?P<query>[^#]+)'",
        r"_VALID_URL = r'https?://(?:(?:www|v3)\.)?redgifs\.com/browse\?(?P<query>[^#]+)'",
        'RedGifsSearchIE._VALID_URL',
    ),
    (
        r"_VALID_URL = r'https?://(?:www\.)?redgifs\.com/users/(?P<username>[^/?#]+)(?:\?(?P<query>[^#]+))?'",
        r"_VALID_URL = r'https?://(?:(?:www|v3)\.)?redgifs\.com/users/(?P<username>[^/?#]+)(?:\?(?P<query>[^#]+))?'",
        'RedGifsUserIE._VALID_URL',
    ),
):
    if new_re not in text:
        if old_re not in text:
            print(f'ERROR: Could not locate {label}.', file=sys.stderr)
            sys.exit(6)
        text = text.replace(old_re, new_re, 1)
        changed = True

if changed:
    path.write_text(text, encoding='utf-8')
    print(f'Patched {path}: v3 domain, API thumbnails, playlist pacing, and HTTP 429 backoff')
else:
    print('RedGifs patches already present')
