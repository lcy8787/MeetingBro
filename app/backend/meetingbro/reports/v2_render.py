"""The single offline template used by both the App frame and HTML export."""
from __future__ import annotations

import base64
import hashlib
from html import escape
import json
from pathlib import Path
import re
from .editorial import clean_titles
from .figures import _recording_time, flow_html, metrics_html, recording_line, table_html
from .svg import sanitize_svg
from .v2_schema import SummaryReportV2


def e(value):
    return escape(str(value), quote=True)


def p(value, cls=''):
    return f'<p class="{cls}">{e(value)}</p>' if value else ''


def highlight(text, term, tag):
    if not term or term not in text:
        return e(text)
    before, after = text.split(term, 1)
    return e(before) + f'<{tag}>' + e(term) + f'</{tag}>' + e(after)


def tree(node):
    children = getattr(node, 'children', [])
    return f'<li><div><strong>{e(node.label)}</strong>{p(getattr(node, "note", ""))}</div>' + ('<ul>' + ''.join(tree(child) for child in children) + '</ul>' if children else '') + '</li>'


LESSON_LABELS = {
    'zh': ('例句', '分析層次', '解題步驟', '提示', '斜率'),
    'en': ('Examples', 'Layers', 'Solution steps', 'Hint', 'Slope'),
    'de': ('Beispiele', 'Ebenen', 'Lösungsschritte', 'Hinweis', 'Steigung'),
}

INTERACTIVE_LABELS = {
    'zh': {
        'show_all_answers': '自測模式：顯示全部答案',
        'hide_all_answers': '自測模式：隱藏全部答案',
        'show_answer': '顯示答案',
        'hide_answer': '隱藏答案',
        'show_hint': '提示',
        'hide_hint': '隱藏提示',
        'quiz_tabs': '選擇題',
        'quiz_correct': '答對了！',
        'quiz_wrong': '再試一次',
        'quiz_answer': '正確答案',
        'walkthrough_tabs': '步驟切換',
        'prev': '上一步',
        'next': '下一步',
        'checker_pending': '請先點選以上條件查看結果。',
        'checker_default': '其他情況',
        'checker_condition': '符合條件',
        'cw_active_lines': '高亮行號',
        'cw_var': '變數',
        'cw_val': '數值',
        'cw_changed': '變更',
        'rel_stages': '結構階段',
        'rel_fk_banner': '已選外鍵：{src} → 參照主鍵：{dst}',
        'spot_tabs': '除錯題目',
        'spot_diff_show': '錯誤版 vs 正確版',
        'spot_diff_hide': '收起對照',
        'spot_wrong_label': '❌ 錯誤寫法',
        'spot_right_label': '✅ 正確寫法',
        'cloze_tabs': '填充練習',
        'cloze_bank_label': '詞庫提示',
        'cloze_check': '核對答案',
        'cloze_reveal': '顯示答案',
        'cloze_reset': '重設',
        'cloze_score_tpl': '得分：{ok} / {total}',
        'checklist_all_owners': '全部組員',
        'checklist_unassigned': '未分配',
        'checklist_progress_tpl': '已完成 {done} / {total} ({pct}%)',
        'checklist_filter_label': '按組員篩選',
        'toc_title': '目錄',
        'toc_toggle': '目錄',
        'toc_close': '關閉目錄',
        'search_placeholder': '搜尋章節、關鍵字或程式碼…',
        'collapse_all': '全部收合',
        'expand_all': '全部展開',
        'exam_mode_on': '溫書自測模式',
        'exam_mode_off': '退出自測模式',
        'cat_all': '全部',
        'cat_code': '程式碼',
        'cat_db_arch': '資料庫與架構圖',
        'cat_practice': '互動練習',
        'cat_meeting': '開會分工與決定',
        'cat_exam_trap': '考試重點與伏位',
        'mastery_tpl': '已掌握 {done} / {total} 章',
        'chapter_mastered': '已掌握',
        'chapter_collapse': '收合',
        'chapter_expand': '展開',
        'filter_empty': '找不到符合搜尋或分類條件的內容。',
        'filter_reset': '重設篩選',
        'filter_count_tpl': '顯示 {n} / {total} 個積木',
    },
    'en': {
        'show_all_answers': 'Self-test: Show all answers',
        'hide_all_answers': 'Self-test: Hide all answers',
        'show_answer': 'Show answer',
        'hide_answer': 'Hide answer',
        'show_hint': 'Hint',
        'hide_hint': 'Hide hint',
        'quiz_tabs': 'Quiz questions',
        'quiz_correct': 'Correct!',
        'quiz_wrong': 'Try again',
        'quiz_answer': 'Correct answer',
        'walkthrough_tabs': 'Steps',
        'prev': 'Previous',
        'next': 'Next',
        'checker_pending': 'Select the conditions above to see the result.',
        'checker_default': 'Other cases',
        'checker_condition': 'Condition',
        'cw_active_lines': 'Active lines',
        'cw_var': 'Variable',
        'cw_val': 'Value',
        'cw_changed': 'Changed',
        'rel_stages': 'Schema stages',
        'rel_fk_banner': 'Foreign key: {src} → Target key: {dst}',
        'spot_tabs': 'Spot & Fix cases',
        'spot_diff_show': 'Wrong vs Fixed',
        'spot_diff_hide': 'Hide comparison',
        'spot_wrong_label': '❌ Wrong',
        'spot_right_label': '✅ Fixed',
        'cloze_tabs': 'Cloze items',
        'cloze_bank_label': 'Word bank',
        'cloze_check': 'Check answers',
        'cloze_reveal': 'Reveal answers',
        'cloze_reset': 'Reset',
        'cloze_score_tpl': 'Score: {ok} / {total}',
        'checklist_all_owners': 'All members',
        'checklist_unassigned': 'Unassigned',
        'checklist_progress_tpl': 'Completed {done} / {total} ({pct}%)',
        'checklist_filter_label': 'Filter by owner',
        'toc_title': 'Contents',
        'toc_toggle': 'Contents',
        'toc_close': 'Close contents',
        'search_placeholder': 'Search chapters, keywords, or code…',
        'collapse_all': 'Collapse all',
        'expand_all': 'Expand all',
        'exam_mode_on': 'Exam mode',
        'exam_mode_off': 'Exit exam mode',
        'cat_all': 'All',
        'cat_code': 'Code',
        'cat_db_arch': 'DB & Architecture',
        'cat_practice': 'Practice',
        'cat_meeting': 'Meeting & Actions',
        'cat_exam_trap': 'Exam & Traps',
        'mastery_tpl': 'Mastered {done} / {total}',
        'chapter_mastered': 'Mastered',
        'chapter_collapse': 'Collapse',
        'chapter_expand': 'Expand',
        'filter_empty': 'No blocks match your search or filter.',
        'filter_reset': 'Reset filter',
        'filter_count_tpl': '{n} / {total} blocks',
    },
    'de': {
        'show_all_answers': 'Selbsttest: Alle Antworten zeigen',
        'hide_all_answers': 'Selbsttest: Alle Antworten verbergen',
        'show_answer': 'Antwort zeigen',
        'hide_answer': 'Antwort verbergen',
        'show_hint': 'Hinweis',
        'hide_hint': 'Hinweis verbergen',
        'quiz_tabs': 'Quizfragen',
        'quiz_correct': 'Richtig!',
        'quiz_wrong': 'Noch einmal versuchen',
        'quiz_answer': 'Richtige Antwort',
        'walkthrough_tabs': 'Schritte',
        'prev': 'Zurück',
        'next': 'Weiter',
        'checker_pending': 'Wählen Sie die Bedingungen oben aus.',
        'checker_default': 'Sonstige Fälle',
        'checker_condition': 'Bedingung',
        'cw_active_lines': 'Aktive Zeilen',
        'cw_var': 'Variable',
        'cw_val': 'Wert',
        'cw_changed': 'Geändert',
        'rel_stages': 'Schema-Phasen',
        'rel_fk_banner': 'Fremdschlüssel: {src} → Zielschlüssel: {dst}',
        'spot_tabs': 'Fehleraufgaben',
        'spot_diff_show': 'Falsch vs. Richtig',
        'spot_diff_hide': 'Vergleich verbergen',
        'spot_wrong_label': '❌ Falsch',
        'spot_right_label': '✅ Richtig',
        'cloze_tabs': 'Lückentexte',
        'cloze_bank_label': 'Wortbank',
        'cloze_check': 'Antworten prüfen',
        'cloze_reveal': 'Antworten zeigen',
        'cloze_reset': 'Zurücksetzen',
        'cloze_score_tpl': 'Ergebnis: {ok} / {total}',
        'checklist_all_owners': 'Alle',
        'checklist_unassigned': 'Nicht zugewiesen',
        'checklist_progress_tpl': 'Erledigt {done} / {total} ({pct}%)',
        'checklist_filter_label': 'Nach Person filtern',
        'toc_title': 'Inhalt',
        'toc_toggle': 'Inhalt',
        'toc_close': 'Inhalt schließen',
        'search_placeholder': 'Kapitel, Begriffe oder Code suchen…',
        'collapse_all': 'Alle einklappen',
        'expand_all': 'Alle ausklappen',
        'exam_mode_on': 'Selbsttest',
        'exam_mode_off': 'Selbsttest aus',
        'cat_all': 'Alle',
        'cat_code': 'Code',
        'cat_db_arch': 'DB & Architektur',
        'cat_practice': 'Übungen',
        'cat_meeting': 'Meeting & Aufgaben',
        'cat_exam_trap': 'Prüfung & Fallen',
        'mastery_tpl': 'Beherrscht {done} / {total}',
        'chapter_mastered': 'Beherrscht',
        'chapter_collapse': 'Einklappen',
        'chapter_expand': 'Ausklappen',
        'filter_empty': 'Keine passenden Inhalte gefunden.',
        'filter_reset': 'Filter zurücksetzen',
        'filter_count_tpl': '{n} / {total} Blöcke',
    },
}


def lesson_tabs(uid, label, entries):
    if len(entries) == 1:
        return ''
    buttons = ''.join(
        f'<button type="button" role="tab" id="{uid}-tab-{i}" aria-controls="{uid}-panel-{i}"'
        f' aria-selected="{str(i == 0).lower()}" tabindex="{0 if i == 0 else -1}">{e(value)}</button>'
        for i, value in enumerate(entries)
    )
    return f'<div class="lesson-controls" data-lesson-tabs role="tablist" aria-label="{e(label)}" hidden>{buttons}</div>'


def layered_html(block, uid, language):
    examples_label, layers_label, *_ = LESSON_LABELS[language]
    tabs = lesson_tabs(uid, examples_label, [example.label for example in block.examples])
    controls = ''
    if len(block.layers) > 1:
        buttons = ''.join(
            f'<button type="button" data-layer-choice="{layer.id}"'
            f' aria-pressed="{str(i == 0).lower()}">{e(layer.label)}</button>'
            for i, layer in enumerate(block.layers)
        )
        controls = f'<div class="lesson-controls" data-layer-controls role="group" aria-label="{e(layers_label)}" hidden>{buttons}</div>'
    panels = []
    for i, example in enumerate(block.examples):
        words = []
        for word in example.words:
            first = block.first_layer_index(word)
            words.append(f'<span data-word-layer="{"" if first is None else first}">{e(word.text)}</span>')
        annotations = {note.layer: note.text for note in example.annotations}
        notes = []
        for layer_index, layer in enumerate(block.layers):
            selected_words = block.revealed_words(example, layer_index)
            note = p(annotations.get(layer.id))
            notes.append(
                f'<div class="lesson-layer-note" data-layer-note="{layer_index}">'
                f'<p><strong>{e(layer.label)}</strong> · {e(selected_words)}</p>{note}</div>'
            )
        panels.append(
            f'<div class="lesson-panel" id="{uid}-panel-{i}">'
            f'<h4>{e(example.label)}</h4><p class="lesson-sentence">{"".join(words)}</p>{"".join(notes)}</div>'
        )
    return (
        f'<div data-lesson data-layered-example>'
        f'{tabs}{controls}{"".join(panels)}</div>'
    )


def plot_html(plot, step, uid, language):
    # Reserve margins for the axis labels, then map model-space to SVG coordinates.
    left, top, width, height = 75, 12, 528, 210
    right, bottom = left + width, top + height
    x_span, y_span = plot.x_max - plot.x_min, plot.y_max - plot.y_min

    def px(x):
        return left + width * (x - plot.x_min) / x_span

    def py(y):
        return bottom - height * (y - plot.y_min) / y_span

    samples = [plot.x_min + x_span * i / 256 for i in range(257)]
    if step.marker:
        samples.append(step.marker.x)
        samples.sort()
    # Clipping is done in SVG. Bound intermediate coordinates so huge offscreen
    # polynomial values don't exceed the rendering engine's coordinate range.
    path = ' '.join(f'{px(x):.3f},{max(-1e6, min(1e6, py(plot.value(x)))):.3f}' for x in samples)
    axes = []
    if plot.x_min <= 0 <= plot.x_max:
        x = px(0)
        axes.append(f'<line x1="{x:g}" x2="{x:g}" y1="{top}" y2="{bottom}"/>')
    if plot.y_min <= 0 <= plot.y_max:
        y = py(0)
        axes.append(f'<line x1="{left}" x2="{right}" y1="{y:g}" y2="{y:g}"/>')
    axis_labels = (
        f'<text text-anchor="end" x="{left - 7}" y="{top + 6}">{plot.y_max:.10g}</text>'
        f'<text text-anchor="end" x="{left - 7}" y="{bottom}">{plot.y_min:.10g}</text>'
        f'<text x="{left}" y="{bottom + 19}">{plot.x_min:.10g}</text>'
        f'<text text-anchor="end" x="{right}" y="{bottom + 19}">{plot.x_max:.10g}</text>'
        f'<text x="{right + 7}" y="{bottom + 19}">x</text><text x="{left - 7}" y="{top + 23}" text-anchor="end">y</text>'
    )
    overlays = ''
    caption = f'<strong>{e(plot.equation())}</strong>'
    if step.marker:
        x = step.marker.x
        y = plot.value(x)
        if step.tangent:
            slope = plot.slope(x)
            lo, hi = plot.x_min, plot.x_max
            # Clip in source units so even steep tangent slopes preserve their geometry.
            if slope != 0 and (
                abs(slope) * x_span > y_span or not (
                    plot.y_min <= y + slope * (lo - x) <= plot.y_max
                    and plot.y_min <= y + slope * (hi - x) <= plot.y_max
                )
            ):
                a, b = sorted((x + (plot.y_min - y) / slope, x + (plot.y_max - y) / slope))
                lo, hi = max(lo, a), min(hi, b)
            overlays += (
                f'<line class="lesson-tangent" x1="{px(lo):.3f}" y1="{py(y + slope * (lo - x)):.3f}"'
                f' x2="{px(hi):.3f}" y2="{py(y + slope * (hi - x)):.3f}"/>'
            )
        overlays += f'<circle class="lesson-marker" cx="{px(x):.3f}" cy="{py(y):.3f}" r="5"><title>{e(step.marker.label)}</title></circle>'
        caption += f' · {e(step.marker.label)} ({x:.10g}, {y:.10g})'
        if step.tangent:
            caption += f' · {e(LESSON_LABELS[language][4])} {slope:.10g}'
    return (
        '<figure class="lesson-plot">'
        f'<svg viewBox="0 0 640 253" role="img" aria-labelledby="{uid}-caption">'
        f'<defs><clipPath id="{uid}-clip"><rect x="{left}" y="{top}" width="{width}" height="{height}"/></clipPath></defs>'
        f'<rect class="lesson-plot-frame" x="{left}" y="{top}" width="{width}" height="{height}"/>'
        f'<g class="lesson-axes">{"".join(axes)}</g>'
        f'<g clip-path="url(#{uid}-clip)"><polyline class="lesson-curve" points="{path}"/></g>{overlays}'
        f'<g class="lesson-axis-labels">{axis_labels}</g></svg>'
        f'<figcaption id="{uid}-caption">{caption}</figcaption></figure>'
    )


def math_steps_html(block, uid, language):
    _, _, steps_label, hint_label, _ = LESSON_LABELS[language]
    tabs = lesson_tabs(uid, steps_label, [step.label for step in block.steps])
    panels = []
    for i, step in enumerate(block.steps):
        hint = f'<p class="lesson-hint"><strong>{e(hint_label)}</strong> · {e(step.hint)}</p>' if step.hint else ''
        panels.append(
            f'<div class="lesson-panel" id="{uid}-panel-{i}"><h4>{e(step.label)}</h4>'
            f'{p(step.explanation)}{plot_html(block.plot, step, f"{uid}-{i}", language)}{hint}</div>'
        )
    return f'<div data-lesson>{tabs}{"".join(panels)}</div>'


def flashcard_html(block, uid, language):
    labels = INTERACTIVE_LABELS[language]
    toolbar = (
        '<div class="flashcard-toolbar" data-flashcard-toolbar hidden>'
        f'<button type="button" data-flashcard-toggle-all aria-pressed="false"'
        f' data-label-show="{e(labels["show_all_answers"])}"'
        f' data-label-hide="{e(labels["hide_all_answers"])}">'
        f'{e(labels["show_all_answers"])}</button></div>'
    )
    cards = []
    for i, card in enumerate(block.cards):
        hint_btn = ''
        hint_box = ''
        if card.hint:
            hint_btn = (
                f'<button type="button" data-flashcard-hint-btn aria-expanded="false"'
                f' aria-controls="{uid}-hint-{i}"'
                f' data-label-show="{e(labels["show_hint"])}"'
                f' data-label-hide="{e(labels["hide_hint"])}">'
                f'{e(labels["show_hint"])}</button>'
            )
            hint_box = f'<p class="flashcard-hint" id="{uid}-hint-{i}" data-flashcard-hint hidden>{e(card.hint)}</p>'
        ans_btn = (
            f'<button type="button" data-flashcard-answer-btn aria-expanded="false"'
            f' aria-controls="{uid}-ans-{i}"'
            f' data-label-show="{e(labels["show_answer"])}"'
            f' data-label-hide="{e(labels["hide_answer"])}">'
            f'{e(labels["show_answer"])}</button>'
        )
        cards.append(
            f'<div class="flashcard" data-flashcard>'
            f'{p(card.tag, "kicker")}<h4 class="flashcard-q">{e(card.question)}</h4>'
            f'<div class="flashcard-actions">{hint_btn}{ans_btn}</div>'
            f'{hint_box}'
            f'<div class="flashcard-answer" id="{uid}-ans-{i}" data-flashcard-answer hidden>'
            f'{p(card.answer)}{p(card.detail_note, "muted")}</div></div>'
        )
    return f'<div class="flashcard-deck" data-flashcard-deck>{toolbar}{"".join(cards)}</div>'


def quiz_choice_html(block, uid, language):
    labels = INTERACTIVE_LABELS[language]
    tabs = lesson_tabs(uid, labels['quiz_tabs'], [item.label for item in block.items])
    panels = []
    for i, item in enumerate(block.items):
        options = ''.join(
            f'<button type="button" class="quiz-option" data-quiz-option="{opt_i}"'
            f' aria-pressed="false"'
            f'{" data-is-correct=\"true\"" if opt_i == item.answer_index else ""}>'
            f'{e(opt)}</button>'
            for opt_i, opt in enumerate(item.options)
        )
        panels.append(
            f'<div class="lesson-panel quiz-panel" id="{uid}-panel-{i}" data-quiz-item'
            f' data-answer-index="{item.answer_index}"'
            f' data-msg-correct="{e(labels["quiz_correct"])}"'
            f' data-msg-wrong="{e(labels["quiz_wrong"])}">'
            f'<p class="quiz-prompt">{highlight(item.prompt, item.target_highlight, "mark")}</p>'
            f'<div class="quiz-options">{options}</div>'
            f'<div class="quiz-feedback" data-quiz-feedback hidden>'
            f'<p class="quiz-status" data-quiz-status></p>'
            f'<p class="quiz-explanation" data-quiz-explanation hidden>{e(item.explanation)}</p>'
            f'</div></div>'
        )
    return f'<div class="quiz-widget" data-lesson data-quiz>{tabs}{"".join(panels)}</div>'


def step_walkthrough_html(block, uid, language):
    labels = INTERACTIVE_LABELS[language]
    tabs = lesson_tabs(uid, labels['walkthrough_tabs'], [step.label for step in block.steps])
    nav = ''
    if block.mode == 'steps':
        nav = (
            '<div class="walkthrough-nav" data-walkthrough-nav hidden>'
            f'<button type="button" data-walkthrough-prev disabled>{e(labels["prev"])}</button>'
            f'<span class="walkthrough-counter" data-walkthrough-counter>1 / {len(block.steps)}</span>'
            f'<button type="button" data-walkthrough-next>{e(labels["next"])}</button>'
            '</div>'
        )
    panels = []
    for i, step in enumerate(block.steps):
        mini_table = table_html(step.table_headers, step.table_rows, step.label) if step.table_headers and step.table_rows else ''
        panels.append(
            f'<div class="lesson-panel walkthrough-panel" id="{uid}-panel-{i}">'
            f'<h4>{e(step.label)}</h4>'
            f'<div class="walkthrough-formula">{e(step.content)}</div>'
            f'{mini_table}{p(step.explanation, "explanation")}</div>'
        )
    return (
        f'<div class="walkthrough-widget" data-lesson data-walkthrough'
        f' data-walkthrough-mode="{e(block.mode)}">{tabs}{nav}{"".join(panels)}</div>'
    )


def decision_checker_html(block, uid, language):
    labels = INTERACTIVE_LABELS[language]
    opt_labels = {
        (q.id, opt.option_id): opt.label
        for q in block.questions
        for opt in q.options
    }
    questions = []
    for q in block.questions:
        btns = ''.join(
            f'<button type="button" class="checker-option" data-checker-option="{e(opt.option_id)}"'
            f' aria-pressed="false">{e(opt.label)}</button>'
            for opt in q.options
        )
        questions.append(
            f'<div class="checker-question" data-checker-question="{e(q.id)}">'
            f'<p class="checker-prompt">{e(q.prompt)}</p>'
            f'<div class="checker-options">{btns}</div></div>'
        )
    outcomes = []
    for outcome in block.outcomes:
        match_expr = '&'.join(f'{m.question_id}={m.option_id}' for m in outcome.matches)
        summary = ' · '.join(opt_labels.get((m.question_id, m.option_id), m.option_id) for m in outcome.matches)
        outcomes.append(
            f'<div class="checker-outcome tone-{outcome.tone}" data-checker-outcome'
            f' data-match="{e(match_expr)}" hidden>'
            f'<p class="kicker checker-condition-print">{e(labels["checker_condition"])}: {e(summary)}</p>'
            f'<h4>{e(outcome.title)}</h4>{p(outcome.detail)}</div>'
        )
    default = block.default_outcome
    default_html = (
        f'<div class="checker-outcome tone-{default.tone}" data-checker-default hidden>'
        f'<p class="kicker checker-condition-print">{e(labels["checker_default"])}</p>'
        f'<h4>{e(default.title)}</h4>{p(default.detail)}</div>'
    )
    return (
        f'<div class="decision-checker" data-decision-checker>'
        f'<div class="checker-questions">{"".join(questions)}</div>'
        f'<div class="checker-outcomes" data-checker-outcomes>'
        f'<p class="muted checker-pending" data-checker-pending>{e(labels["checker_pending"])}</p>'
        f'{"".join(outcomes)}{default_html}</div></div>'
    )


def code_walkthrough_html(block, uid, language):
    labels = INTERACTIVE_LABELS[language]
    pills = ''.join(
        f'<button type="button" role="tab" id="{uid}-tab-{i}" aria-controls="{uid}-panel-{i}"'
        f' data-cw-step="{i}" aria-selected="{str(i == 0).lower()}" tabindex="{0 if i == 0 else -1}">'
        f'{e(step.label)}</button>'
        for i, step in enumerate(block.steps)
    )
    controls = (
        f'<div class="lesson-controls" data-cw-pills role="tablist" aria-label="{e(labels["walkthrough_tabs"])}" hidden>{pills}</div>'
        '<div class="cw-nav" data-cw-nav hidden>'
        f'<button type="button" data-cw-prev disabled>{e(labels["prev"])}</button>'
        f'<span class="cw-counter" data-cw-counter>1 / {len(block.steps)}</span>'
        f'<button type="button" data-cw-next>{e(labels["next"])}</button>'
        '</div>'
    )
    code_items = ''.join(
        f'<li data-line="{line_no}"><code>{e(line)}</code></li>'
        for line_no, line in enumerate(block.code_lines, 1)
    )
    code_pane = (
        '<div class="cw-code-pane">'
        f'<div class="cw-code-header"><span class="cw-lang">{e(block.code_language)}</span></div>'
        f'<ol class="cw-code" data-cw-code>{code_items}</ol>'
        '</div>'
    )
    panels = []
    for i, step in enumerate(block.steps):
        var_table = ''
        if step.state_rows:
            rows_html = ''.join(
                f'<tr class="{"is-changed" if r.changed else ""}">'
                f'<td><code>{e(r.name)}</code></td><td><code>{e(r.value)}</code></td></tr>'
                for r in step.state_rows
            )
            var_table = (
                f'<table class="cw-vars"><thead><tr><th>{e(labels["cw_var"])}</th>'
                f'<th>{e(labels["cw_val"])}</th></tr></thead><tbody>{rows_html}</tbody></table>'
            )
        mini_table = table_html(step.table_headers, step.table_rows, step.label) if step.table_headers and step.table_rows else ''
        active_csv = ','.join(str(line_no) for line_no in step.active_lines)
        print_badge = (
            f'<span class="cw-active-print">{", ".join(f"L{n}" for n in step.active_lines)}</span>'
            if step.active_lines else ''
        )
        panels.append(
            f'<div class="cw-step-panel" id="{uid}-panel-{i}" data-cw-panel="{i}"'
            f' data-active-lines="{active_csv}" role="tabpanel" aria-labelledby="{uid}-tab-{i}"'
            f'{" hidden" if i > 0 else ""}>'
            f'<h4>{e(step.label)}{print_badge}</h4>{var_table}{mini_table}'
            f'<p class="explanation cw-explanation">{e(step.explanation)}</p></div>'
        )
    return (
        f'<div class="code-walkthrough" data-code-walkthrough>{controls}'
        f'<div class="cw-split">{code_pane}<div class="cw-state-pane">{"".join(panels)}</div></div></div>'
    )


def relation_explorer_html(block, uid, language):
    labels = INTERACTIVE_LABELS[language]
    tabs = lesson_tabs(uid, labels['rel_stages'], [stage.label for stage in block.stages])
    role_badges = {'pk': 'PK', 'fk': 'FK', 'pk_fk': 'PK·FK', 'attr': ''}
    stages_html = []
    for i, stage in enumerate(block.stages):
        ent_names = {ent.id: ent.name for ent in stage.entities}
        entities_html = []
        for ent in stage.entities:
            fields_html = []
            for fld in ent.fields:
                badge = role_badges[fld.role]
                badge_html = f'<span class="rel-badge">{badge}</span>' if badge else ''
                type_html = f'<span class="rel-ftype">{e(fld.data_type)}</span>' if fld.data_type else ''
                if fld.role in ('fk', 'pk_fk') and fld.ref_entity:
                    target_ent_name = ent_names.get(fld.ref_entity, fld.ref_entity)
                    fields_html.append(
                        f'<li class="rel-field role-{fld.role}" data-field-name="{e(fld.name)}">'
                        f'<button type="button" class="rel-fk-btn" data-fk-btn'
                        f' data-ref-entity="{e(fld.ref_entity)}" data-ref-field="{e(fld.ref_field)}"'
                        f' data-src-entity="{e(ent.id)}" data-src-field="{e(fld.name)}"'
                        f' data-src-label="{e(ent.name + "." + fld.name)}"'
                        f' data-dst-label="{e(target_ent_name + "." + fld.ref_field)}"'
                        f' aria-pressed="false">'
                        f'{badge_html}<span class="rel-fname">{e(fld.name)}</span>{type_html}'
                        f'<span class="rel-ref">→ {e(target_ent_name)}.{e(fld.ref_field)}</span></button></li>'
                    )
                else:
                    fields_html.append(
                        f'<li class="rel-field role-{fld.role}" data-field-name="{e(fld.name)}">'
                        f'{badge_html}<span class="rel-fname">{e(fld.name)}</span>{type_html}</li>'
                    )
            entities_html.append(
                f'<div class="rel-entity" data-entity-id="{e(ent.id)}">'
                f'<div class="rel-entity-head"><strong>{e(ent.name)}</strong>{p(ent.badge, "kicker")}</div>'
                f'<ul class="rel-fields">{"".join(fields_html)}</ul></div>'
            )
        links_html = ''
        if stage.relations:
            chips = ''.join(
                f'<span class="rel-link-chip" data-from="{e(link.from_entity)}" data-to="{e(link.to_entity)}">'
                f'{e(ent_names.get(link.from_entity, link.from_entity))} <b>{e(link.cardinality)}</b> '
                f'{e(ent_names.get(link.to_entity, link.to_entity))}'
                f'{f" · {e(link.label)}" if link.label else ""}</span>'
                for link in stage.relations
            )
            links_html = f'<div class="rel-links">{chips}</div>'
        stages_html.append(
            f'<div class="lesson-panel rel-stage" id="{uid}-panel-{i}" data-rel-stage="{e(stage.stage_id)}">'
            f'<h4>{e(stage.label)}</h4>{p(stage.explanation)}'
            f'<p class="rel-link-banner" data-rel-banner data-tpl-fk="{e(labels["rel_fk_banner"])}" hidden aria-live="polite"></p>'
            f'<div class="rel-entities">{"".join(entities_html)}</div>{links_html}</div>'
        )
    return f'<div class="relation-explorer" data-lesson data-relation-explorer>{tabs}{"".join(stages_html)}</div>'


def spot_and_fix_html(block, uid, language):
    labels = INTERACTIVE_LABELS[language]
    tabs = lesson_tabs(uid, labels['spot_tabs'], [case.label for case in block.cases])
    cases_html = []
    for i, case in enumerate(block.cases):
        candidates = ''.join(
            f'<button type="button" class="spot-candidate" data-spot-candidate="{e(cand.id)}"'
            f' data-is-bug="{str(cand.is_bug).lower()}" aria-pressed="false">{e(cand.label)}</button>'
            for cand in case.candidates
        )
        cases_html.append(
            f'<div class="lesson-panel spot-case" id="{uid}-panel-{i}" data-spot-case'
            f' data-msg-correct="{e(labels["quiz_correct"])}" data-msg-wrong="{e(labels["quiz_wrong"])}">'
            f'<p class="spot-prompt">{e(case.prompt)}</p>'
            f'<pre class="spot-snippet domain-{e(case.domain)}"><code>{e(case.snippet)}</code></pre>'
            f'<div class="spot-candidates">{candidates}</div>'
            f'<div class="spot-feedback" data-spot-feedback hidden>'
            f'<p class="spot-status" data-spot-status></p>'
            f'<p class="spot-reason" data-spot-reason hidden>{e(case.error_reason)}</p></div>'
            f'<button type="button" class="spot-diff-toggle" data-spot-diff-toggle aria-expanded="false"'
            f' aria-controls="{uid}-diff-{i}" data-label-show="{e(labels["spot_diff_show"])}"'
            f' data-label-hide="{e(labels["spot_diff_hide"])}">{e(labels["spot_diff_show"])}</button>'
            f'<div class="spot-diff" id="{uid}-diff-{i}" data-spot-diff hidden>'
            f'<div class="diff"><div class="wrong"><small>{e(labels["spot_wrong_label"])}</small>'
            f'<p>{highlight(case.wrong_text, case.error_highlight, "del")}</p></div>'
            f'<span class="diff-arrow" aria-hidden="true">→</span>'
            f'<div class="right"><small>{e(labels["spot_right_label"])}</small>'
            f'<p>{highlight(case.right_text, case.fix_highlight, "mark")}</p></div></div>'
            f'{p(case.error_reason, "explanation")}{p(case.fix_explanation, "explanation")}</div></div>'
        )
    return f'<div class="spot-fix" data-lesson data-spot-fix>{tabs}{"".join(cases_html)}</div>'


_CLOZE_TOKEN_RE = re.compile(r'\{\{([A-Za-z0-9_-]{1,32})\}\}')


def _cloze_blank_html(blank):
    answers_json = json.dumps(blank.accepted_answers, ensure_ascii=False)
    if blank.blank_type == 'bit_toggle':
        bit_count = len(blank.accepted_answers[0])
        cells = ''.join(
            '<span class="bit-cell">'
            + (f'<small class="bit-lbl">{e(blank.bit_labels[k])}</small>' if k < len(blank.bit_labels) else '')
            + f'<button type="button" class="bit-btn" data-bit-toggle data-bit-index="{k}" aria-pressed="false">0</button></span>'
            for k in range(bit_count)
        )
        return (
            f'<span class="cloze-blank cloze-bits" data-cloze-blank="{e(blank.id)}"'
            f' data-blank-type="bit_toggle" data-answers="{e(answers_json)}">'
            f'{cells}<span class="cloze-print-ans">{e(blank.accepted_answers[0])}</span></span>'
        )
    aria_lbl = blank.label or blank.id
    return (
        f'<span class="cloze-blank" data-cloze-blank="{e(blank.id)}" data-blank-type="text"'
        f' data-answers="{e(answers_json)}" data-case-sensitive="{str(blank.case_sensitive).lower()}">'
        f'<input type="text" class="cloze-input" data-cloze-input aria-label="{e(aria_lbl)}" placeholder="____">'
        f'<span class="cloze-print-ans">{e(blank.accepted_answers[0])}</span></span>'
    )


def cloze_practice_html(block, uid, language):
    labels = INTERACTIVE_LABELS[language]
    tabs = lesson_tabs(uid, labels['cloze_tabs'], [item.label for item in block.items])
    items_html = []
    for i, item in enumerate(block.items):
        blank_map = {blk.id: blk for blk in item.blanks}
        used_ids = set()
        parts = []
        pos = 0
        for match in _CLOZE_TOKEN_RE.finditer(item.prompt):
            parts.append(e(item.prompt[pos:match.start()]))
            bid = match.group(1)
            if bid in blank_map:
                used_ids.add(bid)
                parts.append(_cloze_blank_html(blank_map[bid]))
            else:
                parts.append(e(match.group(0)))
            pos = match.end()
        parts.append(e(item.prompt[pos:]))
        extra = [blk for blk in item.blanks if blk.id not in used_ids]
        extra_html = ''
        if extra:
            extra_rows = ''.join(
                f'<div class="cloze-extra-row">{f"<span class=\"cloze-extra-lbl\">{e(blk.label)}:</span> " if blk.label else ""}{_cloze_blank_html(blk)}</div>'
                for blk in extra
            )
            extra_html = f'<div class="cloze-extra-blanks">{extra_rows}</div>'
        bank_html = ''
        if item.word_bank:
            chips = ''.join(f'<button type="button" class="cloze-chip" data-cloze-chip="{e(w)}">{e(w)}</button>' for w in item.word_bank)
            bank_html = f'<div class="cloze-bank" aria-label="{e(labels["cloze_bank_label"])}">{chips}</div>'
        hints = [blk for blk in item.blanks if blk.hint]
        hint_btn = ''
        hint_box = ''
        if hints:
            hint_btn = (
                f'<button type="button" data-cloze-hint-btn aria-expanded="false"'
                f' aria-controls="{uid}-hints-{i}">{e(labels["show_hint"])}</button>'
            )
            hint_items = ''.join(f'<li><strong>{e(blk.label or blk.id)}</strong>: {e(blk.hint)}</li>' for blk in hints)
            hint_box = f'<ul class="cloze-hints" id="{uid}-hints-{i}" data-cloze-hints hidden>{hint_items}</ul>'
        items_html.append(
            f'<div class="lesson-panel cloze-item" id="{uid}-panel-{i}" data-cloze-item>'
            f'{bank_html}<p class="cloze-prompt">{"".join(parts)}</p>{extra_html}'
            f'<div class="cloze-actions">{hint_btn}'
            f'<button type="button" data-cloze-check>{e(labels["cloze_check"])}</button>'
            f'<button type="button" data-cloze-reveal>{e(labels["cloze_reveal"])}</button>'
            f'<button type="button" data-cloze-reset>{e(labels["cloze_reset"])}</button></div>'
            f'{hint_box}'
            f'<div class="cloze-result" data-cloze-result hidden>'
            f'<p class="cloze-score" data-cloze-score data-tpl-score="{e(labels["cloze_score_tpl"])}"></p>'
            f'<p class="cloze-explanation" data-cloze-explanation>{e(item.explanation)}</p></div></div>'
        )
    return f'<div class="cloze-widget" data-lesson data-cloze>{tabs}{"".join(items_html)}</div>'


def _block_categories(b) -> str:
    kind = b.type
    if kind == 'code_walkthrough':
        return 'code practice'
    if kind == 'relation_explorer':
        return 'db_arch practice'
    if kind == 'spot_and_fix':
        cats = ['practice', 'exam_trap']
        if any(c.domain == 'code' for c in b.cases):
            cats.append('code')
        if any(c.domain == 'config' for c in b.cases):
            cats.append('db_arch')
        return ' '.join(cats)
    if kind in ('cloze_practice', 'quiz_choice', 'flashcard_qa'):
        return 'practice exam_trap'
    if kind in ('layered_example', 'math_steps', 'step_walkthrough'):
        return 'practice'
    if kind == 'decision_checker':
        return 'practice meeting exam_trap'
    if kind in ('action_checklist', 'comparison_cards', 'timeline', 'metric_comparison'):
        return 'meeting'
    if kind == 'notice_board':
        return 'meeting exam_trap'
    if kind == 'data_table':
        return 'db_arch meeting'
    if kind in ('visual_diagram', 'flow_chain'):
        return 'db_arch'
    if kind in ('correction_diff', 'rubric_bars', 'rating_list', 'concept_grid', 'step_cards'):
        return 'exam_trap'
    if kind == 'callout_quote':
        if b.variant in ('warning', 'tip'):
            return 'exam_trap'
        if b.variant == 'primary':
            return 'meeting'
    return ''


def block_html(b, sources, uid, language='zh'):
    kind = b.type
    content = ''
    if kind == 'notice_board':
        content = ''.join(f'<div class="notice {"urgent" if x.urgent else ""}">{p(x.badge, "kicker")}<h4>{e(x.title)}</h4>{p(x.detail)}{p(x.deadline_or_meta, "deadline")}</div>' for x in b.items)
    elif kind == 'step_cards':
        content = flow_html(b)
    elif kind == 'flow_chain':
        content = flow_html(b) + p(b.outcome_badge, "outcome")
    elif kind == 'timeline':
        content = '<ol class="timeline">' + ''.join(
            f'<li class="{"milestone" if x.is_milestone else ""}"><strong>{e(x.time_label)}</strong>'
            f'<div><h4>{e(x.title)}</h4>{p(x.desc if x.title != x.desc else "")}</div></li>'
            for x in b.events) + '</ol>'
    elif kind == 'comparison_cards':
        content = f'<div class="cards cols-{b.columns}">' + ''.join(f'<div class="tone-{x.tone}">{p(x.badge, "kicker")}<h4>{e(x.headline)}</h4>{p(x.body)}<ul>' + ''.join(f'<li>{e(v)}</li>' for v in x.bullet_points) + '</ul></div>' for x in b.items) + '</div>'
    elif kind == 'correction_diff':
        for x in b.cases:
            content += f'<div class="correction">{p(x.error_type_badge, "kicker")}<div class="diff"><div class="wrong"><small>{e(x.wrong_label)}</small><p>{highlight(x.wrong_text, x.error_highlight, "del")}</p></div><span class="diff-arrow" aria-hidden="true">→</span><div class="right"><small>{e(x.right_label)}</small><p>{highlight(x.right_text, x.fix_highlight, "mark")}</p></div></div>{p(x.explanation, "explanation")}</div>'
    elif kind == 'rating_list':
        content = p(b.metric_label, 'muted') + ''.join(f'<div class="rating"><div><strong>{e(x.name)}</strong>{p(x.highlight_badge, "kicker")}<span class="dots" aria-label="{x.level} / {b.max_level}">{"● " * x.level}<span class="empty">{"○ " * (b.max_level-x.level)}</span></span></div>{p(x.desc)}{p(x.example, "muted")}</div>' for x in b.items)
    elif kind == 'rubric_bars':
        content = p(b.total_label, 'muted') + ''.join(f'<div class="rubric"><div><strong>{e(x.label)}</strong><b class="weight">{e(x.weight_text)}</b></div><div class="bar" role="meter" aria-label="{e(x.label)}" aria-valuenow="{x.percentage:g}" aria-valuemin="0" aria-valuemax="100"><span style="width:{x.percentage:g}%"></span></div>{p(x.criteria_desc)}</div>' for x in b.items)
    elif kind == 'concept_grid':
        content = f'<div class="cards cols-{b.columns} concepts">' + ''.join(f'<div>{p(x.category_tag, "kicker")}<strong class="symbol">{e(x.symbol_or_term)}</strong>{p(x.phonetic_or_sub, "phonetic")}{p(x.definition)}<div class="examples">' + ' · '.join(e(v) for v in x.examples) + '</div></div>' for x in b.cards) + '</div>'
    elif kind == 'metric_comparison':
        content = metrics_html(b) + p(b.footnote, "muted")
    elif kind == 'data_table':
        content = table_html(b.headers, b.rows, b.title) + p(b.footnote, "muted")
    elif kind == 'callout_quote':
        content = f'<div class="callout {b.variant}">{p(b.headline if b.headline != b.title else "", "key")}{p(b.body)}</div>'
    elif kind == 'visual_diagram':
        if b.diagram_kind == 'hierarchy_tree':
            content = '<div class="tree"><ul>' + tree(b.root_node) + '</ul></div>'
        elif b.diagram_kind == 'quadrant':
            positions = ['top_left', 'top_right', 'bottom_left', 'bottom_right']
            content = '<div class="quadrants">' + ''.join(f'<div><h4>{e(x.title)}</h4><ul>' + ''.join(f'<li>{e(v)}</li>' for v in x.items) + '</ul></div>' for x in sorted(b.quadrants, key=lambda x: positions.index(x.position))) + '</div>'
        else:
            # Re-sanitize even if an object was created by model_construct or modified in memory.
            content = '<div class="safe-svg">' + sanitize_svg(b.svg_markup) + '</div>'
    elif kind == 'layered_example':
        content = layered_html(b, 'lesson-' + uid.replace(':', '-'), language)
    elif kind == 'math_steps':
        content = math_steps_html(b, 'lesson-' + uid.replace(':', '-'), language)
    elif kind == 'flashcard_qa':
        content = flashcard_html(b, 'fc-' + uid.replace(':', '-'), language)
    elif kind == 'quiz_choice':
        content = quiz_choice_html(b, 'quiz-' + uid.replace(':', '-'), language)
    elif kind == 'step_walkthrough':
        content = step_walkthrough_html(b, 'wt-' + uid.replace(':', '-'), language)
    elif kind == 'decision_checker':
        content = decision_checker_html(b, 'dc-' + uid.replace(':', '-'), language)
    elif kind == 'code_walkthrough':
        content = code_walkthrough_html(b, 'cw-' + uid.replace(':', '-'), language)
    elif kind == 'relation_explorer':
        content = relation_explorer_html(b, 'rel-' + uid.replace(':', '-'), language)
    elif kind == 'spot_and_fix':
        content = spot_and_fix_html(b, 'spot-' + uid.replace(':', '-'), language)
    elif kind == 'cloze_practice':
        content = cloze_practice_html(b, 'cloze-' + uid.replace(':', '-'), language)
    elif kind == 'action_checklist':
        labels = INTERACTIVE_LABELS[language]
        owners = list(dict.fromkeys(x.owner.strip() for x in b.items if x.owner.strip()))
        has_unassigned = any(not x.owner.strip() for x in b.items)
        filter_bar = ''
        if owners:
            owner_btns = ''.join(
                f'<button type="button" data-owner-filter="{e(owner)}" aria-pressed="false">{e(owner)}</button>'
                for owner in owners
            )
            unassigned_btn = (
                f'<button type="button" data-owner-filter="__unassigned__" aria-pressed="false">{e(labels["checklist_unassigned"])}</button>'
                if has_unassigned else ''
            )
            filter_bar = (
                f'<div class="checklist-filters" role="group" aria-label="{e(labels["checklist_filter_label"])}">'
                f'<button type="button" data-owner-filter="" aria-pressed="true">{e(labels["checklist_all_owners"])}</button>'
                f'{owner_btns}{unassigned_btn}</div>'
            )
        checked_init = sum(1 for x in b.items if x.checked)
        pct_init = round(checked_init / len(b.items) * 100) if b.items else 0
        init_summary = labels['checklist_progress_tpl'].format(done=checked_init, total=len(b.items), pct=pct_init)
        progress = (
            '<div class="checklist-progress">'
            f'<span class="checklist-summary" data-checklist-summary data-tpl-progress="{e(labels["checklist_progress_tpl"])}">{e(init_summary)}</span>'
            f'<span class="checklist-track"><span class="checklist-bar" data-checklist-bar style="width:{pct_init}%"></span></span>'
            '</div>'
        )
        rows = ''.join(
            f'<li data-owner="{e(x.owner.strip() or "__unassigned__")}"><label><input type="checkbox" data-action="{e(uid + ":" + x.id)}" {"checked" if x.checked else ""}>'
            f'<span><strong>{e(x.task)}</strong>{p(" · ".join(filter(None, (x.owner, x.due))), "muted")}</span></label></li>'
            for x in b.items
        )
        content = f'<div class="checklist-widget" data-checklist-widget>{progress}{filter_bar}<ul class="checklist">{rows}</ul></div>'
    heading = f'<h3>{e(b.title)}</h3>' if b.title else ''
    cats = _block_categories(b)
    return (f'<article class="block block-{kind}" data-block-type="{kind}" data-block-cats="{cats}">'
            f'{heading}{p(b.context, "context")}{content}{p(b.insight, "insight")}</article>')

SCRIPT = Path(__file__).with_name("v2_interactions.js").read_text(encoding="utf-8")


def _chapter_time_label(part, sources):
    if part.time_range:
        return part.time_range, True
    times = (_recording_time(ref, sources) for b in part.blocks for ref in b.source_refs)
    first = min((t for t in times if t is not None), default=None)
    if first is not None:
        total_s = max(0, int(first))
        hours, rem = divmod(total_s, 3600)
        minutes, secs = divmod(rem, 60)
        return (f'{minutes:02d}:{secs:02d}' if hours == 0 else f'{hours:02d}:{minutes:02d}:{secs:02d}'), True
    return f'P{part.part_number:02d}', False


def _toc_time_tag(part, sources):
    label, is_clock = _chapter_time_label(part, sources)
    return f'<time>{e(label)}</time>' if is_clock else f'<span class="toc-part-num">{e(label)}</span>'


def _toc_html(doc, sources, labels):
    has_units = any(part.unit_title for part in doc.parts)
    if has_units:
        groups = []
        current_key = object()
        for i, part in enumerate(doc.parts):
            u_key = (part.unit_index, part.unit_id, part.unit_title)
            if u_key != current_key:
                current_key = u_key
                unit_label = part.unit_title or (f'Unit {part.unit_index}' if part.unit_index is not None else part.unit_id or labels['toc_title'])
                groups.append([unit_label, []])
            groups[-1][1].append((i, part))
        units_html = []
        for u_idx, (unit_label, items) in enumerate(groups):
            lis = ''.join(
                f'<li data-toc-item="chapter-{i}"><a href="#chapter-{i}" data-toc-link="chapter-{i}">'
                f'{_toc_time_tag(part, sources)}'
                f'<span class="toc-title">{e(part.part_title)}</span>'
                f'<span class="toc-check" data-toc-check="chapter-{i}" aria-hidden="true">✓</span></a></li>'
                for i, part in items
            )
            units_html.append(
                f'<div class="toc-unit">'
                f'<button type="button" class="toc-unit-toggle" data-toc-unit-toggle aria-expanded="true"'
                f' aria-controls="toc-unit-{u_idx}">{e(unit_label)}</button>'
                f'<ol class="toc-list" id="toc-unit-{u_idx}">{lis}</ol></div>'
            )
        toc_body = ''.join(units_html)
    else:
        lis = ''.join(
            f'<li data-toc-item="chapter-{i}"><a href="#chapter-{i}" data-toc-link="chapter-{i}">'
            f'{_toc_time_tag(part, sources)}'
            f'<span class="toc-title">{e(part.part_title)}</span>'
            f'<span class="toc-check" data-toc-check="chapter-{i}" aria-hidden="true">✓</span></a></li>'
            for i, part in enumerate(doc.parts)
        )
        toc_body = f'<ol class="toc-list">{lis}</ol>'
    return (
        f'<aside id="report-toc" class="report-toc" role="navigation" aria-label="{e(labels["toc_title"])}" data-report-toc>'
        f'<div class="toc-header"><strong>{e(labels["toc_title"])}</strong>'
        f'<button type="button" class="toc-close-btn" data-toc-close aria-label="{e(labels["toc_close"])}">✕</button></div>'
        f'{toc_body}</aside>'
        '<div class="toc-backdrop" data-toc-backdrop hidden></div>'
    )


def _reading_bar_html(doc, labels):
    cats = [
        ('all', labels['cat_all']),
        ('code', labels['cat_code']),
        ('db_arch', labels['cat_db_arch']),
        ('practice', labels['cat_practice']),
        ('meeting', labels['cat_meeting']),
        ('exam_trap', labels['cat_exam_trap']),
    ]
    pills = ''.join(
        f'<button type="button" class="filter-pill" data-cat-filter="{cat}"'
        f' aria-pressed="{str(cat == "all").lower()}">{e(text)}</button>'
        for cat, text in cats
    )
    total_parts = len(doc.parts)
    init_mastery = labels['mastery_tpl'].format(done=0, total=total_parts)
    return (
        '<div class="reading-bar" data-reading-bar>'
        '<div class="reading-bar-row">'
        f'<button type="button" class="bar-btn" data-toc-toggle aria-expanded="true" aria-controls="report-toc">{e(labels["toc_toggle"])}</button>'
        f'<input type="search" class="reading-search" data-search-input placeholder="{e(labels["search_placeholder"])}" aria-label="{e(labels["search_placeholder"])}">'
        f'<button type="button" class="bar-btn" data-collapse-all data-state="expanded" aria-pressed="false"'
        f' data-label-collapse="{e(labels["collapse_all"])}" data-label-expand="{e(labels["expand_all"])}">{e(labels["collapse_all"])}</button>'
        f'<button type="button" class="bar-btn" data-exam-mode-toggle aria-pressed="false"'
        f' data-label-on="{e(labels["exam_mode_on"])}" data-label-off="{e(labels["exam_mode_off"])}">{e(labels["exam_mode_on"])}</button>'
        '</div>'
        '<div class="reading-bar-row reading-bar-filters">'
        f'<div class="filter-pills" role="group">{pills}</div>'
        f'<span class="filter-count" data-filter-count data-tpl-count="{e(labels["filter_count_tpl"])}" hidden></span>'
        f'<div class="mastery-overview" data-mastery-overview>'
        f'<span class="mastery-text" data-mastery-text data-tpl-mastery="{e(labels["mastery_tpl"])}">{e(init_mastery)}</span>'
        '<span class="mastery-track"><span class="mastery-fill" data-mastery-fill style="width:0%"></span></span>'
        '</div></div></div>'
    )


def section_html(part, sources, index, language):
    labels = INTERACTIVE_LABELS[language]
    # Group the explanation, figure and conclusion in a single reading surface.
    # Old short, adjacent prose blocks no longer each receive a separate card.
    modules = []
    for j, block in enumerate(part.blocks):
        title = block.title if block.title != part.part_title else ''
        body = block_html(block.model_copy(update={'title': title}), sources, f'{index}:{j}', language)
        if modules and (block.type == 'callout_quote' or modules[-1][0] == 'callout_quote'):
            modules[-1][1].append(body)
            if block.type != 'callout_quote':
                modules[-1][0] = block.type
        else:
            modules.append([block.type, [body]])
    content = ''.join('<div class="module">' + ''.join(items) + '</div>' for _, items in modules)
    actions = (
        '<div class="part-actions">'
        f'<button type="button" class="part-btn" data-mastery-toggle="chapter-{index}" aria-pressed="false">{e(labels["chapter_mastered"])}</button>'
        f'<button type="button" class="part-btn" data-chapter-toggle="chapter-{index}" aria-expanded="true"'
        f' aria-controls="chapter-{index}-body" data-label-collapse="{e(labels["chapter_collapse"])}"'
        f' data-label-expand="{e(labels["chapter_expand"])}">{e(labels["chapter_collapse"])}</button>'
        '</div>'
    )
    return (
        f'<section id="chapter-{index}" data-chapter-id="chapter-{index}">'
        f'<div class="part-heading"><span>PART {part.part_number:02d}</span>'
        f'<h2>{e(part.part_title)}</h2>{actions}</div>'
        f'<div class="chapter-body" id="chapter-{index}-body" data-chapter-body>'
        f'{p(part.part_subtitle, "subtitle")}{content}</div></section>'
    )


def render_report(report, transcript):
    doc = report.document
    if not isinstance(doc, SummaryReportV2) or doc.generation_method != 'llm':
        raise ValueError('Expected model-generated V2 report')
    doc = clean_titles(doc)
    sources = {x.id: x for x in transcript}
    css = Path(__file__).with_name('v2.css').read_text(encoding='utf-8')
    labels = INTERACTIVE_LABELS[doc.language]
    hero = doc.meta.hero_callout
    callout = ''
    if hero:
        headline = hero.headline if hero.headline != doc.meta.title else ''
        body = hero.body if hero.body != doc.meta.lead else ''
        if headline or body:
            callout = f'<aside class="hero-callout {hero.style}">{p(headline, "key")}{p(body)}</aside>'
    sections = ''.join(section_html(part, sources, i, doc.language) for i, part in enumerate(doc.parts))
    reading_bar = _reading_bar_html(doc, labels)
    toc_html = _toc_html(doc, sources, labels)
    empty_state = (
        f'<div class="filter-empty" data-filter-empty hidden>'
        f'<p>{e(labels["filter_empty"])}</p>'
        f'<button type="button" data-filter-reset>{e(labels["filter_reset"])}</button></div>'
    )
    digest = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()
    lang = {'zh': 'zh-Hant', 'en': 'en', 'de': 'de'}[doc.language]
    return f'''<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'">
<title>{e(doc.meta.title)}</title><style>{css}</style></head><body data-theme="{doc.theme}"><div class="ebook-shell" data-ebook-shell>{reading_bar}{toc_html}<main data-report-key="{e(report.report_id)}:{report.revision}">
<header>{p(doc.meta.category, 'eyebrow')}<h1>{e(doc.meta.title)}</h1>{p(doc.meta.lead, 'lead')}{callout}{recording_line(doc.parts, sources)}</header>
{empty_state}{sections}</main></div><script>{SCRIPT}</script></body></html>'''
