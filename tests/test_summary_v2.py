"""Three scene fixtures exercise the complete V2 authoring/export contract offline."""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest
from jsonschema import Draft202012Validator

from meetingbro.exporter import export_meeting
from meetingbro.reports.generator import generate_report, ReportGenerationError
from meetingbro.reports.standalone import write_standalone_report
from meetingbro.reports.svg import sanitize_svg
from meetingbro.reports.v2_markdown import report_markdown
from meetingbro.reports.v2_prompt import SCHEMA
from meetingbro.reports.v2_render import render_report
from meetingbro.reports.v2_schema import SummaryReportV2, BLOCK_ADAPTER
from meetingbro.schemas import ReportDocument, ReportRevision, TranscriptSegment
from meetingbro.storage.db import Storage


NOW = datetime.now(timezone.utc)


def source(text, key='s', start=725):
    return TranscriptSegment(id=key, meeting_id='m', start_time=start, end_time=start+10,
                             text=text, original_language='zh', confidence=1, created_at=NOW)


def scene(name):
    if name == 'seminar_debate':
        text = '倫理辯論：實名制降低濫用，但損害匿名表達。資料收集導致被監控感及寒蟬效應。先公開諮詢，再評估。管束強度為3級。甲方案12單位，乙方案6單位。'
        blocks = [
            dict(type='comparison_cards', title='實名與匿名', columns=2, items=[
                dict(badge='優點', headline='降低濫用', body='實名制降低濫用', tone='positive'),
                dict(badge='代價', headline='表達受限', body='損害匿名表達', tone='negative')]),
            dict(type='flow_chain', title='寒蟬效應', direction='horizontal', nodes=[
                dict(title='資料收集'), dict(title='被監控感'), dict(title='寒蟬效應')], outcome_badge='表達受限'),
            dict(type='rating_list', title='管束強度', metric_label='強度', max_level=3,
                 items=[dict(name='實名制', level=3, desc='降低濫用')]),
            dict(type='timeline', title='評估進程', events=[
                dict(time_label='先', title='公開諮詢', desc='公開諮詢'),
                dict(time_label='再', title='評估', desc='評估', is_milestone=True)]),
            dict(type='metric_comparison', title='方案成本', metrics=[
                dict(label='甲方案', value_text='12單位', trend='up'),
                dict(label='乙方案', value_text='6單位', trend='down')]),
            dict(type='callout_quote', label='核心觀點', headline='匿名表達', body='實名制降低濫用，但損害匿名表達。', variant='primary'),
        ]
        title, theme = '倫理辯論與匿名表達', 'ocean_blue'
    elif name == 'language_drill':
        text = '英語課作業星期五提交。原句 He go to school. 應改為 He goes to school. 因主詞是第三人稱單數。/θ/ 是清輔音，例如 think, bath。/æ/ 是元音，例如 cat。舌尖輕觸上齒，送氣。'
        blocks = [
            dict(type='notice_board', title='本週作業', items=[dict(badge='作業', title='英語課作業', detail='提交作業', deadline_or_meta='星期五', urgent=True)]),
            dict(type='concept_grid', title='IPA 發音', columns=2, cards=[
                dict(symbol_or_term='/θ/', category_tag='清輔音', definition='舌尖輕觸上齒，送氣', examples=['think', 'bath']),
                dict(symbol_or_term='/æ/', category_tag='元音', definition='元音', examples=['cat'])]),
            dict(type='correction_diff', title='病句修改', cases=[dict(error_type_badge='主謂一致', wrong_text='He go to school.', error_highlight='go', right_text='He goes to school.', fix_highlight='goes', explanation='主詞是第三人稱單數。')]),
            dict(type='callout_quote', label='', headline='主謂一致', body='主詞是第三人稱單數。', variant='neutral'),
            dict(type='data_table', title='發音對照', headers=['音標', '類別'], rows=[['/θ/', '清輔音'], ['/æ/', '元音']]),
        ]
        title, theme = '英語語法與 IPA 課堂', 'jade_teal'
    else:
        text = '口頭展示備考：內容40%，表達30%，投影片30%。先閱讀題目，再準備投影片，最後練習。應清楚表達，避免照稿朗讀。小明負責練習，星期五完成。準備包含內容和表達；內容須閱讀題目。'
        blocks = [
            dict(type='rubric_bars', title='評分權重', total_label='口頭展示', items=[
                dict(label='內容', weight_text='40%', percentage=40, criteria_desc='內容'),
                dict(label='表達', weight_text='30%', percentage=30, criteria_desc='清楚表達'),
                dict(label='投影片', weight_text='30%', percentage=30, criteria_desc='準備投影片')]),
            dict(type='step_cards', title='準備流程', steps=[
                dict(step_label='STEP 1', title='閱讀題目', desc='先閱讀題目'),
                dict(step_label='STEP 2', title='準備投影片', desc='再準備投影片'),
                dict(step_label='STEP 3', title='練習', desc='最後練習')]),
            dict(type='visual_diagram', title='準備架構', diagram_kind='hierarchy_tree', root_node=dict(label='準備', children=[
                dict(label='內容', children=[dict(label='閱讀題目')]), dict(label='表達', note='清楚表達')])),
            dict(type='action_checklist', title='備考核對', items=[dict(id='practice', task='練習', owner='小明', due='星期五')]),
            dict(type='callout_quote', label='', headline='展示技巧', body='避免照稿朗讀。', variant='neutral'),
        ]
        title, theme = '口頭展示備考指南', 'indigo_violet'
    for block in blocks:
        block['source_refs'] = [dict(segment_id='s', quote=text, timestamp_label='untrusted')]
    payload = dict(schema_version='2.0', archetype=name, theme=theme, meta=dict(
        icon='📚', category='課堂與討論', title=title, lead=text, tags=[dict(label='主題', value=title)],
        hero_callout=dict(style='key_takeaway', label='核心重點', headline=title, body=text)),
        parts=[dict(part_id='overview', part_number=1, part_title=title, blocks=blocks)])
    return payload, source(text)


class Client:
    max_output_tokens = 7200
    def __init__(self, *payloads):
        self.payloads = iter(payloads)
        self.calls = []
    def chat(self, **kwargs):
        self.calls.append(kwargs)
        value = next(self.payloads)
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def revision(doc):
    return ReportRevision(report_id='r', meeting_id='m', report_type='meeting', revision=1, document=doc, created_at=NOW)


@pytest.mark.parametrize('name', ['seminar_debate', 'language_drill', 'exam_prep'])
def test_scene_generation_storage_html_and_markdown(name, tmp_path):
    payload, segment = scene(name)
    client = Client('```json\n' + json.dumps(payload, ensure_ascii=False) + '\n```')
    doc = generate_report([segment], language='zh', client=client)
    assert isinstance(doc, SummaryReportV2)
    assert doc.archetype == name and doc.schema_version == '2.0'
    assert len({b.type for p in doc.parts for b in p.blocks}) >= 4
    assert all(ref.timestamp_label == '12:05' for p in doc.parts for b in p.blocks for ref in b.source_refs)
    assert len(client.calls) == 1 and client.calls[0]['single_attempt'] is True
    assert 'Traditional Chinese' in client.calls[0]['system']
    storage = Storage(tmp_path / 'db.sqlite')
    storage.create_meeting('m')
    storage.insert_segment(segment)
    storage.insert_report_revision(revision(doc))
    saved = storage.list_report_revisions('m')[0]
    assert isinstance(saved.document, SummaryReportV2)
    assert saved.document == doc
    result = export_meeting(storage=storage, meeting_id='m', export_root=tmp_path / 'exports')
    html = (tmp_path / 'exports' / result.export_dir / 'meeting-report.html').read_text()
    markdown = (tmp_path / 'exports' / result.export_dir / 'summary.md').read_text()
    assert html == render_report(saved, [segment])
    assert markdown == report_markdown(doc)
    assert f'data-theme="{doc.theme}"' in html and 'Content-Security-Policy' in html
    assert 'https://' not in html and '<script src=' not in html
    for block in doc.parts[0].blocks:
        assert f'data-block-type="{block.type}"' in html
    if name == 'language_drill':
        assert '<del>go</del>' in html and '<mark>goes</mark>' in html
        assert '/θ/' in markdown and '❌' in markdown and '<details><summary>' in markdown
    if name == 'exam_prep':
        assert 'width:40%' in html and '[ ] 練習' in markdown and '| 內容 | 40% |' in markdown
    storage.close()


def test_schema_and_summary_variants():
    Draft202012Validator.check_schema(SCHEMA)
    variants = set()
    for name in ['seminar_debate', 'language_drill', 'exam_prep']:
        payload, _ = scene(name)
        Draft202012Validator(SummaryReportV2.model_json_schema()).validate(payload)
        for block in payload['parts'][0]['blocks']:
            variants.add(BLOCK_ADAPTER.validate_python(block).type)
    assert len(variants) == 14
    schema_json = json.dumps(SCHEMA)
    assert 'FlashcardQA' in schema_json
    assert 'QuizChoice' in schema_json
    assert 'StepWalkthrough' in schema_json
    assert 'DecisionChecker' in schema_json
    # Strict provider output uses every declared field, but model input can omit defaults.
    def check(node):
        if isinstance(node, dict):
            if node.get('type') == 'object':
                assert set(node['required']) == set(node['properties'])
                assert node['additionalProperties'] is False
            for value in node.values(): check(value)
        elif isinstance(node, list):
            for value in node: check(value)
    check(SCHEMA)


def test_one_bad_block_degrades_without_losing_the_report():
    payload, segment = scene('language_drill')
    broken = payload['parts'][0]['blocks'][1]
    broken['columns'] = 99
    doc = generate_report([segment], language='zh', client=Client(payload))
    assert doc.parts[0].blocks[1].type == 'callout_quote'
    assert '/θ/' in doc.parts[0].blocks[1].body
    assert doc.warnings
    assert len(doc.parts[0].blocks) == 5


@pytest.mark.parametrize('change,code', [
    ('source', 'invalid_report_sources'),
    ('number', 'unsupported_report_claim'), ('percentage', 'unsupported_report_claim'),
])
def test_evidence_checks_survive_v2_and_fallback(change, code):
    payload, segment = scene('exam_prep')
    block = payload['parts'][0]['blocks'][0]
    if change == 'source': block['source_refs'][0]['segment_id'] = 'other-meeting'
    elif change == 'percentage': block['items'][0]['percentage'] = 99
    else:
        block['items'][0]['weight_text'] = '99%'
        block['extra_field'] = 'forces fallback'
    if change in ('number', 'percentage'):
        doc = generate_report([segment], language='zh', client=Client(payload))
        assert doc.warnings and len(doc.parts[0].blocks) == len(payload['parts'][0]['blocks']) - 1
        assert '99' not in report_markdown(doc)
        return
    with pytest.raises(ReportGenerationError) as exc:
        generate_report([segment], language='zh', client=Client(payload))
    assert exc.value.code == code


@pytest.mark.parametrize('svg', [
    '<svg viewBox="0 0 200 100" onload="alert(1)"><script>alert(1)</script><rect width="100" height="40" fill="#2563EB" onclick="alert(1)"/><foreignObject><iframe src="https://evil"/></foreignObject></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100"><a href="javascript:alert(1)"><text>evil</text></a><image href="https://evil"/><path d="M0 0 L10 10" fill="url(https://evil)" style="background:url(https://evil)"/></svg>',
])
def test_svg_allowlist_removes_active_elements_attributes_and_colors(svg):
    clean = sanitize_svg(svg)
    assert clean and 'viewBox="0 0 200 100"' in clean
    for value in ['script', 'onload', 'onclick', 'foreignObject', 'iframe', 'href', 'style=', 'https://evil', 'url(']:
        assert value not in clean
    assert sanitize_svg(clean) == clean


@pytest.mark.parametrize('svg', [
    '<!DOCTYPE svg [<!ENTITY secret SYSTEM "file:///etc/passwd">]><svg viewBox="0 0 100 100">&secret;</svg>',
    '<svg viewBox="0 0 99999 100"/>', '<svg viewBox="0 0 NaN 100"/>', '<svg viewBox="0 0 1 1"/>',
    '<svg><path d="M0 0"/></svg>', '<svg xmlns="urn:evil" viewBox="0 0 100 100"/>',
])
def test_svg_rejects_entities_bad_sizes_and_non_svg_namespace(svg):
    assert sanitize_svg(svg) == ''


def test_xss_text_and_svg_in_both_exporters(tmp_path):
    payload, segment = scene('exam_prep')
    evil = '</summary><script>alert(1)</script><img src=x onerror=alert(1)>'
    payload['meta']['title'] = evil
    payload['parts'][0]['blocks'][4]['headline'] = evil
    payload['parts'][0]['blocks'][4]['body'] = '[click](javascript:alert(1))'
    payload['parts'][0]['blocks'].append(dict(type='visual_diagram', diagram_kind='inline_svg',
        svg_markup='<svg viewBox="0 0 100 100"><script>alert(1)</script><text x="10" y="20">safe</text></svg>'))
    doc = SummaryReportV2.model_validate(payload)
    html = render_report(revision(doc), [segment])
    md = report_markdown(doc)
    assert html.count('<script>') == 1  # Only the built-in CSP-hashed controller.
    assert '<img ' not in html and '&lt;script&gt;' in html
    assert '<script>' not in md and '<img ' not in md and '\\[click\\]' in md
    assert 'script' not in doc.parts[0].blocks[-1].svg_markup


def test_quadrants_svg_print_and_v1_compatibility(tmp_path):
    payload, segment = scene('exam_prep')
    payload['parts'][0]['blocks'].append(dict(type='visual_diagram', diagram_kind='quadrant',
        quadrants=[dict(position=position, title=position, items=['review']) for position in
                   ['bottom_right', 'top_left', 'bottom_left', 'top_right']]))
    doc = SummaryReportV2.model_validate(payload)
    html = render_report(revision(doc), [segment])
    assert 'class="quadrants"' in html and r'| top\_left |' in report_markdown(doc)
    assert '@media print' in html and 'print-color-adjust:exact' in html and 'break-inside:avoid' in html
    old = ReportRevision.model_validate(dict(report_id='old', meeting_id='m', report_type='meeting', revision=1,
        created_at=NOW, document=dict(generation_method='llm', title='Old history', sections=[dict(title='Old section', blocks=[dict(text='Old detail')])])) )
    assert isinstance(old.document, ReportDocument)
    path = tmp_path / 'old.html'
    write_standalone_report(path, old, [segment])
    assert 'Old detail' in path.read_text()


def test_v2_read_endpoints_and_atomic_final_job(tmp_path):
    from meetingbro.main import app, report_html, report_markdown_text
    from fastapi import HTTPException
    payload, segment = scene('language_drill')
    doc = generate_report([segment], language='en', client=Client(payload))
    assert doc.language == 'en'
    storage = Storage(tmp_path / 'db.sqlite')
    storage.create_meeting('m')
    storage.insert_segment(segment)
    storage.queue_final_summary('job', 'm', 'zh', '')
    assert storage.claim_final_summary_job()
    assert storage.complete_final_summary_job('job', [], revision(doc))
    app.state.storage = storage
    async def check():
        html = await report_html('m', 'r', 1)
        assert html.body.decode() == render_report(revision(doc), [segment])
        assert '<html lang="en">' in html.body.decode()
        markdown = await report_markdown_text('m', 'r', 1)
        assert markdown.body.decode() == report_markdown(doc)
        with pytest.raises(HTTPException): await report_html('another-meeting', 'r', 1)
        with pytest.raises(HTTPException): await report_html('m', 'r', 2)
    asyncio.run(check())
    storage.close()


def test_multi_chunk_merge_and_partial_coverage():
    payload, segment = scene('language_drill')
    long = segment.model_copy(update={'text': segment.text * 200})
    class Chunks:
        calls = 0
        def chat(self, **kwargs):
            self.calls += 1
            if self.calls == 2: raise TimeoutError('offline fixture failure')
            obj = deepcopy(payload)
            for block in obj['parts'][0]['blocks']: block['source_refs'][0]['quote'] = ''
            return json.dumps(obj)
    client = Chunks()
    doc = generate_report([long], language='zh', client=client)
    assert doc.coverage == 'partial' and doc.missing_parts[0].reason == 'model_timeout'
    assert len(doc.parts) >= 2 and len({p.part_id for p in doc.parts}) == len(doc.parts)
    assert doc.warnings


def test_empty_block_recovers_as_source_backed_notice_and_explicit_v1_reads():
    payload, segment = scene('language_drill')
    payload['parts'][0]['blocks'][0] = {'type': 'notice_board'}
    doc = generate_report([segment], language='zh', client=Client(payload))
    assert doc.parts[0].blocks[0].type == 'callout_quote'
    assert doc.parts[0].blocks[0].source_refs[0].segment_id == 's'
    old = ReportDocument.model_validate({'schema_version': '1.0', 'title': 'history'})
    assert old.title == 'history'


def test_history_list_uses_v2_meta_title_and_prompt_includes_payload_schema(tmp_path):
    payload, segment = scene('language_drill')
    client = Client(payload)
    doc = generate_report([segment], language='zh', client=client)
    assert '"wrong_text"' in client.calls[0]['system'] and '"symbol_or_term"' in client.calls[0]['system']
    storage = Storage(tmp_path / 'db.sqlite')
    storage.create_meeting('m')
    storage.insert_segment(segment)
    storage.insert_report_revision(revision(doc))
    assert storage.list_meetings()[0]['report_title'] == doc.meta.title
    storage.close()


def test_truncated_response_publishes_only_validated_complete_blocks():
    from meetingbro.llm.openai_compatible import LLMResponseError
    from meetingbro.reports.v2_validation import completed_blocks_prefix
    payload, segment = scene('language_drill')
    raw = json.dumps(payload, ensure_ascii=False)
    # Cut in the middle of the final block's data, after previous blocks closed.
    end = raw.index('"data_table"') + 4
    truncated = raw[:end]
    assert completed_blocks_prefix(truncated)['parts'][0]['blocks'] == payload['parts'][0]['blocks'][:-1]
    assert completed_blocks_prefix('{"schema_version":"2.0","meta":{"tags":[{"label":"x"}') is None

    class Truncated:
        def chat(self, **kwargs):
            exc = LLMResponseError('output_truncated', 'limit')
            exc.partial_content = truncated
            raise exc

    doc = generate_report([segment], language='zh', client=Truncated())
    assert doc.coverage == 'partial' and doc.missing_parts[0].reason == 'output_truncated'
    assert len(doc.parts[0].blocks) == 4


def test_only_unverified_block_still_fails_with_specific_location():
    payload, segment = scene('exam_prep')
    rubric = payload['parts'][0]['blocks'][0]
    rubric['items'][0]['percentage'] = 99
    payload['parts'][0]['blocks'] = [rubric]
    with pytest.raises(ReportGenerationError) as exc:
        generate_report([segment], language='zh', client=Client(payload))
    assert exc.value.code == 'unsupported_report_claim'
    assert exc.value.location == 'parts.0.parts.0.blocks.0'


def test_citations_restore_original_typography_without_matching_changed_words_or_values():
    from meetingbro.reports.v2_validation import source_excerpt

    source = '同事說：這台 MacBook  Pro，重 1.5 公斤。'
    assert source_excerpt('MacBook Pro,重 1.5 公斤.', source) == 'MacBook  Pro，重 1.5 公斤。'
    for wrong in ('重 15 公斤', '重 1.6 公斤', 'MacBook Air', '這台電腦', 'Mac Book Pro'):
        assert source_excerpt(wrong, source) is None


def test_quote_mismatch_is_local_to_the_citation_across_history_and_exports(tmp_path):
    payload, segment = scene('exam_prep')
    bad_quote = 'This sentence never appeared in the recording.'
    blocks = payload['parts'][0]['blocks']
    blocks[0]['source_refs'][0]['quote'] = bad_quote
    doc = generate_report([segment], language='zh', client=Client(payload))
    storage = Storage(tmp_path / 'history.sqlite')
    try:
        storage.create_meeting('m')
        storage.insert_segment(segment)
        storage.insert_report_revision(revision(doc))
        saved = storage.list_report_revisions('m')[0]
        report = saved.document
        assert report.coverage == 'complete' and not report.warnings
        assert len(report.parts[0].blocks) == len(blocks)
        rubric = report.parts[0].blocks[0]
        assert rubric.type == 'rubric_bars' and rubric.items[0].weight_text == '40%'
        assert rubric.source_refs[0].quote_mismatch and rubric.source_refs[0].quote == ''
        note = rubric.citation_note('zh')
        assert '12:05' in note and all(not b.citation_note('zh') for b in report.parts[0].blocks[1:])
        for output in [render_report(saved, [segment]), report_markdown(report)]:
            assert note not in output and bad_quote not in output and '40%' in output
        assert bad_quote not in report.model_dump_json()
        assert 'quote_mismatch' not in json.dumps(SCHEMA)
    finally:
        storage.close()
