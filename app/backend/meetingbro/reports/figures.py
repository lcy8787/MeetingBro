"""Responsive, data-driven SVG. Layout numbers never come from model markup."""
from html import escape
import re
from decimal import Decimal
from .vtt import format_clock_label

# Accept only complete, non-negative scalar values. A range, date, estimate,
# rate with a different denominator or mixed unit stays as text.
_MEASURE = re.compile(
    r'(?P<prefix>HK\$|US\$|[$€£¥])?\s*(?P<number>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)'
    r'\s*(?P<unit>%|％|人|份|部|次|台|個|宗|件|頁|票|單位|單|分|小時|分鐘|秒|毫秒|天|日圓|元|港元|萬元|公里|米|公斤|'
    r'ms|seconds?|minutes?|hours?|s|min|h|kg|km|GB|MB|USD|HKD|units?|people|points?)?')
_COUNT_HEADER = re.compile(r'人數|數量|票數|次數|件數|得分|分數|人次|成本|count|score|units|total|\(%\)|（%）', re.I)


def bar_values(values, header=''):
    if len(values) < 2:
        return []
    parsed = [_MEASURE.fullmatch(v.strip()) for v in values]
    if not all(parsed):
        return []
    units = {(m['prefix'] or '', (m['unit'] or '').replace('％', '%')) for m in parsed}
    if len(units) != 1 or (('', '') in units and not _COUNT_HEADER.search(header)):
        return []
    numbers = [Decimal(m['number'].replace(',', '')) for m in parsed]
    peak = max(numbers)
    if not peak:
        return []
    # Percentages use the full scale. Other measures start at zero and share
    # a maximum. Keep the original surface forms in adjacent readable labels.
    if (('', '%') in units or re.search(r'[(（]%[)）]', header)) and peak <= 100:
        peak = Decimal(100)
    return [float(number / peak * 100) for number in numbers]


def bar(width):
    return (f'<svg class="bar" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">'
            '<rect width="100" height="8" class="track"/>'
            f'<rect width="{width:.6f}" height="8" class="measure"/></svg>')


def table_html(headers, rows, title):
    scales = {i: bar_values([row[i] for row in rows], header) for i, header in enumerate(headers) if i}
    head = ''.join(f'<th scope="col">{escape(x)}</th>' for x in headers)
    body = []
    for index, row in enumerate(rows):
        cells = [f'<th scope="row">{escape(row[0])}</th>']
        for col, cell in enumerate(row[1:], 1):
            plot = bar(scales[col][index]) if scales[col] else ''
            cells.append(f'<td>{escape(cell)}{plot}</td>')
        body.append('<tr>' + ''.join(cells) + '</tr>')
    return (f'<div class="table-scroll" tabindex="0" role="region" aria-label="{escape(title or "Table")}">'
            f'<table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>')


def metrics_html(block):
    widths = bar_values([x.value_text for x in block.metrics], block.title)
    group = 'metric-chart' if widths else 'cards metrics'
    items = []
    for i, x in enumerate(block.metrics):
        comparison = ' · '.join(filter(None, (x.sub_comparison, x.delta_badge)))
        caption = f'<small>{escape(comparison)}</small>' if comparison else ''
        plot = bar(widths[i]) if widths else ''
        items.append(f'<div><span>{escape(x.label)}</span>{plot}<strong>{escape(x.value_text)}</strong>{caption}</div>')
    return f'<div class="{group}">{"".join(items)}</div>'


def flow_html(block):
    # Text flows separately from the SVG, so long labels never collide.
    if block.type == 'step_cards':
        nodes = [(step.title, step.desc, step.step_label) for step in block.steps]
        horizontal = True
    else:
        nodes = [(node.title, node.subtitle, '') for node in block.nodes]
        horizontal = len(nodes) <= 4 and block.direction == 'horizontal'
    n = len(nodes)
    items = []
    for title, description, label in nodes:
        # Preserve meaningful step names, but avoid numbering each step twice.
        prefix = ''
        if label and not re.fullmatch(r'(?:step|schritt|步驟|第)?\s*[0-9一二三四]+\s*步?[.、:]?', label.strip(), re.I):
            prefix = f'<small>{escape(label)}</small>'
        text = f'<p>{escape(description)}</p>' if description else ''
        items.append(f'<li>{prefix}<strong>{escape(title)}</strong>{text}</li>')
    diagram = ''
    if horizontal:
        path = []
        for i in range(n):
            x = i * 160 + 80
            if i:
                path.append(f'<path d="M{x-138} 24h112m-7-5 7 5-7 5"/>')
            path.append(f'<circle cx="{x}" cy="24" r="18"/><text x="{x}" y="30">{i+1:02d}</text>')
        diagram = (f'<svg class="route" aria-hidden="true" viewBox="0 0 {160*n} 48">'
                   f'{"".join(path)}</svg>')
    return (f'<figure class="sequence {"across" if horizontal else "down"}" style="--steps:{n}">'
            f'{diagram}<ol>{"".join(items)}</ol></figure>')


# Imported Markdown uses one time code per speaker turn. Never use the
# zero-valued segment clock of an import or a time mentioned in ordinary prose.
_TURN = re.compile(r"^[ \t]*(?:`(\d+:[0-5]\d(?::[0-5]\d)?)`|\[(\d+:[0-5]\d(?::[0-5]\d)?)\])(?=\s)", re.M)


def _recording_time(ref, sources):
    source = sources.get(ref.segment_id)
    if not source or ref.quote_mismatch or not ref.quote:
        return None
    offset = source.text.find(ref.quote)
    if offset < 0:
        return None
    if not source.source_filename:
        return int(source.start_time) if 0 <= source.start_time < source.end_time else None
    if source.source_filename.lower().endswith(('.vtt', '.srt')) and 0 <= source.start_time < source.end_time:
        return int(source.start_time)
    if source.text.find(ref.quote, offset + 1) >= 0:
        return None
    previous = None
    for match in _TURN.finditer(source.text):
        if match.start() > offset:
            break
        previous = match
    if previous is None:
        return None
    seconds = 0
    for field in (previous[1] or previous[2]).split(':'):
        seconds = seconds * 60 + int(field)
    return seconds


def recording_line(parts, sources):
    """Chronological index of each topic's earliest matched passage."""
    if len(parts) < 2 or any(b.type == 'timeline' for part in parts for b in part.blocks):
        return ''
    chapters = []
    for i, part in enumerate(parts):
        times = (_recording_time(ref, sources) for b in part.blocks for ref in b.source_refs)
        first = min((time for time in times if time is not None), default=None)
        if first is not None and part.part_title:
            chapters.append((first, i, part.part_title))
    if len({time for time, _, _ in chapters}) < 2:
        return ''
    rows = []
    for time, i, title in sorted(chapters):
        label = format_clock_label(time)
        rows.append(f'<li><a href="#chapter-{i}"><time>{label}</time>{escape(title)}</a></li>')
    return '<ol class="recording-line">' + ''.join(rows) + '</ol>'
