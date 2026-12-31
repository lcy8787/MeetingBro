"""Readable, inert Markdown for report blocks."""
from html import escape
import re
from .editorial import clean_titles
from .v2_render import INTERACTIVE_LABELS, LESSON_LABELS
from .v2_schema import SummaryReportV2


def md(value):
    # Escape raw HTML and Markdown link/control syntax, including malicious URLs.
    text = escape(str(value), quote=False)
    for char in ('\\', '`', '*', '_', '[', ']', '{', '}', '#', '|', '~'):
        text = text.replace(char, '\\' + char)
    return text.replace('\n', '<br>')


def _safe_code_block(lang, lines):
    safe_lang = re.sub(r'[^A-Za-z0-9_+-]', '', lang or '') or 'text'
    body = '\n'.join(escape(str(line).replace('```', '` ` `'), quote=False) for line in lines)
    return f'```{safe_lang}\n{body}\n```'


def table(headers, rows):
    return '\n'.join(['| ' + ' | '.join(md(x) for x in headers) + ' |',
                      '| ' + ' | '.join('---' for _ in headers) + ' |',
                      *('| ' + ' | '.join(md(x) for x in row) + ' |' for row in rows)])


def block_markdown(b, language='zh'):
    lines = [f'### {md(b.title)}'] if b.title else []
    if b.context: lines.append(md(b.context))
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
    elif t == 'flashcard_qa':
        labels = INTERACTIVE_LABELS[language]
        for card in b.cards:
            heading = f'[{md(card.tag)}] {md(card.question)}' if card.tag else md(card.question)
            body = []
            if card.hint:
                body.append(f'**{labels["show_hint"]}** · {md(card.hint)}')
            body.append(f'**{md(card.answer)}**')
            if card.detail_note:
                body.append(md(card.detail_note))
            lines.append(f'<details><summary>{heading}</summary>\n\n' + '\n\n'.join(body) + '\n\n</details>')
    elif t == 'quiz_choice':
        labels = INTERACTIVE_LABELS[language]
        for item in b.items:
            lines.append(f'#### {md(item.label)} · {md(item.prompt)}')
            lines += [f'- {chr(65 + i)}. {md(opt)}' for i, opt in enumerate(item.options)]
            correct_opt = item.options[item.answer_index]
            lines.append(
                f'<details><summary>{labels["quiz_answer"]}</summary>\n\n'
                f'**{chr(65 + item.answer_index)}. {md(correct_opt)}**\n\n{md(item.explanation)}\n\n</details>'
            )
    elif t == 'step_walkthrough':
        for step in b.steps:
            lines += [f'#### {md(step.label)}', md(step.content)]
            if step.table_headers and step.table_rows:
                lines.append(table(step.table_headers, step.table_rows))
            if step.explanation:
                lines.append(md(step.explanation))
    elif t == 'decision_checker':
        labels = INTERACTIVE_LABELS[language]
        opt_labels = {(q.id, opt.option_id): opt.label for q in b.questions for opt in q.options}
        for q in b.questions:
            lines.append(f'- **{md(q.prompt)}** · ' + ' / '.join(md(opt.label) for opt in q.options))
        rows = [
            [
                ' · '.join(opt_labels.get((m.question_id, m.option_id), m.option_id) for m in outcome.matches),
                outcome.title,
                outcome.detail,
            ]
            for outcome in b.outcomes
        ]
        rows.append([labels['checker_default'], b.default_outcome.title, b.default_outcome.detail])
        lines.append(table([labels['checker_condition'], '結果 / Outcome', '說明 / Detail'], rows))
    elif t == 'action_checklist':
        lines += [f'- [{"x" if x.checked else " "}] {md(x.task)}' + (f' · {md(x.owner)}' if x.owner else '') + (f' · {md(x.due)}' if x.due else '') for x in b.items]
    elif t == 'code_walkthrough':
        labels = INTERACTIVE_LABELS[language]
        numbered = [f'{i:2d} | {line}' for i, line in enumerate(b.code_lines, 1)]
        lines.append(_safe_code_block(b.code_language, numbered))
        for step in b.steps:
            lines.append(f'#### {md(step.label)}')
            if step.active_lines:
                lines.append(f'- **{md(labels["cw_active_lines"])}**: ' + ', '.join(str(n) for n in step.active_lines))
            if step.state_rows:
                lines.append(table(
                    [labels['cw_var'], labels['cw_val'], labels['cw_changed']],
                    [[r.name, r.value, '✓' if r.changed else ''] for r in step.state_rows],
                ))
            if step.table_headers and step.table_rows:
                lines.append(table(step.table_headers, step.table_rows))
            lines.append(md(step.explanation))
    elif t == 'relation_explorer':
        for stage in b.stages:
            ent_names = {ent.id: ent.name for ent in stage.entities}
            lines += [f'#### {md(stage.label)}', md(stage.explanation)]
            for ent in stage.entities:
                heading = f'**{md(ent.name)}**' + (f' ({md(ent.badge)})' if ent.badge else '')
                lines.append(heading)
                lines.append(table(
                    ['欄位 / Field', '角色 / Role', '型別 / Type', '參照 / Reference'],
                    [[f.name, f.role.upper(), f.data_type, f'{ent_names.get(f.ref_entity, f.ref_entity)}.{f.ref_field}' if f.ref_entity else ''] for f in ent.fields],
                ))
            if stage.relations:
                lines.append(table(
                    ['來源 / From', '基數 / Cardinality', '目標 / To', '說明 / Label'],
                    [[ent_names.get(r.from_entity, r.from_entity), r.cardinality, ent_names.get(r.to_entity, r.to_entity), r.label] for r in stage.relations],
                ))
    elif t == 'spot_and_fix':
        labels = INTERACTIVE_LABELS[language]
        for case in b.cases:
            lines += [f'#### {md(case.label)}', md(case.prompt)]
            lines.append(_safe_code_block(case.code_language or case.domain, case.snippet.splitlines() or [case.snippet]))
            lines.append('- ' + ' / '.join(md(c.label) for c in case.candidates))
            bugs = ', '.join(md(c.label) for c in case.candidates if c.is_bug)
            lines.append(
                f'<details><summary>{labels["spot_diff_show"]}</summary>\n\n'
                f'**{bugs}**\n\n'
                f'> {md(labels["spot_wrong_label"])}: {md(case.wrong_text)}\n>\n'
                f'> {md(labels["spot_right_label"])}: {md(case.right_text)}\n\n'
                f'{md(case.error_reason)}\n\n{md(case.fix_explanation)}\n\n</details>'
            )
    elif t == 'cloze_practice':
        labels = INTERACTIVE_LABELS[language]
        for item in b.items:
            blank_map = {blk.id: blk for blk in item.blanks}
            rendered_prompt = re.sub(
                r'\{\{([A-Za-z0-9_-]{1,32})\}\}',
                lambda m: f'[____ ({m.group(1)})]' if m.group(1) in blank_map else m.group(0),
                item.prompt,
            )
            lines += [f'#### {md(item.label)}', md(rendered_prompt)]
            if item.word_bank:
                lines.append(f'**{md(labels["cloze_bank_label"])}** · ' + ' · '.join(md(w) for w in item.word_bank))
            answer_rows = [
                f'- **{md(blk.label or blk.id)}**: ' + ' / '.join(md(ans) for ans in blk.accepted_answers)
                + (f' ({md(blk.hint)})' if blk.hint else '')
                for blk in item.blanks
            ]
            lines.append(
                f'<details><summary>{labels["quiz_answer"]}</summary>\n\n'
                + '\n'.join(answer_rows)
                + f'\n\n{md(item.explanation)}\n\n</details>'
            )
    if b.insight: lines.append(md(b.insight))
    if b.source_refs:
        citations = [f'> {md(ref.timestamp_label)} · {md(ref.segment_id)}' +
                     (f' — {md(ref.quote)}' if ref.quote else '') for ref in b.source_refs]
        lines.append('<details><summary>逐字稿來源 / Transcript sources</summary>\n\n' +
                     '\n\n'.join(citations) + '\n\n</details>')
    return '\n\n'.join(filter(None, lines))


def report_markdown(doc: SummaryReportV2):
    doc = clean_titles(doc)
    lines = [f'# {md(doc.meta.title)}', md(doc.meta.category), md(doc.meta.lead)]
    lines += [f'- **{md(x.label)}**: {md(x.value)}' for x in doc.meta.tags]
    hero = doc.meta.hero_callout
    if hero: lines += [f'> **{md(hero.label)} · {md(hero.headline)}**\n>\n> {md(hero.body)}']
    for part in doc.parts:
        unit_suffix = f' · {md(part.unit_title)}' if part.unit_title else ''
        lines += [f'## PART {part.part_number:02d} · {md(part.part_title)}{unit_suffix}', md(part.part_subtitle)]
        lines += [block_markdown(b, doc.language) for b in part.blocks]
    return '\n\n'.join(filter(None, lines)) + '\n'
