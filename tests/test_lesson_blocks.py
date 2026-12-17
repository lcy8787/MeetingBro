from copy import deepcopy

import pytest
from pydantic import ValidationError

from meetingbro.reports.v2_markdown import report_markdown
from meetingbro.reports.v2_render import plot_html, render_report
from meetingbro.reports.v2_schema import BLOCK_ADAPTER, SummaryReportV2
from meetingbro.reports.v2_validation import validate_v2
from test_summary_v2 import revision, source


def layered_example():
    def example(label, fragments, final_note):
        return dict(label=label, words=[dict(text=text, layers=[layer]) for text, layer in fragments],
                    annotations=[dict(layer='complete', text=final_note)])
    return dict(
        type='layered_example', title='句子結構',
        layers=[dict(id='core', label='核心骨架'), dict(id='modifier', label='定語修飾'),
                dict(id='complete', label='完整句子')],
        examples=[
            example('政府', [('政府', 'core'), ('要', 'complete'), ('妥善', 'complete'), ('解決', 'core'),
                           ('水貨客的', 'modifier'), ('問題', 'core')], '狀語修飾謂語'),
            example('車站', [('上班族', 'core'), ('經過', 'core'), ('四通八達的', 'modifier'), ('車站', 'core')],
                    '無額外修飾'),
        ],
        source_refs=[dict(segment_id='s', timestamp_label='12:05', quote='政府要妥善解決水貨客的問題')],
    )


def grammar_blocks():
    block = layered_example()
    first, second = block['examples']
    rows = [
        source('政府要妥善解決水貨客的問題', key='s'),
        source('上班族經過四通八達的車站', key='station', start=740),
    ]
    blocks = [
        {**block, 'title': '第一句：政府解決問題', 'examples': [first]},
        {**block, 'title': '第二句：上班族經過車站', 'examples': [second],
         'source_refs': [dict(segment_id='station', quote=rows[1].text)]},
    ]
    return blocks, rows


def validate_grammar(blocks, rows):
    raw = lesson_document(blocks).model_dump()
    return validate_v2(raw, [(row.id, row.text) for row in rows], {row.id: row for row in rows},
                       'zh', lambda *_: None, strict_sources=True)


def math_steps():
    return dict(
        type='math_steps', title='三次函數的切線',
        plot=dict(coefficients=[0, 0, 0, 1], x_min=-2, x_max=2, y_min=-8, y_max=8),
        steps=[
            dict(label='原點', explanation='圖中顯示曲線。', marker=dict(x=0, label='拐點')),
            dict(label='切線', explanation='斜率在該點是三。', hint='先對三次項微分。',
                 marker=dict(x=1, label='切點'), tangent=True),
        ],
        source_refs=[dict(segment_id='s', timestamp_label='12:05', quote='y = x³')],
    )


def lesson_document(blocks):
    return SummaryReportV2.model_validate(dict(
        archetype='lecture_knowledge', theme='jade_teal', language='zh',
        meta=dict(icon='課', category='課堂', title='課堂例子', lead='語法和數學例子。'),
        parts=[dict(part_id='chapter', part_number=1, part_title='例子', blocks=blocks)],
    ))


def render_lesson():
    blocks, rows = grammar_blocks()
    merged = validate_grammar(blocks, rows).parts[0].blocks[0]
    return render_report(revision(lesson_document([merged.model_dump(), math_steps()])), rows)


def test_lesson_markdown_keeps_examples_layers_equation_and_solved_steps():
    markdown = report_markdown(lesson_document([layered_example(), math_steps()]))
    assert '政府要妥善解決水貨客的問題' in markdown
    assert '**核心骨架** · 上班族 · 經過 · 車站' in markdown
    assert '**定語修飾** · 政府 · 解決 · 水貨客的 · 問題' in markdown
    assert '**完整句子** · 政府 · 要 · 妥善 · 解決 · 水貨客的 · 問題' in markdown
    assert '**完整句子** · 上班族 · 經過 · 四通八達的 · 車站 · 無額外修飾' in markdown
    assert '**y = x³**' in markdown
    assert '切點 (1, 1) · 斜率 3' in markdown
    assert '**提示** · 先對三次項微分。' in markdown
    assert '12:05 · s' in markdown


def test_single_choices_are_static_and_authored_strings_are_escaped():
    layered = layered_example()
    layered['examples'] = layered['examples'][:1]
    layered['layers'] = layered['layers'][:1]
    for word in layered['examples'][0]['words']:
        word['layers'] = ['core']
    layered['examples'][0]['annotations'] = []
    layered['examples'][0]['label'] = '<img src="https://example.invalid/">'
    math = math_steps()
    math['steps'] = math['steps'][1:]
    html = render_report(revision(lesson_document([layered, math])), [])
    assert 'role="tablist"' not in html
    assert 'data-layer-choice="' not in html
    assert '<img' not in html and '&lt;img' in html
    assert 'class="lesson-tangent"' in html


def test_tangent_is_computed_from_the_polynomial():
    raw = math_steps()
    math = BLOCK_ADAPTER.validate_python(raw)
    assert math.plot.value(1.5) == 3.375
    assert math.plot.slope(1.5) == 6.75
    assert math.plot.value(-2) == -8
    assert math.plot.slope(0) == 0
    html = render_lesson()
    assert 'x1="75.000" y1="222.000" x2="603.000" y2="64.500"' in html
    assert 'cx="471.000" cy="103.875"' in html


def test_horizontal_tangent_outside_viewport_is_clipped_without_dividing_by_zero():
    math = BLOCK_ADAPTER.validate_python(math_steps())
    plot = math.plot.model_copy(update={"coefficients": [9, 0, 0, 0]})
    assert 'class="lesson-tangent"' in plot_html(plot, math.steps[1], "clipped", "zh")


def test_block_displays_without_source_controls():
    block = layered_example()
    segment = source("政府要妥善解決水貨客的問題", key="s", start=12).model_copy(update={"speaker_id": None})
    html = render_report(revision(lesson_document([block])), [segment])
    assert "<summary>" not in html and "逐字稿來源" not in html


def test_invalid_component_data_cannot_reach_interactive_renderers():
    raw = math_steps()
    invalid = [
        {**raw, 'plot': {**raw['plot'], 'coefficients': [float('inf')]}},
        {**raw, 'plot': {**raw['plot'], 'x_max': raw['plot']['x_min']}},
        {**raw, 'plot': {**raw['plot'], 'x_min': '-2'}},
        {**raw, 'plot': {**raw['plot'], 'svg': '<svg onload="alert(1)"/>'}},
        {**raw, 'steps': [dict(label='Invalid', explanation='Missing marker', tangent=True)]},
        {**raw, 'steps': [dict(label='Invalid', explanation='Outside plot', marker={'x': 3, 'label': 'outside'})]},
    ]
    layered = layered_example()
    invalid += [{**layered, 'layers': [dict(id='a" onload="x', label='Invalid')]}]
    duplicate = deepcopy(layered)
    duplicate['layers'].append(duplicate['layers'][0])
    invalid.append(duplicate)
    unknown = deepcopy(layered)
    unknown['examples'][0]['words'][0]['layers'].append('unknown')
    invalid.append(unknown)
    for block in invalid:
        with pytest.raises(ValidationError):
            BLOCK_ADAPTER.validate_python(block)



def test_adjacent_verified_grammar_examples_merge_with_both_titles_and_sources():
    blocks, rows = grammar_blocks()
    merged, = validate_grammar(blocks, rows).parts[0].blocks
    assert [example.label for example in merged.examples] == ['政府', '車站']
    assert merged.title == '第一句：政府解決問題 · 第二句：上班族經過車站'
    assert [(ref.segment_id, ref.quote) for ref in merged.source_refs] == [
        (row.id, row.text) for row in rows
    ]


def test_grammar_examples_with_different_layers_or_over_the_cap_stay_separate():
    blocks, rows = grammar_blocks()
    unrelated = deepcopy(blocks[1])
    unrelated['layers'][1]['label'] = '修飾語'
    assert len(validate_grammar([blocks[0], unrelated], rows).parts[0].blocks) == 2
    multiple = {**blocks[0], 'examples': blocks[0]['examples'] * 8}
    kept = validate_grammar([multiple, blocks[1]], rows).parts[0].blocks
    assert [len(block.examples) for block in kept] == [8, 1]


def test_layered_example_rejects_missing_first_layer():
    missing = layered_example()
    for word in missing['examples'][0]['words']:
        if word['layers'] == ['core']:
            word['layers'] = ['modifier']
    missing['examples'][0]['words'].append(dict(text='。', layers=['core']))
    with pytest.raises(ValidationError, match='first layer'):
        BLOCK_ADAPTER.validate_python(missing)


def test_ungrounded_grammar_is_removed_before_combining():
    blocks, rows = grammar_blocks()
    unsupported = deepcopy(blocks[1])
    unsupported['examples'][0]['words'][0]['text'] = '學生'
    doc = validate_grammar([blocks[0], unsupported], rows)
    assert doc.coverage == 'partial'
    kept, = doc.parts[0].blocks
    assert [example.label for example in kept.examples] == ['政府']
    assert [ref.segment_id for ref in kept.source_refs] == ['s']
