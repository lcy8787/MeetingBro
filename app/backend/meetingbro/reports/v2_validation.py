"""Validate V2 provenance before publishing; format fallback never bypasses evidence."""
from copy import deepcopy
import logging
import re
import xml.etree.ElementTree as ET
from pydantic import ValidationError
from .errors import ReportValidationError, validation_at
from .v2_schema import SummaryReportV2, BLOCK_ADAPTER, SourceRef, fallback_block


# Presentation metadata may contain structural indices, not factual quantities.
STRUCTURAL = {'schema_version', 'type', 'columns', 'part_number', 'part_id', 'id', 'position', 'direction',
              'tone', 'variant', 'diagram_kind', 'step_label', 'trend', 'source_refs', 'max_level',
              'level', 'percentage', 'svg_markup', 'error_highlight', 'fix_highlight'}


def content_text(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield f'{value:g}'
    elif isinstance(value, list):
        for item in value:
            yield from content_text(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key not in STRUCTURAL:
                yield from content_text(item)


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


def validate_v2(payload, chunk, metadata, language, validate_text):
    raw = deepcopy(payload)
    for field in ('generation_method', 'language', 'coverage', 'missing_parts', 'warnings'):
        raw.pop(field, None)
    repairs = 0
    if not isinstance(raw.get('parts'), list):
        raise ValueError('Expected report parts')
    for part in raw['parts']:
        if not isinstance(part, dict) or not isinstance(part.get('blocks'), list):
            raise ValueError('Expected chapter with blocks')
        for index, block in enumerate(part['blocks']):
            try:
                BLOCK_ADAPTER.validate_python(block)
            except ValidationError:
                part['blocks'][index] = fallback_block(block)
                repairs += 1
    doc = SummaryReportV2.model_validate(raw)
    doc.language = language
    sources = {}
    for key, text in chunk:
        sources[key] = sources.get(key, '') + ' ' + text
    all_ids = list(sources)
    omitted = []
    retained_parts = []
    for part_index, part in enumerate(doc.parts):
        kept = []
        for block_index, block in enumerate(part.blocks):
            path = f'parts.{part_index}.blocks.{block_index}'
            with validation_at(path):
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
                    ref.timestamp_label = segment.source_filename or f'{int(segment.start_time // 60):02d}:{int(segment.start_time % 60):02d}'
                try:
                    # Validate fields separately: joining adjacent labels can create a new spoken number.
                    for claim in content_text(block.model_dump()):
                        validate_text(claim, ids, sources)
                    if block.type == 'visual_diagram' and block.diagram_kind == 'inline_svg':
                        validate_text(' '.join(ET.fromstring(block.svg_markup).itertext()), ids, sources)
                    if block.type == 'rubric_bars':
                        for item in block.items:
                            validate_text(f'{item.percentage:g}%', ids, sources)
                    if block.type == 'rating_list':
                        validate_text(str(block.max_level), ids, sources)
                        for item in block.items:
                            validate_text(str(item.level), ids, sources)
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
        raise ReportValidationError('No verified report blocks', code='unsupported_report_claim', location=omitted[0])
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
    meta = doc.meta
    for field in ('category', 'lead', 'title', 'icon'):
        if not supported(getattr(meta, field), all_ids, 'meta.' + field):
            setattr(meta, field, generic_title if field == 'title' else '')
    meta.tags = [tag for tag in meta.tags if all(supported(v, all_ids, 'meta.tags') for v in (tag.label, tag.value))]
    if meta.hero_callout and not all(supported(v, all_ids, 'meta.hero_callout') for v in content_text(meta.hero_callout.model_dump())):
        meta.hero_callout = None
    if omitted:
        logging.getLogger(__name__).warning('Omitted unsupported quantities at %s', ', '.join(omitted))
        doc.warnings.append({'zh': '已略去含未核實數值的區塊或標題文字，可展開來源核對其餘內容。',
                             'en': 'Content with unsupported quantities was omitted. See transcript sources.',
                             'de': 'Inhalte mit unbelegten Zahlen wurden ausgelassen.'}[language])
    if repairs:
        doc.warnings.append({'zh': '部分視覺區塊格式不完整，已保留文字及來源。',
                             'en': 'Some visual blocks were displayed as sourced text because their format was incomplete.',
                             'de': 'Einige unvollständige visuelle Blöcke werden als Text mit Quellen angezeigt.'}[language])
    return doc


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
