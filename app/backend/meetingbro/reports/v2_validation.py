"""Validate V2 provenance before publishing; format fallback never bypasses evidence."""
from copy import deepcopy
import logging
import re
import xml.etree.ElementTree as ET
from pydantic import ValidationError
from .editorial import clean_titles
from .errors import ReportValidationError, validation_at
from .v2_schema import SummaryReportV2, BLOCK_ADAPTER, LayeredExample, SourceRef, fallback_block
from .vtt import format_clock_label


# Presentation metadata may contain structural indices, not factual quantities.
STRUCTURAL = {'schema_version', 'type', 'columns', 'part_number', 'part_id', 'id', 'position', 'direction',
              'tone', 'variant', 'diagram_kind', 'step_label', 'trend', 'source_refs', 'max_level',
              'level', 'percentage', 'svg_markup', 'error_highlight', 'fix_highlight', 'layer', 'plot',
              'answer_index', 'mode', 'question_id', 'option_id', 'matches',
              'unit_id', 'unit_index', 'time_range', 'code_language', 'active_lines', 'changed',
              'stage_id', 'role', 'ref_entity', 'ref_field', 'cardinality', 'from_entity', 'to_entity',
              'domain', 'is_bug', 'blank_type', 'case_sensitive', 'bit_labels'}

BLOCK_EXEMPT_NUMERAL_FIELDS = {
    'code_walkthrough': {'code_lines', 'state_rows', 'table_headers', 'table_rows'},
    'relation_explorer': {'data_type', 'cardinality', 'fields', 'relations'},
    'spot_and_fix': {'snippet', 'wrong_text', 'right_text', 'candidates'},
    'cloze_practice': {'accepted_answers', 'word_bank', 'blanks'},
}

_BINARY_TRUTH_CELL_RE = re.compile(r'^[01TFtf\s|&^!~¬∧∨→↔()-]+$')


def content_text(value, *, skip_keys=()):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield f'{value:g}'
    elif isinstance(value, list):
        for item in value:
            yield from content_text(item, skip_keys=skip_keys)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key not in STRUCTURAL and key not in skip_keys and (
                    key != 'layers' or not all(isinstance(layer, str) for layer in item)):
                yield from content_text(item, skip_keys=skip_keys)


def _block_content_claims(block):
    skip = BLOCK_EXEMPT_NUMERAL_FIELDS.get(block.type, ())
    data = block.model_dump()
    if block.type == 'step_walkthrough':
        for step in data.get('steps', []):
            if isinstance(step, dict) and isinstance(step.get('table_rows'), list):
                step['table_rows'] = [
                    [
                        cell for cell in row
                        if not (isinstance(cell, str) and _BINARY_TRUTH_CELL_RE.fullmatch(cell.strip()))
                    ]
                    for row in step['table_rows']
                    if isinstance(row, list)
                ]
    return content_text(data, skip_keys=skip)


_QUOTE_PUNCT = str.maketrans('，。！？；：（）', ',.!?;:()')


def source_excerpt(quote, source):
    """Return the actual source substring, allowing typographic variants only."""
    if quote in source:
        return quote
    # One character maps to one character. Whitespace runs may change length,
    # so use the regex match span to recover the original for display/export.
    words = quote.translate(_QUOTE_PUNCT).split()
    if not words:
        return None
    pattern = r'\s+'.join(map(re.escape, words))
    match = re.search(pattern, source.translate(_QUOTE_PUNCT))
    return source[match.start():match.end()] if match else None


_SUPERSCRIPTS = str.maketrans({'²': '^2', '³': '^3', '⁴': '^4', '⁵': '^5', '−': '-'})


def _ground_polynomial(block, evidence):
    def normalize(value):
        value = value.translate(_SUPERSCRIPTS).casefold()
        value = re.sub(r'(?<![a-z])x\s*(?:squared|平方)', 'x^2', value)
        value = re.sub(r'(?<![a-z])x\s*(?:cubed|立方)', 'x^3', value)
        value = re.sub(r'(?<=\d)\s*(?:[·×*]\s*)?(?=x)', '', value)
        return re.sub(r'\s*([+\-^])\s*', r'\1', value).strip()

    equation = normalize(block.plot.equation().partition('=')[2])
    # Require the full expression, with operators preserved. Do not match a
    # term of a different polynomial, the tail of a coefficient, or an exponent.
    postfix = r'(?![a-z0-9_^/%]|\.\d|[+*-][a-z0-9(])'
    prefix = r'(?<![a-z0-9_.^/+*-])'
    if not any(re.search(prefix + re.escape(equation) + postfix, normalize(text)) for text in evidence):
        raise ReportValidationError('Polynomial is absent from transcripts', code='unsupported_report_claim')


_CANTONESE_TO_WRITTEN = str.maketrans({
    '嘅': '的', '係': '是', '喺': '在', '唔': '不', '佢': '他', '哋': '們',
    '啲': '些', '咗': '了', '緊': '著', '冇': '沒', '嚟': '來', '畀': '給',
})
_STRIP_PUNCT_RE = re.compile(r'[\s，。！？；：、（）「」『』“”‘’"\'.,!?;:()\-—]+')


def _layered_excerpt_matches(sentence: str, quote: str) -> bool:
    if source_excerpt(sentence, quote) is not None:
        return True
    norm_sentence = _STRIP_PUNCT_RE.sub('', sentence.translate(_CANTONESE_TO_WRITTEN)).casefold()
    norm_quote = _STRIP_PUNCT_RE.sub('', quote.translate(_CANTONESE_TO_WRITTEN)).casefold()
    return bool(norm_sentence) and norm_sentence in norm_quote


def is_practice_type(block_type):
    if not isinstance(block_type, str):
        return False
    lowered = block_type.casefold()
    if lowered in {'flashcard_qa', 'quiz_choice', 'cloze_practice', 'spot_and_fix', 'code_walkthrough', 'relation_explorer'}:
        return False
    return any(name in lowered for name in ('exercise', 'practice', 'recall_prompt'))


def _combine_layered_examples(blocks):
    combined = []
    for block in blocks:
        previous = combined[-1] if combined else None
        if not (isinstance(previous, LayeredExample) and isinstance(block, LayeredExample)
                and previous.layers == block.layers
                and len(previous.examples) + len(block.examples) <= 8):
            combined.append(block)
            continue
        refs = {(ref.segment_id, ref.timestamp_label, ref.quote, ref.quote_mismatch): ref
                for ref in [*previous.source_refs, *block.source_refs]}
        if len(refs) > 64:
            combined.append(block)
            continue
        titles = dict.fromkeys(title for title in (previous.title, block.title) if title)
        combined[-1] = previous.model_copy(update={
            'title': ' · '.join(titles),
            'examples': [*previous.examples, *block.examples],
            'source_refs': list(refs.values()),
        })
    return combined


def validate_v2(payload, chunk, metadata, language, validate_text, *, strict_sources=False,
                preserve_meeting_layout=False):
    raw = deepcopy(payload)
    for field in ('generation_method', 'language', 'summary_kind', 'coverage', 'missing_parts', 'warnings'):
        raw.pop(field, None)
    repairs = 0
    invalid_layout = False
    if not isinstance(raw.get('parts'), list):
        raise ValueError('Expected report parts')
    for part in raw['parts']:
        if not isinstance(part, dict) or not isinstance(part.get('blocks'), list):
            raise ValueError('Expected chapter with blocks')
        part['blocks'] = [b for b in part['blocks']
                          if not isinstance(b, dict) or not is_practice_type(b.get('type'))]
        formatted = []
        for block in part['blocks']:
            kind = block.get('type') if isinstance(block, dict) else None
            if preserve_meeting_layout and kind == 'comparison_cards' and isinstance(block.get('items'), list):
                # Column count is a presentation choice. Do not turn valid option data into prose.
                block.setdefault('columns', 2 if len(block['items']) < 3 else 3)
                if block['columns'] not in (2, 3):
                    block['columns'] = 2 if len(block['items']) < 3 else 3
            try:
                BLOCK_ADAPTER.validate_python(block)
            except ValidationError:
                if preserve_meeting_layout and kind in ('comparison_cards', 'data_table', 'timeline', 'metric_comparison'):
                    invalid_layout = True
                    continue
                block = fallback_block(block)
                repairs += 1
            formatted.append(block)
        part['blocks'] = formatted
    if strict_sources:
        raw['parts'] = [part for part in raw['parts'] if part['blocks']]
        if not raw['parts']:
            raise ReportValidationError('No summary content', code='invalid_report_structure', location='parts')
    doc = SummaryReportV2.model_validate(raw)
    doc.language = language
    sources = {}
    for key, text in chunk:
        sources[key] = sources.get(key, '') + ' ' + text
    all_ids = list(sources)
    omitted = []
    invalid_sources = []
    retained_parts = []
    for part_index, part in enumerate(doc.parts):
        kept = []
        for block_index, block in enumerate(part.blocks):
            path = f'parts.{part_index}.blocks.{block_index}'
            with validation_at(path):
                if strict_sources and (not block.source_refs or any(
                        ref.segment_id not in sources or not ref.quote.strip()
                        or len(ref.quote) > 96 or source_excerpt(ref.quote, sources[ref.segment_id]) is None
                        for ref in block.source_refs)):
                    invalid_sources.append(path)
                    continue
                if not block.source_refs and len(all_ids) <= 64:
                    block.source_refs = [SourceRef(segment_id=key) for key in all_ids]
                ids = [ref.segment_id for ref in block.source_refs] or all_ids
                if any(key not in sources for key in ids):
                    raise ReportValidationError('Unknown transcript source', code='invalid_report_sources')
                for ref_index, ref in enumerate(block.source_refs):
                    ref.quote_mismatch = False  # Only the local matcher sets this status.
                    if ref.quote:
                        excerpt = source_excerpt(ref.quote, sources[ref.segment_id])
                        if excerpt is None:
                            other = any(source_excerpt(ref.quote, text) is not None
                                        for key, text in sources.items() if key != ref.segment_id)
                            logging.getLogger(__name__).warning(
                                'Evidence mismatch at %s.source_refs.%d.quote match_in_other_segment=%s',
                                path, ref_index, other)
                            ref.quote_mismatch = True
                        ref.quote = excerpt or ''
                    else:
                        ref.quote = sources[ref.segment_id].strip()
                    segment = metadata[ref.segment_id]
                    is_subtitle = bool(segment.source_filename and segment.source_filename.lower().endswith(('.vtt', '.srt')))
                    has_clock = 0 <= segment.start_time < segment.end_time
                    ref.timestamp_label = (
                        format_clock_label(segment.start_time)
                        if ((is_subtitle and has_clock) or not segment.source_filename)
                        else segment.source_filename
                    )
                cited_text = sources
                if strict_sources:
                    cited_text = {}
                    for ref in block.source_refs:
                        cited_text[ref.segment_id] = cited_text.get(ref.segment_id, '') + ' ' + ref.quote
                try:
                    # An unsupported number in optional commentary should not erase
                    # the independently verified table, plot or timeline below it.
                    for field in ('context', 'insight'):
                        if not getattr(block, field):
                            continue
                        try:
                            validate_text(getattr(block, field), ids, cited_text)
                        except ReportValidationError as exc:
                            if exc.code != 'unsupported_report_claim':
                                raise
                            setattr(block, field, '')
                            omitted.append(f'{path}.{field}')
                    # Validate fields separately: joining adjacent labels can create a new spoken number.
                    for claim in _block_content_claims(block):
                        validate_text(claim, ids, cited_text)
                    if block.type == 'layered_example':
                        for example in block.examples:
                            sentence = ''.join(word.text for word in example.words)
                            if not any(_layered_excerpt_matches(sentence, ref.quote) for ref in block.source_refs):
                                raise ReportValidationError('Layered example is absent from its excerpts',
                                                            code='unsupported_report_claim')
                    if block.type == 'math_steps':
                        _ground_polynomial(block, [ref.quote for ref in block.source_refs])
                    if block.type == 'visual_diagram' and block.diagram_kind == 'inline_svg':
                        validate_text(' '.join(ET.fromstring(block.svg_markup).itertext()), ids, cited_text)
                    if block.type == 'rubric_bars':
                        for item in block.items:
                            validate_text(f'{item.percentage:g}%', ids, cited_text)
                    if block.type == 'rating_list':
                        validate_text(str(block.max_level), ids, cited_text)
                        for item in block.items:
                            validate_text(str(item.level), ids, cited_text)
                except ReportValidationError as exc:
                    if exc.code != 'unsupported_report_claim':
                        raise
                    omitted.append(path)
                    continue
                kept.append(block)
        if kept:
            part.blocks = kept
            retained_parts.append(part)
    if not retained_parts:
        if invalid_sources:
            raise ReportValidationError('No verified transcript excerpts', code='invalid_report_evidence',
                                        location=invalid_sources[0])
        raise ReportValidationError('No verified report blocks', code='unsupported_report_claim',
                                    location=next(iter(omitted), 'parts'))
    doc.parts = retained_parts
    generic_title = {'zh': '錄音摘要', 'en': 'Recording summary', 'de': 'Zusammenfassung'}[language]

    def supported(value, ids, path):
        try:
            validate_text(value, ids, sources)
        except ReportValidationError as exc:
            if exc.code != 'unsupported_report_claim':
                raise
            omitted.append(path)
            return False
        return True

    for part in retained_parts:
        ids = list(dict.fromkeys(ref.segment_id for b in part.blocks for ref in b.source_refs)) or all_ids
        if not supported(part.part_title, ids, 'part_title'):
            part.part_title = next((b.title for b in part.blocks if b.title), generic_title)
        if not supported(part.part_subtitle, ids, 'part_subtitle'):
            part.part_subtitle = ''
        part.blocks = _combine_layered_examples(part.blocks)
    meta = doc.meta
    for field in ('category', 'lead', 'title', 'icon'):
        if (field == 'title' and not meta.title.strip()) or not supported(getattr(meta, field), all_ids, 'meta.' + field):
            setattr(meta, field, generic_title if field == 'title' else '')
    meta.tags = [tag for tag in meta.tags if all(supported(v, all_ids, 'meta.tags') for v in (tag.label, tag.value))]
    if meta.hero_callout and not all(supported(v, all_ids, 'meta.hero_callout') for v in content_text(meta.hero_callout.model_dump())):
        meta.hero_callout = None
    if strict_sources and (invalid_layout or invalid_sources or any('.blocks.' in path for path in omitted)):
        doc.coverage = 'partial'
    if invalid_layout:
        doc.warnings.append({
            'zh': '部分會議比較或時間線未能核對格式。',
            'en': 'Some meeting comparison or timeline data could not be verified.',
            'de': 'Einige Vergleichs- oder Zeitachsendaten konnten nicht geprüft werden.',
        }[language])
    if invalid_sources:
        doc.warnings.append({'zh': '已略去未能與逐字稿核對來源的內容。',
                             'en': 'Content without verified transcript excerpts was omitted.',
                             'de': 'Inhalte ohne verifizierte Transkriptauszüge wurden ausgelassen.'}[language])
    if omitted:
        logging.getLogger(__name__).warning('Omitted unsupported quantities at %s', ', '.join(omitted))
        doc.warnings.append({'zh': '已略去含未核實數值的區塊或標題文字，可展開來源核對其餘內容。',
                             'en': 'Content with unsupported quantities was omitted. See transcript sources.',
                             'de': 'Inhalte mit unbelegten Zahlen wurden ausgelassen.'}[language])
    if repairs:
        doc.warnings.append({'zh': '部分視覺區塊格式不完整，已保留文字及來源。',
                             'en': 'Some visual blocks were displayed as sourced text because their format was incomplete.',
                             'de': 'Einige unvollständige visuelle Blöcke werden als Text mit Quellen angezeigt.'}[language])
    result = clean_titles(doc)
    if not result.parts:
        raise ReportValidationError('No summary content', code='invalid_report_structure', location='parts')
    return result


def completed_blocks_prefix(text):
    """Recover only whole blocks preceding a cut, for the ordered V2 wire format."""
    import json
    data = (text or '').strip()
    if data.startswith('```'):
        data = data.partition('\n')[2].lstrip()
    if not data.startswith('{'):
        return None
    stack = []
    quoted = escaped = False
    last = None
    for offset, ch in enumerate(data):
        if quoted:
            if escaped:
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch in '[{':
            stack.append(ch)
        elif ch in ']}':
            if not stack or stack.pop() != {'}': '{', ']': '['}[ch]:
                return None
            if ch == '}' and stack == ['{', '[', '{', '[']:
                last = offset + 1
    if last is None:
        return None
    try:
        payload = json.loads(data[:last] + ']}]}')
    except ValueError:
        return None
    # The closure above must terminate a block, never an unrelated nested array.
    if (payload.get('schema_version') != '2.0' or list(payload)[-1] != 'parts'
            or not isinstance(payload['parts'], list) or not payload['parts']
            or not isinstance(payload['parts'][-1], dict) or list(payload['parts'][-1])[-1:] != ['blocks']):
        return None
    return payload
