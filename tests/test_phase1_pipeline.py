"""Comprehensive Phase 1 pipeline tests (1.1-1.6)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path

from fastapi import HTTPException
import pytest

from meetingbro import main
from meetingbro.jobs.final_summary import FinalSummaryWorker
from meetingbro.llm.openai_compatible import OpenAICompatibleClient
from meetingbro.reports.chapter_summary import (
    MicroChapterInventory,
    RollingCourseMemory,
    UnitPlanChapter,
    _contains_lazy_shortcut,
    _enforce_micro_chapter_guardrail,
    _evaluate_subspan_coverage,
    _slice_macro_units,
)
from meetingbro.reports.errors import ReportValidationError
from meetingbro.reports.generator import ReportGenerationError, generate_report
from meetingbro.reports.quantities import number_tokens
from meetingbro.reports.v2_prompt import LOSSLESS_RESTORATION_CONTRACT
from meetingbro.reports.v2_schema import Part, SummaryReportV2
from meetingbro.reports.v2_validation import is_practice_type, validate_v2
from meetingbro.reports.vtt import (
    deduplicate_rolling_cues,
    format_clock_label,
    format_vtt_timestamp,
    parse_subtitle_timestamp,
    parse_subtitle_transcript,
    parse_vtt_segments,
)
from meetingbro.schemas import ImportTextRequest, TranscriptSegment
from meetingbro.storage.db import Storage
from meetingbro.summarization.llm import LLMSummarizer


NOW = datetime.now(timezone.utc)


def _seg(text: str, seg_id: str, start: float, end: float | None = None, speaker: str | None = None) -> TranscriptSegment:
    return TranscriptSegment(
        id=seg_id,
        meeting_id='m-phase1',
        start_time=start,
        end_time=end if end is not None else start + 30.0,
        text=text,
        speaker_id=speaker,
        original_language='zh',
        confidence=1.0,
        created_at=NOW,
    )


def _make_lesson_segments(total_hours: float, *, step_seconds: float = 120.0, chars_per_seg: int = 180) -> list[TranscriptSegment]:
    total_secs = int(total_hours * 3600)
    segs: list[TranscriptSegment] = []
    idx = 0
    t = 0.0
    while t < total_secs:
        idx += 1
        end = min(float(total_secs), t + step_seconds)
        base = f'第{idx}段講解指標與資料庫正規化概念，包含範例步驟與程式碼追蹤。'
        pad = '詳細說明與程式實作步驟。' * max(1, (chars_per_seg - len(base)) // 12)
        segs.append(_seg((base + pad)[:chars_per_seg], f'seg-{idx}', t, end, speaker='Lecturer'))
        t = end
    return segs


def _v2_chapter_payload(title: str, excerpt_ids: list[int], *, body: str = '完整課程重點解析。', blocks: list[dict] | None = None) -> dict:
    if blocks is None:
        blocks = [
            {
                'type': 'callout_quote',
                'title': title,
                'label': '重點',
                'headline': title,
                'body': body,
                'variant': 'neutral',
                'source_refs': [{'excerpt_id': eid} for eid in excerpt_ids],
            }
        ]
    return {
        'schema_version': '2.0',
        'archetype': 'programming_tutorial',
        'theme': 'ocean_blue',
        'meta': {
            'icon': '💻',
            'category': 'IT 課程',
            'title': title,
            'lead': f'{title} 完整課程筆記。',
        },
        'parts': [
            {
                'part_number': 1,
                'part_id': 'part-1',
                'part_title': title,
                'blocks': blocks,
            }
        ],
    }


# ---------------------------------------------------------------------------
# 1.1 VTT Parsing, 24h+ Timestamps, Rolling Deduplication, 16MB Import
# ---------------------------------------------------------------------------

def test_vtt_24h_plus_timestamps_and_clock_labels():
    assert parse_subtitle_timestamp('00:05.000') == 5.0
    assert parse_subtitle_timestamp('01:02:03.500') == 3723.5
    assert parse_subtitle_timestamp('25:14:09.120') == 25 * 3600 + 14 * 60 + 9.12
    assert parse_subtitle_timestamp('100:00:00.000') == 360000.0

    assert format_vtt_timestamp(25 * 3600 + 14 * 60 + 9.12) == '25:14:09.120'
    assert format_vtt_timestamp(360000.0) == '100:00:00.000'

    assert format_clock_label(5) == '00:05'
    assert format_clock_label(725) == '12:05'
    assert format_clock_label(3723) == '01:02:03'
    assert format_clock_label(24 * 3600) == '24:00:00'
    assert format_clock_label(25 * 3600 + 14 * 60 + 9) == '25:14:09'
    assert format_clock_label(100 * 3600) == '100:00:00'


def test_vtt_faster_whisper_single_newline_youtube_header_and_html_entities():
    vtt = (
        'WEBVTT\n'
        'Kind: captions\n'
        'Language: en\n\n'
        '00:00:01.000 --> 00:00:03.000\n'
        'Include &lt;iostream&gt; at the top.\n'
        '00:00:03.100 --> 00:00:05.000\n'
        'Use <25:14:09.120>std::cout for output.\n'
        '25:14:09.120 --> 25:14:12.000\n'
        'Next day marathon session.\n'
    )
    cues = parse_subtitle_transcript(vtt, ext='.vtt')
    assert len(cues) == 3
    assert cues[0]['text'] == 'Include <iostream> at the top.'
    assert cues[1]['text'] == 'Use std::cout for output.'
    assert cues[2]['start_time'] == pytest.approx(25 * 3600 + 14 * 60 + 9.12)
    assert cues[2]['text'] == 'Next day marathon session.'

    compressed = parse_vtt_segments(vtt, compress=True)
    assert len(compressed) == 2
    assert 'Include <iostream>' in compressed[0]['text']
    assert 'Use std::cout' in compressed[0]['text']


def test_vtt_rolling_caption_deduplication_and_spoken_repetition_safety():
    # 1) Progressive prefix expansion + tiny 10ms bridge cue + 2-line rolling window
    rolling_vtt = (
        'WEBVTT\n\n'
        '00:00:01.000 --> 00:00:02.000\n'
        'Today we learn\n\n'
        '00:00:02.000 --> 00:00:02.010\n'
        'learn\n\n'
        '00:00:02.010 --> 00:00:03.500\n'
        'Today we learn binary trees\n\n'
        '00:00:03.600 --> 00:00:05.000\n'
        'First line concept\n'
        'Second line detail\n\n'
        '00:00:05.100 --> 00:00:07.000\n'
        'Second line detail\n'
        'Third line conclusion\n\n'
        '00:00:07.100 --> 00:00:09.000\n'
        'Alpha beta gamma delta epsilon\n\n'
        '00:00:09.200 --> 00:00:11.000\n'
        'gamma delta epsilon zeta eta\n'
    )
    cues = parse_subtitle_transcript(rolling_vtt, ext='.vtt')
    texts = [c['text'] for c in cues]
    assert texts == [
        'Today we learn',
        'binary trees',
        'First line concept Second line detail',
        'Third line conclusion',
        'Alpha beta gamma delta epsilon',
        'zeta eta',
    ]

    # 2) Genuine spoken repetitions and >0.5s pauses must NOT be stripped
    spoken_cues = [
        {'start_time': 0.0, 'end_time': 1.0, 'speaker_id': 'Teacher', 'text': 'Wait, wait'},
        {'start_time': 1.2, 'end_time': 2.0, 'speaker_id': 'Teacher', 'text': 'very, very important'},
        {'start_time': 2.1, 'end_time': 3.0, 'speaker_id': 'Teacher', 'text': '好啦好啦'},
        {'start_time': 4.0, 'end_time': 5.0, 'speaker_id': 'Teacher', 'text': 'Alpha beta gamma delta'},
    ]
    deduped = deduplicate_rolling_cues(spoken_cues)
    assert [c['text'] for c in deduped] == [c['text'] for c in spoken_cues]

    # >0.5s pause preserves exact repeated phrase if spoken later
    paused = [
        {'start_time': 0.0, 'end_time': 1.0, 'speaker_id': 'T', 'text': 'Repeat this point carefully'},
        {'start_time': 2.0, 'end_time': 3.0, 'speaker_id': 'T', 'text': 'Repeat this point carefully'},
    ]
    assert len(deduplicate_rolling_cues(paused)) == 2


def test_subtitle_import_allows_above_256kb_while_markdown_stays_capped(tmp_path, monkeypatch):
    storage = Storage(tmp_path / 'import.sqlite')
    worker = FinalSummaryWorker(storage, LLMSummarizer, report_only=True)
    monkeypatch.setattr(main.app.state, 'storage', storage, raising=False)
    monkeypatch.setattr(main.app.state, 'final_summary_worker', worker, raising=False)
    monkeypatch.setattr(main.app.state, 'report_locks', {}, raising=False)

    # > 256 KB valid VTT
    cue_lines = ['WEBVTT\n\n']
    for i in range(4200):
        s = format_vtt_timestamp(i * 2)
        e = format_vtt_timestamp(i * 2 + 1.5)
        cue_lines.append(f'{s} --> {e}\n<v Prof>Lecture line number {i} discussing databases and pointers.</v>\n\n')
    big_vtt = ''.join(cue_lines)
    assert len(big_vtt.encode('utf-8')) > main.MAX_TEXT_IMPORT_BYTES

    big_md = '# Notes\n' + ('x' * (main.MAX_TEXT_IMPORT_BYTES + 100))

    async def exercise():
        item = await main.import_text(ImportTextRequest(filename='marathon.vtt', text=big_vtt, language='zh'))
        assert item.segment_count > 10
        with pytest.raises(HTTPException) as err:
            await main.import_text(ImportTextRequest(filename='too_big.md', text=big_md, language='zh'))
        assert err.value.status_code == 413
    try:
        asyncio.run(exercise())
    finally:
        storage.close()


# ---------------------------------------------------------------------------
# 1.2 Hierarchical Planning, Guardrails, & Disk Checkpointing
# ---------------------------------------------------------------------------

def test_hierarchical_slicing_24h_and_micro_chapter_guardrail():
    # 3-hour transcript -> ~3 Macro Units
    segs_3h = _make_lesson_segments(3.0, step_seconds=120.0, chars_per_seg=180)
    units_3h = _slice_macro_units(segs_3h)
    assert len(units_3h) == 3
    assert [u.unit_id for u in units_3h] == ['unit-1', 'unit-2', 'unit-3']
    assert units_3h[0].time_range == '00:00–01:00:00'
    assert units_3h[2].time_range == '02:00:00–03:00:00'

    # 24-hour transcript -> 24 Macro Units, 24h+ labels without % 24 wrap
    segs_24h = _make_lesson_segments(24.0, step_seconds=300.0, chars_per_seg=120)
    units_24h = _slice_macro_units(segs_24h)
    assert len(units_24h) == 24
    assert units_24h[-1].time_range.endswith('24:00:00')

    # Guardrail: 45-min single-chapter LLM plan splits into <= 13 min micro-chapters, zero dropped spans
    windows = [
        [{'id': f's-{i}', 'text': '詳細講解內容。' * 20, 'speaker_id': 'Prof', 'start_time': i * 180.0, 'end_time': (i + 1) * 180.0}]
        for i in range(15)
    ]
    megachapter = UnitPlanChapter(title='整段四十五分鐘大章節', span_ids=list(range(1, 14)), layout=['code_walkthrough'])
    # Notice spans 14 and 15 were omitted by the LLM; guardrail must recover them too!
    guarded = _enforce_micro_chapter_guardrail(windows, [megachapter])
    covered_ids = {r['id'] for _, rows in guarded for r in rows}
    assert covered_ids == {f's-{i}' for i in range(15)}
    for ch, rows in guarded:
        dur = max(r['end_time'] for r in rows) - min(r['start_time'] for r in rows)
        assert dur <= 780.0
    assert len(guarded) >= 5

    # Verify >150 chapters can be planned & validated (_MAX_CHAPTERS = 512) without truncation
    many_windows = [
        [{'id': f'm-{i}', 'text': '內容。' * 10, 'speaker_id': 'Prof', 'start_time': i * 500.0, 'end_time': (i + 1) * 500.0}]
        for i in range(160)
    ]
    many_planned = [
        UnitPlanChapter(title=f'微章節 {i+1}', span_ids=[i + 1], layout=[])
        for i in range(160)
    ]
    guarded_160 = _enforce_micro_chapter_guardrail(many_windows, many_planned)
    assert len(guarded_160) == 160
    assert {r['id'] for _, rows in guarded_160 for r in rows} == {f'm-{i}' for i in range(160)}


def test_hierarchical_pipeline_and_checkpoint_resume(tmp_path):
    # 3 hours -> 3 Macro Units -> multiple micro-chapters across >150 windows/segments
    segs = _make_lesson_segments(3.0, step_seconds=120.0, chars_per_seg=240)
    ckpt_dir = tmp_path / 'ckpts'

    class SimulatedCrash(BaseException):
        pass

    class ResumableClient:
        def __init__(self, fail_on_chapter_index: int | None):
            self.model = 'gpt-4o-test'
            self.max_output_tokens = 12000
            self.fail_on_chapter_index = fail_on_chapter_index
            self.calls: list[dict] = []
            self.expand_count = 0

        def chat(self, *, system, user, max_tokens, temperature=0.1, response_schema=None, single_attempt=True):
            ev = json.loads(user)
            self.calls.append({'system': system, 'evidence': ev})
            if 'spans' in ev:
                # Tier 2 Macro Unit plan: 5 micro-chapters covering all spans
                span_ids = [s['span_id'] for s in ev['spans']]
                step = max(1, len(span_ids) // 5)
                chapters = []
                labels = ['甲', '乙', '丙', '丁', '戊', '己', '庚', '辛']
                for idx in range(0, len(span_ids), step):
                    chunk = span_ids[idx:idx + step]
                    tag = labels[len(chapters)] if len(chapters) < len(labels) else f'Part {len(chapters) + 1}'
                    chapters.append({'title': f'指標與資料庫重點微章節 {tag}', 'span_ids': chunk, 'layout': ['code_walkthrough']})
                return json.dumps({'unit_title': '指標與資料庫單元', 'chapters': chapters}, ensure_ascii=False)
            if 'units' in ev:
                return json.dumps({'title': '指標與資料庫完整課程筆記', 'lead': '涵蓋指標與資料庫。', 'category': 'CS', 'icon': '🎓'}, ensure_ascii=False)
            if 'sub_spans' in ev and 'inventory' not in ev:
                # Step 1 MicroChapterInventory
                eids = [ev['transcript'][0][0], ev['transcript'][-1][0]]
                return json.dumps({
                    'chapter_title': ev['chapter'],
                    'points': [
                        {'point_id': 'P1', 'time_bucket': ev['sub_spans'][0]['time_range'], 'category': 'concept', 'summary': '課程重點一', 'excerpt_ids': [eids[0]], 'recommended_block': 'callout_quote'},
                    ],
                    'new_terms': [f'Term_{ev["chapter"]}'],
                    'active_artifacts': [f'Artifact_{ev["chapter"]}'],
                }, ensure_ascii=False)
            if 'formats_to_check' in ev or 'missing_sub_spans' in ev:
                blocks = [
                    {
                        'type': 'callout_quote',
                        'title': '補齊段落',
                        'label': '補充',
                        'headline': '補齊',
                        'body': '補充說明課程實作細節。',
                        'variant': 'neutral',
                        'source_refs': [{'excerpt_id': row[0]} for row in ev['transcript']],
                    }
                ]
                return json.dumps({'blocks': blocks[:4]}, ensure_ascii=False)
            # Step 2 expansion
            self.expand_count += 1
            if self.fail_on_chapter_index is not None and self.expand_count == self.fail_on_chapter_index:
                raise SimulatedCrash('Simulated crash on micro-chapter 4')
            # Cite every segment in this micro-chapter across blocks so coverage_ok=True
            all_eids = [row[0] for row in ev['transcript']]
            title = ev['chapter']['title']
            return json.dumps(_v2_chapter_payload(title, all_eids[:6], blocks=[
                {
                    'type': 'callout_quote',
                    'title': title,
                    'label': '重點',
                    'headline': title,
                    'body': '指標與資料庫正規化步驟完整說明。',
                    'variant': 'neutral',
                    'source_refs': [{'excerpt_id': eid} for eid in all_eids],
                }
            ]), ensure_ascii=False)

    # First run: abort mid-run on micro-chapter #4
    client_fail = ResumableClient(fail_on_chapter_index=4)
    with pytest.raises(SimulatedCrash):
        generate_report(segs, language='zh', summary_kind='lesson', client=client_fail, checkpoint_dir=ckpt_dir)
    ckpt_files = list(ckpt_dir.glob('summary_ckpt_*.json'))
    assert len(ckpt_files) == 1
    saved = json.loads(ckpt_files[0].read_text(encoding='utf-8'))
    assert len(saved['completed_chapters']) == 3
    assert len(saved['rolling_memory']['glossary']) == 3

    # Second run: resume from disk; micro-chapters #1-#3 must make ZERO LLM calls!
    client_resume = ResumableClient(fail_on_chapter_index=None)
    complete_doc = generate_report(segs, language='zh', summary_kind='lesson', client=client_resume, checkpoint_dir=ckpt_dir)
    assert complete_doc.coverage == 'complete'
    assert complete_doc.meta.category == 'CS'
    assert complete_doc.meta.icon == '🎓'
    assert all(p.unit_id and p.unit_index and p.unit_title and p.time_range for p in complete_doc.parts)
    # Verify micro-chapters 1-3 were skipped (expanded count == total parts - 3)
    assert client_resume.expand_count == len(complete_doc.parts) - 3
    # Checkpoint cleared after complete assembly
    assert not list(ckpt_dir.glob('summary_ckpt_*.json'))


def test_single_unit_resume_preserves_meta_and_multi_unit_long_segments_keep_distinct_ids(tmp_path):
    # Two 1-hour Macro Units, each containing a very long segment (> _WINDOW_TEXT) so both generate split aliases!
    long_u1 = _seg('第一小時講解指標與記憶體管理。' + ('指標重點說明。' * 1200), 'unit1-long-seg', 0.0, 3600.0, speaker='Prof')
    long_u2 = _seg('第二小時講解資料庫正規化與外鍵。' + ('資料庫重點說明。' * 1200), 'unit2-long-seg', 3600.0, 7200.0, speaker='Prof')
    ckpt_dir = tmp_path / 'ckpts-multi'

    class CrashOnce(BaseException):
        pass

    class MultiUnitClient:
        def __init__(self, fail_on_expand: int | None):
            self.model = 'default-model'
            self.max_output_tokens = 12000
            self.fail_on_expand = fail_on_expand
            self.expand_calls = 0

        def chat(self, *, system, user, max_tokens, temperature=0.1, response_schema=None, single_attempt=True):
            ev = json.loads(user)
            if 'spans' in ev:
                return json.dumps({
                    'unit_title': '課程單元總覽',
                    'chapters': [{'title': '長段落解析', 'span_ids': [s['span_id'] for s in ev['spans']], 'layout': []}],
                }, ensure_ascii=False)
            if 'units' in ev:
                return json.dumps({'title': '兩小時課程', 'lead': '指標與資料庫總覽。', 'category': 'CS Core', 'icon': '🧪'}, ensure_ascii=False)
            if 'span_id' in ev:
                return json.dumps({'topics': '課程重點'}, ensure_ascii=False)
            if 'sub_spans' in ev and 'inventory' not in ev:
                return json.dumps({
                    'chapter_title': ev['chapter'],
                    'points': [{'point_id': 'P1', 'time_bucket': ev['sub_spans'][0]['time_range'], 'category': 'concept', 'summary': '重點', 'excerpt_ids': [ev['transcript'][0][0]], 'recommended_block': ''}],
                    'new_terms': [],
                    'active_artifacts': [],
                }, ensure_ascii=False)
            self.expand_calls += 1
            if self.fail_on_expand is not None and self.expand_calls == self.fail_on_expand:
                raise CrashOnce('stop at unit 2')
            eids = [r[0] for r in ev['transcript']]
            payload = _v2_chapter_payload(ev['chapter']['title'], eids, blocks=[{
                'type': 'callout_quote', 'title': '重點', 'label': '重點', 'headline': '重點',
                'body': '完整重點說明。', 'variant': 'neutral',
                'source_refs': [{'excerpt_id': eid} for eid in eids],
            }])
            payload['meta'] = {'icon': '🧪', 'category': 'CS Core', 'title': '長段落解析', 'lead': '保留原始中繼資料。'}
            return json.dumps(payload, ensure_ascii=False)

    with pytest.raises(CrashOnce):
        generate_report([long_u1, long_u2], language='zh', summary_kind='lesson', client=MultiUnitClient(fail_on_expand=2), checkpoint_dir=ckpt_dir)

    resumed_doc = generate_report([long_u1, long_u2], language='zh', summary_kind='lesson', client=MultiUnitClient(fail_on_expand=None), checkpoint_dir=ckpt_dir)
    assert resumed_doc.coverage == 'complete'
    assert resumed_doc.meta.category == 'CS Core'
    assert resumed_doc.meta.icon == '🧪'
    unit1_cited = {ref.segment_id for p in resumed_doc.parts if p.unit_index == 1 for b in p.blocks for ref in b.source_refs}
    unit2_cited = {ref.segment_id for p in resumed_doc.parts if p.unit_index == 2 for b in p.blocks for ref in b.source_refs}
    assert unit1_cited == {'unit1-long-seg'}
    assert unit2_cited == {'unit2-long-seg'}

    # Also verify single-unit checkpoint resume restores Meta from checkpoint directly
    ckpt_single = tmp_path / 'ckpts-single'
    u1_only = [
        _seg('第一節課指標講解。' * 15, f'u1-{i}', i * 120.0, (i + 1) * 120.0)
        for i in range(12)
    ]

    class SingleUnitClient:
        def __init__(self, fail_second: bool):
            self.model = 'default-model'
            self.max_output_tokens = 12000
            self.fail_second = fail_second
            self.expands = 0

        def chat(self, *, system, user, max_tokens, temperature=0.1, response_schema=None, single_attempt=True):
            ev = json.loads(user)
            if 'spans' in ev:
                sids = [s['span_id'] for s in ev['spans']]
                return json.dumps({'unit_title': '單單元課程', 'chapters': [
                    {'title': '章節甲', 'span_ids': sids[:1], 'layout': []},
                    {'title': '章節乙', 'span_ids': sids[1:], 'layout': []},
                ]}, ensure_ascii=False)
            if 'sub_spans' in ev and 'inventory' not in ev:
                return json.dumps({
                    'chapter_title': ev['chapter'],
                    'points': [{'point_id': 'P1', 'time_bucket': ev['sub_spans'][0]['time_range'], 'category': 'concept', 'summary': '重點', 'excerpt_ids': [ev['transcript'][0][0]], 'recommended_block': ''}],
                    'new_terms': [],
                    'active_artifacts': [],
                }, ensure_ascii=False)
            self.expands += 1
            if self.fail_second and self.expands == 2:
                raise CrashOnce('stop on chapter 2')
            eids = [r[0] for r in ev['transcript']]
            payload = _v2_chapter_payload(ev['chapter']['title'], eids, blocks=[{
                'type': 'callout_quote', 'title': '重點', 'label': '重點', 'headline': '重點',
                'body': '指標詳細筆記。', 'variant': 'neutral',
                'source_refs': [{'excerpt_id': eid} for eid in eids],
            }])
            payload['meta'] = {'icon': '🔬', 'category': 'Systems', 'title': '單單元課程', 'lead': '單單元完整導言。'}
            return json.dumps(payload, ensure_ascii=False)

    with pytest.raises(CrashOnce):
        generate_report(u1_only, language='zh', summary_kind='lesson', client=SingleUnitClient(fail_second=True), checkpoint_dir=ckpt_single, hierarchical=True)

    single_resumed = generate_report(u1_only, language='zh', summary_kind='lesson', client=SingleUnitClient(fail_second=False), checkpoint_dir=ckpt_single, hierarchical=True)
    assert single_resumed.meta.category == 'Systems'
    assert single_resumed.meta.icon == '🔬'
    assert single_resumed.meta.lead == '單單元完整導言。'


# ---------------------------------------------------------------------------
# 1.3 Two-Step Micro-Chapter + Anti-Laziness
# ---------------------------------------------------------------------------

def test_two_step_dual_client_routing_and_anti_laziness_repair():
    segs = _make_lesson_segments(0.4, step_seconds=120.0, chars_per_seg=700)  # 24 mins -> hierarchical
    fast_calls_log: list[dict] = []
    primary_calls_log: list[dict] = []

    class FastClient:
        model = 'fast-mini'
        max_output_tokens = 12000

        def chat(self, *, system, user, max_tokens, temperature=0.1, response_schema=None, single_attempt=True):
            ev = json.loads(user)
            fast_calls_log.append({'system': system, 'ev': ev})
            if 'span_id' in ev:
                return json.dumps({'topics': '指標與程式'}, ensure_ascii=False)
            if 'sub_spans' in ev and 'inventory' not in ev:
                return json.dumps({
                    'chapter_title': ev['chapter'],
                    'points': [{'point_id': 'P1', 'time_bucket': '00:00–02:00', 'category': 'concept', 'summary': '指標概念', 'excerpt_ids': [ev['transcript'][0][0]], 'recommended_block': 'callout_quote'}],
                    'new_terms': ['Pointer'],
                    'active_artifacts': [],
                }, ensure_ascii=False)
            if 'anti_laziness_note' in ev or 'missing_sub_spans' in ev or 'formats_to_check' in ev:
                return json.dumps({
                    'blocks': [
                        {
                            'type': 'callout_quote',
                            'title': '完整補充',
                            'label': '詳解',
                            'headline': '完整推導',
                            'body': '將每個範例步驟完整展開說明。',
                            'variant': 'neutral',
                            'source_refs': [{'excerpt_id': ev['transcript'][0][0]}, {'excerpt_id': ev['transcript'][-1][0]}],
                        }
                    ]
                }, ensure_ascii=False)
            return json.dumps({'title': '課程', 'lead': '摘要', 'category': 'CS', 'icon': '📘'}, ensure_ascii=False)

    class PrimaryClient:
        model = 'claude-3.7-sonnet'
        max_output_tokens = 12000

        def chat(self, *, system, user, max_tokens, temperature=0.1, response_schema=None, single_attempt=True):
            ev = json.loads(user)
            primary_calls_log.append({'system': system, 'ev': ev})
            if 'spans' in ev:
                return json.dumps({
                    'unit_title': '指標入門單元',
                    'chapters': [{'title': '指標與正規化', 'span_ids': [s['span_id'] for s in ev['spans']], 'layout': []}],
                }, ensure_ascii=False)
            assert LOSSLESS_RESTORATION_CONTRACT in system
            all_eids = [row[0] for row in ev['transcript']]
            # Inject lazy shortcut phrase to trigger anti-laziness repair on fast_client!
            return json.dumps(_v2_chapter_payload('指標與正規化', all_eids, blocks=[
                {
                    'type': 'callout_quote',
                    'title': '指標重點',
                    'label': '重點',
                    'headline': '重點',
                    'body': '所有範例說明完成，其餘略過。',
                    'variant': 'neutral',
                    'source_refs': [{'excerpt_id': eid} for eid in all_eids],
                }
            ]), ensure_ascii=False)

    doc = generate_report(segs, language='zh', summary_kind='lesson', client=PrimaryClient(), fast_client=FastClient())
    assert doc.coverage == 'complete'
    assert any('sub_spans' in c['ev'] and 'inventory' not in c['ev'] for c in fast_calls_log)
    anti_lazy_repairs = [c for c in fast_calls_log if 'anti_laziness_note' in c['ev']]
    assert len(anti_lazy_repairs) == len(doc.parts) == 2
    assert len({c['ev']['chapter'] for c in anti_lazy_repairs}) == 2
    assert any('完整推導' in getattr(b, 'headline', '') for p in doc.parts for b in p.blocks)

    # Direct unit test of _contains_lazy_shortcut
    lazy_doc = SummaryReportV2.model_validate(_v2_chapter_payload('Test', [1], blocks=[
        {
            'type': 'callout_quote', 'label': '', 'headline': 'H',
            'body': '類似概念不重複，詳見影片。', 'variant': 'neutral',
            'source_refs': [{'segment_id': 's1', 'quote': 'q'}],
        }
    ]))
    hits = _contains_lazy_shortcut(lazy_doc)
    assert '類似概念不重複' in hits and '詳見影片' in hits


# ---------------------------------------------------------------------------
# 1.4 Hard 2-Minute Sub-Span Coverage Gate
# ---------------------------------------------------------------------------

def test_subspan_coverage_gate_repairs_and_emits_exact_gaps():
    # 12-min rows: 6 two-minute buckets
    rows = [
        {'id': f'seg-{i}', 'text': f'Bucket {i} lecture material.', 'speaker_id': 'T', 'start_time': i * 120.0, 'end_time': (i + 1) * 120.0}
        for i in range(6)
    ]
    cov_fail = _evaluate_subspan_coverage(rows, {'seg-0'})
    assert cov_fail.passed is False
    assert cov_fail.coverage_ratio < 0.85
    assert cov_fail.max_consecutive_uncited == 5

    # End-to-end: chapter citing only minute 0..2 triggers targeted repair over uncovered buckets
    segs = [_seg(f'Segment {i} covers topic {i} in detail.' * 15, f's-{i}', i * 120.0, (i + 1) * 120.0) for i in range(12)]
    repair_requests: list[dict] = []

    class GateClient:
        model = 'gpt-4o'
        max_output_tokens = 12000

        def chat(self, *, system, user, max_tokens, temperature=0.1, response_schema=None, single_attempt=True):
            ev = json.loads(user)
            if 'spans' in ev:
                sids = [s['span_id'] for s in ev['spans']]
                return json.dumps({'unit_title': 'Unit', 'chapters': [
                    {'title': 'First Half', 'span_ids': sids[:len(sids)//2], 'layout': []},
                    {'title': 'Second Half', 'span_ids': sids[len(sids)//2:], 'layout': []},
                ]}, ensure_ascii=False)
            if 'sub_spans' in ev and 'inventory' not in ev:
                return json.dumps({
                    'chapter_title': ev['chapter'],
                    'points': [
                        {'point_id': 'P1', 'time_bucket': ev['sub_spans'][0]['time_range'], 'category': 'concept', 'summary': 'Point 1', 'excerpt_ids': [ev['transcript'][0][0]], 'recommended_block': ''},
                        {'point_id': 'P2', 'time_bucket': ev['sub_spans'][-1]['time_range'], 'category': 'concept', 'summary': 'Missing tail point', 'excerpt_ids': [ev['transcript'][-1][0]], 'recommended_block': ''},
                    ],
                    'new_terms': [],
                    'active_artifacts': [],
                }, ensure_ascii=False)
            if 'missing_sub_spans' in ev:
                repair_requests.append(ev)
                if 'Second Half' in ev.get('chapter', ''):
                    # Leave Second Half unrecoverable to test exact CoverageGap timestamps
                    return json.dumps({'blocks': []}, ensure_ascii=False)
                return json.dumps({'blocks': [{
                    'type': 'callout_quote', 'title': 'Recovered', 'label': 'R', 'headline': 'Recovered',
                    'body': 'Recovered missing buckets.', 'variant': 'neutral',
                    'source_refs': [{'excerpt_id': row[0]} for row in ev['transcript']],
                }]}, ensure_ascii=False)
            # Initial expand cites ONLY excerpt 1 (minute 0..2)!
            return json.dumps(_v2_chapter_payload(ev['chapter']['title'], [1], body='Intro only.'), ensure_ascii=False)

    doc = generate_report(segs, language='en', summary_kind='lesson', client=GateClient(), hierarchical=True)
    assert len(repair_requests) >= 2
    # Targeted repair only received uncovered buckets, not the already-cited first segment, plus missing inventory points
    assert all('Segment 0 ' not in row[1] for row in repair_requests[0]['transcript'])
    assert any(p['point_id'] == 'P2' for p in repair_requests[0]['missing_points'])
    # First Half recovered via repair, Second Half emitted exact uncited_sub_span CoverageGaps!
    assert doc.coverage == 'partial'
    assert any(g.reason == 'uncited_sub_span' and g.part == 2 for g in doc.missing_parts)
    assert 'uncited_sub_span' not in doc.warnings[-1]
    assert 'Sub-span missing verified citations' in doc.warnings[-1]


# ---------------------------------------------------------------------------
# 1.5 Rolling Course Memory
# ---------------------------------------------------------------------------

def test_rolling_course_memory_retains_all_and_prioritizes_upcoming():
    mem = RollingCourseMemory()
    for ch_idx in range(1, 14):
        inv = MicroChapterInventory(
            chapter_title=f'Chapter {ch_idx}',
            points=[{
                'point_id': 'P1', 'time_bucket': '00:00–02:00', 'category': 'concept',
                'summary': 'Summary', 'excerpt_ids': [1], 'recommended_block': '',
            }],
            new_terms=[f'Concept_{ch_idx}_{j}' for j in range(5)],
            active_artifacts=[f'Table_{ch_idx}', f'Script_{ch_idx}'] if ch_idx <= 11 else [],
        )
        part = Part(
            part_id=f'part-{ch_idx}',
            part_number=ch_idx,
            part_title=f'Chapter {ch_idx}',
            blocks=[{
                'type': 'callout_quote',
                'label': 'Note',
                'headline': f'End of {ch_idx}',
                'body': 'Detailed explanation.',
                'variant': 'neutral',
                'source_refs': [{'segment_id': 's1', 'quote': 'q'}],
            }],
        )
        mem.update_from_chapter(part, part_index=ch_idx, inventory=inv, time_range=f'{ch_idx:02d}:00–{ch_idx+1:02d}:00')

    assert len(mem.glossary) == 65
    assert len(mem.active_artifacts) == 22

    prompt_dict = mem.to_prompt_dict(
        current_transcript_text='Now we revisit Concept_1_0 and Table_2 in detail.',
        max_chars=1200,
    )
    serialized = json.dumps(prompt_dict, ensure_ascii=False, separators=(',', ':'))
    assert len(serialized) <= 1200
    returned_terms = [item['term'] for item in prompt_dict['glossary']]
    returned_artifacts = [item['name'] for item in prompt_dict['active_artifacts']]
    assert 'Concept_1_0' in returned_terms
    assert 'Table_2' in returned_artifacts


# ---------------------------------------------------------------------------
# 1.6 Dual-Model Routing, Unified CallBudget, & Anti-False-Deletion Validation
# ---------------------------------------------------------------------------

def test_from_env_fast_and_unified_call_budget(monkeypatch):
    monkeypatch.delenv('MEETINGBRO_FAST_LLM_MODEL', raising=False)
    monkeypatch.setenv('MEETINGBRO_LLM_API_KEY', 'k-primary')
    monkeypatch.setenv('MEETINGBRO_LLM_BASE_URL', 'https://example.com/v1')
    monkeypatch.setenv('MEETINGBRO_LLM_MODEL', 'primary-model')
    assert OpenAICompatibleClient.from_env_fast() is None

    monkeypatch.setenv('MEETINGBRO_FAST_LLM_MODEL', 'fast-model')
    fast = OpenAICompatibleClient.from_env_fast()
    assert fast is not None
    assert fast.model == 'fast-model'
    assert asyncio.run(main.get_config())['fast_llm_model'] == 'fast-model'

    # max_model_calls caps combined calls across primary + fast clients
    segs = _make_lesson_segments(0.4, step_seconds=120.0, chars_per_seg=700)
    combined_calls = []

    class BudgetClient:
        def __init__(self, tag):
            self.model = tag
            self.max_output_tokens = 12000

        def chat(self, **kwargs):
            combined_calls.append(self.model)
            ev = json.loads(kwargs['user'])
            if 'spans' in ev:
                return json.dumps({
                    'unit_title': 'Unit 1',
                    'chapters': [
                        {'title': 'Ch1', 'span_ids': [ev['spans'][0]['span_id']], 'layout': []},
                        {'title': 'Ch2', 'span_ids': [s['span_id'] for s in ev['spans'][1:]], 'layout': []},
                    ],
                }, ensure_ascii=False)
            if 'sub_spans' in ev and 'inventory' not in ev:
                return json.dumps({
                    'chapter_title': ev['chapter'],
                    'points': [{'point_id': 'P1', 'time_bucket': '00:00–02:00', 'category': 'concept', 'summary': 'S', 'excerpt_ids': [ev['transcript'][0][0]], 'recommended_block': ''}],
                    'new_terms': [],
                    'active_artifacts': [],
                }, ensure_ascii=False)
            all_eids = [r[0] for r in ev['transcript']]
            return json.dumps(_v2_chapter_payload(ev['chapter']['title'], all_eids), ensure_ascii=False)

    doc = generate_report(
        segs,
        language='zh',
        summary_kind='lesson',
        client=BudgetClient('primary'),
        fast_client=BudgetClient('fast'),
        max_model_calls=3,
    )
    assert len(combined_calls) <= 3
    assert doc.coverage == 'partial'


def test_anti_false_deletion_technical_tokens_and_strict_prose_invariants():
    # is_practice_type whitelist preserves all new interactive blocks
    for block_name in ('flashcard_qa', 'quiz_choice', 'cloze_practice', 'spot_and_fix', 'code_walkthrough', 'relation_explorer'):
        assert is_practice_type(block_name) is False
    assert is_practice_type('exercise') is True

    # Technical tokens masked in non-source mode
    tech_prose = (
        'Step 1: Use C++17 with arr[0], O(n^2), 0xFF, 0b1010, 32-bit, 2^8, '
        'VARCHAR(255), 1NF, 2NF, 3NF, 1:1, 1:N, M:N, Q1, (1), 第1題.'
    )
    arabic, chinese, spoken = number_tokens(tech_prose, source=False)
    assert arabic == set() and chinese == set() and spoken == set()

    # Factual prose numbers are NOT masked
    for bad in ('99 respondents agreed.', 'Accuracy reached 99%.', 'Cost 99 USD.'):
        bad_arabic, _, _ = number_tokens(bad, source=False)
        assert ('number', 99) in bad_arabic or ('percent', 99) in bad_arabic

    # Full validate_v2 with all 4 new blocks + step_walkthrough truth table
    transcript_text = '課堂講解指標迴圈、學生選課資料庫正規化、英文改錯與二進制轉換。'
    seg = _seg(transcript_text, 's1', 120.0, 180.0)
    raw = {
        'schema_version': '2.0',
        'archetype': 'programming_tutorial',
        'theme': 'ocean_blue',
        'meta': {'icon': '💻', 'category': 'IT', 'title': 'CS Recap', 'lead': '指標與資料庫總結。'},
        'parts': [
            {
                'part_id': 'p1',
                'part_number': 1,
                'part_title': '實作練習',
                'blocks': [
                    {
                        'type': 'code_walkthrough',
                        'title': 'C++17 陣列與迴圈',
                        'context': 'Step 1 解析 arr[0] 與 O(n^2) 複雜度。',
                        'code_language': 'cpp',
                        'code_lines': ['int arr[3] = {10, 20, 30};', 'int sum = arr[0] + 42;'],
                        'steps': [
                            {'label': 'Line 1', 'active_lines': [1], 'state_rows': [{'name': 'arr[0]', 'value': '10', 'changed': True}], 'explanation': '初始化陣列第1行。'},
                            {'label': 'Line 2', 'active_lines': [2], 'state_rows': [{'name': 'sum', 'value': '52', 'changed': True}], 'explanation': '完成累加計算。'},
                        ],
                        'source_refs': [{'segment_id': 's1', 'quote': '課堂講解指標迴圈'}],
                    },
                    {
                        'type': 'relation_explorer',
                        'title': '資料庫 3NF 關聯',
                        'context': '從 1NF 演進至 3NF，建立 1:N 關聯。',
                        'stages': [
                            {
                                'stage_id': 's3nf',
                                'label': '3NF',
                                'explanation': '透過外鍵建立 1:N 關聯。',
                                'entities': [
                                    {'id': 'dept', 'name': 'Department', 'fields': [{'name': 'dept_id', 'role': 'pk', 'data_type': 'INT'}]},
                                    {'id': 'emp', 'name': 'Employee', 'fields': [
                                        {'name': 'emp_id', 'role': 'pk', 'data_type': 'INT'},
                                        {'name': 'dept_name', 'role': 'attr', 'data_type': 'VARCHAR(255)'},
                                        {'name': 'dept_id', 'role': 'fk', 'data_type': 'INT', 'ref_entity': 'dept', 'ref_field': 'dept_id'},
                                    ]},
                                ],
                                'relations': [{'from_entity': 'dept', 'to_entity': 'emp', 'cardinality': '1:N', 'label': 'has'}],
                            }
                        ],
                        'source_refs': [{'segment_id': 's1', 'quote': '學生選課資料庫正規化'}],
                    },
                    {
                        'type': 'spot_and_fix',
                        'title': '第1題除錯',
                        'cases': [
                            {
                                'label': 'Q1',
                                'domain': 'code',
                                'code_language': 'python',
                                'prompt': '找出 (1) 處索引錯誤。',
                                'snippet': 'x = arr[5]\nreturn x',
                                'candidates': [
                                    {'id': 'c1', 'label': 'Line 1 arr[5]', 'is_bug': True},
                                    {'id': 'c2', 'label': 'Line 2 return', 'is_bug': False},
                                ],
                                'wrong_text': 'arr[5]',
                                'right_text': 'arr[0]',
                                'error_reason': '超出範圍。',
                                'fix_explanation': '改用 arr[0]。',
                            }
                        ],
                        'source_refs': [{'segment_id': 's1', 'quote': '英文改錯'}],
                    },
                    {
                        'type': 'cloze_practice',
                        'title': '二進制練習',
                        'items': [
                            {
                                'label': '第1題',
                                'mode': 'bit_toggle',
                                'prompt': '填入 0b1010 的 4-bit 表示：{{b1}}',
                                'blanks': [
                                    {'id': 'b1', 'blank_type': 'bit_toggle', 'accepted_answers': ['1010'], 'bit_labels': ['8', '4', '2', '1']},
                                ],
                                'explanation': '二進制由高位到低位表示。',
                            }
                        ],
                        'source_refs': [{'segment_id': 's1', 'quote': '二進制轉換'}],
                    },
                    {
                        'type': 'step_walkthrough',
                        'title': '邏輯閘真值表',
                        'mode': 'steps',
                        'steps': [
                            {
                                'label': 'Step 1',
                                'content': 'AND 真值表檢視。',
                                'table_headers': ['A', 'B', 'OUT'],
                                'table_rows': [['0', '0', '0'], ['1', '1', '1']],
                            },
                            {
                                'label': 'Step 2',
                                'content': 'OR 真值表檢視。',
                                'table_headers': ['A', 'B', 'OUT'],
                                'table_rows': [['0', '1', '1'], ['1', '0', '1']],
                            },
                        ],
                        'source_refs': [{'segment_id': 's1', 'quote': '二進制轉換'}],
                    },
                ],
            }
        ],
    }

    def _check_text(text, ids, sources):
        evidence = ' '.join(sources[k] for k in ids)
        a, c, sp = number_tokens(text)
        ev = set().union(*number_tokens(evidence, source=True))
        if not (a <= ev and c <= ev and sp <= ev):
            from meetingbro.reports.errors import ReportValidationError
            raise ReportValidationError('Unsupported number', code='unsupported_report_claim')

    doc = validate_v2(raw, [('s1', transcript_text)], {'s1': seg}, 'zh', _check_text, strict_sources=True)
    assert doc.coverage == 'complete'
    assert [b.type for b in doc.parts[0].blocks] == [
        'code_walkthrough', 'relation_explorer', 'spot_and_fix', 'cloze_practice', 'step_walkthrough'
    ]

    # Unsupported factual claim in prose STILL fails!
    bad_raw = json.loads(json.dumps(raw))
    bad_raw['parts'][0]['blocks'] = [bad_raw['parts'][0]['blocks'][0]]
    bad_raw['parts'][0]['blocks'][0]['steps'][0]['explanation'] = '共有 99 respondents 參與測試。'
    with pytest.raises(ReportValidationError) as err:
        validate_v2(bad_raw, [('s1', transcript_text)], {'s1': seg}, 'zh', _check_text, strict_sources=True)
    assert err.value.code == 'unsupported_report_claim'

    # Missing / mismatched source_refs STILL fails with invalid_report_evidence!
    ungrounded = json.loads(json.dumps(raw))
    ungrounded['parts'][0]['blocks'] = [ungrounded['parts'][0]['blocks'][0]]
    ungrounded['parts'][0]['blocks'][0]['source_refs'] = [{'segment_id': 's1', 'quote': '不存在於逐字稿的引文'}]
    with pytest.raises(ReportValidationError) as err2:
        validate_v2(ungrounded, [('s1', transcript_text)], {'s1': seg}, 'zh', _check_text, strict_sources=True)
    assert err2.value.code == 'invalid_report_evidence'
