"""Unit and integration tests for unbanned flashcard_qa, new interactive blocks,
Cantonese normalization, Layer 2 archetype inference, and model-aware chunking."""
import json

import pytest
from pydantic import ValidationError

from meetingbro.reports.chapter_summary import (
    ChapterResult,
    PlanChapter,
    _context_budget,
    _missing_formats,
)
from meetingbro.reports.editorial import clean_titles
from meetingbro.reports.generator import generate_report
from meetingbro.reports.scene import infer_archetype, infer_summary_kind
from meetingbro.reports.v2_markdown import report_markdown
from meetingbro.reports.v2_render import render_report
from meetingbro.reports.v2_schema import BLOCK_ADAPTER, SummaryReportV2
from meetingbro.reports.v2_validation import validate_v2
from test_summary_v2 import Client, revision, source


def interactive_blocks():
    return [
        dict(
            type='flashcard_qa',
            title='重點自測翻牌卡',
            cards=[
                dict(
                    tag='核心規則',
                    question='何謂第三人稱單數現在式規則？',
                    hint='留意動詞詞尾',
                    answer='主詞為 he/she/it 時動詞須加 s 或 es。',
                    detail_note='例如 He goes to school.',
                ),
                dict(
                    tag='病句陷阱',
                    question='點解「水貨客嘅問題」書面語要寫作「水貨客的問題」？',
                    hint='',
                    answer='將口語結構助詞「嘅」轉寫為書面語「的」。',
                    detail_note='',
                ),
            ],
            source_refs=[dict(segment_id='s1', quote='政府要妥善解決水貨客嘅問題')],
        ),
        dict(
            type='quiz_choice',
            title='即判選擇題',
            items=[
                dict(
                    label='第 1 題',
                    prompt='「政府要妥善解決水貨客的問題」中，「水貨客的」屬於咩成分？',
                    target_highlight='水貨客的',
                    options=['主語', '定語', '狀語'],
                    answer_index=1,
                    explanation='「水貨客的」修飾名詞「問題」，因此係定語。',
                ),
                dict(
                    label='第 2 題',
                    prompt='「妥善」喺句中擔當咩成分？',
                    target_highlight='妥善',
                    options=['狀語', '賓語', '補語'],
                    answer_index=0,
                    explanation='「妥善」修飾動詞「解決」，因此係狀語。',
                ),
            ],
            source_refs=[dict(segment_id='s1', quote='政府要妥善解決水貨客嘅問題')],
        ),
        dict(
            type='step_walkthrough',
            title='QBE 查詢網格演示',
            mode='steps',
            steps=[
                dict(
                    label='步驟 1：欄位選擇',
                    content='先勾選需要顯示的 StudentName 與 Score 欄位。',
                    explanation='Show 勾選框決定最終結果顯示邊幾欄。',
                    table_headers=['Field', 'Score', 'Show'],
                    table_rows=[['StudentName', '', '✓'], ['Score', '', '✓']],
                ),
                dict(
                    label='步驟 2：AND 條件',
                    content='同一行填入兩個條件表示 AND。',
                    explanation='必須同時符合兩個條件。',
                    table_headers=['Field', 'Score', 'City'],
                    table_rows=[['Criteria', '>=60', '"HK"']],
                ),
                dict(
                    label='步驟 3：OR 條件',
                    content='不同行填入條件表示 OR。',
                    explanation='符合其中一行條件即會列出。',
                    table_headers=['Field', 'Score', 'City'],
                    table_rows=[['Criteria', '>=80', ''], ['or', '', '"Macau"']],
                ),
            ],
            source_refs=[dict(segment_id='s2', quote='QBE 查詢同一行係 AND，唔同行係 OR')],
        ),
        dict(
            type='decision_checker',
            title='重考資格自測器',
            questions=[
                dict(
                    id='absent',
                    prompt='有冇提交有效缺席證明？',
                    options=[
                        dict(option_id='yes', label='有'),
                        dict(option_id='no', label='冇'),
                    ],
                ),
                dict(
                    id='deadline',
                    prompt='有冇喺限期前遞交申請？',
                    options=[
                        dict(option_id='on_time', label='限期前'),
                        dict(option_id='late', label='逾期'),
                    ],
                ),
            ],
            outcomes=[
                dict(
                    matches=[
                        dict(question_id='absent', option_id='yes'),
                        dict(question_id='deadline', option_id='on_time'),
                    ],
                    tone='positive',
                    title='符合重考資格',
                    detail='可獲安排參加補考。',
                ),
                dict(
                    matches=[
                        dict(question_id='deadline', option_id='late'),
                    ],
                    tone='negative',
                    title='逾期未申請',
                    detail='一般情況下不獲受理。',
                ),
            ],
            default_outcome=dict(
                tone='warning',
                title='需要補交文件',
                detail='請先向教務處查詢補交證明細節。',
            ),
            source_refs=[dict(segment_id='s2', quote='重考資格必須有證明及限期前申請')],
        ),
    ]


def interactive_doc():
    return SummaryReportV2.model_validate(
        dict(
            archetype='lab_exam_admin',
            theme='indigo_violet',
            language='zh',
            meta=dict(
                icon='試',
                category='互動示範',
                title='互動積木完整示範報告',
                lead='一次過測試翻牌卡、選擇題、步驟切換器同條件自測器。',
            ),
            parts=[
                dict(
                    part_id='part-1',
                    part_number=1,
                    part_title='互動練習與規則自測',
                    blocks=interactive_blocks(),
                )
            ],
        )
    )


def interactive_sources():
    return [
        source('政府要妥善解決水貨客嘅問題', key='s1', start=60),
        source('QBE 查詢同一行係 AND，唔同行係 OR；重考資格必須有證明及限期前申請', key='s2', start=180),
    ]


def test_interactive_blocks_render_safely_without_onclick():
    doc = interactive_doc()
    doc = clean_titles(doc)
    assert [b.type for b in doc.parts[0].blocks] == [
        'flashcard_qa',
        'quiz_choice',
        'step_walkthrough',
        'decision_checker',
    ]
    html = render_report(revision(doc), interactive_sources())
    assert 'onclick=' not in html.lower()
    assert 'data-flashcard-deck' in html
    assert 'data-quiz-option="1"' in html
    assert 'data-walkthrough-next' in html
    assert 'data-decision-checker' in html
    assert 'data-match="absent=yes&amp;deadline=on_time"' in html
    assert html.count('<script>') == 1

    md = report_markdown(doc)
    assert '<details><summary>' in md
    assert 'B. 定語' in md
    assert '| Field | Score | City |' in md
    assert '符合重考資格' in md


def test_interactive_block_validation_rejects_bad_payloads():
    quiz = interactive_blocks()[1]
    bad_quiz = dict(quiz, items=[dict(quiz['items'][0], answer_index=9)])
    with pytest.raises(ValidationError):
        BLOCK_ADAPTER.validate_python(bad_quiz)

    wt = interactive_blocks()[2]
    with pytest.raises(ValidationError):
        BLOCK_ADAPTER.validate_python(dict(wt, steps=[wt['steps'][0]]))
    bad_table = dict(wt['steps'][0], table_rows=[['only-one-cell']])
    with pytest.raises(ValidationError):
        BLOCK_ADAPTER.validate_python(dict(wt, steps=[bad_table, wt['steps'][1]]))

    dc = interactive_blocks()[3]
    bad_dc = dict(
        dc,
        outcomes=[
            dict(
                matches=[dict(question_id='unknown', option_id='yes')],
                tone='positive',
                title='Oops',
                detail='Invalid reference',
            )
        ],
    )
    with pytest.raises(ValidationError):
        BLOCK_ADAPTER.validate_python(bad_dc)


def test_interactive_blocks_escape_xss_in_html_and_markdown():
    blocks = interactive_blocks()
    evil = '<img src=x onerror=alert(1)>'
    blocks[0]['cards'][0]['question'] = evil
    blocks[1]['items'][0]['prompt'] = evil
    blocks[2]['steps'][0]['content'] = evil
    blocks[3]['default_outcome']['detail'] = evil
    doc = SummaryReportV2.model_validate(
        dict(
            archetype='language_drill',
            theme='jade_teal',
            language='zh',
            meta=dict(icon='測', category='安全', title='安全測試', lead=''),
            parts=[dict(part_id='p1', part_number=1, part_title='安全', blocks=blocks)],
        )
    )
    html = render_report(revision(doc), interactive_sources())
    md = report_markdown(doc)
    assert '<img ' not in html and '&lt;img' in html
    assert '<img ' not in md and '&lt;img' in md


def test_cantonese_written_normalization_for_layered_example():
    spoken = source('政府要妥善解決水貨客嘅問題。', key='s1', start=10)
    block = dict(
        type='layered_example',
        title='例句拆解',
        layers=[dict(id='core', label='核心'), dict(id='mod', label='修飾')],
        examples=[
            dict(
                label='例句',
                words=[
                    dict(text='政府', layers=['core']),
                    dict(text='要妥善', layers=['mod']),
                    dict(text='解決', layers=['core']),
                    dict(text='水貨客的', layers=['mod']),
                    dict(text='問題', layers=['core']),
                ],
            )
        ],
        source_refs=[dict(segment_id='s1', quote='政府要妥善解決水貨客嘅問題。')],
    )
    payload = dict(
        schema_version='2.0',
        archetype='language_drill',
        theme='jade_teal',
        meta=dict(icon='語', category='語法', title='語法課', lead=''),
        parts=[dict(part_id='p1', part_number=1, part_title='句法', blocks=[block])],
    )
    doc = validate_v2(payload, [(spoken.id, spoken.text)], {spoken.id: spoken}, 'zh', lambda *_: None, strict_sources=True)
    assert doc.parts[0].blocks[0].type == 'layered_example'

    wrong = dict(block, examples=[dict(label='錯', words=[dict(text='學生解決問題', layers=['core'])])])
    payload['parts'][0]['blocks'] = [wrong]
    with pytest.raises(Exception):
        validate_v2(payload, [(spoken.id, spoken.text)], {spoken.id: spoken}, 'zh', lambda *_: None, strict_sources=True)


@pytest.mark.parametrize(
    ('text', 'expected_kind', 'expected_archetype'),
    [
        ('老師：今堂講語法病句同音標 IPA。', 'lesson', 'language_drill'),
        ('微積分洛必達法則同函數切線斜率公式推導。', 'lesson', 'stem_problem_solving'),
        ('重考資格申請及 Access QBE 查詢網格實操。', 'lesson', 'lab_exam_admin'),
        ('網絡安全通識講座：釣魚攻擊同密碼隱私風險。', 'lesson', 'concept_safety_lecture'),
        ('讀書會書評：槍炮、病菌與鋼鐵同文明歷史。', 'lesson', 'book_narrative_review'),
        ('自動駕駛倫理、效益主義同持份者責任分級。', 'lesson', 'policy_stakeholder_talk'),
        ('開會比較甲乙方案預算，表決拍板。', 'meeting', 'meeting_decision'),
        ('例會同步專案進度同客戶交付 KPI。', 'meeting', 'project_sync_ops'),
    ],
)
def test_scene_and_archetype_inference(text, expected_kind, expected_archetype):
    rows = [source(text, key='s1')]
    kind = infer_summary_kind(rows)
    assert kind == expected_kind
    assert infer_archetype(rows, kind) == expected_archetype


def test_model_aware_budget_and_missing_interactive_formats():
    class FakeModel:
        def __init__(self, model):
            self.model = model

    assert _context_budget(FakeModel('google/gemini-2.5-flash'))[0] == 24000
    assert _context_budget(FakeModel('anthropic/claude-sonnet-4'))[0] == 16000
    assert _context_budget(FakeModel('unknown-model'))[0] == 8000

    # Gemini model handles 12k chars in a single call instead of chunking
    long_text = 'Pilot status approved. ' * 520
    class GeminiClient:
        model = 'gemini-2.5-flash'
        def chat(self, **kwargs):
            return json.dumps(
                dict(
                    schema_version='2.0',
                    archetype='meeting_decision',
                    theme='slate_minimal',
                    meta=dict(icon='', category='Minutes', title='Pilot', lead=''),
                    parts=[
                        dict(
                            part_id='p1',
                            part_number=1,
                            part_title='Pilot',
                            blocks=[
                                dict(
                                    type='callout_quote',
                                    title='',
                                    label='',
                                    headline='',
                                    body='Pilot status approved.',
                                    variant='neutral',
                                    source_refs=[dict(excerpt_id=1)],
                                )
                            ],
                        )
                    ],
                )
            )

    client = GeminiClient()
    doc = generate_report([source(long_text, key='s1')], language='en', summary_kind='meeting', client=client)
    assert doc.coverage == 'complete'

    # _missing_formats flags missing interactive blocks that the chapter planned
    chapter = PlanChapter(title='語法練習', span_ids=[1], layout=['layered_example', 'quiz_choice', 'flashcard_qa'])
    placeholder = SummaryReportV2.model_validate(
        dict(
            archetype='language_drill',
            theme='jade_teal',
            meta=dict(icon='', category='', title='t', lead=''),
            parts=[
                dict(
                    part_id='p1',
                    part_number=1,
                    part_title='t',
                    blocks=[dict(type='callout_quote', label='', headline='', body='x', variant='neutral')],
                )
            ],
        )
    )
    missing = _missing_formats(ChapterResult(chapter=chapter, span_ids=[1], document=placeholder))
    assert set(missing) == {'layered_example', 'quiz_choice', 'flashcard_qa'}
