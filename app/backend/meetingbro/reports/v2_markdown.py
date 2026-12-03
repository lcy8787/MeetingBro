"""Readable, inert Markdown for report blocks."""
from html import escape
from .v2_render import LESSON_LABELS
from .v2_schema import SummaryReportV2


def md(value):
    # Escape raw HTML and Markdown link/control syntax, including malicious URLs.
    text = escape(str(value), quote=False)
    for char in ('\\', '`', '*', '_', '[', ']', '{', '}', '#', '|', '~'):
        text = text.replace(char, '\\' + char)
    return text.replace('\n', '<br>')


def table(headers, rows):
    return '\n'.join(['| ' + ' | '.join(md(x) for x in headers) + ' |',
                      '| ' + ' | '.join('---' for _ in headers) + ' |',
                      *('| ' + ' | '.join(md(x) for x in row) + ' |' for row in rows)])


def block_markdown(b, language='zh'):
    lines = [f'### {md(b.title)}'] if b.title else []
    t = b.type
    if t == 'notice_board':
        lines += [f'- **{md(x.badge)} · {md(x.title)}** — {md(x.detail)}' + (f' · **{md(x.deadline_or_meta)}**' if x.deadline_or_meta else '') for x in b.items]
    elif t == 'step_cards':
        lines += [f'{i}. **{md(x.step_label)} · {md(x.title)}** — {md(x.desc)}' for i, x in enumerate(b.steps, 1)]
    elif t == 'flow_chain':
        lines.append(' → '.join(f'**{md(x.title)}**' + (f' ({md(x.subtitle)})' if x.subtitle else '') for x in b.nodes))
        if b.outcome_badge: lines.append(md(b.outcome_badge))
    elif t == 'timeline':
        lines += [f'- **{md(x.time_label)} · {md(x.title)}** — {md(x.desc)}' for x in b.events]
    elif t == 'comparison_cards':
        for x in b.items:
            lines += [f'#### {md(x.badge)} · {md(x.headline)}', md(x.body), *('- ' + md(v) for v in x.bullet_points)]
    elif t == 'correction_diff':
        for x in b.cases:
            lines += [f'**{md(x.error_type_badge)}**', f'> ❌ {md(x.wrong_label)}: {md(x.wrong_text)}\n>\n> ✅ {md(x.right_label)}: {md(x.right_text)}', md(x.explanation)]
    elif t == 'rating_list':
        lines.append(md(b.metric_label))
        lines.append(table(['項目 / Item', '評級 / Rating', '說明 / Notes'], [[x.name, f'{"●" * x.level}{"○" * (b.max_level-x.level)} {x.highlight_badge}', ' · '.join(filter(None, (x.desc, x.example)))] for x in b.items]))
    elif t == 'rubric_bars':
        if b.total_label: lines.append(md(b.total_label))
        lines.append(table(['項目 / Item', '權重 / Weight', '標準 / Criteria'], [[x.label, x.weight_text, x.criteria_desc] for x in b.items]))
    elif t == 'concept_grid':
        for x in b.cards:
            lines += [f'#### {md(x.symbol_or_term)}' + (f' · {md(x.category_tag)}' if x.category_tag else ''), md(x.phonetic_or_sub), md(x.definition)]
            if x.examples: lines.append(' · '.join(md(v) for v in x.examples))
    elif t == 'metric_comparison':
        lines.append(table(['指標 / Metric', '數值 / Value', '比較 / Comparison'], [[x.label, x.value_text, ' · '.join(filter(None, (x.sub_comparison, x.delta_badge, x.trend)))] for x in b.metrics]))
        if b.footnote: lines.append(md(b.footnote))
    elif t == 'data_table':
        lines.append(table(b.headers, b.rows))
        if b.footnote: lines.append(md(b.footnote))
    elif t == 'callout_quote':
        lines.append(f'> **{md(b.label)} · {md(b.headline)}**\n>\n> {md(b.body)}')
    elif t == 'flashcard_qa':
        for x in b.cards:
            lines.append(f'<details><summary>{escape(x.tag + " · " if x.tag else "")}{escape(x.question)}</summary>\n\n' + '\n\n'.join(md(v) for v in (x.hint, x.answer, x.detail_note) if v) + '\n\n</details>')
    elif t == 'visual_diagram':
        if b.diagram_kind == 'hierarchy_tree':
            def walk(node, depth=0):
                result = ['  ' * depth + '- **' + md(node.label) + '**' + (' — ' + md(node.note) if getattr(node, 'note', '') else '')]
                for child in getattr(node, 'children', []): result += walk(child, depth+1)
                return result
            lines.append('\n'.join(walk(b.root_node)))
        elif b.diagram_kind == 'quadrant':
            lines.append(table(['象限 / Quadrant', '主題 / Topic', '內容 / Contents'], [[x.position, x.title, '; '.join(x.items)] for x in b.quadrants]))
        else:
            # Retain the sanitized drawing as inert source, never active markup.
            lines.append('```xml\n' + b.svg_markup.replace('```', '') + '\n```')
    elif t == 'layered_example':
        for example in b.examples:
            lines += [f'#### {md(example.label)}', md(''.join(word.text for word in example.words))]
            annotations = {note.layer: note.text for note in example.annotations}
            for layer_index, layer in enumerate(b.layers):
                words = b.revealed_words(example, layer_index)
                annotation = annotations.get(layer.id)
                item = f'- **{md(layer.label)}** · {md(words)}'
                lines.append(item + (f' · {md(annotation)}' if annotation else ''))
    elif t == 'math_steps':
        plot = b.plot
        _, _, _, hint_label, slope_label = LESSON_LABELS[language]
        lines.append(f'**{md(plot.equation())}** · x ∈ [{plot.x_min:.10g}, {plot.x_max:.10g}]'
                     f' · y ∈ [{plot.y_min:.10g}, {plot.y_max:.10g}]')
        for step in b.steps:
            lines += [f'#### {md(step.label)}', md(step.explanation)]
            if step.marker:
                x = step.marker.x
                marker = f'{md(step.marker.label)} ({x:.10g}, {plot.value(x):.10g})'
                if step.tangent:
                    marker += f' · {slope_label} {plot.slope(x):.10g}'
                lines.append(marker)
            if step.hint:
                lines.append(f'**{hint_label}** · {md(step.hint)}')
    elif t == 'action_checklist':
        lines += [f'- [{"x" if x.checked else " "}] {md(x.task)}' + (f' · {md(x.owner)}' if x.owner else '') + (f' · {md(x.due)}' if x.due else '') for x in b.items]
    if b.source_refs:
        lines.append(md(b.citation_note(language)))
        citations = [f'> {md(ref.timestamp_label)} · {md(ref.segment_id)}' +
                     (f' — {md(ref.quote)}' if ref.quote else '') for ref in b.source_refs]
        lines.append('<details><summary>逐字稿來源 / Transcript sources</summary>\n\n' +
                     '\n\n'.join(citations) + '\n\n</details>')
    return '\n\n'.join(filter(None, lines))


def report_markdown(doc: SummaryReportV2):
    lines = [f'# {md(doc.meta.title)}', md(doc.meta.category), md(doc.meta.lead)]
    lines += [f'- **{md(x.label)}**: {md(x.value)}' for x in doc.meta.tags]
    hero = doc.meta.hero_callout
    if hero: lines += [f'> **{md(hero.label)} · {md(hero.headline)}**\n>\n> {md(hero.body)}']
    lines += [md(w) for w in doc.warnings]
    for part in doc.parts:
        lines += [f'## PART {part.part_number:02d} · {md(part.part_title)}', md(part.part_subtitle)]
        lines += [block_markdown(b, doc.language) for b in part.blocks]
    return '\n\n'.join(filter(None, lines)) + '\n'
