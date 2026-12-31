"""Cross-feature checks for the recorder and offline HTML, with no paid requests."""
import asyncio
from datetime import datetime, timezone
import json

import pytest

from meetingbro import main
from meetingbro.reports.figures import bar_values
from meetingbro.reports.generator import generate_report
from meetingbro.reports.progress import Progress, current_progress
from meetingbro.reports.scene import infer_summary_kind
from meetingbro.reports.v2_render import render_report
from meetingbro.reports.v2_prompt import SCHEMA, MEETING_SCHEMA, SUMMARY_SCHEMA
from meetingbro.schemas import ReportRevision, TranscriptSegment
from summary_fixtures import summary_response


def segments(*texts):
    return [TranscriptSegment(id=f's{i}', meeting_id='reading', text=text, start_time=i*100, end_time=i*100+50,
            original_language='zh', confidence=1, created_at=datetime.now(timezone.utc)) for i, text in enumerate(texts)]


@pytest.mark.parametrize('text, kind', [
    ('各位同學，今堂我哋會用例題講解點樣求導。', 'lesson'),
    ('Today’s lecture covers grammar. The exam is on Friday.', 'lesson'),
    ('同学们，今天讲公式。期末考试要复习课本。', 'lesson'),
    ('Vorlesung zur Prüfung und Hausaufgaben.', 'lesson'),
    ('團隊會議決定下星期上線，小明負責跟進客戶，之後錄製課程。', 'meeting'),
    ('In this meeting we agreed on the budget for the lecture.', 'meeting'),
    ('', 'meeting'),
])
def test_scene_selection(text, kind):
    assert infer_summary_kind(segments(text)) == kind


def test_no_practice_contract_or_routes():
    assert not any('exercises' in path for path in main.app.openapi()['paths'])
    assert 'flashcard' not in json.dumps(MEETING_SCHEMA).lower()
    assert 'flashcard' in json.dumps(SCHEMA).lower()
    assert 'flashcard' in json.dumps(SUMMARY_SCHEMA).lower()


def test_progress_interpolates_inside_real_work_then_cleans_up(monkeypatch):
    now = [0]
    monkeypatch.setattr('meetingbro.reports.progress.monotonic', lambda: now[0])
    tracker = Progress('first')
    tracker.model = 'example'
    try:
        assert current_progress('first')['percent'] == 0
        assert current_progress('unrelated') is None
        tracker.begin('writing', 1, 2)
        start = current_progress('first')
        now[0] += 10
        update = asyncio.run(main.report_progress('first'))
        assert start['percent'] < update['percent'] < 55
        assert start['remaining_seconds'] > update['remaining_seconds'] > 0
        tracker.record_call(10)
        tracker.begin('writing', 2, 2)
        assert current_progress('first')['remaining_seconds'] == 10
        now[0] += 60
        late = current_progress('first')
        assert late['overrun'] and late['percent'] < 90
        tracker.begin('saving')
        assert current_progress('first')['percent'] == 98
    finally:
        tracker.close()
    assert current_progress('first') is None


def demo_inputs():
    rows = segments(
        '圖書館會議決定先在北館試行延長開放。考試期間晚間座位不足，但通宵開放需要額外保安。先試夜間自修，再看入場紀錄決定其他分館是否跟隨。',
        '上星期同一時段點算，北館有 84 人候位，南館有 36 人，東館有 12 人。三間館都是在晚上八時點算，並非全日入場人次。',
        '北館現有 120 個座位，有夜班保安。南館有 90 個座位，需要另聘保安。東館只有 60 個座位，夜間要維修照明。',
        '星期一開放預約，讀者可以揀晚間時段。星期三開始試行，北館延長至晚上十一時。星期五檢討，對照入場紀錄和候位人數，再決定是否擴展。',
        '入場流程是先用學生證預約座位，再到入口拍卡確認，離開前要在自助機簽退。未簽退的座位不會釋放，所以請當值同事提醒讀者。',
        '嘉欣負責星期一更新預約頁，列明夜間自修區入口。志明負責星期五整理每晚到場人數和候位情況。')
    def block(kind, ref, **fields):
        return dict(type=kind, source_refs=[dict(excerpt_id=ref)], **fields)
    payload = dict(schema_version='2.0', archetype='meeting_decision', theme='ocean_blue',
        meta=dict(icon='', category='圖書館營運會議', title='北館延長開放，先試行夜間自修',
                  lead='考試期間晚間座位不足。北館候位人數最多，亦已有夜班保安，館方決定先在北館試行，再按入場紀錄決定其他分館是否跟隨。'),
        parts=[
            dict(part_id='demand', part_number=1, part_title='為何從北館開始', blocks=[
                block('metric_comparison', 2, title='晚上八時，哪間館最多人等位？',
                      context='上星期，館方在同一時段到各分館點算。北館門外仍有 84 人等候，南館和東館的隊伍相對較短。',
                      metrics=[dict(label=name, value_text=value) for name, value in
                               [('北館', '84 人'), ('南館', '36 人'), ('東館', '12 人')]],
                      footnote='點算只反映當晚八時的候位情況，不能當作全日入場人次。'),
                block('data_table', 3, title='各館可以動用的座位與人手',
                      headers=['分館', '座位數量', '夜間開放條件'],
                      rows=[['北館', '120', '已有夜班保安'], ['南館', '90', '須另聘保安'], ['東館', '60', '夜間維修照明']],
                      insight='北館有現成的夜班人手。南館要先安排保安，東館則要處理照明維修。')]),
            dict(part_id='pilot', part_number=2, part_title='由預約到檢討', blocks=[
                block('timeline', 4, title='試行首週安排', events=[
                    dict(time_label='星期一', title='開放預約', desc='讀者可在預約頁選擇夜間自修時段。'),
                    dict(time_label='星期三', title='北館延長開放至晚上十一時', desc='夜間自修正式試行。', is_milestone=True),
                    dict(time_label='星期五', title='檢討其他分館是否跟隨', desc='對照實際入場紀錄及候位人數，再決定會否擴展。')]),
                block('flow_chain', 5, title='讀者離開後，座位如何重新開放？', direction='horizontal', nodes=[
                    dict(title='預約座位', subtitle='使用學生證'), dict(title='入場確認', subtitle='在入口拍卡'),
                    dict(title='簽退', subtitle='離開前使用自助機')],
                    insight='未簽退的座位不會釋放，當值同事要提醒讀者離開前完成最後一步。'),
                block('action_checklist', 6, title='本週分工', items=[
                    dict(id='page', task='更新預約頁，列明夜間自修區入口', owner='嘉欣', due='星期一'),
                    dict(id='data', task='整理每晚到場人數及候位情況', owner='志明', due='星期五')])])])
    return rows, payload


def render_demo():
    rows, payload = demo_inputs()
    class RecordedResponse:
        def chat(self, **kwargs):
            assert len(json.loads(kwargs['user'])['transcript']) == len(rows)
            return json.dumps(payload)
    doc = generate_report(rows, language='zh', summary_kind=infer_summary_kind(rows), client=RecordedResponse())
    report = ReportRevision(report_id='example', revision=1, report_type='meeting', meeting_id='reading',
                            document=doc, created_at=datetime.now(timezone.utc))
    return report, render_report(report, rows)


def test_readable_summary_in_both_modes():
    report, html = render_demo()
    assert report.document.coverage == 'complete'
    assert '<table>' in html and 'class="timeline"' in html and '<svg class="route"' in html
    assert html.count('<svg class="bar"') == 6 and 'class="insight"' in html
    markup_only = html.split('<script>', 1)[0]
    assert 'class="toolbar"' not in markup_only and '<details' not in markup_only and '<nav' not in markup_only
    assert 'class="quiz-item"' not in markup_only and 'class="flashcard"' not in markup_only
    report.document.warnings = ['找不到逐字稿來源']
    report.document.meta.title = '冇逐字稿做證據'
    html = render_report(report, [])
    assert '<title>為何從北館開始</title>' in html and '逐字稿' not in html


def test_no_mixed_scales():
    assert bar_values(['24 人', '36%']) == []
    assert bar_values(['約 24 人', '36 人']) == []
    assert bar_values(['2024', '2026']) == []
    assert bar_values(['25%', '50%']) == [25, 50]
    assert bar_values(['1,250 人', '2,500 人']) == [50, 100]


def test_drop_unsupported_caption_without_losing_verified_table():
    data = summary_response('本週的候位情況')
    data['parts'][0]['blocks'] = [dict(type='data_table', title='候位', context='合共有 99 人。',
                                       headers=['館別', '人數'], rows=[['北館', '25 人'], ['南館', '12 人']],
                                       source_refs=[dict(excerpt_id=1)])]
    class Client:
        def chat(self, **kwargs):
            return json.dumps(data)
    doc = generate_report(segments('北館有 25 人，南館有 12 人。'), language='zh', client=Client(), summary_kind='lesson')
    assert doc.coverage == 'partial'
    block = doc.parts[0].blocks[0]
    assert block.type == 'data_table' and not block.context


def test_chapter_timeline_follows_recorded_passages_and_never_guesses_import_times():
    report, _ = render_demo()
    rows, _ = demo_inputs()
    report.document.parts[1].blocks.pop(0)
    html = render_report(report, rows)
    assert '<time>01:40</time>為何從北館開始' in html
    assert '<time>06:40</time>由預約到檢討' in html
    for row in rows:
        row.source_filename = 'library.md'
    assert '<time>' not in render_report(report, rows)
    rows[1].text = '`00:52` **嘉欣**：' + rows[1].text
    rows[4].text = '時間 09:20\n[1:03:02] 志明：' + rows[4].text
    html = render_report(report, rows)
    assert '<time>00:52</time>' in html and '<time>01:03:02</time>' in html
    rows[1].text += rows[1].text
    main_html = render_report(report, rows).split('<main', 1)[1]
    assert '<time>' not in main_html and 'class="recording-line"' not in main_html


def test_hide_only_editorial_notes():
    from meetingbro.reports.editorial import reader_text
    assert reader_text('搵唔到') == ''
    assert reader_text('冇逐字稿做證據。北館會延長開放。') == '北館會延長開放。'
    assert reader_text('研究人員搵唔到兩者有關連。') == '研究人員搵唔到兩者有關連。'
