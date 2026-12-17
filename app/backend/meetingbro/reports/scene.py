"""Local scene selection. Count independent cues, not repetitions by one speaker."""
import re
from collections.abc import Sequence
from ..schemas import SummaryKind, TranscriptSegment

_TEACHING = (
    (5, r'同學[們仔]?|同学们?|今堂|今節|今课|這堂|呢堂|上堂|落堂|下堂|課堂|课堂|老師[：:]|老师[：:]|\b(?:lecture|lesson|class today|today.s class|students|professor|vorlesung|unterricht)\b'),
    (4, r'考試|考试|試卷|试卷|測驗|测验|重考|期[中末]考|功課|作業|作业|複習|复习|\b(?:exams?|quiz|homework|midterm|syllabus|klausur|prüfung|hausaufgaben)\b'),
    (3, r'教科書|課本|教材|課程|课程|講義|讲义|學習目標|學分|評分|评分|\b(?:textbook|coursework|rubric|assignments?|lecture notes)\b'),
    (3, r'解題|解题|例題|例题|定理|公式|求導|微分|積分|語法|病句|\b(?:theorem|derivative|equation|calculus|grammar|satzbau)\b'),
    (2, r'今日教|今日我哋學|今天學|今日學|我哋講下|舉例|举例|定義|定义|\b(?:today we.ll learn|we will learn|definition|worked example|learning objectives)\b'),
)
_BUSINESS = (
    (5, r'會議|会议|開會|开会|例會|例会|週會|周会|議程|议程|\b(?:meetings?|standup|stand-up|agenda|besprechung|sitzung)\b'),
    (4, r'決議|决议|表決|通過議案|指派|分工|負責|负责|跟進|跟进|待辦|待办|\b(?:action items?|assigned|follow[- ]up|owner|responsible|zuständig)\b'),
    (3, r'客戶|客户|預算|预算|報價|报价|專案|项目|交付|上線|上线|\b(?:client|budget|sprint|launch|deliverables?|projekt)\b'),
    (2, r'拍板|批准|決定|决定|里程碑|進度|进度|\b(?:agreed|decision|approved|milestones?|beschluss)\b'),
)


def infer_summary_kind(segments: Sequence[TranscriptSegment]) -> SummaryKind:
    text = '\n'.join(s.text for s in segments).casefold()
    def score(cues):
        return sum(weight for weight, pattern in cues if re.search(pattern, text))
    education = score(_TEACHING)
    return 'lesson' if education >= 2 and education > score(_BUSINESS) else 'meeting'
