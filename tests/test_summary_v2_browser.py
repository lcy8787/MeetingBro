"""Exercise offline V2 disclosures, sandbox embedding, mobile layout and printing."""
import asyncio
import base64
import json
from pathlib import Path
import subprocess
import urllib.request

import pytest

from test_lesson_blocks import render_lesson
from test_report_browser_interactions import CDP, chrome_binary
from test_summary_v2 import scene, revision, Client
from meetingbro.reports.generator import generate_report
from meetingbro.reports.v2_render import render_report


@pytest.mark.skipif(chrome_binary() is None, reason='Google Chrome/Chromium is not installed')
def test_v2_offline_browser_interactions_print_and_sandbox(tmp_path):
    import websockets

    paths = {}
    for name in ['seminar_debate', 'language_drill', 'exam_prep']:
        payload, segment = scene(name)
        document = generate_report([segment], language='zh', client=Client(payload))
        path = tmp_path / f'{name}.html'
        path.write_text(render_report(revision(document), [segment]))
        paths[name] = path
    lesson = tmp_path / 'lesson.html'
    lesson.write_text(render_lesson())
    frame = tmp_path / 'frame.html'
    frame.write_text('''<!doctype html><html><body style="margin:0"><iframe title="Report" sandbox="allow-scripts allow-modals"
        style="width:100%;height:640px;border:0" src="''' + paths['exam_prep'].as_uri() + '''"></iframe>
        <script>window.received=[];addEventListener('message', e => {if(e.source===document.querySelector('iframe').contentWindow)received.push(e.data)});</script></body></html>''')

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
                if port_file.exists() or process.poll() is not None: break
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
                async def visit(path):
                    cdp.events.clear()
                    await cdp.call('Page.navigate', {'url': path.as_uri()})
                    for _ in range(100):
                        if await cdp.evaluate('document.readyState') == 'complete': break
                        await asyncio.sleep(.05)
                    await asyncio.sleep(.15)
                for name, path in paths.items():
                    await visit(path)
                    assert await cdp.evaluate("document.querySelectorAll('[data-block-type]').length >= 5")
                    assert await cdp.evaluate("getComputedStyle(document.body).backgroundColor") in ['rgba(0, 0, 0, 0)', 'rgb(16, 22, 19)']
                    assert await cdp.evaluate("getComputedStyle(document.documentElement).backgroundColor") == 'rgb(16, 22, 19)'
                    assert await cdp.evaluate("getComputedStyle(document.querySelector('.block')).backgroundColor") == 'rgb(25, 33, 28)'
                    await cdp.call('Emulation.setEmulatedMedia', {'media': 'print'})
                    assert await cdp.evaluate("getComputedStyle(document.body).backgroundColor") == 'rgb(255, 255, 255)'
                    await cdp.call('Emulation.setEmulatedMedia', {'media': 'screen'})
                    assert await cdp.evaluate("document.querySelector('nav a').click();location.hash") == '#chapter-0'
                    assert await cdp.evaluate("document.querySelector('[data-expand]').click();[...document.querySelectorAll('[data-expandable]')].every(x=>x.open)")
                    assert await cdp.evaluate("document.querySelector('[data-collapse]').click();[...document.querySelectorAll('[data-expandable]')].every(x=>!x.open)")
                    if name == 'language_drill':
                        assert await cdp.evaluate("document.querySelector('.flashcard summary').click();document.querySelector('.flashcard').open")
                        assert await cdp.evaluate("document.querySelector('.wrong del').textContent") == 'go'
                        assert await cdp.evaluate("document.querySelector('.right mark').textContent") == 'goes'
                    if name == 'exam_prep':
                        assert await cdp.evaluate("document.querySelector('[data-action]').click();document.querySelector('[data-action]').checked")
                        await visit(path)
                        assert await cdp.evaluate("document.querySelector('[data-action]').checked")
                        assert await cdp.evaluate("document.querySelector('.bar span').style.width") == '40%'
                        assert await cdp.evaluate("document.querySelector('[data-collapse]').click();dispatchEvent(new Event('beforeprint'));[...document.querySelectorAll('[data-expandable]')].every(x=>x.open)")
                        assert await cdp.evaluate("dispatchEvent(new Event('afterprint'));[...document.querySelectorAll('[data-expandable]')].every(x=>!x.open)")
                        pdf = await cdp.call('Page.printToPDF', {'printBackground': True, 'preferCSSPageSize': True})
                        data = base64.b64decode(pdf['data'])
                        assert data.startswith(b'%PDF') and len(data) > 10000
                        (tmp_path / 'exam-prep.pdf').write_bytes(data)
                    await cdp.call('Emulation.setDeviceMetricsOverride', {'width': 390, 'height': 844, 'deviceScaleFactor': 1, 'mobile': True})
                    assert await cdp.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    shot = await cdp.call('Page.captureScreenshot', {'format': 'png', 'captureBeyondViewport': False})
                    (tmp_path / f'{name}-mobile.png').write_bytes(base64.b64decode(shot['data']))
                    await cdp.call('Emulation.clearDeviceMetricsOverride')
                    assert await cdp.evaluate("performance.getEntriesByType('resource').map(x=>x.name)") == []
                    errors = [e for e in cdp.events if e.get('method') == 'Runtime.exceptionThrown' or
                              e.get('method') == 'Log.entryAdded' and 'Content Security Policy' in json.dumps(e)]
                    assert not errors
                await visit(lesson)
                assert await cdp.evaluate("""
                    const layered = document.querySelector('[data-layered-example]');
                    const layer = name => layered.querySelector('[data-layer-choice="' + name + '"]');
                    const examples = [...layered.querySelectorAll('[role="tab"]')];
                    const current = () => layered.querySelector('[role="tabpanel"]:not([hidden])');
                    const words = css => [...current().querySelectorAll(css)].map(word => word.textContent).join('');
                    const core = words('.lesson-word-active') === '政府解決問題';
                    layer('modifier').click();
                    const withModifier = words('.lesson-word-active') === '政府解決水貨客的問題'
                        && words('.lesson-word-dim') === '要妥善';
                    layer('complete').click();
                    const complete = words('.lesson-word-active') === '政府要妥善解決水貨客的問題'
                        && words('.lesson-word-dim') === '';
                    examples[0].dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight'}));
                    core && withModifier && complete && document.activeElement === examples[1]
                      && examples[1].getAttribute('aria-selected') === 'true'
                      && layer('complete').getAttribute('aria-pressed') === 'true'
                      && words('.lesson-word-active') === '上班族經過四通八達的車站'
                      && current().querySelector('.lesson-layer-note:not([hidden])').textContent.includes('無額外修飾')
                    """)
                assert await cdp.evaluate("""
                    const math = document.querySelector('.block-math_steps');
                    const steps = [...math.querySelectorAll('[role="tab"]')];
                    steps[1].click();
                    math.querySelector('[role="tabpanel"]:not([hidden]) .lesson-tangent') !== null
                      && math.querySelector('[role="tabpanel"]:not([hidden]) figcaption').textContent.includes('斜率 3')
                    """)
                await cdp.call('Emulation.setDeviceMetricsOverride', {'width': 390, 'height': 844, 'deviceScaleFactor': 1, 'mobile': True})
                assert await cdp.evaluate('document.documentElement.scrollWidth <= innerWidth')
                await cdp.call('Emulation.clearDeviceMetricsOverride')
                assert await cdp.evaluate("performance.getEntriesByType('resource').map(x=>x.name)") == []
                await cdp.call('Emulation.setEmulatedMedia', {'media': 'print'})
                assert await cdp.evaluate("""
                    [...document.querySelectorAll('.lesson-panel, .lesson-layer-note')]
                      .every(element => getComputedStyle(element).display === 'block')
                      && [...document.querySelectorAll('.lesson-controls')]
                        .every(element => getComputedStyle(element).display === 'none')
                      && document.querySelector('[data-layer-note="1"]').textContent.includes('政府 · 解決 · 水貨客的 · 問題')
                    """)
                await cdp.call('Emulation.setEmulatedMedia', {'media': 'screen'})
                assert not [e for e in cdp.events if e.get('method') == 'Runtime.exceptionThrown' or
                            e.get('method') == 'Log.entryAdded' and 'Content Security Policy' in json.dumps(e)]
                await visit(frame)
                assert await cdp.evaluate("received.some(x=>x.type==='meetingbro-report-height' && x.height>1000)")
                assert await cdp.evaluate("document.querySelector('iframe').sandbox.value") == 'allow-scripts allow-modals'
                assert not [e for e in cdp.events if e.get('method') == 'Runtime.exceptionThrown']
        finally:
            process.terminate()
            try: process.wait(timeout=5)
            except subprocess.TimeoutExpired: process.kill()
    asyncio.run(exercise())
