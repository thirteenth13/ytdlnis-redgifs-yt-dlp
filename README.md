# Custom patched yt-dlp source (RedGifs, TikTok, OnlyFans)

This repository builds the current upstream **yt-dlp** (`master`) with four focused patches tailored for Android front-ends (YTDLnis, Seal, GDL/media_downloader) and CLI usage.

## Patches included

### 1. RedGifs (`patch_redgifs.py`)
- Extracts `thumbnail` and `thumbnails` directly from RedGifs API fields (`urls.poster`, `urls.thumbnail`, etc.) without emitting dead unsigned `thumbs2.redgifs.com` fallback URLs.
- Supports `v3.redgifs.com` in addition to `www.redgifs.com` / `redgifs.com` across single videos, user profiles, and search URLs.
- Adds bounded exponential backoff + jitter for HTTP 429 on both `/v2/auth/temporary` and API calls (respecting numeric and HTTP-date `Retry-After` headers without burning 429 retries on 401 token refreshes).
- Adds polite page-to-page pacing (`1.0–2.0s`) on large playlists when `--sleep-requests` is not already configured.

### 2. TikTok (`patch_tiktok.py`)
- Supports `/photo/<id>` URLs (`/@user/photo/<id>` and `/share/photo/<id>`) in addition to `/video/<id>`.
- **Web-first by default:** uses upstream yt-dlp's web extraction (with native Python WAF challenge solving, UA-safe impersonation, and a single HTTP 403 retry) first, falling back to Android app API and cached-`secUid` user-feed lookup only when web extraction fails. Explicit `--extractor-args "tiktok:app_info=..."` / `device_id=...` is still honored.
- **Slideshow/photo posts:** extracts individual image entries (`format_id: tiktok_image`), prefers `.jpeg`/`.jpg`/`.png`/`.webp` over `.heic`/`.image`, normalizes `.image` to `.jpg`, preserves `uploader`/`timestamp`/`description`/`webpage_url`, and caches `secUid`.
- **Cookies & User-Agent safety:** does not force browser impersonation to clobber an explicit custom `User-Agent` header (`yt-dlp#18045`).
- **User profiles:** reuses persistently cached `secUid` for watched profiles and retries empty JSON responses from `/api/creator/item_list/` (`yt-dlp#17548`).

### 3. Image-only format selection (`patch_image_default_format.py`)
- Selects `tiktok_image` and `onlyfans_image` automatically both when no `-f` format is specified (`_default_format_spec`) **and** when GUI front-ends pass standard video/audio selectors like `-f best` or `-f bv*+ba/b` (`_select_formats` fallback strictly for entries whose formats are exclusively custom image formats).

### 4. OnlyFans (`patch_onlyfans.py`, experimental non-DRM)
- Authenticated `OnlyFansPostIE` and `OnlyFansUserIE` extractors signed via `DATAHOARDERS/dynamic-rules/main/onlyfans.json` (cached per extractor instance).
- Requires logged-in `auth_id` and `sess` cookies plus `x-bc` (via cookies or `--extractor-args "onlyfans:x_bc=VALUE"`).
- Handles `format=infinite` pagination (`{"list": ..., "hasMore": ..., "tailMarker": ...}`), photos, non-DRM videos, GIFs, and audio. Widevine DRM-protected media is not supported.

## Use in YTDLnis / Android front-ends

In YTDLnis:

`More → Settings → Updating → yt-dlp Source → Add`

    thirteenth13/ytdlnis-redgifs-yt-dlp@latest

Then select that source and install/update yt-dlp.

> **Note on scheduled builds:** GitHub Actions automatically pauses `schedule` workflows after 60 days without commits. If daily builds pause, re-enable the workflow in **Actions → Build patched yt-dlp** or trigger **Run workflow**.

## Local testing

```bash
git clone --depth=1 https://github.com/yt-dlp/yt-dlp.git upstream
cd upstream
python ../patch_redgifs.py
python ../patch_tiktok.py
python ../patch_image_default_format.py
python ../patch_onlyfans.py
PYTHONPATH=. python -m unittest discover -s ../tests -v
```

If upstream changes an expected block in `redgifs.py`, `tiktok.py`, or `YoutubeDL.py`, the patch scripts fail fast with a non-zero exit code instead of producing a broken build.
