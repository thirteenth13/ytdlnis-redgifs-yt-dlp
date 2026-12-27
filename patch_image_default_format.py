#!/usr/bin/env python3
from pathlib import Path
import sys

path = Path('yt_dlp/YoutubeDL.py')
text = path.read_text(encoding='utf-8')

IMAGE_FORMAT_IDS = "('tiktok_image', 'onlyfans_image')"

# 1. Select image-only formats cleanly when no explicit -f is passed.
old_default = '''    def _default_format_spec(self, info_dict):
        prefer_best = (
'''
new_default = f'''    def _default_format_spec(self, info_dict):
        formats = self._get_formats(info_dict)
        for image_format_id in {IMAGE_FORMAT_IDS}:
            if formats and any(f.get('format_id') == image_format_id for f in formats):
                return image_format_id

        prefer_best = (
'''

if f"for image_format_id in {IMAGE_FORMAT_IDS}:" not in text:
    if old_default not in text:
        print('ERROR: Could not locate YoutubeDL._default_format_spec', file=sys.stderr)
        sys.exit(2)
    text = text.replace(old_default, new_default, 1)

# 2. Also allow explicit video/audio -f selectors (e.g. -f best, -f bv*+ba/b from YTDLnis/Seal)
#    to fall back to image-only formats when EVERY available format is a custom image format.
old_select = '''    def _select_formats(self, formats, selector):
        return list(selector({
            'formats': formats,
            'has_merged_format': any('none' not in (f.get('acodec'), f.get('vcodec')) for f in formats),
            'incomplete_formats': (all(f.get('vcodec') == 'none' for f in formats)  # No formats with video
                                   or all(f.get('acodec') == 'none' for f in formats)),  # OR, No formats with audio
        }))
'''
new_select = f'''    def _select_formats(self, formats, selector):
        selected = list(selector({{
            'formats': formats,
            'has_merged_format': any('none' not in (f.get('acodec'), f.get('vcodec')) for f in formats),
            'incomplete_formats': (all(f.get('vcodec') == 'none' for f in formats)  # No formats with video
                                   or all(f.get('acodec') == 'none' for f in formats)),  # OR, No formats with audio
        }}))
        if not selected and formats and all(
            f.get('format_id') in {IMAGE_FORMAT_IDS} for f in formats
        ):
            return [formats[-1]]
        return selected
'''

if f"f.get('format_id') in {IMAGE_FORMAT_IDS} for f in formats" not in text:
    if old_select not in text:
        print('ERROR: Could not locate YoutubeDL._select_formats', file=sys.stderr)
        sys.exit(3)
    text = text.replace(old_select, new_select, 1)

path.write_text(text, encoding='utf-8')
print(f'Patched {path}: image-only entries work with both default and explicit -f format selectors')
