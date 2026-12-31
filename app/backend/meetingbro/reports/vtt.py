"""Parse and compress WebVTT (.vtt) and SubRip (.srt) subtitle transcripts."""
from __future__ import annotations

import html
import re


_TIMESTAMP_LINE = re.compile(
    r"^\s*(?P<start>(?:\d+:)?[0-5]\d:[0-5]\d(?:[.,]\d{1,3})?)\s*-->\s*"
    r"(?P<end>(?:\d+:)?[0-5]\d:[0-5]\d(?:[.,]\d{1,3})?)(?:\s+.*)?$"
)
_VOICE_OPEN = re.compile(r"^<v(?:\.[^>\s]+)*\s+([^>]+)>", re.IGNORECASE)
_VOICE_CLOSE = re.compile(r"</v>\s*$", re.IGNORECASE)
_INLINE_TAG = re.compile(
    r"</?(?:c|i|b|u|v|ruby|rt|lang|font)(?=[\s.>/])[^>]*>|<\d+:[0-5]\d(?::[0-5]\d)?(?:[.,]\d{1,3})?>",
    re.IGNORECASE,
)
_SPEAKER_PREFIX = re.compile(
    r"^\s*(?:\[([^\[\]]{1,40})\]|([A-Za-z0-9\u4e00-\u9fff][\w\u4e00-\u9fff .·-]{0,30})(?:：|:(?!:|//)))\s*(.+)$"
)
_ASCII_EDGE = re.compile(r"[A-Za-z0-9]$")
_ASCII_START = re.compile(r"^[A-Za-z0-9]")
_CJK_CHAR = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_WORD_OR_BOUNDARY = re.compile(r"[A-Za-z0-9_]+|[\u3400-\u9fff\uf900-\ufaff]|[^\s]")


def _join_text(left: str, right: str) -> str:
    if not left:
        return right
    if not right:
        return left
    if _ASCII_EDGE.search(left) and _ASCII_START.search(right):
        return f"{left} {right}"
    return f"{left}{right}"


def parse_subtitle_timestamp(raw: str) -> float:
    normalized = raw.strip().replace(",", ".")
    parts = normalized.split(":")
    if len(parts) == 2:
        hours, minutes, seconds = 0, int(parts[0]), float(parts[1])
    elif len(parts) == 3:
        hours, minutes, seconds = int(parts[0]), int(parts[1]), float(parts[2])
    else:
        raise ValueError(f"Invalid subtitle timestamp: {raw!r}")
    if hours < 0 or not (0 <= minutes < 60) or not (0 <= seconds < 60):
        raise ValueError(f"Invalid subtitle timestamp: {raw!r}")
    return hours * 3600 + minutes * 60 + seconds


def format_vtt_timestamp(seconds: float) -> str:
    total_ms = max(0, round(seconds * 1000))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"


def format_clock_label(seconds: float) -> str:
    total_s = max(0, int(seconds))
    hours, rem = divmod(total_s, 3600)
    minutes, secs = divmod(rem, 60)
    if hours == 0:
        return f"{minutes:02d}:{secs:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _clean_cue_text(
    raw_lines: list[str],
    active_voice: str | None = None,
) -> tuple[str | None, str, list[str], str | None]:
    non_empty = [line.strip() for line in raw_lines if line.strip()]
    if not non_empty:
        return None, "", [], active_voice

    speaker: str | None = None
    next_voice: str | None = active_voice
    joined_raw = "\n".join(non_empty)
    open_match = _VOICE_OPEN.match(joined_raw)
    has_close = bool(_VOICE_CLOSE.search(joined_raw))
    if open_match:
        speaker = open_match.group(1).strip() or None
        joined_raw = joined_raw[open_match.end():]
        if has_close:
            joined_raw = _VOICE_CLOSE.sub("", joined_raw)
            next_voice = None
        else:
            next_voice = speaker
    elif has_close:
        speaker = active_voice
        joined_raw = _VOICE_CLOSE.sub("", joined_raw)
        next_voice = None
    elif active_voice is not None:
        speaker = active_voice
        next_voice = active_voice

    cleaned_lines: list[str] = []
    for raw_line in joined_raw.split("\n"):
        stripped = _INLINE_TAG.sub("", raw_line)
        stripped = html.unescape(stripped)
        stripped = re.sub(r"\s+", " ", stripped).strip()
        if stripped:
            cleaned_lines.append(stripped)

    if not cleaned_lines:
        return speaker, "", [], next_voice

    joined = ""
    for line in cleaned_lines:
        joined = _join_text(joined, line)
    joined = joined.strip()

    if speaker is None and joined:
        prefix = _SPEAKER_PREFIX.match(joined)
        if prefix:
            candidate = (prefix.group(1) or prefix.group(2) or "").strip()
            body = prefix.group(3).strip()
            if candidate and body and not re.match(r"^(?:http|https|NOTE|STYLE|REGION)$", candidate, re.IGNORECASE):
                speaker = candidate
                joined = body
                first_prefix = _SPEAKER_PREFIX.match(cleaned_lines[0])
                if first_prefix:
                    first_body = first_prefix.group(3).strip()
                    if first_body:
                        cleaned_lines[0] = first_body
                    else:
                        cleaned_lines.pop(0)
    return speaker, joined, cleaned_lines, next_voice


def _norm_caption(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _is_boundary_prefix(prefix: str, full: str) -> bool:
    if not full.startswith(prefix) or len(full) <= len(prefix):
        return False
    prev_ch = prefix[-1]
    next_ch = full[len(prefix)]
    if prev_ch.isspace() or next_ch.isspace():
        return True
    if _CJK_CHAR.match(prev_ch) or _CJK_CHAR.match(next_ch):
        return True
    return not (prev_ch.isalnum() and next_ch.isalnum())


def _suffix_prefix_overlap(prev_text: str, curr_text: str) -> str:
    """Return the matched prefix of curr_text when prev_text's suffix overlaps (>=3 EN words or >=4 CJK chars)."""
    prev_norm = _norm_caption(prev_text)
    curr_norm = _norm_caption(curr_text)
    max_len = min(len(prev_norm), len(curr_norm))
    for length in range(max_len, 0, -1):
        candidate = curr_norm[:length]
        if not prev_norm.endswith(candidate):
            continue
        if not _is_boundary_prefix(candidate, curr_norm):
            continue
        # Ensure prev_norm also breaks on a boundary before candidate.
        prefix_in_prev = prev_norm[:len(prev_norm) - length]
        if prefix_in_prev and not _is_boundary_prefix(prefix_in_prev, prev_norm):
            continue
        words = re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?", candidate)
        cjk_count = len(_CJK_CHAR.findall(candidate))
        if len(words) >= 3 or cjk_count >= 4:
            return candidate
    return ""


def deduplicate_rolling_cues(cues: list[dict]) -> list[dict]:
    """Deduplicate YouTube-style rolling / overlapping auto-captions without harming spoken repetition."""
    result: list[dict] = []
    prev_raw_text = ""
    prev_raw_lines: list[str] = []

    for cue in cues:
        item = dict(cue)
        curr_text = str(item.get("text") or "").strip()
        if not curr_text:
            continue
        curr_lines = [str(x).strip() for x in item.get("_lines", []) if str(x).strip()]
        if not curr_lines:
            curr_lines = [curr_text]

        if not result:
            result.append(item)
            prev_raw_text = curr_text
            prev_raw_lines = curr_lines
            continue

        prev = result[-1]
        gap = float(item["start_time"]) - float(prev["end_time"])
        if prev.get("speaker_id") != item.get("speaker_id") or gap > 0.5:
            result.append(item)
            prev_raw_text = curr_text
            prev_raw_lines = curr_lines
            continue

        norm_prev = _norm_caption(prev_raw_text)
        norm_curr = _norm_caption(curr_text)
        curr_dur = float(item["end_time"]) - float(item["start_time"])

        # Step A: Exact duplicate or tiny bridge cue (trailing suffix <= 0.25s)
        if norm_curr == norm_prev or (
            curr_dur <= 0.25
            and norm_prev.endswith(norm_curr)
            and (len(norm_prev) == len(norm_curr) or _is_boundary_prefix(norm_prev[:-len(norm_curr)], norm_prev))
        ):
            prev["end_time"] = max(float(prev["end_time"]), float(item["end_time"]))
            if norm_curr == norm_prev:
                prev_raw_text = curr_text
                prev_raw_lines = curr_lines
            continue

        # Step B: Progressive prefix expansion
        if (len(norm_prev) >= 6 or len(norm_prev.split()) >= 2) and _is_boundary_prefix(norm_prev, norm_curr):
            delta = norm_curr[len(norm_prev):].strip()
            prev_raw_text = curr_text
            prev_raw_lines = curr_lines
            if not delta:
                prev["end_time"] = max(float(prev["end_time"]), float(item["end_time"]))
                continue
            item["text"] = delta
            item["_lines"] = [delta]
            result.append(item)
            continue

        # Step C1: 2-line rolling window (line-level overlap)
        matched_lines = 0
        max_k = min(len(prev_raw_lines), len(curr_lines))
        for k in range(max_k, 0, -1):
            if [_norm_caption(x) for x in prev_raw_lines[-k:]] == [_norm_caption(x) for x in curr_lines[:k]]:
                matched_lines = k
                break
        if matched_lines:
            remaining_lines = curr_lines[matched_lines:]
            prev_raw_text = curr_text
            prev_raw_lines = curr_lines
            if not remaining_lines:
                prev["end_time"] = max(float(prev["end_time"]), float(item["end_time"]))
                continue
            rejoined = ""
            for line in remaining_lines:
                rejoined = _join_text(rejoined, line)
            item["text"] = rejoined.strip()
            item["_lines"] = remaining_lines
            if not item["text"]:
                prev["end_time"] = max(float(prev["end_time"]), float(item["end_time"]))
                continue
            result.append(item)
            continue

        # Step C2: Token / CJK suffix-prefix overlap (>=3 EN words or >=4 CJK chars)
        overlap = _suffix_prefix_overlap(norm_prev, norm_curr)
        if overlap:
            delta = norm_curr[len(overlap):].strip()
            prev_raw_text = curr_text
            prev_raw_lines = curr_lines
            if not delta:
                prev["end_time"] = max(float(prev["end_time"]), float(item["end_time"]))
                continue
            item["text"] = delta
            item["_lines"] = [delta]
            result.append(item)
            continue

        result.append(item)
        prev_raw_text = curr_text
        prev_raw_lines = curr_lines

    return result


def parse_subtitle_transcript(
    text: str,
    *,
    ext: str,
    deduplicate_rolling: bool = True,
) -> list[dict]:
    """Extract normalized cue dicts from .vtt or .srt content using a line-by-line state machine."""
    kind = ext.lower().lstrip(".")
    if kind not in {"vtt", "srt"}:
        raise ValueError(f"Unsupported subtitle extension: {ext!r}")
    cleaned = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = cleaned.split("\n")

    raw_cues: list[tuple[float, float, list[str]]] = []
    in_cue = False
    skip_block = False
    cur_start = 0.0
    cur_end = 0.0
    cur_lines: list[str] = []

    def _flush() -> None:
        nonlocal in_cue, cur_lines
        if in_cue:
            raw_cues.append((cur_start, cur_end, cur_lines))
        in_cue = False
        cur_lines = []

    for line in lines:
        stripped = line.strip()
        if not stripped:
            _flush()
            skip_block = False
            continue
        time_match = _TIMESTAMP_LINE.match(line)
        if time_match:
            _flush()
            skip_block = False
            start = parse_subtitle_timestamp(time_match.group("start"))
            end = parse_subtitle_timestamp(time_match.group("end"))
            if end <= start:
                end = start + 0.001
            cur_start = start
            cur_end = end
            cur_lines = []
            in_cue = True
            continue
        if skip_block:
            continue
        if in_cue:
            cur_lines.append(line)
            continue
        if kind == "vtt" and stripped.startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            skip_block = True
            continue

    _flush()

    cues: list[dict] = []
    active_voice: str | None = None
    for start, end, payload_lines in raw_cues:
        speaker, cue_text, cleaned_lines, active_voice = _clean_cue_text(payload_lines, active_voice)
        if not cue_text:
            continue
        cues.append({
            "start_time": start,
            "end_time": end,
            "speaker_id": speaker,
            "text": cue_text,
            "_lines": cleaned_lines,
        })

    if deduplicate_rolling:
        cues = deduplicate_rolling_cues(cues)

    for cue in cues:
        cue.pop("_lines", None)
    return cues


def compress_subtitle_cues(
    cues: list[dict],
    *,
    max_gap_seconds: float = 3.0,
    max_merged_chars: int = 320,
    keep_speakers: bool = True,
) -> list[dict]:
    """Merge consecutive short cues from the same speaker to save tokens while keeping timestamps."""
    merged: list[dict] = []
    for cue in cues:
        speaker = cue.get("speaker_id") if keep_speakers else None
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        start = float(cue["start_time"])
        end = max(start + 0.001, float(cue["end_time"]))
        if merged:
            prev = merged[-1]
            same_speaker = (prev["speaker_id"] == speaker)
            gap = start - prev["end_time"]
            combined = _join_text(prev["text"], text)
            if same_speaker and gap <= max_gap_seconds and len(combined) <= max_merged_chars:
                prev["text"] = combined
                prev["end_time"] = max(prev["end_time"], end)
                continue
        merged.append({
            "start_time": start,
            "end_time": end,
            "speaker_id": speaker,
            "text": text,
        })
    return merged


def parse_vtt_segments(text: str, *, compress: bool = True) -> list[dict]:
    """Parse a WebVTT transcript and optionally compress adjacent same-speaker cues."""
    cues = parse_subtitle_transcript(text, ext="vtt")
    return compress_subtitle_cues(cues) if compress else cues
