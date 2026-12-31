"""Summary modes and provenance across planned transcript spans."""
from datetime import datetime, timezone
import json

import pytest

from meetingbro.reports.generator import ReportGenerationError, generate_report
from meetingbro.schemas import TranscriptSegment


def segment(text, key='s', start=0):
    return TranscriptSegment(id=key, meeting_id='test', start_time=start, end_time=start + 10,
                             text=text, original_language='en', confidence=1,
                             created_at=datetime.now(timezone.utc))


def block(source, quote, body='Keep the pilot on schedule.'):
    return dict(type='callout_quote', title='', label='Decision', headline='', body=body,
                variant='neutral', source_refs=[dict(segment_id=source, quote=quote)])


def sourced(name, *excerpts, **content):
    return dict(type=name, title='', source_refs=[dict(excerpt_id=index) for index in excerpts], **content)


def prose(body, excerpt):
    return sourced('callout_quote', excerpt, label='', headline='', body=body, variant='neutral')


def report(*blocks):
    return dict(schema_version='2.0', archetype='meeting_decision', theme='slate_minimal',
                meta=dict(icon='', category='Minutes', title='Pilot coordination', lead=''),
                parts=[dict(part_number=1, part_id='chapter', part_title='Pilot decision', blocks=list(blocks))])


class Client:
    def __init__(self, respond):
        self.calls = []
        self.respond = respond

    def chat(self, **kwargs):
        evidence = json.loads(kwargs['user'])
        self.calls.append((kwargs, evidence))
        return json.dumps(self.respond(evidence))


@pytest.mark.parametrize('kind', ['meeting', 'lesson'])
def test_short_summary_uses_one_call_with_no_practice_or_layout_minimum(kind):
    good = block('s', 'Keep the pilot on schedule.')
    good['source_refs'] = [dict(excerpt_id=1)]
    unwanted = dict(type='exercise', cards=[dict(question='When?', answer='Soon')])
    client = Client(lambda evidence: report(good, unwanted))
    doc = generate_report([segment('Keep the pilot on schedule.')], language='en', summary_kind=kind,
                          client=client, max_model_calls=1)
    assert doc.coverage == 'complete' and doc.summary_kind == kind
    assert [b.type for b in doc.parts[0].blocks] == ['callout_quote']
    ref = doc.parts[0].blocks[0].source_refs[0]
    assert (ref.segment_id, ref.quote) == ('s', 'Keep the pilot on schedule.')
    [(call, _)] = client.calls
    assert call['single_attempt']
    refs = call['response_schema']['$defs']['Part']['properties']['blocks']['items']['anyOf']
    if kind == 'meeting':
        assert not any('FlashcardQA' in choice['$ref'] for choice in refs)
        assert any('DecisionChecker' in choice['$ref'] for choice in refs)
    else:
        assert any('FlashcardQA' in choice['$ref'] for choice in refs)
        assert any('QuizChoice' in choice['$ref'] for choice in refs)
        assert any('StepWalkthrough' in choice['$ref'] for choice in refs)
        assert any('DecisionChecker' in choice['$ref'] for choice in refs)


def test_incomplete_global_plan_cannot_publish_complete_coverage():
    rows = [segment('Pilot was approved. ' + 'a' * 3000, 'early', 0),
            segment('Deployment is pending. ' + 'b' * 3000, 'middle', 20),
            segment('Pilot received feedback. ' + 'c' * 3000, 'late', 40)]

    def respond(evidence):
        if 'spans' in evidence:
            assert [span['span_id'] for span in evidence['spans']] == [1, 2, 3]
            return {'title': 'Pilot coordination', 'chapters': [{'title': 'Pilot', 'span_ids': [1, 3]}]}
        assert [item['span_id'] for item in evidence['transcript_spans']] == [1, 3]
        return report(block('early', 'Pilot was approved.'), block('late', 'Pilot received feedback.'))

    client = Client(respond)
    doc = generate_report(rows, language='en', summary_kind='meeting', client=client, max_model_calls=2)
    assert len(client.calls) == 2
    assert doc.coverage == 'partial'
    assert doc.meta.title == 'Pilot coordination'
    assert doc.cited_ids() == {'early', 'late'}
    assert [(gap.part, gap.start_time, gap.reason) for gap in doc.missing_parts] == [
        (2, 20, 'unplanned_transcript_span')]


def test_a_citation_cannot_refer_to_a_different_piece_of_the_same_segment():
    row = segment('Beginning. ' + 'a' * 8100 + ' End.')
    def respond(evidence):
        if 'spans' in evidence:
            return {'title': 'Review', 'chapters': [{'title': 'Review', 'span_ids': [1, 3]}]}
        ending = evidence['transcript'][-1][0]
        good = block('s', 'Ignored')
        good['source_refs'] = [{'excerpt_id': ending}]
        return report(block('s', 'End.'), good)

    doc = generate_report([row], language='en', summary_kind='lesson', client=Client(respond))
    assert doc.coverage == 'partial'
    assert all(len(part.blocks) == 1 for part in doc.parts)
    assert doc.cited_ids() == {'s'}
    assert doc.parts[0].blocks[0].source_refs[0].quote.endswith(' End.')


def test_long_inventory_and_model_call_budget():
    rows = [segment(f'Pilot status. ' + 'a' * 3000, f's{key}', key * 20) for key in range(5)]

    def respond(evidence):
        if 'spans' in evidence:
            assert all('topics' in span and not 'transcript' in span for span in evidence['spans'])
            return {'title': 'Pilot review', 'chapters': [
                {'title': 'Pilot', 'span_ids': [key]} for key in range(1, 6)
            ]}
        if 'span_id' in evidence:
            return {'topics': 'Pilot status.'}
        cited = block('s', 'Ignored')
        cited['source_refs'] = [{'excerpt_id': evidence['transcript'][0][0]}]
        return report(cited)

    full_client = Client(respond)
    complete = generate_report(rows, language='en', summary_kind='meeting', client=full_client)
    assert complete.coverage == 'complete'
    assert sum('span_id' in evidence for _, evidence in full_client.calls) == 5

    client = Client(respond)
    doc = generate_report(rows, language='en', summary_kind='meeting', client=client, max_model_calls=4)
    assert len(client.calls) == 4
    assert len(doc.parts) == 3
    assert doc.coverage == 'partial'
    assert {gap.reason for gap in doc.missing_parts} == {'model_call_budget_exhausted'}


def test_explicit_summary_rejects_uncited_content():
    client = Client(lambda evidence: report(block('s', 'Made-up quote.')))
    with pytest.raises(ReportGenerationError) as error:
        generate_report([segment('Real transcript.')], language='en', summary_kind='meeting', client=client)
    assert error.value.code == 'invalid_report_evidence'


def test_math_plot_requires_the_polynomial_as_recorded():
    evidence = 'The curve y = x³ has a horizontal tangent at x = 0.'
    math_block = dict(type='math_steps', title='Cubic curve',
                      plot=dict(coefficients=[0, 0, 0, 1], x_min=-2, x_max=2, y_min=-8, y_max=8),
                      steps=[dict(label='Tangent', explanation='The tangent is horizontal.',
                                  marker=dict(x=0, label='Origin'), tangent=True)],
                      source_refs=[dict(segment_id='s', quote=evidence)])
    client = Client(lambda _: report(math_block))
    doc = generate_report([segment(evidence)], language='en', summary_kind='lesson', client=client)
    assert doc.parts[0].blocks[0].type == 'math_steps'

    # Changing a sign is unsupported even though the cited numbers still match.
    math_block['plot']['coefficients'][-1] = -1
    with pytest.raises(ReportGenerationError) as error:
        generate_report([segment(evidence)], language='en', summary_kind='lesson', client=client)
    assert error.value.code == 'unsupported_report_claim'


def test_layered_example_preserves_the_recorded_sentence():
    evidence = 'Cold winds shake trees.'
    layered = dict(type='layered_example', title='Sentence structure',
                   layers=[dict(id='subject', label='Subject'), dict(id='verb', label='Verb')],
                   examples=[dict(label='Example', words=[
                       dict(text='Cold winds', layers=['subject']),
                       dict(text=' ', layers=[]),
                       dict(text='shake', layers=['verb']),
                       dict(text=' trees.', layers=[]),
                   ])],
                   source_refs=[dict(segment_id='s', quote=evidence)])
    client = Client(lambda _: report(layered))
    doc = generate_report([segment(evidence)], language='en', summary_kind='lesson', client=client)
    assert doc.parts[0].blocks[0].type == 'layered_example'
    layered['examples'][0]['words'][0]['text'] = 'Warm winds'
    with pytest.raises(ReportGenerationError) as error:
        generate_report([segment(evidence)], language='en', summary_kind='lesson', client=client)
    assert error.value.code == 'unsupported_report_claim'



def test_chapter_can_reuse_evidence_and_missing_citations_cannot_reopen_coverage():
    rows = [segment('Pilot approved. ' + 'a' * 3000, 'early', 0),
            segment('Pilot feedback. ' + 'b' * 3000, 'late', 20),
            segment('Pilot concluded. ' + 'c' * 3000, 'conclusion', 40)]

    def respond(evidence):
        if 'spans' in evidence:
            return {'title': 'Pilot review', 'chapters': [
                {'title': 'Decision', 'span_ids': [1]},
                {'title': 'Feedback', 'span_ids': [1, 2]},
                {'title': 'Conclusion', 'span_ids': [3]},
            ]}
        start = evidence['transcript_spans'][-1]['first_excerpt']
        cited = block('s', 'Ignored')
        cited['source_refs'] = [{'excerpt_id': start}]
        return report(cited)

    doc = generate_report(rows, language='en', summary_kind='meeting', client=Client(respond))
    assert doc.coverage == 'complete'
    assert doc.missing_parts == []
    assert doc.cited_ids() == {'early', 'late', 'conclusion'}



@pytest.mark.parametrize('kind, chars', [('meeting', 5000), ('lesson', 8000)])
def test_normal_transcripts_up_to_eight_thousand_characters_get_one_call(kind, chars):
    client = Client(lambda evidence: report(block('s', 'Pilot status.')))
    text = ('Pilot status. ' * chars)[:chars]
    doc = generate_report([segment(text)], language='en', summary_kind=kind, client=client, max_model_calls=1)
    assert doc.coverage == 'complete'
    [(call, evidence)] = client.calls
    assert set(evidence) == {'transcript'}
    assert len(call['user']) < 10000


def test_many_short_timestamp_lines_use_compact_evidence_and_keep_original_citation():
    rows = [segment('Pilot', f'long-storage-id-{index}', index * 10) for index in range(500)]
    def respond(evidence):
        cited = block('s', 'Ignored')
        cited['source_refs'] = [{'excerpt_id': evidence['transcript'][-1][0]}]
        return report(cited)

    client = Client(respond)
    doc = generate_report(rows, language='en', summary_kind='meeting', client=client, max_model_calls=1)
    [(call, evidence)] = client.calls
    assert len(call['user']) < 8000
    assert evidence['transcript'][-1] == [500, 'Pilot']
    assert doc.cited_ids() == {'long-storage-id-499'}



def test_partial_import_coverage_notice_uses_span_index_when_timestamps_are_absent():
    rows = [segment('Pilot status. ' + 'a' * 3000, str(index)).model_copy(update={'end_time': 0})
            for index in range(3)]

    def respond(evidence):
        if 'spans' in evidence:
            return {'title': 'Pilot status', 'chapters': [{'title': 'Pilot', 'span_ids': [1]}]}
        cited = block('0', 'Ignored')
        cited['source_refs'] = [{'excerpt_id': 1}]
        return report(cited)

    doc = generate_report(rows, language='en', summary_kind='lesson', client=Client(respond))
    assert doc.meta.title == 'Pilot status'
    assert 'Transcript span 2' in doc.warnings[-1]
    assert '00:00' not in doc.warnings[-1]


def _repair_fixture():
    return [
        segment('Pilot approved. ' + 'a' * 3000, 'early', 0),
        segment('Pilot feedback was positive. ' + 'b' * 3000, 'middle', 20),
        segment('Pilot concluded. ' + 'c' * 3000, 'late', 40),
    ]


def test_long_chapter_repair_recovers_failed_expansion_and_preserves_rich_blocks():
    from meetingbro.llm.openai_compatible import LLMResponseError

    def respond(evidence):
        if 'spans' in evidence:
            return {'title': 'Pilot review', 'chapters': [
                {'title': 'Approval and feedback', 'span_ids': [1, 2]},
                {'title': 'Conclusion', 'span_ids': [3]},
            ]}
        if evidence.get('chapter') == 'Approval and feedback':
            return {'blocks': [prose('Feedback was positive.', 1)]}
        if evidence.get('chapter') == 'Conclusion':
            return {'blocks': [prose('The pilot ended.', 1)]}
        chapter = evidence['chapter']['title']
        if chapter == 'Conclusion':
            raise LLMResponseError('output_truncated', 'limit')
        return report(dict(type='notice_board', title='Approval', items=[
            dict(badge='', title='Pilot approved', detail='The pilot was approved.')
        ], source_refs=[dict(excerpt_id=1)]))

    client = Client(respond)
    doc = generate_report(_repair_fixture(), language='en', summary_kind='meeting', client=client,
                          max_model_calls=5)
    assert len(client.calls) == 5
    assert doc.coverage == 'complete'
    assert doc.cited_ids() == {'early', 'middle', 'late'}
    assert [b.type for b in doc.parts[0].blocks] == ['notice_board', 'callout_quote']
    assert doc.parts[1].blocks[0].body == 'The pilot ended.'
    assert client.calls[3][1]['transcript'][0][1].startswith('Pilot feedback')


def test_long_repair_checks_excerpt_ids_and_keeps_unverified_spans_explicit():
    def respond(evidence):
        if 'spans' in evidence:
            return {'title': 'Pilot review', 'chapters': [{'title': 'Pilot decision', 'span_ids': [1, 2]}]}
        if isinstance(evidence.get('chapter'), dict):
            return report(block('early', 'Pilot approved.'))
        if evidence.get('chapter') == 'Pilot decision':
            return {'blocks': [
                prose('There were 99 respondents.', 1),
                prose('The pilot was successful.', 99999),
            ]}
        return {'blocks': [prose('The pilot ended.', 1)]}

    client = Client(respond)
    doc = generate_report(_repair_fixture(), language='en', summary_kind='meeting', client=client)
    assert len(client.calls) == 4
    assert doc.coverage == 'partial'
    assert doc.cited_ids() == {'early', 'late'}
    assert [(gap.part, gap.reason) for gap in doc.missing_parts] == [(2, 'uncited_transcript_span')]
    assert '99' not in doc.model_dump_json()


def test_long_chapter_repair_skips_connection_failures():
    from meetingbro.llm.openai_compatible import LLMResponseError

    def respond(evidence):
        if 'spans' in evidence:
            return {'title': 'Pilot review', 'chapters': [
                {'title': 'Approval', 'span_ids': [1, 2]},
                {'title': 'Closing', 'span_ids': [3]},
            ]}
        if evidence['chapter']['title'] == 'Closing':
            raise LLMResponseError('model_connection', 'offline')
        return report(block('early', 'Pilot approved.'), block('middle', 'Pilot feedback was positive.'))

    client = Client(respond)
    doc = generate_report(_repair_fixture(), language='en', summary_kind='meeting', client=client)
    assert len(client.calls) == 3
    assert doc.coverage == 'partial'
    assert [(gap.part, gap.reason) for gap in doc.missing_parts] == [(3, 'model_connection')]


def test_repair_deduplicates_a_previously_verified_block_by_text_and_evidence():
    def respond(evidence):
        if 'spans' in evidence:
            return {'title': 'Pilot review', 'chapters': [
                {'title': 'Approval and feedback', 'span_ids': [1, 2]},
                {'title': 'Conclusion', 'span_ids': [3]},
            ]}
        if evidence.get('chapter') == 'Approval and feedback':
            middle = next(index for index, quote, *_ in evidence['transcript']
                          if quote.startswith('Pilot feedback'))
            return {'blocks': [
                prose('The pilot was approved.', 1),
                prose('Feedback was positive.', middle),
            ]}
        if evidence['chapter']['title'] == 'Conclusion':
            return report(block('late', 'Pilot concluded.', 'The pilot concluded.'))
        good = block('s', 'Ignored', 'The pilot was approved.')
        good['source_refs'] = [{'excerpt_id': 1}]
        return report(good, block('middle', 'Pilot feedback was positive.', 'There were 99 respondents.'))

    client = Client(respond)
    doc = generate_report(_repair_fixture(), language='en', summary_kind='meeting', client=client,
                          max_model_calls=4)
    assert doc.coverage == 'complete'
    assert [block.body for block in doc.parts[0].blocks] == [
        'The pilot was approved.', 'Feedback was positive.']


def test_long_meeting_recovers_comparison_and_timeline_when_summary_is_prose():
    first = '內部試行成本較低，能較快推出。外部供應商需要採購，但提供技術支援。'
    second = '先做內部試行。試行後收集意見，最後由委員會審議。'
    rows = [segment(first + '甲' * 2970, 'options'),
            segment(second + '乙' * 2970, 'milestones'),
            segment('委員會已同意開始試行。' + '丙' * 2970, 'decision')]

    def respond(evidence):
        if 'spans' in evidence:
            return {'title': '試行安排', 'chapters': [
                {'title': '方案及安排', 'span_ids': [1, 2, 3], 'layout': ['comparison_cards', 'timeline']},
                {'title': '委員會決定', 'span_ids': [3], 'layout': 'notice_board', 'summary': '同意試行。'},
            ]}
        if 'formats_to_check' in evidence:
            options = next(i for i, text, *_ in evidence['transcript'] if text.startswith(first))
            schedule = next(i for i, text, *_ in evidence['transcript'] if text.startswith(second))
            assert set(evidence['formats_to_check']) == {
                'comparison_cards', 'data_table', 'metric_comparison', 'timeline',
            }
            return {'blocks': [
                sourced('data_table', options, headers=['方案', '考慮'], rows=[
                    ['內部試行', '成本較低，能較快推出'],
                    ['外部供應商', '需要採購，提供技術支援'],
                ]),
                sourced('timeline', schedule, events=[
                    dict(time_label='先', title='內部試行', desc=''),
                    dict(time_label='試行後', title='收集意見', desc=''),
                    dict(time_label='最後', title='委員會審議', desc=''),
                ]),
            ]}
        if evidence['chapter']['title'] == '方案及安排':
            return report(block('options', first, '有內部及外部方案。'),
                          block('milestones', second, '試行後會收集意見。'))
        return report(block('decision', '委員會已同意開始試行。', '委員會已同意開始試行。'))

    client = Client(respond)
    doc = generate_report(rows, language='zh', summary_kind='meeting', client=client, max_model_calls=4)
    assert len(client.calls) == 4
    assert doc.coverage == 'complete'
    assert [block.type for block in doc.parts[0].blocks] == ['callout_quote', 'callout_quote', 'data_table', 'timeline']
    assert doc.parts[0].blocks[-1].source_refs[0].segment_id == 'milestones'


def test_short_meeting_keeps_comparison_and_timeline_on_openrouter_transport(monkeypatch):
    from meetingbro.llm.openai_compatible import OpenAICompatibleClient, OpenAICompatibleConfig
    from meetingbro.reports.v2_render import render_report
    from meetingbro.schemas import ReportRevision

    rows = [
        segment('方案甲用現有人手，成本較低。', 'option-a'),
        segment('方案乙外判支援，工期較短。', 'option-b'),
        segment('12月7日開始試行，12月14日檢討。', 'schedule'),
    ]
    client = OpenAICompatibleClient(OpenAICompatibleConfig(
        'test-fixture', 'https://openrouter.ai/api/v1', 'fixture/model',
    ))
    call_count = 0

    def post(url, body, *, expects_json):
        nonlocal call_count
        call_count += 1
        assert url == 'https://openrouter.ai/api/v1/chat/completions'
        assert expects_json and body['response_format']['type'] == 'json_schema'
        assert body['provider']['require_parameters']
        prompt = body['messages'][0]['content']
        assert 'Give each option a row' in prompt and 'dated or explicitly ordered milestones' in prompt
        definitions = body['response_format']['json_schema']['schema']['$defs']
        assert definitions['SourceRef']['required'] == ['excerpt_id']
        assert {'comparison', 'timeline'} <= set(definitions['Part']['required'])
        comparison = sourced('comparison_cards', 1, 2, items=[
            dict(badge='', headline='方案甲', body='成本較低'),
            dict(badge='', headline='方案乙', body='工期較短'),
        ])
        timeline = sourced('timeline', 3, events=[
            dict(time_label='12月7日', title='試行', desc=''),
            dict(time_label='12月14日', title='檢討', desc=''),
        ])
        payload = report()
        payload['parts'][0].update(comparison=comparison, timeline=timeline)
        return json.dumps(payload, ensure_ascii=False)

    monkeypatch.setattr('meetingbro.llm.openai_compatible._openrouter_reasoning', lambda model: None)
    monkeypatch.setattr(client, '_post', post)
    doc = generate_report(rows, language='zh', summary_kind='meeting', client=client)
    assert call_count == 1 and doc.coverage == 'complete'
    assert doc.parts[0].blocks[0].columns == 2
    revision = ReportRevision(meeting_id='test', report_id='report', report_type='meeting', revision=1,
                              document=doc, created_at=datetime.now(timezone.utc))
    html = render_report(revision, rows)
    assert 'data-block-type="comparison_cards"' in html
    assert 'data-block-type="timeline"' in html and '12月14日' in html
    assert 'data-block-type="callout_quote"' not in html


def test_repair_keeps_verified_footnotes_out_of_claim_numbers():
    from meetingbro.reports.chapter_summary import RepairBlock, _recovery_callout

    note = RepairBlock(heading='步驟', body='先交代表格[1][2]。保留 A[1]。未確認[90]。', excerpt_ids=[1])
    block = _recovery_callout(note, {1: 'source A', 2: 'source B'})
    assert block['body'] == '先交代表格。保留 A[1]。未確認[90]。'
    assert block['source_refs'] == [{'excerpt_id': 1}, {'excerpt_id': 2}]
