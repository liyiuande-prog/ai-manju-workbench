"""Per-version subtitle cues in original clip seconds, independent of video trims."""
import math
import re


TIMECODE = r'(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})'


def _seconds(parts):
    hours, minutes, seconds, milliseconds = map(int, parts)
    return hours * 3600 + minutes * 60 + seconds + milliseconds / 1000


def validate(cues, duration):
    if not isinstance(cues, list) or len(cues) > 500:
        raise ValueError('每个镜头最多保存500条字幕')
    result = []
    previous_end = 0
    for cue in cues:
        if not isinstance(cue, dict):
            raise ValueError('字幕条目无效')
        start, end, text = cue.get('start'), cue.get('end'), cue.get('text')
        if (type(start) not in (int, float) or type(end) not in (int, float)
                or not math.isfinite(start + end) or not 0 <= start < end <= duration + 0.001):
            raise ValueError('字幕起止时间必须位于本镜头原视频时长内')
        if start < previous_end - 0.001:
            raise ValueError('字幕必须按时间排序，且不能重叠')
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise ValueError('每条字幕需填写1–2000字的正文')
        result.append({'start':round(start,3), 'end':round(end,3), 'text':text.strip()})
        if result[-1]['start'] >= result[-1]['end']:
            raise ValueError('字幕时长需至少1毫秒')
        previous_end = end
    return result


def parse_srt(text, duration):
    if not isinstance(text, str) or len(text) > 500000:
        raise ValueError('字幕文本最多500000字')
    text = text.lstrip('\ufeff').replace('\r\n', '\n').replace('\r', '\n').strip()
    cues = []
    if text:
        for block in re.split(r'\n[ \t]*\n', text):
            lines = block.strip().split('\n')
            if lines and lines[0].strip().isdigit():
                lines.pop(0)
            match = re.fullmatch(TIMECODE + r'\s*-->\s*' + TIMECODE, lines[0].strip()) if lines else None
            if not match or len(lines) < 2:
                raise ValueError('SRT格式无效，请使用「00:00:00,000 --> 00:00:01,000」及下一行正文')
            cues.append({'start':_seconds(match.groups()[:4]), 'end':_seconds(match.groups()[4:]),
                         'text':'\n'.join(lines[1:])})
    return validate(cues, duration)
