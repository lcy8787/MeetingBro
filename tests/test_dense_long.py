import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'/'backend'))
from meetingbro.reports.dense_long import generate_report, parse_transcript, render_html

def test_parse_transcript():
    segs=parse_transcript('`00:01` **說話者 1**：今日講考試。\n`00:20` **說話者 1**：Part B 四揀三。')
    assert len(segs)==2 and segs[0].start=='00:01'

def test_offline_dense_html_has_sections_and_all_turns():
    report,html=generate_report('`00:01` **A**：先做 A+C。\n`00:20` **A**：再做 B。',use_llm=False)
    assert report['sections']
    assert 'MEETINGBRO DENSE LONG REPORT' not in html and '再做 B。' in html

def test_render_diagram_bars():
    html=render_html({'title':'T','hero':'H','sections':[{'id':'x','title':'X','diagram':{'type':'bars','title':'Scores','items':[{'label':'A+C','value':55,'note':'55'}]}}]})
    assert '<svg' in html and 'A+C' in html

def test_chunk_long_transcript_no_silent_truncation():
    from meetingbro.reports.dense_long import chunk_transcript, generate_long_report
    # Synthetic 10-hour transcript: one segment every 10 seconds.
    lines=[]
    for i in range(3600):
        h=i//360; m=(i%360)//6; sec=(i%6)*10
        lines.append(f'`{h:02d}:{m:02d}:{sec:02d}` **講者**：第 {i} 段，討論主題 {i%20}，需要保留證據同結論。')
    text='\n'.join(lines)
    chunks=chunk_transcript(text,max_chars=20000)
    assert len(chunks)>5
    report,html=generate_long_report(text,title='10 小時測試',use_llm=False,max_chars=20000)
    assert len(report['sections'])>20
    assert '10 小時測試' in html
    assert '避免長文本截斷' not in html and '第 3599 段' in html

def test_xss_escaped():
    html=render_html({'title':'<script>alert(1)</script>','hero':'x','sections':[{'id':'a','title':'<b>x</b>','lead':'<img src=x onerror=alert(1)>'}]})
    assert '<script>alert' not in html
    assert '&lt;script&gt;' in html

def test_component_planner_picks_code_and_loop():
    from meetingbro.reports.dense_long import plan_components, render_html
    report={'title':'T','hero':'H','sections':[{'id':'loop','title':'for loop 迴圈','lead':'講 for loop 點逐圈執行','bullets':['初始化','條件','更新']}]}
    planned=plan_components(report)
    assert 'code_block' in planned['sections'][0]['components']
    assert 'loop_trace' in planned['sections'][0]['components']
    html=render_html(planned)
    assert '<pre><code>' not in html and 'i=0' not in html
    assert '<svg' in html and '初始化' in html

def test_component_planner_decision_table():
    from meetingbro.reports.dense_long import plan_components
    report={'sections':[{'title':'決策與待辦','lead':'決定下星期上線，負責人係阿明'}]}
    planned=plan_components(report)
    assert 'decision_table' in planned['sections'][0]['components']
    assert 'table' not in planned['sections'][0]
    assert '待確認' not in render_html(planned)
    report['sections'][0]['bullets'] = ['上線：阿明', '驗收：小林']
    assert plan_components(report)['sections'][0]['table']['rows'] == [['上線', '阿明'], ['驗收', '小林']]

def test_prompt_requires_diverse_elements():
    from meetingbro.reports.dense_long import PROMPT
    assert 'Bullets alone are forbidden' in PROMPT
    assert 'code blocks' in PROMPT
    assert '14-22 sections' in PROMPT

def test_render_stats_checklist_code():
    html=render_html({'title':'T','hero':'H','sections':[{'id':'x','title':'X','lead':'詳細段落','code':'for(int i=0;i<3;i++){}','stats':[{'label':'電池','value':'45','note':'小時'}],'checklist':['檢查時間戳']}]})
    assert '<pre><code>' in html
    assert '45' in html and '檢查時間戳' in html
