"""Versioned, finite report vocabulary. No model-authored HTML or CSS is executed."""
from __future__ import annotations

from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator
from .svg import sanitize_svg


class Data(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class SourceRef(Data):
    segment_id: str = Field(min_length=1, max_length=200)
    timestamp_label: str = ''
    quote: str = ''
    quote_mismatch: bool = False


class Block(Data):
    title: str = ''
    context: str = ''
    insight: str = ''
    source_refs: list[SourceRef] = Field(default_factory=list, max_length=64)


    def citation_note(self, language):
        stamps = list(dict.fromkeys(ref.timestamp_label for ref in self.source_refs if ref.quote_mismatch))
        if not stamps:
            return ''
        label = {'zh': '引文與此時段的逐字稿未能對上', 'en': 'Quote could not be matched to this transcript interval',
                 'de': 'Zitat in diesem Transkriptabschnitt nicht bestätigt'}[language]
        return label + ' · ' + ', '.join(stamps)


class NoticeItem(Data):
    badge: str
    title: str
    detail: str
    deadline_or_meta: str = ''
    urgent: bool = False


class NoticeBoard(Block):
    type: Literal['notice_board']
    items: list[NoticeItem] = Field(min_length=1, max_length=20)


class Step(Data):
    step_label: str
    title: str
    desc: str


class StepCards(Block):
    type: Literal['step_cards']
    steps: list[Step] = Field(min_length=2, max_length=4)


class FlowNode(Data):
    title: str
    subtitle: str = ''


class FlowChain(Block):
    type: Literal['flow_chain']
    direction: Literal['horizontal', 'vertical']
    nodes: list[FlowNode] = Field(min_length=2, max_length=12)
    outcome_badge: str = ''


class Event(Data):
    time_label: str
    title: str
    desc: str
    is_milestone: bool = False


class Timeline(Block):
    type: Literal['timeline']
    events: list[Event] = Field(min_length=1, max_length=20)


class ComparisonItem(Data):
    badge: str
    headline: str
    body: str
    tone: Literal['neutral', 'positive', 'negative', 'highlight'] = 'neutral'
    bullet_points: list[str] = Field(default_factory=list, max_length=12)


class ComparisonCards(Block):
    type: Literal['comparison_cards']
    columns: Literal[2, 3]
    items: list[ComparisonItem] = Field(min_length=2, max_length=12)


class Correction(Data):
    error_type_badge: str
    wrong_label: str = '❌ 原句'
    wrong_text: str
    error_highlight: str = ''
    right_label: str = '✅ 修改'
    right_text: str
    fix_highlight: str = ''
    explanation: str


class CorrectionDiff(Block):
    type: Literal['correction_diff']
    cases: list[Correction] = Field(min_length=1, max_length=12)


class Rating(Data):
    name: str
    level: int = Field(ge=0, le=5)
    highlight_badge: str = ''
    desc: str
    example: str = ''


class RatingList(Block):
    type: Literal['rating_list']
    metric_label: str
    max_level: Literal[3, 5]
    items: list[Rating] = Field(min_length=1, max_length=20)

    @model_validator(mode='after')
    def levels(self):
        if any(item.level > self.max_level for item in self.items):
            raise ValueError('Rating exceeds scale')
        return self


class Rubric(Data):
    label: str
    weight_text: str
    percentage: float = Field(ge=0, le=100, allow_inf_nan=False)
    criteria_desc: str


class RubricBars(Block):
    type: Literal['rubric_bars']
    total_label: str = ''
    items: list[Rubric] = Field(min_length=1, max_length=20)


class Concept(Data):
    symbol_or_term: str
    phonetic_or_sub: str = ''
    category_tag: str = ''
    definition: str
    examples: list[str] = Field(default_factory=list, max_length=12)


class ConceptGrid(Block):
    type: Literal['concept_grid']
    columns: Literal[2, 3, 4]
    cards: list[Concept] = Field(min_length=1, max_length=32)


class Metric(Data):
    label: str
    value_text: str
    sub_comparison: str = ''
    delta_badge: str = ''
    trend: Literal['up', 'down', 'flat'] = 'flat'


class MetricComparison(Block):
    type: Literal['metric_comparison']
    metrics: list[Metric] = Field(min_length=1, max_length=12)
    footnote: str = ''


class DataTable(Block):
    type: Literal['data_table']
    headers: list[str] = Field(min_length=1, max_length=12)
    rows: list[list[str]] = Field(min_length=1, max_length=32)
    footnote: str = ''

    @model_validator(mode='after')
    def width(self):
        if any(len(row) != len(self.headers) for row in self.rows):
            raise ValueError('Table row width must match headings')
        return self


class CalloutQuote(Block):
    type: Literal['callout_quote']
    label: str
    headline: str
    body: str
    variant: Literal['primary', 'warning', 'tip', 'neutral']


class Flashcard(Data):
    tag: str = ''
    question: str
    hint: str = ''
    answer: str
    detail_note: str = ''


class FlashcardQA(Block):
    type: Literal['flashcard_qa']
    cards: list[Flashcard] = Field(min_length=1, max_length=24)


class Leaf(Data):
    label: str
    note: str = ''


class Branch(Leaf):
    children: list[Leaf] = Field(default_factory=list, max_length=12)


class Root(Data):
    label: str
    children: list[Branch] = Field(default_factory=list, max_length=12)


class Quadrant(Data):
    position: Literal['top_left', 'top_right', 'bottom_left', 'bottom_right']
    title: str
    items: list[str] = Field(max_length=12)


class VisualDiagram(Block):
    type: Literal['visual_diagram']
    diagram_kind: Literal['hierarchy_tree', 'quadrant', 'inline_svg']
    root_node: Root | None = None
    quadrants: list[Quadrant] = Field(default_factory=list, max_length=4)
    svg_markup: str = Field(default='', max_length=24000)

    @model_validator(mode='after')
    def diagram(self):
        if self.diagram_kind == 'hierarchy_tree':
            if self.root_node is None or self.quadrants or self.svg_markup:
                raise ValueError('Hierarchy needs only a root')
        elif self.diagram_kind == 'quadrant':
            if len({q.position for q in self.quadrants}) != 4 or self.root_node or self.svg_markup:
                raise ValueError('Quadrant needs four unique positions')
        else:
            if self.root_node or self.quadrants:
                raise ValueError('SVG cannot contain another diagram payload')
            self.svg_markup = sanitize_svg(self.svg_markup)
            if not self.svg_markup:
                raise ValueError('No safe SVG content')
        return self


class Action(Data):
    id: str = Field(min_length=1, max_length=200)
    task: str
    owner: str = ''
    due: str = ''
    checked: bool = False


class ActionChecklist(Block):
    type: Literal['action_checklist']
    items: list[Action] = Field(min_length=1, max_length=32)

    @model_validator(mode='after')
    def identifiers(self):
        if len({item.id for item in self.items}) != len(self.items):
            raise ValueError('Duplicate action id')
        return self


LayerId = Annotated[str, Field(pattern=r'^[A-Za-z0-9_-]{1,32}$')]
LessonLabel = Annotated[str, Field(min_length=1, max_length=120)]
LessonText = Annotated[str, Field(min_length=1, max_length=2400)]


class ExampleLayer(Data):
    id: LayerId
    label: LessonLabel


class ExampleWord(Data):
    text: str = Field(min_length=1, max_length=160)
    layers: list[LayerId] = Field(max_length=6)


class ExampleAnnotation(Data):
    layer: LayerId
    text: LessonText


class LayeredSentence(Data):
    label: LessonLabel
    words: list[ExampleWord] = Field(min_length=1, max_length=120)
    annotations: list[ExampleAnnotation] = Field(default_factory=list, max_length=6)


class LayeredExample(Block):
    type: Literal['layered_example']
    layers: list[ExampleLayer] = Field(min_length=1, max_length=6)
    examples: list[LayeredSentence] = Field(min_length=1, max_length=8)

    @model_validator(mode='after')
    def layer_references(self):
        declared = {layer.id for layer in self.layers}
        if len(declared) != len(self.layers):
            raise ValueError('Duplicate example layer id')
        for example in self.examples:
            if any(set(word.layers) - declared for word in example.words):
                raise ValueError('Example words must use declared layers')
            if not any(self.layers[0].id in word.layers and any(char.isalnum() for char in word.text)
                       for word in example.words):
                raise ValueError('Each example must reveal text in the first layer')
            annotations = {annotation.layer for annotation in example.annotations}
            if annotations - declared or len(annotations) != len(example.annotations):
                raise ValueError('Example annotations must use distinct declared layers')
        return self

    def first_layer_index(self, word: ExampleWord) -> int | None:
        return next((i for i, layer in enumerate(self.layers) if layer.id in word.layers), None)

    def revealed_words(self, example: LayeredSentence, layer_index: int) -> str:
        return ' · '.join(word.text.strip() for word in example.words
                          if word.text.strip() and (
                              (first := self.first_layer_index(word)) is not None and first <= layer_index))


PlotNumber = Annotated[float, Field(ge=-1000, le=1000, allow_inf_nan=False)]


class PolynomialPlot(Data):
    # Coefficients ascend from the constant term.
    coefficients: list[PlotNumber] = Field(min_length=1, max_length=6)
    x_min: PlotNumber
    x_max: PlotNumber
    y_min: PlotNumber
    y_max: PlotNumber

    @model_validator(mode='after')
    def viewport(self):
        if self.x_max - self.x_min < 1e-6 or self.y_max - self.y_min < 1e-6:
            raise ValueError('Plot bounds must be ordered and at least 0.000001 apart')
        return self

    def value(self, x):
        result = 0.0
        for coefficient in reversed(self.coefficients):
            result = result * x + coefficient
        return result

    def slope(self, x):
        result = 0.0
        for power in reversed(range(1, len(self.coefficients))):
            result = result * x + power * self.coefficients[power]
        return result

    def equation(self):
        terms = []
        for power, coefficient in reversed(list(enumerate(self.coefficients))):
            if coefficient == 0:
                continue
            term = '' if power and abs(coefficient) == 1 else format(abs(coefficient), '.15g')
            if power:
                term += 'x' + ('²³⁴⁵'[power - 2] if power > 1 else '')
            if coefficient < 0:
                terms.append((' − ' if terms else '−') + term)
            else:
                terms.append((' + ' if terms else '') + term)
        return 'y = ' + (''.join(terms) or '0')


class MathMarker(Data):
    x: PlotNumber
    label: LessonLabel


class MathStep(Data):
    label: LessonLabel
    explanation: LessonText
    hint: str = Field(default='', max_length=2400)
    marker: MathMarker | None = None
    tangent: bool = False


class MathSteps(Block):
    type: Literal['math_steps']
    plot: PolynomialPlot
    steps: list[MathStep] = Field(min_length=1, max_length=8)

    @model_validator(mode='after')
    def markers(self):
        for step in self.steps:
            marker = step.marker
            if marker is None:
                if step.tangent:
                    raise ValueError('Plot tangent requires a marker')
                continue
            if not (self.plot.x_min <= marker.x <= self.plot.x_max and
                    self.plot.y_min <= self.plot.value(marker.x) <= self.plot.y_max):
                raise ValueError('Plot marker must be inside the viewport')
        return self


VisualBlock = Annotated[NoticeBoard | StepCards | FlowChain | Timeline | ComparisonCards | CorrectionDiff |
    RatingList | RubricBars | ConceptGrid | MetricComparison | DataTable | CalloutQuote | FlashcardQA |
    VisualDiagram | ActionChecklist | LayeredExample | MathSteps, Field(discriminator='type')]
BLOCK_ADAPTER = TypeAdapter(VisualBlock)


def fallback_block(raw) -> dict:
    """Salvage text, never raw markup, numbers used as layout, or broken SVG code."""
    excluded = {'type', 'source_refs', 'svg_markup', 'id', 'position', 'direction', 'tone', 'variant',
                'diagram_kind', 'step_label', 'trend'}
    def strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            for item in value:
                yield from strings(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key not in excluded:
                    yield from strings(item)
    text = '\n'.join(dict.fromkeys(strings(raw)))[:16000]
    if not text.strip():
        text = '內容格式不完整，請參閱逐字稿。 / Incomplete block; see transcript sources.'
    refs = raw.get('source_refs', []) if isinstance(raw, dict) else []
    # Invalid references are not silently discarded and rebound to other sources.
    return dict(type='callout_quote', title='', label='Content / 內容', headline='', body=text,
                variant='neutral', source_refs=refs)


class Part(Data):
    part_id: str = Field(min_length=1, max_length=200)
    part_number: int = Field(ge=1)
    part_title: str
    part_subtitle: str = ''
    blocks: list[VisualBlock] = Field(min_length=1, max_length=32)

    @model_validator(mode='before')
    @classmethod
    def repair_blocks(cls, raw):
        if not isinstance(raw, dict) or not isinstance(raw.get('blocks'), list):
            return raw
        blocks = []
        for block in raw['blocks']:
            try:
                blocks.append(BLOCK_ADAPTER.validate_python(block))
            except ValidationError:
                blocks.append(BLOCK_ADAPTER.validate_python(fallback_block(block)))
        return {**raw, 'blocks': blocks}


class Tag(Data):
    label: str
    value: str


class HeroCallout(Data):
    style: Literal['conclusion', 'notice_deadline', 'key_takeaway']
    label: str
    headline: str
    body: str


class Meta(Data):
    icon: str = Field(max_length=16)
    category: str
    title: str
    lead: str
    tags: list[Tag] = Field(default_factory=list, max_length=12)
    hero_callout: HeroCallout | None = None


class CoverageGap(Data):
    part: int = Field(ge=1)
    start_time: float
    end_time: float
    reason: str


class SummaryReportV2(Data):
    schema_version: Literal['2.0'] = '2.0'
    archetype: Literal['lecture_knowledge', 'language_drill', 'exam_prep', 'seminar_debate', 'meeting_decision', 'general_recap']
    theme: Literal['ocean_blue', 'jade_teal', 'indigo_violet', 'amber_warm', 'slate_minimal']
    meta: Meta
    parts: list[Part] = Field(min_length=1, max_length=128)
    generation_method: Literal['llm'] = 'llm'
    language: Literal['zh', 'en', 'de'] = 'zh'
    summary_kind: Literal['meeting', 'lesson'] | None = None
    coverage: Literal['complete', 'partial'] = 'complete'
    missing_parts: list[CoverageGap] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def identifiers(self):
        if len({p.part_id for p in self.parts}) != len(self.parts):
            raise ValueError('Duplicate part id')
        if len({p.part_number for p in self.parts}) != len(self.parts):
            raise ValueError('Duplicate part number')
        return self

    @property
    def title(self):
        return self.meta.title

    def cited_ids(self):
        return {ref.segment_id for part in self.parts for block in part.blocks for ref in block.source_refs}
