"""Keep diagnostics in report metadata and out of the reader's copy."""
import re

# Only filter editorial boilerplate. A genuine claim, for example "the study
# found no evidence of a difference", must retain its original meaning.
_DIAGNOSTIC = re.compile(
    r'(?:逐字稿|轉錄|转录|原文|引文|片段|錄音稿|摘錄|摘录).{0,16}'
    r'(?:未能|無法|无法|沒有|没有|冇|缺少|不足|不支持|未提|未有|未提供|找不到|搵唔到|未核實|未經核實)|'
    r'(?:無法|无法|未能|沒有|没有|冇|缺少|找不到|搵唔到|未有).{0,14}(?:逐字稿|可核實|摘錄|原文依據|引文|引用來源)|'
    r'^(?:搵唔到|找不到|未能核實|無法驗證|未經核實|沒有證據|冇證據|證明唔到|找不到證據|搵唔到證據|沒有足夠證據|無法證明)[。！! ]*$|'
    r'^(?:內容格式不完整，請參閱逐字稿|Content / 內容|Incomplete block; see transcript sources)|'
    r'(?:transcript|excerpt|citation).{0,24}(?:does not|missing|unverified|not (?:found|available|provided))|'
    r'(?:no (?:supporting |verified )?|cannot verify.{0,20}|insufficient )'
    r'(?:transcript|excerpts?|citations?|evidence in the transcript)|'
    r'(?:transkript|beleg).{0,20}(?:fehlt|nicht verifizierbar)', re.I)


def reader_text(text):
    """Strip process notes without rewriting content or asserting certainty."""
    if not text or not _DIAGNOSTIC.search(text):
        return text
    pieces = re.split(r'(?<=[。！？!?])|(?<=\. )|\n', text)
    return ' '.join(p.strip() for p in pieces if not _DIAGNOSTIC.search(p)).strip()


def clean_titles(doc):
    """Apply also on render so previously saved summaries benefit without a DB migration."""
    parts = []
    for part in doc.parts:
        blocks = []
        for block in part.blocks:
            if block.type == 'flashcard_qa':
                continue
            fields = {name: reader_text(getattr(block, name))
                      for name in ('title', 'context', 'insight', 'label', 'headline', 'body', 'footnote')
                      if isinstance(getattr(block, name, None), str)}
            if block.type == 'callout_quote' and not (fields['headline'] or fields['body']):
                continue
            blocks.append(block.model_copy(update=fields))
        if not blocks:
            continue
        title = reader_text(part.part_title) or next((b.title for b in blocks if b.title), '')
        parts.append(part.model_copy(update=dict(part_title=title, part_subtitle=reader_text(part.part_subtitle),
                                                blocks=blocks)))
    meta = doc.meta
    title = reader_text(meta.title) or next((p.part_title for p in parts if p.part_title), '')
    hero = meta.hero_callout
    if hero and not all(reader_text(s) == s for s in (hero.label, hero.headline, hero.body)):
        hero = None
    return doc.model_copy(update=dict(parts=parts, meta=meta.model_copy(update=dict(
        title=title or {'zh': '錄音摘要', 'en': 'Recording summary', 'de': 'Zusammenfassung'}[doc.language],
        lead=reader_text(meta.lead), category=reader_text(meta.category), hero_callout=hero,
        tags=[t for t in meta.tags if reader_text(t.label) == t.label and reader_text(t.value) == t.value]))))
