"""Local scene selection. Count independent cues, not repetitions by one speaker."""
import re
from collections.abc import Sequence
from ..schemas import SummaryKind, TranscriptSegment

_TEACHING = (
    (5, r'同學[們仔]?|同学们?|今堂|今節|今课|這堂|呢堂|上堂|落堂|下堂|課堂|课堂|老師[：:]|老师[：:]|\b(?:lecture|lesson|class today|today.s class|students|professor|vorlesung|unterricht)\b'),
    (4, r'考試|考试|試卷|试卷|測驗|测验|重考|補考|考場|期[中末]考|功課|作業|作业|複習|复习|\b(?:exams?|quiz|homework|midterm|syllabus|retake|klausur|prüfung|hausaufgaben)\b'),
    (3, r'教科書|課本|教材|課程|课程|講義|讲义|學習目標|學分|評分|评分|書評|讀書會|演講|講座|科普|分享會|通識|分析框架|實操|\b(?:textbook|coursework|rubric|assignments?|lecture notes|seminar|workshop|tutorial|book review|case study)\b'),
    (3, r'解題|解题|例題|例题|定理|公式|求導|微分|積分|洛必達|函數|切線|極限|語法|病句|主謂賓|定狀補|音標|網絡安全|自動駕駛|倫理|效益主義|QBE|Access|\b(?:theorem|derivative|equation|calculus|grammar|satzbau|ethics|cybersecurity|phishing|stakeholder)\b'),
    (3, r'c\+\+|\b(?:python|java|sql)\b|指標|指針|遞迴|遞歸|正規化|主鍵|外鍵|二進制|邏輯閘|作業系統|子網|學術寫作|閱讀理解|完形填空|\b(?:pointer|recursion|object[- ]oriented|normalization|primary key|foreign key|binary|boolean|subnet|osi model|ielts|eap|cloze)\b'),
    (2, r'今日教|今日我哋學|今天學|今日學|我哋講下|舉例|举例|定義|定义|\b(?:today we.ll learn|we will learn|definition|worked example|learning objectives)\b'),
)
_BUSINESS = (
    (5, r'會議|会议|開會|开会|例會|例会|週會|周会|議程|议程|\b(?:meetings?|standup|stand-up|agenda|besprechung|sitzung)\b'),
    (5, r'組會|组会|小組會議|小组会议|專題分組|專題會議|組員|组员|交\s*demo|負責\s*(?:前端|後端|資料庫)|\b(?:group project|fyp|capstone|team sync|demo deadline|tech stack)\b'),
    (4, r'決議|决议|表決|通過議案|指派|分工|負責|负责|跟進|跟进|待辦|待办|\b(?:action items?|assigned|follow[- ]up|owner|responsible|zuständig)\b'),
    (3, r'客戶|客户|預算|预算|報價|报价|專案|项目|交付|上線|上线|\b(?:client|budget|sprint|launch|deliverables?|projekt)\b'),
    (2, r'拍板|批准|決定|决定|里程碑|進度|进度|\b(?:agreed|decision|approved|milestones?|beschluss)\b'),
)

_MEETING_ARCHETYPES = (
    ('group_project_sync', (
        (5, r'組會|组会|小組會議|小组会议|組員|组员|專題|专题|\b(?:fyp|capstone|group\s+project|demo)\b'),
        (4, r'分工|負責\s*(?:前端|後端|資料庫|設計|測試|簡報)|技術棧|技術選型|系統架構|資料表設計|api\s*規格|\b(?:tech stack|frontend|backend|erd|schema|github|pull request|repo|merge|sprint)\b'),
        (2, r'截止|死線|風險|风险|未解決|進度|进度|卡關|\b(?:blocker|deadline|risk|milestone)\b'),
    )),
    ('project_sync_ops', (
        (3, r'進度|进度|同步|跟進|跟进|週會|周会|例會|例会|客戶|客户|KPI|指標|指标|交付|阻礙|阻碍|\b(?:standup|stand-up|sync|status|sprint|kpi|blockers?|follow[- ]up|ops)\b'),
    )),
    ('meeting_decision', (
        (3, r'方案|比較|比较|表決|表决|決議|决议|拍板|批准|預算|预算|報價|报价|採購|采购|利弊|取捨|取舍|\b(?:proposal|decision|approved|budget|quote|trade[- ]?offs?|options?|vote)\b'),
    )),
)

_LESSON_ARCHETYPES = (
    ('programming_tutorial', (
        (5, r'c\+\+|指標|指針|記憶體位址|遞迴|遞歸|迴圈|循環|物件導向|繼承|多型|陣列|鏈結串列|演算法|時間複雜度|o\(n|\b(?:python|java|javascript|typescript|cpp|pointer|recursion|for loop|while loop|array|linked list|oop|polymorphism|algorithm|big[- ]o|debug|compiler|segfault)\b'),
        (3, r'函式|函數呼叫|變數|參數|回傳值|例外處理|語法錯誤|\b(?:function|variable|parameter|return value|exception|syntax error|stdout|cin|cout|printf)\b'),
    )),
    ('database_systems', (
        (5, r'正規化|規範化|主鍵|外鍵|複合主鍵|中介表|橋接表|關聯式資料庫|實體關聯|er\s*圖|\b(?:1nf|2nf|3nf|bcnf|erd|normalization|primary key|foreign key|bridge table|junction table|composite key|entity[- ]relationship|relational database|sql|select|join|group by|having|acid|transaction|index)\b'),
        (3, r'資料表|欄位|一對多|多對多|一對一|相依|函數相依|1:1|1:n|m:n|\b(?:many[- ]to[- ]many|functional dependency|schema|table|query)\b'),
    )),
    ('computer_fundamentals', (
        (5, r'二進制|十六進制|補數|二補數|邏輯閘|真值表|布林代數|卡諾圖|暫存器|組合語言|作業系統|排程|死鎖|分頁|虛擬記憶體|子網遮罩|子網路|tcp/ip|osi\s*七層|封包|\b(?:binary|hexadecimal|two.s complement|logic gate|boolean algebra|karnaugh|cpu register|assembly|operating system|scheduling|deadlock|paging|virtual memory|subnet|cidr|ipv4|udp|osi model|routing|dns|http)\b'),
        (3, r'位元|位元組|進位|記憶體|執行緒|行程|協定|\b(?:bit|byte|msb|lsb|overflow|thread|process|protocol|port|firewall)\b'),
    )),
    ('english_exam_prep', (
        (5, r'學術英語|學術寫作|英文閱讀|完形填空|改寫同義詞|英文作文|改錯題|\b(?:ielts|eap|toefl|dse\s*english|academic writing|reading comprehension|cloze|paraphras(?:e|ing)|cohesion|coherence|topic sentence|thesis statement|hedging|proofreading|error spotting)\b'),
        (3, r'英文文法|連接詞|被動語態|關係子句|\b(?:passive voice|relative clause|nominalization|collocation|transition words|citation|apa|harvard style|band\s*[5-9])\b'),
    )),
    ('stem_problem_solving', (
        (4, r'微積分|微积分|公式|定理|求導|求导|微分|積分|积分|洛必達|洛必达|函數|函数|切線|切线|極限|极限|方程|演繹|演绎|對確|对确|真確|真值表|增值表|充分條件|充分条件|必要條件|必要条件|條件句|条件句|質位互換|\b(?:calculus|derivative|integral|l.hopital|equation|theorem|tangent|polynomial|limit|truth table|deductive|valid|sound|sufficient|necessary|contraposition)\b'),
        (2, r'解題|解题|計算|计算|斜率|坐標|座標|求解|\b(?:slope|solve|proof|derive)\b'),
    )),
    ('lab_exam_admin', (
        (4, r'重考|補考|补考|考場|考场|實操|实操|Access|QBE|網格|网格|\b(?:retake|eligibility|lab exam|access|qbe)\b'),
        (2, r'資格|资格|及格|行政|規則|规则|申請|申请|條件|条件|\b(?:eligible|criteria|rule|deadline|register)\b'),
    )),
    ('language_drill', (
        (4, r'語法|语法|病句|主謂賓|主谓宾|定狀補|定状补|音標|音标|發音|发音|IPA|例句|\b(?:grammar|syntax|pronunciation|phonetic|ipa|sentence)\b'),
        (2, r'修改|原句|第三人稱|時態|詞性|元音|輔音|\b(?:vowel|consonant|tense|correction)\b'),
    )),
    ('concept_safety_lecture', (
        (4, r'網絡安全|网络安全|網路安全|釣魚|钓鱼|密碼|密码|隱私|隐私|數碼倫理|科普|通識|通识|\b(?:cybersecurity|phishing|malware|password|privacy|digital ethics|security)\b'),
        (2, r'風險|风险|防護|防护|概念|術語|术语|攻擊|攻击|\b(?:risk|threat|defense|concept)\b'),
    )),
    ('book_narrative_review', (
        (4, r'書評|书评|讀書會|读书会|作者|槍炮|病菌|鋼鐵|文明|歷史|历史|地理決定|\b(?:book review|author|civilization|history|narrative|guns,\s*germs)\b'),
        (2, r'論證|论证|比喻|章節|章节|觀點|观点|正反|\b(?:argument|metaphor|chapter)\b'),
    )),
    ('policy_stakeholder_talk', (
        (4, r'自動駕駛|自动驾驶|效益主義|效益主义|持份者|責任分級|責任主體|法規|法规|電車難題|政策|\b(?:autonomous|self-driving|utilitarian|stakeholder|regulation|policy|trolley|liability)\b'),
        (2, r'倫理|伦理|L[0-5]|事故率|道德|\b(?:ethics|moral|safety level)\b'),
    )),
    ('exam_prep', (
        (4, r'口頭展示|口头展示|簡報|简报|報告坊|報告|評分權重|評分標準|投影片|\b(?:oral exam|presentation|rubric|slides|workshop|grading)\b'),
        (2, r'備考|备考|複習|复习|練習|练习|\b(?:revision|prep|practice)\b'),
    )),
    ('seminar_debate', (
        (4, r'辯論|辩论|正方|反方|實名制|匿名|寒蟬效應|寒蝉效应|研討|研讨|\b(?:debate|viewpoint|anonymity|chilling effect|seminar)\b'),
        (2, r'爭議|争议|權衡|权衡|立場|立场|\b(?:trade[- ]?off|stance|controversy)\b'),
    )),
)


def _score_and_hits(cues, text: str) -> tuple[int, int]:
    score = 0
    hits = 0
    for weight, pattern in cues:
        matches = {m.group(0) for m in re.finditer(pattern, text)}
        if matches:
            score += weight
            hits += min(5, len(matches))
    return score, hits


def _score(cues, text: str) -> int:
    return sum(weight for weight, pattern in cues if re.search(pattern, text))


def infer_summary_kind(segments: Sequence[TranscriptSegment]) -> SummaryKind:
    text = '\n'.join(s.text for s in segments).casefold()
    education = _score(_TEACHING, text)
    return 'lesson' if education >= 2 and education > _score(_BUSINESS, text) else 'meeting'


def infer_archetype(segments: Sequence[TranscriptSegment], summary_kind: SummaryKind | None = None) -> str:
    kind = summary_kind or infer_summary_kind(segments)
    text = '\n'.join(s.text for s in segments).casefold()
    candidates = _MEETING_ARCHETYPES if kind == 'meeting' else _LESSON_ARCHETYPES
    default_name = 'meeting_decision' if kind == 'meeting' else 'lecture_knowledge'
    best_name = default_name
    best_rank = (0, 0, 0)
    for priority_index, (name, cues) in enumerate(candidates):
        score, hits = _score_and_hits(cues, text)
        if score > 0:
            rank = (score, hits, -priority_index)
            if rank > best_rank:
                best_rank = rank
                best_name = name
    return best_name
