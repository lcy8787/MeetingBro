"""The single offline template used by both the App frame and HTML export."""
from __future__ import annotations

import base64
import hashlib
from html import escape
from pathlib import Path
from .svg import sanitize_svg
from .v2_schema import SummaryReportV2


def e(value):
    return escape(str(value), quote=True)


def p(value, cls=''):
    return f'<p class="{cls}">{e(value)}</p>' if value else ''


def pill(value):
    return f'<span class="pill">{e(value)}</span>' if value else ''


def highlight(text, term, tag):
    if not term or term not in text:
        return e(text)
    before, after = text.split(term, 1)
    return e(before) + f'<{tag}>' + e(term) + f'</{tag}>' + e(after)


def evidence(block, sources):
    rows = []
    imported = False
    for ref in block.source_refs:
        segment = sources.get(ref.segment_id)
        if segment is None:
            continue
        if segment.source_filename:
            imported = True
            label = e(segment.source_filename)
            text = ref.quote or segment.text
        else:
            stamp = f'{int(segment.start_time // 60):02d}:{int(segment.start_time % 60):02d}'
            label = f'{e(stamp)} · {e(segment.speaker_id or "")}'
            text = segment.text
        rows.append(f'<blockquote><small>{label}</small>{p(text)}</blockquote>')
    title = 'Text source / 文字檔來源' if imported else 'Transcript sources / 逐字稿來源'
    return f'<details class="sources" data-expandable><summary>{title}</summary>' + ''.join(rows) + '</details>' if rows else ''


def tree(node):
    children = getattr(node, 'children', [])
    return f'<li><div><strong>{e(node.label)}</strong>{p(getattr(node, "note", ""))}</div>' + ('<ul>' + ''.join(tree(child) for child in children) + '</ul>' if children else '') + '</li>'


def block_html(b, sources, uid, language='zh'):
    kind = b.type
    content = ''
    if kind == 'notice_board':
        content = ''.join(f'<div class="notice {"urgent" if x.urgent else ""}">{pill(x.badge)}<h4>{e(x.title)}</h4>{p(x.detail)}{p(x.deadline_or_meta, "deadline")}</div>' for x in b.items)
    elif kind == 'step_cards':
        content = f'<ol class="cards cols-{len(b.steps)} steps">' + ''.join(f'<li>{pill(x.step_label)}<h4>{e(x.title)}</h4>{p(x.desc)}</li>' for x in b.steps) + '</ol>'
    elif kind == 'flow_chain':
        content = f'<ol class="flow {b.direction}">' + ''.join(f'<li><strong>{e(x.title)}</strong>{p(x.subtitle)}</li>' for x in b.nodes) + '</ol>' + pill(b.outcome_badge)
    elif kind == 'timeline':
        content = '<ol class="timeline">' + ''.join(f'<li class="{"milestone" if x.is_milestone else ""}"><small>{e(x.time_label)}</small><h4>{e(x.title)}</h4>{p(x.desc)}</li>' for x in b.events) + '</ol>'
    elif kind == 'comparison_cards':
        content = f'<div class="cards cols-{b.columns}">' + ''.join(f'<div class="tone-{x.tone}">{pill(x.badge)}<h4>{e(x.headline)}</h4>{p(x.body)}<ul>' + ''.join(f'<li>{e(v)}</li>' for v in x.bullet_points) + '</ul></div>' for x in b.items) + '</div>'
    elif kind == 'correction_diff':
        for x in b.cases:
            content += f'<div class="correction">{pill(x.error_type_badge)}<div class="diff"><div class="wrong"><small>{e(x.wrong_label)}</small><p>{highlight(x.wrong_text, x.error_highlight, "del")}</p></div><span class="diff-arrow" aria-hidden="true">→</span><div class="right"><small>{e(x.right_label)}</small><p>{highlight(x.right_text, x.fix_highlight, "mark")}</p></div></div>{p(x.explanation, "explanation")}</div>'
    elif kind == 'rating_list':
        content = p(b.metric_label, 'muted') + ''.join(f'<div class="rating"><div><strong>{e(x.name)}</strong>{pill(x.highlight_badge)}<span class="dots" aria-label="{x.level} / {b.max_level}">{"● " * x.level}<span class="empty">{"○ " * (b.max_level-x.level)}</span></span></div>{p(x.desc)}{p(x.example, "muted")}</div>' for x in b.items)
    elif kind == 'rubric_bars':
        content = p(b.total_label, 'muted') + ''.join(f'<div class="rubric"><div><strong>{e(x.label)}</strong><b class="weight">{e(x.weight_text)}</b></div><div class="bar" role="meter" aria-label="{e(x.label)}" aria-valuenow="{x.percentage:g}" aria-valuemin="0" aria-valuemax="100"><span style="width:{x.percentage:g}%"></span></div>{p(x.criteria_desc)}</div>' for x in b.items)
    elif kind == 'concept_grid':
        content = f'<div class="cards cols-{b.columns} concepts">' + ''.join(f'<div>{pill(x.category_tag)}<strong class="symbol">{e(x.symbol_or_term)}</strong>{p(x.phonetic_or_sub, "phonetic")}{p(x.definition)}<div class="examples">' + ''.join(pill(v) for v in x.examples) + '</div></div>' for x in b.cards) + '</div>'
    elif kind == 'metric_comparison':
        content = '<div class="cards cols-3 metrics">' + ''.join(f'<div><small>{e(x.label)}</small><strong class="metric">{e(x.value_text)}</strong>{p(x.sub_comparison)}{pill((dict(up="↑", down="↓", flat="↔")[x.trend] + " " + x.delta_badge) if x.delta_badge else "")}</div>' for x in b.metrics) + '</div>' + p(b.footnote, 'muted')
    elif kind == 'data_table':
        content = '<div class="table-scroll" tabindex="0" role="region" aria-label="' + e(b.title or 'Table') + '"><table><thead><tr>' + ''.join(f'<th scope="col">{e(x)}</th>' for x in b.headers) + '</tr></thead><tbody>' + ''.join('<tr>' + ''.join(f'<td>{e(x)}</td>' for x in row) + '</tr>' for row in b.rows) + '</tbody></table></div>' + p(b.footnote, 'muted')
    elif kind == 'callout_quote':
        content = f'<div class="callout {b.variant}">{pill(b.label)}<h4>{e(b.headline)}</h4>{p(b.body)}</div>'
    elif kind == 'flashcard_qa':
        content = ''.join(f'<details class="flashcard" data-expandable><summary>{pill(x.tag)}<strong>{e(x.question)}</strong>{p(x.hint, "muted")}<span class="reveal">查看解析 / Show answer ▾</span></summary><div class="answer">{p(x.answer)}{p(x.detail_note, "muted")}</div></details>' for x in b.cards)
    elif kind == 'visual_diagram':
        if b.diagram_kind == 'hierarchy_tree':
            content = '<div class="tree"><ul>' + tree(b.root_node) + '</ul></div>'
        elif b.diagram_kind == 'quadrant':
            positions = ['top_left', 'top_right', 'bottom_left', 'bottom_right']
            content = '<div class="quadrants">' + ''.join(f'<div><h4>{e(x.title)}</h4><ul>' + ''.join(f'<li>{e(v)}</li>' for v in x.items) + '</ul></div>' for x in sorted(b.quadrants, key=lambda x: positions.index(x.position))) + '</div>'
        else:
            # Re-sanitize even if an object was created by model_construct or modified in memory.
            content = '<div class="safe-svg">' + sanitize_svg(b.svg_markup) + '</div>'
    elif kind == 'action_checklist':
        content = '<ul class="checklist">' + ''.join(f'<li><label><input type="checkbox" data-action="{e(uid + ":" + x.id)}" {"checked" if x.checked else ""}><span><strong>{e(x.task)}</strong>{p(" · ".join(filter(None, (x.owner, x.due))), "muted")}</span></label></li>' for x in b.items) + '</ul>'
    return f'<article class="block block-{kind}" data-block-type="{kind}">' + (f'<h3>{e(b.title)}</h3>' if b.title else '') + content + p(b.citation_note(language), 'muted') + evidence(b, sources) + '</article>'


SCRIPT = r'''
(() => {
  const all = () => [...document.querySelectorAll('[data-expandable]')];
  document.querySelector('[data-expand]').addEventListener('click', () => all().forEach(x => x.open = true));
  document.querySelector('[data-collapse]').addEventListener('click', () => all().forEach(x => x.open = false));
  document.querySelector('[data-print]').addEventListener('click', () => window.print());
  let before = [];
  window.addEventListener('beforeprint', () => { before = all().map(x => x.open); all().forEach(x => x.open = true); });
  window.addEventListener('afterprint', () => { all().forEach((x, i) => x.open = before[i] ?? false); });
  const key = document.querySelector('main').dataset.reportKey;
  document.querySelectorAll('[data-action]').forEach(input => {
    const id = key + ':' + input.dataset.action;
    try { const saved = localStorage.getItem(id); if (saved !== null) input.checked = saved === 'true'; } catch (_) {}
    input.addEventListener('change', () => { try { localStorage.setItem(id, String(input.checked)); } catch (_) {} });
  });
  const sendHeight = () => { if (parent !== window) parent.postMessage({type:'meetingbro-report-height', height:Math.ceil(document.querySelector('main').getBoundingClientRect().height) + 48}, '*'); };
  new ResizeObserver(sendHeight).observe(document.querySelector('main'));
  sendHeight();
})();
'''


def render_report(report, transcript):
    doc = report.document
    if not isinstance(doc, SummaryReportV2) or doc.generation_method != 'llm':
        raise ValueError('Expected model-generated V2 report')
    sources = {x.id: x for x in transcript}
    css = Path(__file__).with_name('v2.css').read_text(encoding='utf-8')
    nav = ''.join(f'<a href="#chapter-{i}">{part.part_number:02d} · {e(part.part_title)}</a>' for i, part in enumerate(doc.parts))
    hero = doc.meta.hero_callout
    callout = f'<aside class="hero-callout {hero.style}">{pill(hero.label)}<h2>{e(hero.headline)}</h2>{p(hero.body)}</aside>' if hero else ''
    sections = ''.join(f'<section id="chapter-{i}"><div class="part-heading"><div class="eyebrow">PART {part.part_number:02d}</div><h2>{e(part.part_title)}</h2>{p(part.part_subtitle, "subtitle")}</div>' + ''.join(block_html(b, sources, f'{i}:{j}', doc.language) for j, b in enumerate(part.blocks)) + '</section>' for i, part in enumerate(doc.parts))
    digest = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()
    lang = {'zh': 'zh-Hant', 'en': 'en', 'de': 'de'}[doc.language]
    return f'''<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'">
<title>{e(doc.meta.title)}</title><style>{css}</style></head><body data-theme="{doc.theme}"><main data-report-key="{e(report.report_id)}:{report.revision}">
<header><div class="eyebrow">{e(doc.meta.icon)} {e(doc.meta.category)}</div><h1>{e(doc.meta.title)}</h1>{p(doc.meta.lead, 'lead')}
<div class="tags">{''.join(pill(x.label + ' · ' + x.value) for x in doc.meta.tags)}</div>{callout}
{''.join(p(x, 'warning') for x in doc.warnings)}</header><div class="toolbar"><button type="button" data-expand>全部展開 / Expand all</button><button type="button" data-collapse>收合解析 / Collapse all</button><button type="button" data-print>列印 / PDF</button></div><nav aria-label="Chapters / 章節">{nav}</nav>{sections}
<footer>MeetingBro · {e(doc.archetype.replace('_', ' '))} · v2.0 · {report.revision}</footer></main><script>{SCRIPT}</script></body></html>'''
