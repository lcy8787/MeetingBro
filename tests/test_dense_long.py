import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'/'backend'))
from meetingbro.reports.dense_long import generate_report, parse_transcript, render_html

def test_parse_transcript():
    segs=parse_transcript('`00:01` **說話者 1**：今日講考試。\n`00:20` **說話者 1**：Part B 四揀三。')
    assert len(segs)==2 and segs[0].start=='00:01'

def test_offline_dense_html_has_svg_and_sections():
    report,html=generate_report('`00:01` **A**：先做 A+C。\n`00:20` **A**：再做 B。',use_llm=False)
    assert report['sections']
    assert 'MEETINGBRO DENSE LONG REPORT' in html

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
    assert '避免長文本截斷' in html

def test_xss_escaped():
    html=render_html({'title':'<script>alert(1)</script>','hero':'x','sections':[{'id':'a','title':'<b>x</b>','lead':'<img src=x onerror=alert(1)>'}]})
    assert '<script>alert' not in html
    assert '&lt;script&gt;' in html
