#!/usr/bin/env python3
"""Unit tests for custom yt-dlp patches (RedGifs, TikTok, Image formats, OnlyFans).

Run with PYTHONPATH pointing to a patched yt-dlp checkout:
    PYTHONPATH=upstream python -m unittest discover -s tests -v
"""

import json
import unittest
from unittest import mock

from yt_dlp import YoutubeDL
from yt_dlp.extractor import OnlyFansPostIE, OnlyFansUserIE
from yt_dlp.extractor.onlyfans import OnlyFansBaseIE
from yt_dlp.extractor.redgifs import RedGifsBaseIE, RedGifsIE
from yt_dlp.extractor.tiktok import TikTokBaseIE, TikTokIE, TikTokUserIE
from yt_dlp.networking.exceptions import HTTPError
from yt_dlp.utils import ExtractorError


class _FakeCache:
    def __init__(self):
        self.data = {}

    def store(self, section, key, value):
        self.data[(section, key)] = value

    def load(self, section, key, default=None):
        return self.data.get((section, key), default)


class _FakeDownloader:
    def __init__(self, params=None):
        self.params = params or {}
        self.cache = _FakeCache()


class _FakeResponse:
    def __init__(self, status, headers=None, reason='Error'):
        self.status = status
        self.headers = headers or {}
        self.reason = reason


def _make_http_error(status, headers=None):
    err = HTTPError(_FakeResponse(status, headers=headers))
    return ExtractorError(f'HTTP Error {status}', cause=err)


class RedGifsPatchTests(unittest.TestCase):
    def test_redgifs_matches_v3_domain(self):
        self.assertTrue(RedGifsIE.suitable('https://www.redgifs.com/watch/cloudyignorantghostshrimp'))
        self.assertTrue(RedGifsIE.suitable('https://v3.redgifs.com/watch/cloudyignorantghostshrimp'))
        self.assertTrue(RedGifsIE.suitable('https://v3.redgifs.com/ifr/cloudyignorantghostshrimp'))

    def test_redgifs_extracts_thumbnail_and_thumbnails_without_dead_thumbs2_fallback(self):
        ie = object.__new__(RedGifsBaseIE)
        sample = {
            'id': 'CloudyIgnorantGhostShrimp',
            'height': 720,
            'width': 1280,
            'urls': {
                'hd': 'https://media.redgifs.com/video.mp4',
                'poster': 'https://media.redgifs.com/poster.jpg?sig=1',
                'thumbnail': 'https://media.redgifs.com/thumb.jpg?sig=2',
            },
            'tags': ['test'],
        }
        info = ie._parse_gif_data(sample)
        self.assertEqual(info['thumbnail'], 'https://media.redgifs.com/poster.jpg?sig=1')
        thumb_urls = [t['url'] for t in info.get('thumbnails') or []]
        self.assertIn('https://media.redgifs.com/poster.jpg?sig=1', thumb_urls)
        self.assertIn('https://media.redgifs.com/thumb.jpg?sig=2', thumb_urls)

        no_thumb = {
            'id': 'NoThumbId',
            'height': 720,
            'width': 1280,
            'urls': {'hd': 'https://media.redgifs.com/video.mp4'},
            'tags': [],
        }
        info_no_thumb = ie._parse_gif_data(no_thumb)
        self.assertIsNone(info_no_thumb.get('thumbnail'))
        self.assertEqual(info_no_thumb.get('thumbnails') or [], [])

    def test_redgifs_call_api_401_does_not_burn_429_retry_and_handles_http_date_retry_after(self):
        ie = object.__new__(RedGifsBaseIE)
        ie._API_HEADERS = dict(RedGifsBaseIE._API_HEADERS)
        ie._API_HEADERS['authorization'] = 'Bearer expired'
        ie.report_warning = mock.MagicMock()

        calls = {'count': 0}

        def fake_fetch_token(video_id):
            ie._API_HEADERS['authorization'] = 'Bearer fresh'

        def fake_download_json(url, video_id, **kwargs):
            calls['count'] += 1
            if calls['count'] == 1:
                raise _make_http_error(401)
            if calls['count'] <= 7:
                # 6 consecutive 429s must still succeed on the 7th attempt after 401 refresh
                headers = {'Retry-After': 'Wed, 27 Dec 2026 14:00:05 GMT'} if calls['count'] == 2 else {'Retry-After': '1'}
                raise _make_http_error(429, headers=headers)
            return {'gif': {'id': video_id}}

        ie._fetch_oauth_token = fake_fetch_token
        ie._download_json = fake_download_json

        with mock.patch('yt_dlp.extractor.redgifs.time.sleep') as mock_sleep:
            data = ie._call_api('gifs/demo', 'demo')
        self.assertEqual(data, {'gif': {'id': 'demo'}})
        self.assertEqual(mock_sleep.call_count, 6)

    def test_redgifs_fetch_oauth_token_retries_on_429(self):
        ie = object.__new__(RedGifsBaseIE)
        ie._API_HEADERS = dict(RedGifsBaseIE._API_HEADERS)
        ie.report_warning = mock.MagicMock()

        attempts = {'n': 0}

        def fake_download_json(url, video_id, **kwargs):
            attempts['n'] += 1
            if attempts['n'] == 1:
                raise _make_http_error(429, headers={'Retry-After': '1'})
            return {'token': 'tok123'}

        ie._download_json = fake_download_json
        with mock.patch('yt_dlp.extractor.redgifs.time.sleep') as mock_sleep:
            ie._fetch_oauth_token('demo')
        self.assertEqual(ie._API_HEADERS['authorization'], 'Bearer tok123')
        self.assertEqual(mock_sleep.call_count, 1)

    def test_redgifs_fetch_page_paces_subsequent_pages(self):
        ie = object.__new__(RedGifsBaseIE)
        ie._downloader = _FakeDownloader()
        ie.get_param = lambda k, default=None: ie._downloader.params.get(k, default)
        ie.write_debug = mock.MagicMock()
        ie._call_api = mock.MagicMock(return_value={'gifs': []})

        with mock.patch('yt_dlp.extractor.redgifs.time.sleep') as mock_sleep:
            list(ie._fetch_page('users/u/search', 'u', {}, 0))
            self.assertEqual(mock_sleep.call_count, 0)
            list(ie._fetch_page('users/u/search', 'u', {}, 1))
            self.assertEqual(mock_sleep.call_count, 1)


class TikTokPatchTests(unittest.TestCase):
    def setUp(self):
        TikTokBaseIE._FEED_ITEM_CACHE.clear()

    def test_tiktok_user_entries_caches_feed_items_for_fast_direct_video_extraction(self):
        ydl = YoutubeDL({'quiet': True})
        user_ie = TikTokUserIE(ydl)
        user_ie._get_cookies = mock.MagicMock(return_value={})
        feed_item = {
            'id': '7723414585964809492',
            'desc': 'Cached feed clip',
            'createTime': 1700000500,
            'author': {
                'uniqueId': 'marmelatka90',
                'id': '12345',
                'nickname': 'Marmelatka',
                'secUid': 'MS4wLjABAAAAcached_secuid',
            },
            'video': {
                'id': 'v123456',
                'playAddr': 'https://v16-webapp-prime.tiktok.com/video/tos/blocked.mp4',
                'bitrateInfo': [{
                    'GearName': 'normal_1080_0',
                    'Bitrate': 900000,
                    'PlayAddr': {
                        'UrlList': [
                            'https://v16-webapp-prime.tiktok.com/video/tos/blocked.mp4',
                            'https://www.tiktok.com/aweme/v1/play/?faid=1988&video_id=v123456',
                        ],
                        'Width': 576,
                        'Height': 1024,
                    },
                }],
            },
        }
        user_ie._download_json = mock.MagicMock(return_value={
            'itemList': [feed_item],
            'hasMorePrevious': False,
        })
        entries = list(user_ie._entries('MS4wLjABAAAA' + 'e' * 64, 'marmelatka90'))
        self.assertEqual(len(entries), 1)

        # Now TikTokIE must resolve directly from cache without hitting webpage, app API, or user-feed again.
        video_ie = TikTokIE(ydl)
        video_ie._extract_web_data_and_status = mock.MagicMock(
            side_effect=AssertionError('Should reuse cached feed item instead of fetching webpage'))
        video_ie._extract_aweme_app_with_retry = mock.MagicMock(
            side_effect=AssertionError('Should reuse cached feed item instead of calling app API'))
        video_ie._extract_aweme_from_user_feed = mock.MagicMock(
            side_effect=AssertionError('Should reuse cached feed item instead of re-scanning user feed'))

        res = video_ie._real_extract('https://www.tiktok.com/@marmelatka90/video/7723414585964809492')
        self.assertEqual(res['id'], '7723414585964809492')
        self.assertEqual(res['uploader'], 'marmelatka90')
        urls = [f['url'] for f in res['formats']]
        self.assertTrue(any('www.tiktok.com/aweme/v1/play' in u for u in urls), urls)
        self.assertFalse(any('webapp-prime.tiktok.com' in u for u in urls), urls)

    def test_tiktok_cached_feed_item_with_expired_url_falls_back_to_live_extraction(self):
        ydl = YoutubeDL({'quiet': True})
        video_ie = TikTokIE(ydl)
        expired_item = {
            'id': '7723414585964809493',
            'desc': 'Expired cached clip',
            'createTime': 1700000500,
            'author': {'uniqueId': 'marmelatka90', 'id': '12345', 'nickname': 'Marmelatka'},
            'video': {
                'id': 'v123457',
                'bitrateInfo': [{
                    'GearName': 'normal_1080_0',
                    'Bitrate': 900000,
                    'PlayAddr': {
                        'UrlList': [
                            'https://www.tiktok.com/aweme/v1/play/?faid=1988&video_id=v123457&x-expires=1000000000',
                        ],
                        'Width': 576,
                        'Height': 1024,
                    },
                }],
            },
        }
        video_ie._cache_feed_item(expired_item)
        live_item = {
            'id': '7723414585964809493',
            'desc': 'Fresh live clip',
            'author': {'uniqueId': 'marmelatka90', 'id': '12345', 'nickname': 'Marmelatka'},
            'video': {
                'id': 'v123457',
                'playAddr': 'https://v16-webapp-prime.tiktok.com/video/tos/fresh.mp4',
            },
        }
        video_ie._extract_web_data_and_status = mock.MagicMock(return_value=(live_item, 0))

        res = video_ie._real_extract('https://www.tiktok.com/@marmelatka90/video/7723414585964809493')
        video_ie._extract_web_data_and_status.assert_called_once()
        self.assertEqual(res['title'], 'Fresh live clip')
        self.assertNotIn('7723414585964809493', TikTokBaseIE._FEED_ITEM_CACHE)

    def test_tiktok_cached_feed_item_without_aweme_play_url_falls_back_to_live_extraction(self):
        ydl = YoutubeDL({'quiet': True})
        video_ie = TikTokIE(ydl)
        webapp_prime_only = {
            'id': '7723414585964809494',
            'desc': 'No aweme play url',
            'createTime': 1700000500,
            'author': {'uniqueId': 'marmelatka90', 'id': '12345', 'nickname': 'Marmelatka'},
            'video': {
                'id': 'v123458',
                'playAddr': 'https://v16-webapp-prime.tiktok.com/video/tos/needs-ssr-token.mp4',
            },
        }
        video_ie._cache_feed_item(webapp_prime_only)
        live_item = {
            'id': '7723414585964809494',
            'desc': 'Fresh SSR clip',
            'author': {'uniqueId': 'marmelatka90', 'id': '12345', 'nickname': 'Marmelatka'},
            'video': {
                'id': 'v123458',
                'playAddr': 'https://v16-webapp-prime.tiktok.com/video/tos/fresh-with-token.mp4',
            },
        }
        video_ie._extract_web_data_and_status = mock.MagicMock(return_value=(live_item, 0))

        res = video_ie._real_extract('https://www.tiktok.com/@marmelatka90/video/7723414585964809494')
        video_ie._extract_web_data_and_status.assert_called_once()
        self.assertEqual(res['title'], 'Fresh SSR clip')

    def test_tiktok_evict_cached_feed_item_forces_fresh_extraction(self):
        ydl = YoutubeDL({'quiet': True})
        video_ie = TikTokIE(ydl)
        cached = {
            'id': '7723414585964809495',
            'desc': 'Cached clip',
            'author': {'uniqueId': 'marmelatka90', 'id': '12345', 'nickname': 'Marmelatka'},
            'video': {
                'id': 'v123459',
                'bitrateInfo': [{
                    'PlayAddr': {
                        'UrlList': ['https://www.tiktok.com/aweme/v1/play/?faid=1988&video_id=v123459'],
                        'Width': 576,
                        'Height': 1024,
                    },
                }],
            },
        }
        video_ie._cache_feed_item(cached)
        TikTokBaseIE._evict_cached_feed_item('7723414585964809495')
        self.assertNotIn('7723414585964809495', TikTokBaseIE._FEED_ITEM_CACHE)


    def test_tiktok_matches_photo_urls(self):
        self.assertTrue(TikTokIE.suitable('https://www.tiktok.com/@user/video/7604865440145280263'))
        self.assertTrue(TikTokIE.suitable('https://www.tiktok.com/@user/photo/7604865440145280263'))
        self.assertTrue(TikTokIE.suitable('https://www.tiktok.com/share/photo/7604865440145280263'))
        self.assertTrue(TikTokIE.suitable('https://www.tiktokv.com/share/photo/7604865440145280263/'))

    def test_tiktok_uses_web_first_when_no_explicit_app_info(self):
        ydl = YoutubeDL({'quiet': True})
        ie = TikTokIE(ydl)
        ie._extract_aweme_app = mock.MagicMock(side_effect=AssertionError('Should not call app API first by default'))
        ie._extract_web_data_and_status = mock.MagicMock(return_value=({'id': '7604865440145280263'}, 0))
        ie._parse_aweme_video_web = mock.MagicMock(return_value={'id': '7604865440145280263'})

        res = ie._real_extract('https://www.tiktok.com/@creator/photo/7604865440145280263')
        self.assertEqual(res['id'], '7604865440145280263')
        ie._extract_aweme_app.assert_not_called()
        called_url = ie._extract_web_data_and_status.call_args[0][0]
        # TikTok SSR only populates webapp.video-detail on /video/<id>, even for photo slideshows.
        self.assertEqual(called_url, 'https://www.tiktok.com/@creator/video/7604865440145280263')

    def test_tiktok_web_failure_falls_back_to_app_then_user_feed(self):
        ydl = YoutubeDL({'quiet': True})
        ie = TikTokIE(ydl)
        ie._extract_web_data_and_status = mock.MagicMock(side_effect=ExtractorError('Web blocked'))
        ie._extract_aweme_app_with_retry = mock.MagicMock(side_effect=ExtractorError('App empty'))
        ie._extract_aweme_from_user_feed = mock.MagicMock(return_value={'id': '7604865440145280263'})
        ie._parse_aweme_video_web = mock.MagicMock(return_value={'id': '7604865440145280263', 'title': 'ok'})

        res = ie._real_extract('https://www.tiktok.com/@creator/video/7604865440145280263')
        self.assertEqual(res['title'], 'ok')
        ie._extract_aweme_app_with_retry.assert_called_once_with('7604865440145280263', fallback_app_info=True)
        ie._extract_aweme_from_user_feed.assert_called_once()

    def test_tiktok_slideshow_app_prefers_compatible_image_ext_keeps_metadata_and_caches_secuid(self):
        ie = object.__new__(TikTokBaseIE)
        ie._downloader = _FakeDownloader()
        ie.write_debug = mock.MagicMock()

        sample = {
            'aweme_id': '123456789',
            'desc': 'test slideshow',
            'create_time': 1700000000,
            'author': {
                'unique_id': 'alice',
                'uid': '999',
                'nickname': 'Alice',
                'sec_uid': 'MS4wLjABAAAA_test_secuid_app_123456',
            },
            'image_post_info': {
                'images': [
                    {
                        'display_image': {
                            'url_list': [
                                'https://p16.tiktokcdn.com/img1~tplv-photomode-image.heic?x=1',
                                'https://p16.tiktokcdn.com/img1~tplv-photomode-image.jpeg?x=1',
                            ],
                        },
                    },
                    {
                        'download_url': {
                            'url_list': [
                                'https://p16.tiktokcdn.com/img2~tplv-tiktokx-origin.image?x=2',
                            ],
                        },
                    },
                ],
            },
        }
        result = ie._parse_aweme_slideshow_app(sample)
        self.assertEqual(result['_type'], 'playlist')
        self.assertEqual(result['uploader'], 'alice')
        self.assertEqual(result['channel_id'], 'MS4wLjABAAAA_test_secuid_app_123456')
        entries = list(result['entries'])
        self.assertEqual(len(entries), 2)
        self.assertIn('.jpeg', entries[0]['formats'][0]['url'])
        self.assertEqual(entries[0]['formats'][0]['ext'], 'jpeg')
        self.assertEqual(entries[1]['formats'][0]['ext'], 'jpg')
        self.assertEqual(entries[0]['formats'][0]['format_id'], 'tiktok_image')
        self.assertEqual(entries[0]['uploader'], 'alice')
        self.assertEqual(entries[0]['timestamp'], 1700000000)
        self.assertEqual(
            ie._downloader.cache.load('tiktok-secuid', 'alice'),
            'MS4wLjABAAAA_test_secuid_app_123456',
        )

    def test_tiktok_slideshow_web_prefers_compatible_image_ext_keeps_metadata_and_caches_secuid(self):
        ie = object.__new__(TikTokBaseIE)
        ie._downloader = _FakeDownloader()
        ie.write_debug = mock.MagicMock()

        sample = {
            'id': '987654321',
            'desc': 'web slideshow',
            'createTime': 1700000123,
            'author': {
                'uniqueId': 'bob',
                'id': '777',
                'nickname': 'Bob',
                'secUid': 'MS4wLjABAAAA_test_secuid_web_654321',
            },
            'imagePost': {
                'images': [
                    {
                        'imageURL': {
                            'urlList': [
                                'https://p16.tiktokcdn.com/a~tplv-tiktokx-origin.image?a=1',
                                'https://p16.tiktokcdn.com/a~tplv-photomode-image.webp?a=1',
                            ],
                        },
                    },
                ],
            },
        }
        result = ie._parse_aweme_slideshow_web(
            sample, 'https://www.tiktok.com/@bob/photo/987654321', '987654321')
        self.assertEqual(result['_type'], 'playlist')
        entries = list(result['entries'])
        self.assertEqual(len(entries), 1)
        self.assertIn('.webp', entries[0]['formats'][0]['url'])
        self.assertEqual(entries[0]['formats'][0]['ext'], 'webp')
        self.assertEqual(entries[0]['formats'][0]['format_id'], 'tiktok_image')
        self.assertEqual(entries[0]['uploader'], 'bob')
        self.assertEqual(entries[0]['timestamp'], 1700000123)
        self.assertEqual(
            ie._downloader.cache.load('tiktok-secuid', 'bob'),
            'MS4wLjABAAAA_test_secuid_web_654321',
        )

    def test_tiktok_auth_respects_custom_user_agent(self):
        ydl = YoutubeDL({'quiet': True, 'http_headers': {'User-Agent': 'CustomBrowser/157.0'}})
        ie = TikTokIE(ydl)
        ie._get_cookies = mock.MagicMock(return_value={'sessionid': mock.MagicMock(value='abc')})
        ie._download_webpage_handle = mock.MagicMock(return_value=False)

        ie._extract_web_data_and_status('https://www.tiktok.com/@u/video/1', '1', fatal=False)
        _, kwargs = ie._download_webpage_handle.call_args
        # Must NOT override user's custom User-Agent with browser impersonation
        self.assertIsNone(kwargs.get('impersonate'))

    def test_default_user_agent_keeps_impersonation_enabled(self):
        ydl = YoutubeDL({'quiet': True})
        tiktok_ie = TikTokIE(ydl)
        tiktok_ie._get_cookies = mock.MagicMock(return_value={})
        tiktok_ie._download_webpage_handle = mock.MagicMock(return_value=False)

        tiktok_ie._extract_web_data_and_status('https://www.tiktok.com/@u/video/1', '1', fatal=False)
        _, kwargs = tiktok_ie._download_webpage_handle.call_args
        self.assertTrue(kwargs.get('impersonate'))

        of_ie = OnlyFansBaseIE(ydl)
        self.assertTrue(of_ie._impersonate_arg())

    def test_tiktok_user_entries_retries_empty_api_response(self):
        ydl = YoutubeDL({'quiet': True, 'extractor_retries': 2})
        ie = TikTokUserIE(ydl)
        ie._get_cookies = mock.MagicMock(return_value={})

        calls = {'n': 0}

        def fake_download_json(*args, **kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                raise ExtractorError('Unable to parse JSON', cause=json.JSONDecodeError('Expecting value', '', 0))
            return {
                'itemList': [{'id': '111', 'createTime': 1700000000}],
                'hasMorePrevious': False,
            }

        ie._download_json = fake_download_json
        entries = list(ie._entries('MS4wLjABAAAA' + 'a' * 64, 'testuser'))
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['id'], '111')
        self.assertEqual(calls['n'], 2)

    def test_tiktok_user_reuses_cached_secuid(self):
        ydl = YoutubeDL({'quiet': True})
        ie = TikTokUserIE(ydl)
        ie._downloader.cache = _FakeCache()
        sec_uid = 'MS4wLjABAAAA' + 'x' * 64
        ie._downloader.cache.store('tiktok-secuid', 'watched_creator', sec_uid)
        ie._download_webpage = mock.MagicMock(side_effect=AssertionError('Should reuse cached secUid'))
        ie._entries = mock.MagicMock(return_value=iter([]))

        res = ie._real_extract('https://www.tiktok.com/@watched_creator')
        self.assertEqual(res['id'], sec_uid)
        ie._entries.assert_called_once_with(sec_uid, 'watched_creator', False)

    def test_tiktok_user_entries_paces_pages_and_retries_429(self):
        ydl = YoutubeDL({'quiet': True, 'extractor_retries': 2})
        ie = TikTokUserIE(ydl)
        ie._get_cookies = mock.MagicMock(return_value={})

        calls = {'n': 0}

        def fake_download_json(*args, **kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                return {
                    'itemList': [{'id': '101', 'createTime': 1700000100}],
                    'hasMorePrevious': True,
                }
            if calls['n'] == 2:
                raise _make_http_error(429)
            return {
                'itemList': [{'id': '102', 'createTime': 1700000000}],
                'hasMorePrevious': False,
            }

        ie._download_json = fake_download_json
        with mock.patch('yt_dlp.extractor.tiktok.time.sleep') as sleep_mock:
            entries = list(ie._entries('MS4wLjABAAAA' + 'b' * 64, 'testuser'))

        self.assertEqual([e['id'] for e in entries], ['101', '102'])
        self.assertEqual(calls['n'], 3)
        # Page 2 pacing sleep + HTTP 429 backoff sleep
        self.assertGreaterEqual(sleep_mock.call_count, 2)

    def test_tiktok_user_entries_preserves_collected_items_when_429_persists_on_later_page(self):
        ydl = YoutubeDL({'quiet': True, 'extractor_retries': 1})
        ie = TikTokUserIE(ydl)
        ie._get_cookies = mock.MagicMock(return_value={})

        calls = {'n': 0}

        def fake_download_json(*args, **kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                return {
                    'itemList': [
                        {'id': '201', 'createTime': 1700000200},
                        {'id': '202', 'createTime': 1700000100},
                    ],
                    'hasMorePrevious': True,
                }
            raise _make_http_error(429)

        ie._download_json = fake_download_json
        with mock.patch('yt_dlp.extractor.tiktok.time.sleep'):
            entries = list(ie._entries('MS4wLjABAAAA' + 'c' * 64, 'testuser'))

        self.assertEqual([e['id'] for e in entries], ['201', '202'])
        self.assertEqual(calls['n'], 3)  # page 1 + page 2 attempt 1 + page 2 retry 1

    def test_tiktok_user_entries_retries_transient_transport_error(self):
        from yt_dlp.networking.exceptions import TransportError

        ydl = YoutubeDL({'quiet': True, 'extractor_retries': 2})
        ie = TikTokUserIE(ydl)
        ie._get_cookies = mock.MagicMock(return_value={})

        calls = {'n': 0}

        def fake_download_json(*args, **kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                raise ExtractorError(
                    'Unable to download JSON metadata',
                    cause=TransportError("Failed to resolve 'www.tiktok.com' ([Errno 7] No address associated with hostname)"),
                )
            return {
                'itemList': [{'id': '301', 'createTime': 1700000300}],
                'hasMorePrevious': False,
            }

        ie._download_json = fake_download_json
        with mock.patch('yt_dlp.extractor.tiktok.time.sleep') as sleep_mock:
            entries = list(ie._entries('MS4wLjABAAAA' + 'd' * 64, 'testuser'))

        self.assertEqual([e['id'] for e in entries], ['301'])
        self.assertEqual(calls['n'], 2)
        self.assertEqual(sleep_mock.call_count, 1)

    def test_tiktok_extracts_mobile_reflow_video_detail(self):
        ydl = YoutubeDL({'quiet': True})
        ie = TikTokIE(ydl)
        reflow_payload = {
            '__DEFAULT_SCOPE__': {
                'webapp.reflow.video.detail': {
                    'statusCode': 0,
                    'itemInfo': {
                        'itemStruct': {
                            'id': '7723414585964809492',
                            'author': {
                                'uniqueId': 'marmelatka90',
                                'secUid': 'MS4wLjABAAAAreflow_secuid_test',
                            },
                            'video': {'playAddr': 'https://cdn.example.invalid/v.mp4'},
                        },
                    },
                },
            },
        }
        html = (
            '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
            + json.dumps(reflow_payload)
            + '</script>'
        )
        fake_urlh = mock.MagicMock(url='https://www.tiktok.com/@marmelatka90/video/7723414585964809492', extensions={})
        ie._download_webpage_handle = mock.MagicMock(return_value=(html, fake_urlh))

        video_data, status = ie._extract_web_data_and_status(
            'https://www.tiktok.com/@marmelatka90/video/7723414585964809492', '7723414585964809492')
        self.assertEqual(status, 0)
        self.assertEqual(video_data['id'], '7723414585964809492')
        self.assertEqual(video_data['author']['secUid'], 'MS4wLjABAAAAreflow_secuid_test')

    def test_tiktok_empty_status_zero_falls_back_to_app_then_user_feed(self):
        ydl = YoutubeDL({'quiet': True})
        ie = TikTokIE(ydl)
        ie._extract_web_data_and_status = mock.MagicMock(return_value=(None, 0))
        ie._extract_aweme_app_with_retry = mock.MagicMock(side_effect=ExtractorError('App empty'))
        ie._extract_aweme_from_user_feed = mock.MagicMock(return_value={'id': '7723414585964809492'})
        ie._parse_aweme_video_web = mock.MagicMock(return_value={'id': '7723414585964809492', 'title': 'recovered'})

        res = ie._real_extract('https://www.tiktok.com/@marmelatka90/video/7723414585964809492')
        self.assertEqual(res['title'], 'recovered')
        ie._extract_aweme_app_with_retry.assert_called_once_with('7723414585964809492', fallback_app_info=True)
        ie._extract_aweme_from_user_feed.assert_called_once()

    def test_tiktok_user_retries_once_on_403_before_embed_fallback(self):
        ydl = YoutubeDL({'quiet': True})
        ie = TikTokUserIE(ydl)
        ie._downloader.cache = _FakeCache()
        sec_uid = 'MS4wLjABAAAA' + 'z' * 64
        profile_html = (
            '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
            + json.dumps({
                '__DEFAULT_SCOPE__': {
                    'webapp.user-detail': {
                        'statusCode': 0,
                        'userInfo': {
                            'user': {'secUid': sec_uid},
                            'stats': {'videoCount': 10},
                        },
                    },
                },
            })
            + '</script>'
        )
        attempts = {'n': 0}

        def fake_download_webpage(*args, **kwargs):
            attempts['n'] += 1
            if attempts['n'] == 1:
                raise _make_http_error(403)
            return profile_html

        ie._download_webpage = fake_download_webpage
        ie._entries = mock.MagicMock(return_value=iter([]))

        with mock.patch('yt_dlp.extractor.tiktok.time.sleep') as mock_sleep:
            res = ie._real_extract('https://www.tiktok.com/@marmelatka90')

        self.assertEqual(attempts['n'], 2)
        self.assertEqual(mock_sleep.call_count, 1)
        self.assertEqual(res['id'], sec_uid)

    def test_tiktok_user_feed_fallback_prefers_aweme_play_urls(self):
        ydl = YoutubeDL({'quiet': True})
        ie = TikTokIE(ydl)
        feed_item = {
            'id': '7723414585964809492',
            'desc': 'demo',
            'createTime': 1798247608,
            'author': {
                'uniqueId': 'marmelatka90',
                'id': '123',
                'nickname': 'Marmelatka',
                'secUid': 'MS4wLjABAAAA_feed_test_secuid',
            },
            'video': {
                'width': 576,
                'height': 1024,
                'duration': 11,
                'playAddr': 'https://v16-webapp-prime.us.tiktok.com/video/tos/dead-play',
                'downloadAddr': 'https://v16-webapp-prime.us.tiktok.com/video/tos/dead-dl',
                'bitrateInfo': [
                    {
                        'PlayAddr': {
                            'UrlKey': 'v14044g50000_bytevc1_540p_560195',
                            'DataSize': 818025,
                            'UrlList': [
                                'https://v16-webapp-prime.us.tiktok.com/video/tos/dead1',
                                'https://v19-webapp-prime.us.tiktok.com/video/tos/dead2',
                                'https://www.tiktok.com/aweme/v1/play/?faid=1988&file_id=abc123&is_play_url=1&item_id=7723414585964809492',
                            ],
                        },
                    },
                    {
                        'PlayAddr': {
                            'UrlKey': 'v14044g50000_h264_540p_330481',
                            'DataSize': 482585,
                            'UrlList': [
                                'https://v16-webapp-prime.us.tiktok.com/video/tos/dead3',
                                'https://www.tiktok.com/aweme/v1/play/?faid=1988&file_id=def456&is_play_url=1&item_id=7723414585964809492',
                            ],
                        },
                    },
                ],
            },
            'music': {
                'playUrl': 'https://v19.tiktokcdn-us.com/music.mp3',
            },
        }
        ie._extract_web_data_and_status = mock.MagicMock(side_effect=ExtractorError('HTTP Error 403'))
        ie._extract_aweme_app_with_retry = mock.MagicMock(side_effect=ExtractorError('App empty'))
        ie._extract_aweme_from_user_feed = mock.MagicMock(return_value=feed_item)

        res = ie._real_extract('https://www.tiktok.com/@marmelatka90/video/7723414585964809492')
        video_formats = [f for f in res['formats'] if f.get('vcodec') != 'none']
        self.assertEqual(len(video_formats), 2)
        self.assertTrue(all('www.tiktok.com/aweme/v1/play/' in f['url'] for f in video_formats))
        self.assertTrue(all((f.get('http_headers') or {}).get('Referer') == 'https://www.tiktok.com/' for f in video_formats))
        # Audio stream on tiktokcdn is preserved alongside aweme/v1/play video streams
        self.assertTrue(any(f.get('format_id') == 'audio' for f in res['formats']))




class ImageDefaultFormatTests(unittest.TestCase):
    def test_image_format_selected_with_default_and_explicit_format_specs(self):
        ydl = YoutubeDL({'quiet': True})
        for format_id in ('tiktok_image', 'onlyfans_image'):
            info = {
                'formats': [{
                    'format_id': format_id,
                    'url': 'https://example.invalid/image.jpg',
                    'ext': 'jpg',
                    'vcodec': 'none',
                    'acodec': 'none',
                }],
            }
            default_spec = ydl._default_format_spec(info)
            self.assertEqual(default_spec, format_id)

            for spec in (
                default_spec,
                'best',
                'b',
                'bv*+ba/b',
                'bestvideo+bestaudio/best',
                'best[height<=1080]',
            ):
                selected = ydl._select_formats(info['formats'], ydl.build_format_selector(spec))
                self.assertEqual(len(selected), 1, f'Failed for {format_id} with -f {spec}')
                self.assertEqual(selected[0]['format_id'], format_id)

        # Ensure normal video formats are NOT hijacked by image fallback
        video_formats = [{
            'format_id': '1080p',
            'url': 'https://example.invalid/video.mp4',
            'ext': 'mp4',
            'vcodec': 'h264',
            'acodec': 'aac',
            'height': 1080,
        }]
        impossible = ydl._select_formats(video_formats, ydl.build_format_selector('best[height<=360]'))
        self.assertEqual(impossible, [])


class OnlyFansPatchTests(unittest.TestCase):
    def test_onlyfans_registered_in_extractors(self):
        self.assertTrue(OnlyFansPostIE.suitable('https://onlyfans.com/123456/creator'))
        self.assertTrue(OnlyFansUserIE.suitable('https://onlyfans.com/creator'))
        self.assertFalse(OnlyFansUserIE.suitable('https://onlyfans.com/my/settings'))

    def test_onlyfans_user_pagination_handles_infinite_dict_and_tail_marker(self):
        ydl = YoutubeDL({'quiet': True})
        ie = OnlyFansUserIE(ydl)
        pages = [
            {
                'list': [{
                    'id': 101,
                    'text': 'post 1',
                    'postedAtPrecise': '1700000100.000000',
                    'media': [{
                        'id': 1001,
                        'type': 'photo',
                        'canView': True,
                        'files': {'full': {'url': 'https://cdn.example.invalid/p1.jpg'}},
                    }],
                }],
                'hasMore': True,
                'tailMarker': '1700000100.000000',
            },
            {
                'list': [{
                    'id': 102,
                    'text': 'post 2',
                    'postedAtPrecise': '1700000200.000000',
                    'media': [{
                        'id': 1002,
                        'type': 'video',
                        'canView': True,
                        'files': {'full': {'url': 'https://cdn.example.invalid/v2.mp4'}},
                    }],
                }],
                'hasMore': False,
                'tailMarker': '1700000200.000000',
            },
        ]
        seen_queries = []

        def fake_signed_json(url, video_id, *, note=None, query=None):
            seen_queries.append(dict(query or {}))
            return pages[len(seen_queries) - 1]

        ie._signed_json = fake_signed_json
        entries = list(ie._entries(42, 'creator'))
        self.assertEqual([e['id'] for e in entries], ['1001', '1002'])
        self.assertEqual(len(seen_queries), 2)
        self.assertEqual(seen_queries[1].get('afterPublishTime'), '1700000100.000000')

    def test_onlyfans_rules_cached_across_requests(self):
        ydl = YoutubeDL({'quiet': True})
        ie = OnlyFansBaseIE(ydl)
        ie._get_cookies = mock.MagicMock(return_value={
            'auth_id': mock.MagicMock(value='12345'),
            'sess': mock.MagicMock(value='sessval'),
            'x-bc': mock.MagicMock(value='xbc' * 15),
        })
        rules_payload = {
            'static_param': 'static',
            'format': '1:{}:{:x}:2',
            'checksum_indexes': [0, 1],
            'checksum_constant': 10,
            'app_token': 'tok',
            'remove_headers': ['user-id'],
        }

        download_calls = []

        def fake_download_json(url, video_id, **kwargs):
            download_calls.append(url)
            if url == ie._RULES_URL:
                return rules_payload
            return {'ok': True}

        ie._download_json = fake_download_json
        ie._signed_json('https://onlyfans.com/api2/v2/users/alice', 'alice')
        ie._signed_json('https://onlyfans.com/api2/v2/users/1/posts', 'alice')

        rules_fetches = [u for u in download_calls if u == ie._RULES_URL]
        self.assertEqual(len(rules_fetches), 1)

    def test_onlyfans_media_entries_handles_photo_video_gif_audio_and_dict_source(self):
        ie = object.__new__(OnlyFansBaseIE)
        post = {
            'id': 500,
            'text': 'mixed post',
            'postedAtPrecise': '1700000500.000000',
            'author': {'id': 9, 'username': 'creator'},
            'media': [
                {
                    'id': 1,
                    'type': 'photo',
                    'canView': True,
                    'files': {
                        'full': {'url': 'https://cdn.example.invalid/photo_no_ext?Policy=abc'},
                        'thumb': {'url': 'https://cdn.example.invalid/thumb.jpg'},
                    },
                },
                {
                    'id': 2,
                    'type': 'gif',
                    'canView': True,
                    'source': {'source': 'https://cdn.example.invalid/anim.mp4'},
                },
                {
                    'id': 3,
                    'type': 'audio',
                    'canView': True,
                    'files': {'full': {'url': 'https://cdn.example.invalid/voice.mp3'}},
                },
                {
                    'id': 4,
                    'type': 'photo',
                    'canView': False,
                    'files': {'preview': {'url': 'https://cdn.example.invalid/locked.jpg'}},
                },
            ],
        }
        entries = ie._media_entries(post, 'creator')
        self.assertEqual(len(entries), 3)

        photo, gif, audio = entries
        self.assertEqual(photo['formats'][0]['format_id'], 'onlyfans_image')
        self.assertEqual(photo['formats'][0]['ext'], 'jpg')
        self.assertEqual(photo.get('thumbnail'), 'https://cdn.example.invalid/thumb.jpg')

        self.assertEqual(gif['url'], 'https://cdn.example.invalid/anim.mp4')
        self.assertEqual(gif['ext'], 'mp4')

        self.assertEqual(audio['url'], 'https://cdn.example.invalid/voice.mp3')
        self.assertEqual(audio['ext'], 'mp3')
        self.assertEqual(audio['vcodec'], 'none')


if __name__ == '__main__':
    unittest.main()
