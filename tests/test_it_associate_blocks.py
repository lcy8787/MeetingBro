"""Unit and real-browser tests for Phase 2 IT/English blocks and Phase 3 E-Book Reading Shell."""
import asyncio
import json
import subprocess
import urllib.request

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from meetingbro.reports.editorial import clean_titles
from meetingbro.reports.scene import infer_archetype, infer_summary_kind
from meetingbro.reports.v2_markdown import report_markdown
from meetingbro.reports.v2_prompt import (
    ALL_FORMATS,
    ARCHETYPE_PROFILES,
    INTERACTIVE_FORMATS,
    LOSSLESS_RESTORATION_CONTRACT,
    MEETING_FORMATS,
    MEETING_SCHEMA,
    SCHEMA,
    SUMMARY_SCHEMA,
    micro_inventory_prompt,
    summary_prompt,
)
from meetingbro.reports.v2_render import render_report
from meetingbro.reports.v2_schema import BLOCK_ADAPTER, Part, SummaryReportV2, fallback_block
from test_interactive_blocks import interactive_blocks
from test_lesson_blocks import math_steps, layered_example
from test_report_browser_interactions import CDP, chrome_binary
from test_summary_v2 import revision, source


def it_blocks():
    return [
        dict(
            type='code_walkthrough',
            title='C++ 指標與迴圈追蹤',
            code_language='cpp',
            code_lines=[
                'int sum = 0;',
                'for (int i = 1; i <= 2; i++) {',
                '    sum += i;',
                '}',
            ],
            steps=[
                dict(
                    label='初始狀態',
                    active_lines=[1],
                    state_rows=[dict(name='sum', value='0', changed=True)],
                    explanation='先將累加器 sum 初始化為 0。',
                ),
                dict(
                    label='第一輪迴圈',
                    active_lines=[2, 3],
                    state_rows=[
                        dict(name='i', value='1', changed=True),
                        dict(name='sum', value='1', changed=True),
                    ],
                    table_headers=['Step', 'i', 'sum'],
                    table_rows=[['1', '1', '1']],
                    explanation='i=1 時將 1 加進 sum。',
                ),
                dict(
                    label='第二輪迴圈',
                    active_lines=[2, 3],
                    state_rows=[
                        dict(name='i', value='2', changed=True),
                        dict(name='sum', value='3', changed=True),
                    ],
                    table_headers=['Step', 'i', 'sum'],
                    table_rows=[['1', '1', '1'], ['2', '2', '3']],
                    explanation='i=2 時 sum 更新為 3，之後跳出迴圈。',
                ),
            ],
            source_refs=[dict(segment_id='s1', quote='int sum = 0; 迴圈累加 i')],
        ),
        dict(
            type='relation_explorer',
            title='3NF 資料表關聯設計',
            stages=[
                dict(
                    stage_id='stage_1nf',
                    label='1NF 單表',
                    explanation='初始未拆表，學生與課程資訊混在同一張表。',
                    entities=[
                        dict(
                            id='raw_reg',
                            name='RegistrationRaw',
                            badge='1NF',
                            fields=[
                                dict(name='student_id', role='pk', data_type='INT'),
                                dict(name='course_id', role='pk', data_type='VARCHAR(10)'),
                            ],
                        )
                    ],
                    relations=[],
                ),
                dict(
                    stage_id='stage_3nf',
                    label='3NF 正規化',
                    explanation='拆出 Enrollment 中介表並以 FK 參照 Student 與 Course。',
                    entities=[
                        dict(
                            id='students',
                            name='Students',
                            badge='PK',
                            fields=[
                                dict(name='student_id', role='pk', data_type='INT'),
                                dict(name='name', role='attr', data_type='VARCHAR(80)'),
                            ],
                        ),
                        dict(
                            id='courses',
                            name='Courses',
                            badge='PK',
                            fields=[
                                dict(name='course_id', role='pk', data_type='VARCHAR(10)'),
                                dict(name='title', role='attr', data_type='VARCHAR(120)'),
                            ],
                        ),
                        dict(
                            id='enrollments',
                            name='Enrollments',
                            badge='Bridge',
                            fields=[
                                dict(
                                    name='student_id',
                                    role='pk_fk',
                                    data_type='INT',
                                    ref_entity='students',
                                    ref_field='student_id',
                                ),
                                dict(
                                    name='course_id',
                                    role='pk_fk',
                                    data_type='VARCHAR(10)',
                                    ref_entity='courses',
                                    ref_field='course_id',
                                ),
                            ],
                        ),
                    ],
                    relations=[
                        dict(from_entity='enrollments', to_entity='students', cardinality='N:1', label='學生選課'),
                        dict(from_entity='enrollments', to_entity='courses', cardinality='N:1', label='課程紀錄'),
                    ],
                ),
            ],
            source_refs=[dict(segment_id='s2', quote='3NF 拆出 Enrollment 中介表，用 FK 連去 Student 同 Course')],
        ),
        dict(
            type='spot_and_fix',
            title='SQL 與英文改錯練習',
            cases=[
                dict(
                    label='SQL WHERE vs HAVING',
                    domain='code',
                    code_language='sql',
                    prompt='找出以下 SQL 查詢的邏輯錯誤片段：',
                    snippet='SELECT dept, COUNT(*) FROM emp\nWHERE COUNT(*) > 5\nGROUP BY dept;',
                    candidates=[
                        dict(id='c1', label='SELECT dept, COUNT(*)', is_bug=False),
                        dict(id='c2', label='WHERE COUNT(*) > 5', is_bug=True),
                        dict(id='c3', label='GROUP BY dept', is_bug=False),
                    ],
                    wrong_text='WHERE COUNT(*) > 5',
                    error_highlight='WHERE',
                    right_text='HAVING COUNT(*) > 5',
                    fix_highlight='HAVING',
                    error_reason='聚合函式條件不能寫在 WHERE。',
                    fix_explanation='分組後篩選聚合結果必須改用 HAVING。',
                ),
                dict(
                    label='Academic Writing Cohesion',
                    domain='english',
                    prompt='Spot the grammatical error in the sentence:',
                    snippet='Although the server crashed, but the backup survived.',
                    candidates=[
                        dict(id='e1', label='Although ... but', is_bug=True),
                        dict(id='e2', label='the backup survived', is_bug=False),
                    ],
                    wrong_text='Although the server crashed, but the backup survived.',
                    error_highlight='but',
                    right_text='Although the server crashed, the backup survived.',
                    fix_highlight='the backup',
                    error_reason='Do not pair "although" with "but" in the same sentence.',
                    fix_explanation='Remove "but" to keep a single subordinating conjunction.',
                ),
            ],
            source_refs=[dict(segment_id='s2', quote='WHERE 唔可以放 COUNT(*)，要改用 HAVING')],
        ),
        dict(
            type='cloze_practice',
            title='二進制位元切換與 SQL 填充',
            items=[
                dict(
                    label='十進制轉 4-bit 二進制',
                    mode='mixed',
                    prompt='關鍵字 {{kw}} 用於連接兩張資料表；十進制 10 的 4-bit 二進制是 {{bits}}。',
                    word_bank=['JOIN', 'DROP'],
                    blanks=[
                        dict(
                            id='kw',
                            blank_type='text',
                            label='SQL 關鍵字',
                            accepted_answers=['JOIN'],
                            case_sensitive=False,
                            hint='用來合併兩個關聯表',
                        ),
                        dict(
                            id='bits',
                            blank_type='bit_toggle',
                            label='4-bit Binary',
                            accepted_answers=['1010'],
                            bit_labels=['8', '4', '2', '1'],
                            hint='8 + 2 = 10',
                        ),
                    ],
                    explanation='JOIN 結合多表資料；1010₂ = 8 + 2 = 10。',
                ),
            ],
            source_refs=[dict(segment_id='s3', quote='十進制 10 係二進制 1010')],
        ),
    ]


def test_prompt_contracts_and_strict_schema_for_all_24_blocks():
    assert len(ALL_FORMATS) == 24
    assert len(INTERACTIVE_FORMATS) == 11
    assert {'decision_checker', 'code_walkthrough', 'relation_explorer'}.issubset(MEETING_FORMATS)
    for name in ('programming_tutorial', 'database_systems', 'computer_fundamentals', 'english_exam_prep', 'group_project_sync'):
        assert name in ARCHETYPE_PROFILES
    assert 'cloze_practice' in ARCHETYPE_PROFILES['programming_tutorial']['recommended']
    assert 'cloze_practice' in ARCHETYPE_PROFILES['programming_tutorial']['interactive']
    assert 'code_walkthrough' in ARCHETYPE_PROFILES['database_systems']['recommended']
    assert 'code_walkthrough' in ARCHETYPE_PROFILES['database_systems']['interactive']
    assert {'relation_explorer', 'code_walkthrough'}.issubset(ARCHETYPE_PROFILES['computer_fundamentals']['recommended'])
    assert {'relation_explorer', 'code_walkthrough'}.issubset(ARCHETYPE_PROFILES['computer_fundamentals']['interactive'])

    for schema in (SCHEMA, MEETING_SCHEMA, SUMMARY_SCHEMA):
        Draft202012Validator.check_schema(schema)

    def check_strict(node):
        if isinstance(node, dict):
            if node.get('type') == 'object':
                assert set(node['required']) == set(node['properties'])
                assert node['additionalProperties'] is False
            for val in node.values():
                check_strict(val)
        elif isinstance(node, list):
            for val in node:
                check_strict(val)

    check_strict(SCHEMA)
    check_strict(MEETING_SCHEMA)
    check_strict(SUMMARY_SCHEMA)
    assert 'unit_id' not in SCHEMA['$defs']['Part']['properties']
    assert SCHEMA['$defs']['Part']['properties']['blocks']['maxItems'] == 20
    assert LOSSLESS_RESTORATION_CONTRACT in summary_prompt('Traditional Chinese', 'lesson', chapter=True, detailed=True)
    assert LOSSLESS_RESTORATION_CONTRACT not in summary_prompt('Traditional Chinese', 'lesson', chapter=True, detailed=False)
    inv_prompt = micro_inventory_prompt('Traditional Chinese', 'lesson', 'programming_tutorial')
    assert 'MicroChapterInventory' in inv_prompt and 'programming_tutorial' in inv_prompt


@pytest.mark.parametrize(
    ('text', 'expected_kind', 'expected_archetype'),
    [
        ('今堂 C++ 講 pointer 指標、recursion 遞迴同 Big-O 時間複雜度。', 'lesson', 'programming_tutorial'),
        ('資料庫課堂：1NF 到 3NF 正規化、Primary Key 主鍵、Foreign Key 外鍵同 SQL JOIN。', 'lesson', 'database_systems'),
        ('計算機基礎：二進制 two\'s complement 補數、邏輯閘、OS paging 分頁同子網路遮罩 subnet。', 'lesson', 'computer_fundamentals'),
        ('IELTS / EAP academic writing 學術寫作、error spotting 改錯題同 cloze 完形填空。', 'lesson', 'english_exam_prep'),
        ('組會同步專題分工：Alice 負責前端、Bob 負責資料庫，星期五交 demo。', 'meeting', 'group_project_sync'),
        ('重考資格申請及 Access QBE 查詢網格實操。', 'lesson', 'lab_exam_admin'),
        ('課堂講演繹對確、真確與語法例句分析。', 'lesson', 'stem_problem_solving'),
    ],
)
def test_new_archetype_inference(text, expected_kind, expected_archetype):
    rows = [source(text, key='s1')]
    kind = infer_summary_kind(rows)
    assert kind == expected_kind
    assert infer_archetype(rows, kind) == expected_archetype


def test_new_blocks_validation_limits_and_fallback():
    blocks = it_blocks()
    for blk in blocks:
        validated = BLOCK_ADAPTER.validate_python(blk)
        assert validated.type == blk['type']

    # CodeWalkthrough rejections
    cw = blocks[0]
    with pytest.raises(ValidationError):
        BLOCK_ADAPTER.validate_python({**cw, 'steps': [cw['steps'][0]]})
    with pytest.raises(ValidationError):
        BLOCK_ADAPTER.validate_python({
            **cw,
            'steps': [dict(cw['steps'][0], active_lines=[99]), cw['steps'][1]],
        })
    with pytest.raises(ValidationError):
        BLOCK_ADAPTER.validate_python({
            **cw,
            'steps': [dict(cw['steps'][0], table_headers=['A', 'B'], table_rows=[['only_one']]), cw['steps'][1]],
        })

    # RelationExplorer rejections
    rel = blocks[1]
    bad_fk = json.loads(json.dumps(rel))
    bad_fk['stages'][1]['entities'][2]['fields'][0]['ref_field'] = 'missing_col'
    with pytest.raises(ValidationError):
        BLOCK_ADAPTER.validate_python(bad_fk)
    bad_attr = json.loads(json.dumps(rel))
    bad_attr['stages'][1]['entities'][0]['fields'][1]['ref_entity'] = 'courses'
    with pytest.raises(ValidationError):
        BLOCK_ADAPTER.validate_python(bad_attr)

    # SpotAndFix rejections
    spot = blocks[2]
    no_bug = json.loads(json.dumps(spot))
    for cand in no_bug['cases'][0]['candidates']:
        cand['is_bug'] = False
    with pytest.raises(ValidationError):
        BLOCK_ADAPTER.validate_python(no_bug)

    # ClozePractice rejections
    cloze = blocks[3]
    bad_bits = json.loads(json.dumps(cloze))
    bad_bits['items'][0]['blanks'][1]['accepted_answers'] = ['102']
    with pytest.raises(ValidationError):
        BLOCK_ADAPTER.validate_python(bad_bits)
    bad_bit_labels = json.loads(json.dumps(cloze))
    bad_bit_labels['items'][0]['blanks'][1]['bit_labels'] = ['8', '4']
    with pytest.raises(ValidationError):
        BLOCK_ADAPTER.validate_python(bad_bit_labels)

    # fallback_block excludes structural metadata
    fb = fallback_block({'type': 'code_walkthrough', 'code_language': 'cpp', 'stage_id': 's1', 'title': 'Keep me'})
    assert fb['type'] == 'callout_quote'
    assert 'Keep me' in fb['body']
    assert 'cpp' not in fb['body']

    # Scale limits: 40 blocks in one Part, 140 Parts in SummaryReportV2
    many_blocks = [dict(type='callout_quote', label='Tip', headline='H', body='B', variant='neutral') for _ in range(40)]
    big_part = Part.model_validate(dict(
        part_id='p1', part_number=1, part_title='Big', unit_id='u1', unit_index=1, unit_title='Unit 1',
        time_range='25:14:09–25:26:00', blocks=many_blocks,
    ))
    assert len(big_part.blocks) == 40
    many_parts = [
        dict(part_id=f'p{i}', part_number=i, part_title=f'Ch {i}', blocks=[many_blocks[0]])
        for i in range(1, 141)
    ]
    big_doc = SummaryReportV2.model_validate(dict(
        archetype='programming_tutorial', theme='ocean_blue',
        meta=dict(icon='💻', category='CS', title='24h Course', lead='Full'),
        parts=many_parts,
    ))
    assert len(big_doc.parts) == 140


def test_new_blocks_xss_escaping_and_markdown_and_unit_titles():
    blocks = it_blocks()
    evil = '</script><img src=x onerror=alert(1)>'
    blocks[0]['code_lines'][0] = evil
    blocks[1]['stages'][0]['entities'][0]['name'] = evil
    blocks[2]['cases'][0]['snippet'] = evil
    blocks[3]['items'][0]['prompt'] = f'Check {{{{kw}}}} {evil}'

    doc = SummaryReportV2.model_validate(dict(
        archetype='database_systems', theme='indigo_violet', language='zh',
        meta=dict(icon='🗄', category='DB', title='XSS Test', lead=''),
        parts=[dict(
            part_id='p1', part_number=1, part_title='Ch 1',
            unit_id='u1', unit_index=1, unit_title=f'Unit 1 {evil}。找不到逐字稿。',
            time_range='00:00–00:12', blocks=blocks,
        )],
    ))
    cleaned = clean_titles(doc)
    assert '找不到逐字稿' not in cleaned.parts[0].unit_title
    assert cleaned.parts[0].unit_id == 'u1'

    srcs = [
        source('int sum = 0; 迴圈累加 i', key='s1', start=10),
        source('3NF 拆出 Enrollment 中介表，用 FK 連去 Student 同 Course；WHERE 唔可以放 COUNT(*)，要改用 HAVING', key='s2', start=120),
        source('十進制 10 係二進制 1010', key='s3', start=240),
    ]
    html = render_report(revision(cleaned), srcs)
    md = report_markdown(cleaned)
    assert html.count('<script>') == 1
    assert '<img ' not in html and '&lt;img' in html
    assert 'onclick=' not in html.lower()
    assert 'https://' not in html
    assert '<script>' not in md and '<img ' not in md
    assert 'Unit 1' in md


@pytest.mark.skipif(chrome_binary() is None, reason='Google Chrome/Chromium is not installed')
def test_it_associate_blocks_and_ebook_shell_in_browser(tmp_path):
    import websockets

    srcs = [
        source('int sum = 0; 迴圈累加 i', key='s1', start=10),
        source('3NF 拆出 Enrollment 中介表，用 FK 連去 Student 同 Course；WHERE 唔可以放 COUNT(*)，要改用 HAVING', key='s2', start=120),
        source('十進制 10 係二進制 1010', key='s3', start=90849),
        source('政府要妥善解決水貨客嘅問題', key='s', start=725),
        source('y = x³', key='s_math', start=800),
        source('QBE 查詢同一行係 AND，唔同行係 OR；重考資格必須有證明及限期前申請', key='s_admin', start=900),
    ]
    b_it = it_blocks()
    b_inter = interactive_blocks()
    checklist = dict(
        type='action_checklist',
        title='專題組員分工',
        items=[
            dict(id='t1', task='完成前端頁面', owner='Alice', due='星期三'),
            dict(id='t2', task='設計 ER 圖', owner='Bob', due='星期四'),
            dict(id='t3', task='寫單元測試', owner='Alice', due='星期五'),
            dict(id='t4', task='撰寫簡報結尾', owner='', due=''),
        ],
        source_refs=[dict(segment_id='s1', quote='int sum = 0; 迴圈累加 i')],
    )
    corr_diff = dict(
        type='correction_diff',
        title='常見語法陷阱',
        cases=[dict(
            error_type_badge='主謂一致',
            wrong_text='He go home.',
            error_highlight='go',
            right_text='He goes home.',
            fix_highlight='goes',
            explanation='第三人稱單數需要加 es。',
        )],
        source_refs=[dict(segment_id='s', quote='政府要妥善解決水貨客嘅問題')],
    )

    doc = SummaryReportV2.model_validate(dict(
        archetype='programming_tutorial',
        theme='ocean_blue',
        language='zh',
        meta=dict(icon='💻', category='IT 副學士課程', title='24小時程式與資料庫精讀手冊', lead='完整覆蓋程式、資料庫、二進制與專題分工。'),
        parts=[
            dict(
                part_id='ch1', part_number=1, part_title='C++ 迴圈與資料庫正規化',
                unit_id='u1', unit_index=1, unit_title='單元一：程式與資料庫', time_range='00:00–00:12',
                blocks=[b_it[0], b_it[1], checklist],
            ),
            dict(
                part_id='ch2', part_number=2, part_title='除錯、二進制與英文改錯',
                unit_id='u2', unit_index=2, unit_title='單元二：邏輯與英文', time_range='00:12–00:24',
                blocks=[b_it[2], b_it[3], corr_diff],
            ),
            dict(
                part_id='ch3', part_number=3, part_title='綜合自測與數學圖表',
                unit_id='u2', unit_index=2, unit_title='單元二：邏輯與英文', time_range='25:14:09–25:26:00',
                blocks=[b_inter[0], b_inter[1], layered_example(), math_steps()],
            ),
        ],
    ))

    html_path = tmp_path / 'ebook.html'
    html_path.write_text(render_report(revision(doc), srcs), encoding='utf-8')

    async def exercise():
        profile = tmp_path / 'chrome-profile'
        profile.mkdir()
        process = subprocess.Popen([
            chrome_binary(), '--headless=new', '--disable-gpu', '--no-first-run',
            '--no-default-browser-check', '--disable-background-networking', '--disable-component-update',
            '--disable-sync', '--disable-extensions', '--mute-audio', '--allow-file-access-from-files',
            '--remote-allow-origins=*', '--remote-debugging-port=0', f'--user-data-dir={profile}', 'about:blank',
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            port_file = profile / 'DevToolsActivePort'
            for _ in range(200):
                if port_file.exists() or process.poll() is not None:
                    break
                await asyncio.sleep(.05)
            assert port_file.exists(), f'Chrome startup failed: {process.poll()}'
            port = int(port_file.read_text().splitlines()[0])
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=5) as response:
                target = next(x for x in json.load(response) if x['type'] == 'page')
            async with websockets.connect(target['webSocketDebuggerUrl'], max_size=None) as ws:
                cdp = CDP(ws)
                await cdp.call('Page.enable')
                await cdp.call('Runtime.enable')
                await cdp.call('Log.enable')
                await cdp.call('Emulation.setDeviceMetricsOverride', {
                    'width': 1280, 'height': 900, 'deviceScaleFactor': 1, 'mobile': False,
                })

                async def visit():
                    cdp.events.clear()
                    await cdp.call('Page.navigate', {'url': html_path.as_uri()})
                    for _ in range(100):
                        if await cdp.evaluate('document.readyState') == 'complete':
                            break
                        await asyncio.sleep(.05)
                    await asyncio.sleep(.15)

                await visit()

                # Guardrails: zero nav/toolbar/details/summary, zero external requests, zero CSP/runtime errors
                assert await cdp.evaluate("!document.querySelector('nav, .toolbar, details, summary')")
                assert await cdp.evaluate("performance.getEntriesByType('resource').map(x => x.name)") == []

                # 1. CodeWalkthrough
                assert await cdp.evaluate("""(() => {
                    const cw = document.querySelector('[data-code-walkthrough]');
                    const activeLines = () => [...cw.querySelectorAll('[data-cw-code] li.is-active-line')].map(el => el.dataset.line);
                    const s1 = activeLines().join(',');
                    cw.querySelector('[data-cw-next]').click();
                    const c2 = cw.querySelector('[data-cw-counter]').textContent.trim();
                    const s2 = activeLines().join(',');
                    cw.querySelector('[data-cw-prev]').click();
                    const c1 = cw.querySelector('[data-cw-counter]').textContent.trim();
                    return s1 === '1' && c2 === '2 / 3' && s2 === '2,3' && c1 === '1 / 3';
                })()""")

                # 2. RelationExplorer FK -> PK highlight + stage clear (click & keyboard)
                assert await cdp.evaluate("""(() => {
                    const rel = document.querySelector('[data-relation-explorer]');
                    const stageTabs = [...rel.querySelectorAll('[data-lesson-tabs] [role="tab"]')];
                    stageTabs[1].click();
                    const stage2 = rel.querySelector('[data-rel-stage="stage_3nf"]');
                    const fkBtn = stage2.querySelector('[data-fk-btn][data-ref-entity="students"]');
                    fkBtn.click();
                    const fkActive = fkBtn.getAttribute('aria-pressed') === 'true' && fkBtn.classList.contains('is-fk-active');
                    const pkTarget = stage2.querySelector('[data-entity-id="students"] [data-field-name="student_id"]').classList.contains('is-pk-target');
                    const linkChip = stage2.querySelector('.rel-link-chip[data-from="enrollments"][data-to="students"]').classList.contains('is-link-active');
                    const bannerText = stage2.querySelector('[data-rel-banner]').textContent;
                    const bannerShown = !stage2.querySelector('[data-rel-banner]').hidden && bannerText.includes('Students.student_id');
                    fkBtn.click();
                    const cleared = fkBtn.getAttribute('aria-pressed') === 'false' && stage2.querySelector('[data-rel-banner]').hidden;
                    fkBtn.click();
                    stageTabs[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
                    stageTabs[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
                    const clearedOnKeyboardSwitch = !stage2.querySelector('.is-pk-target') && stage2.querySelector('[data-rel-banner]').hidden;
                    return fkActive && pkTarget && linkChip && bannerShown && cleared && clearedOnKeyboardSwitch;
                })()""")

                # 3. SpotAndFix
                assert await cdp.evaluate("""(() => {
                    const sf = document.querySelector('[data-spot-fix]');
                    const sc = sf.querySelector('[data-spot-case]');
                    const wrongCand = sc.querySelector('[data-spot-candidate="c1"]');
                    const bugCand = sc.querySelector('[data-spot-candidate="c2"]');
                    wrongCand.click();
                    const wrongOk = wrongCand.classList.contains('is-wrong') && sc.querySelector('[data-spot-reason]').hidden;
                    bugCand.click();
                    const bugOk = bugCand.classList.contains('is-correct') && !sc.querySelector('[data-spot-reason]').hidden;
                    const diffBtn = sc.querySelector('[data-spot-diff-toggle]');
                    const diffBox = sc.querySelector('[data-spot-diff]');
                    const initiallyHidden = diffBox.hidden;
                    diffBtn.click();
                    const toggledOpen = !diffBox.hidden;
                    return wrongOk && bugOk && initiallyHidden && toggledOpen;
                })()""")

                # 4. ClozePractice (word bank + text + bit_toggle + check + reveal + reset)
                assert await cdp.evaluate("""(() => {
                    const cl = document.querySelector('[data-cloze]');
                    const item = cl.querySelector('[data-cloze-item]');
                    const input = item.querySelector('[data-cloze-input]');
                    item.querySelector('[data-cloze-chip="JOIN"]').click();
                    const chipFilled = input.value === 'JOIN';
                    input.value = 'join'; // verify case-insensitive match
                    const bits = [...item.querySelectorAll('[data-bit-toggle]')];
                    bits[0].click(); // 1
                    bits[2].click(); // 1 -> 1010
                    const bitText = bits.map(b => b.textContent).join('');
                    item.querySelector('[data-cloze-check]').click();
                    const graded = input.classList.contains('is-correct')
                        && item.querySelector('[data-cloze-blank="bits"]').classList.contains('is-correct')
                        && item.querySelector('[data-cloze-score]').textContent.includes('2 / 2');
                    item.querySelector('[data-cloze-reset]').click();
                    const resetOk = input.value === ''
                        && bits.map(b => b.textContent).join('') === '0000'
                        && item.querySelector('[data-cloze-result]').hidden;
                    item.querySelector('[data-cloze-reveal]').click();
                    const revealOk = input.value === 'JOIN'
                        && bits.map(b => b.textContent).join('') === '1010';
                    return chipFilled && bitText === '1010' && graded && resetOk && revealOk;
                })()""")

                # 5. Checklist owner filter (including __unassigned__) + percentage + localStorage persistence
                assert await cdp.evaluate("""(() => {
                    const cw = document.querySelector('[data-checklist-widget]');
                    cw.querySelector('[data-owner-filter="Alice"]').click();
                    const visibleAlice = [...cw.querySelectorAll('.checklist > li')].filter(li => !li.hidden).length;
                    const summaryAlice = cw.querySelector('[data-checklist-summary]').textContent.trim();
                    cw.querySelector('[data-action*="t1"]').click();
                    const summaryAfterCheck = cw.querySelector('[data-checklist-summary]').textContent.trim();
                    cw.querySelector('[data-owner-filter="__unassigned__"]').click();
                    const visibleUnassigned = [...cw.querySelectorAll('.checklist > li')].filter(li => !li.hidden).length;
                    const summaryUnassigned = cw.querySelector('[data-checklist-summary]').textContent.trim();
                    cw.querySelector('[data-owner-filter=""]').click();
                    const summaryAll = cw.querySelector('[data-checklist-summary]').textContent.trim();
                    return visibleAlice === 2
                        && summaryAlice === '已完成 0 / 2 (0%)'
                        && summaryAfterCheck === '已完成 1 / 2 (50%)'
                        && visibleUnassigned === 1
                        && summaryUnassigned === '已完成 0 / 1 (0%)'
                        && summaryAll === '已完成 1 / 4 (25%)';
                })()""")

                # 6. Phase 3 Reading Shell: TOC units, mastery persistence, collapse, search/filter, exam mode
                assert await cdp.evaluate("""(() => {
                    return document.querySelectorAll('.toc-unit').length === 2
                        && document.querySelector('[data-toc-link="chapter-2"] time').textContent.trim() === '25:14:09–25:26:00'
                        && document.querySelector('[data-toc-toggle]').getAttribute('aria-expanded') === 'true';
                })()""")
                assert await cdp.evaluate("""(() => {
                    const tocBtn = document.querySelector('[data-toc-toggle]');
                    tocBtn.click();
                    const collapsed = document.body.dataset.tocCollapsed === 'true';
                    tocBtn.click();
                    const restored = !document.body.dataset.tocCollapsed;
                    return collapsed && restored;
                })()""")
                assert await cdp.evaluate("""(() => {
                    document.querySelector('[data-mastery-toggle="chapter-0"]').click();
                    return document.querySelector('[data-toc-check="chapter-0"]').classList.contains('is-mastered')
                        && document.querySelector('[data-mastery-text]').textContent.trim() === '已掌握 1 / 3 章';
                })()""")

                # Reload to verify checklist + mastery localStorage persistence
                await visit()
                assert await cdp.evaluate("""(() => {
                    return document.querySelector('[data-action*="t1"]').checked
                        && document.querySelector('[data-toc-check="chapter-0"]').classList.contains('is-mastered')
                        && document.querySelector('[data-mastery-text]').textContent.trim() === '已掌握 1 / 3 章';
                })()""")

                # Chapter collapse + TOC link auto-expand + Collapse All aria-pressed
                assert await cdp.evaluate("""(() => {
                    document.querySelector('[data-chapter-toggle="chapter-0"]').click();
                    const ch0Hidden = document.querySelector('#chapter-0 [data-chapter-body]').hidden;
                    document.querySelector('[data-toc-link="chapter-0"]').click();
                    const ch0Expanded = !document.querySelector('#chapter-0 [data-chapter-body]').hidden;
                    const collapseBtn = document.querySelector('[data-collapse-all]');
                    collapseBtn.click();
                    const allHidden = [...document.querySelectorAll('[data-chapter-body]')].every(b => b.hidden)
                        && collapseBtn.getAttribute('aria-pressed') === 'true';
                    collapseBtn.click();
                    const allOpen = [...document.querySelectorAll('[data-chapter-body]')].every(b => !b.hidden)
                        && collapseBtn.getAttribute('aria-pressed') === 'false';
                    return ch0Hidden && ch0Expanded && allHidden && allOpen;
                })()""")

                # Category filter + Debounced search auto-expands collapsed matching chapters + Reset
                assert await cdp.evaluate("""(() => {
                    document.querySelector('[data-cat-filter="code"]').click();
                    const onlyCode = [...document.querySelectorAll('article.block')].filter(b => !b.hidden).every(b => b.dataset.blockCats.includes('code'));
                    const mutedCh3 = document.querySelector('[data-toc-item="chapter-2"]').classList.contains('is-muted');
                    document.querySelector('[data-filter-reset]').click();
                    const allRestored = [...document.querySelectorAll('article.block')].every(b => !b.hidden);
                    return onlyCode && mutedCh3 && allRestored;
                })()""")
                await cdp.evaluate("""(() => {
                    document.querySelector('[data-collapse-all]').click();
                    const inp = document.querySelector('[data-search-input]');
                    inp.value = 'HAVING';
                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                })()""")
                await asyncio.sleep(0.2)
                assert await cdp.evaluate("!document.querySelector('#chapter-1 [data-chapter-body]').hidden")
                await cdp.evaluate("""(() => {
                    const inp = document.querySelector('[data-search-input]');
                    inp.value = 'xyznonexistent999';
                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                })()""")
                await asyncio.sleep(0.2)
                assert await cdp.evaluate("!document.querySelector('[data-filter-empty]').hidden")
                assert await cdp.evaluate("""(() => {
                    document.querySelector('[data-filter-reset]').click();
                    return document.querySelector('[data-filter-empty]').hidden;
                })()""")

                # Global Exam Mode: resets interactive blocks + masks correction_diff + click-to-peek
                assert await cdp.evaluate("""(() => {
                    document.querySelector('[data-cloze-reveal]').click();
                    document.querySelector('[data-exam-mode-toggle]').click();
                    const on = document.body.dataset.examMode === 'true';
                    const clozeReset = document.querySelector('[data-cloze-input]').value === '';
                    const rightP = document.querySelector('.block-correction_diff .right p');
                    const masked = getComputedStyle(rightP).filter.includes('blur');
                    document.querySelector('.block-correction_diff .right').click();
                    const peeked = getComputedStyle(rightP).filter === 'none';
                    return on && clozeReset && masked && peeked;
                })()""")

                # 390px Mobile responsive layout + drawer + [data-toc-close] + Escape close
                await cdp.call('Emulation.setDeviceMetricsOverride', {
                    'width': 390, 'height': 844, 'deviceScaleFactor': 1, 'mobile': True,
                })
                assert await cdp.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert await cdp.evaluate("""(() => {
                    document.querySelector('[data-toc-toggle]').click();
                    const opened = document.body.dataset.tocOpen === 'true';
                    const closeBtnVisible = getComputedStyle(document.querySelector('[data-toc-close]')).display !== 'none';
                    document.querySelector('[data-toc-close]').click();
                    const closedByBtn = !document.body.dataset.tocOpen;
                    document.querySelector('[data-toc-toggle]').click();
                    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
                    const closedByEsc = !document.body.dataset.tocOpen;
                    return opened && closeBtnVisible && closedByBtn && closedByEsc;
                })()""")
                await cdp.call('Emulation.clearDeviceMetricsOverride')

                # @media print full auto-expansion (even with Exam Mode ON & chapters collapsed!)
                await cdp.evaluate("document.querySelector('[data-collapse-all]').click()")
                await cdp.call('Emulation.setEmulatedMedia', {'media': 'print'})
                assert await cdp.evaluate("""
                    [...document.querySelectorAll('.chapter-body, .cw-step-panel, .spot-diff, .cloze-hints, .cloze-result, .cloze-explanation, .rel-stage')]
                      .every(el => getComputedStyle(el).display === 'block')
                """)
                assert await cdp.evaluate("""
                    [...document.querySelectorAll('.cloze-print-ans, .cw-active-print')]
                      .every(el => getComputedStyle(el).display !== 'none')
                """)
                assert await cdp.evaluate("""
                    [...document.querySelectorAll('.reading-bar, .report-toc, .cw-nav, .cloze-actions, .checklist-filters, .bit-cell')]
                      .every(el => getComputedStyle(el).display === 'none')
                """)
                assert await cdp.evaluate(
                    "getComputedStyle(document.querySelector('.block-correction_diff .right p')).filter === 'none'"
                )
                await cdp.call('Emulation.setEmulatedMedia', {'media': 'screen'})

                errors = [
                    ev for ev in cdp.events
                    if ev.get('method') == 'Runtime.exceptionThrown'
                    or (ev.get('method') == 'Log.entryAdded' and 'Content Security Policy' in json.dumps(ev))
                ]
                assert not errors
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()

    asyncio.run(exercise())
