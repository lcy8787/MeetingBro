"""Phase 4: 24-Hour Stress Test, Checkpoint Crash-Resume, & Multi-MB E-Book Integrity."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
import re

import pytest

from meetingbro.reports.generator import generate_report
from meetingbro.reports.v2_render import render_report
from meetingbro.reports.vtt import (
    compress_subtitle_cues,
    format_vtt_timestamp,
    parse_subtitle_transcript,
)
from meetingbro.schemas import ReportRevision, TranscriptSegment


NOW = datetime.now(timezone.utc)


def _build_24h_vtt() -> str:
    """Build a synthetic 24-hour IT Associate multi-subject .vtt stream (00:00:00 to 24:00:00)."""
    lines = ["WEBVTT\n\n"]
    # 24 hours * 36 slots of 100s each = 864 slots -> 24:00:00
    # Each 100s slot has 2 adjacent cues (<3s gap) so compress_subtitle_cues merges them into 1 segment (~270 chars),
    # followed by a 4s gap (>3s) so adjacent slots remain separate segments.
    subject_cues = [
        (
            "C++17 指標與陣列追蹤示範：請先引入 <iostream> 標頭檔，並以 arr[0] 作為起始索引。",
            "計算時間複雜度時需避免 O(n^2) 雙層迴圈，在 Step 1 先確認邊界條件。",
        ),
        (
            "資料庫正規化設計：由 1NF、2NF 演進至 3NF，必須把多對多 M:N 關聯拆成中介表。",
            "透過 Primary Key 主鍵與 Foreign Key 外鍵建立 1:N 一對多參照，確保資料表一致。",
        ),
        (
            "計算機基礎二進制換算：0b1010 等於十進制 10，計算時由高位到低位逐位累加。",
            "邏輯閘真值表以 0 與 1 表示輸入與輸出狀態，例如 0 配 1 在 OR 閘輸出為 1。",
        ),
        (
            "學術英文 EAP 寫作與完形填空：請注意第 (1) 題的語句銜接與轉折詞用法。",
            "正式英文論文不可將 although 與 but 同時連用，應保留單一連接詞。",
        ),
    ]
    for hour in range(24):
        part_a, part_b = subject_cues[hour % 4]
        speaker = f"Lecturer_{(hour % 4) + 1}"
        for slot in range(36):
            base_t = hour * 3600 + slot * 100
            t1_start = format_vtt_timestamp(base_t)
            t1_end = format_vtt_timestamp(base_t + 47.0)
            t2_start = format_vtt_timestamp(base_t + 48.0)
            t2_end = format_vtt_timestamp(86400.0 if (hour == 23 and slot == 35) else (base_t + 96.0))
            lines.append(f"{t1_start} --> {t1_end}\n<v {speaker}>[H{hour:02d}S{slot:02d}] {part_a}</v>\n\n")
            lines.append(f"{t2_start} --> {t2_end}\n<v {speaker}>{part_b}（Unit {hour + 1} 重點整理）</v>\n\n")
    return "".join(lines)


def _vtt_to_segments(vtt_text: str) -> list[TranscriptSegment]:
    cues = parse_subtitle_transcript(vtt_text, ext=".vtt")
    compressed = compress_subtitle_cues(cues, max_gap_seconds=3.0, max_merged_chars=360)
    return [
        TranscriptSegment(
            id=f"seg-{idx}",
            meeting_id="stress-24h",
            start_time=cue["start_time"],
            end_time=cue["end_time"],
            text=cue["text"],
            speaker_id=cue["speaker_id"],
            original_language="zh",
            confidence=1.0,
            source_filename="it_associate_24h.vtt",
            created_at=NOW,
        )
        for idx, cue in enumerate(compressed, 1)
    ]


class _SimulatedCrash(BaseException):
    pass


class _FastStressClient:
    def __init__(self) -> None:
        self.model = "fast-stress-mini"
        self.max_output_tokens = 12000
        self.inventory_calls: list[str] = []
        self.header_calls = 0

    def chat(self, *, system, user, max_tokens, temperature=0.1, response_schema=None, single_attempt=True):
        ev = json.loads(user)
        if "units" in ev:
            self.header_calls += 1
            return json.dumps(
                {
                    "title": "IT 副學士 24 小時跨科精讀電子書",
                    "lead": "完整涵蓋 24 小時 C++、資料庫正規化、二進制邏輯與學術英文課程。",
                    "category": "IT Associate 24H",
                    "icon": "📚",
                },
                ensure_ascii=False,
            )
        if "sub_spans" in ev and "inventory" not in ev:
            ch_title = ev["chapter"]
            self.inventory_calls.append(ch_title)
            first_eid = ev["transcript"][0][0]
            return json.dumps(
                {
                    "chapter_title": ch_title,
                    "points": [
                        {
                            "point_id": "P1",
                            "time_bucket": ev["sub_spans"][0]["time_range"],
                            "category": "concept",
                            "summary": f"{ch_title} 核心概念與實例解析",
                            "excerpt_ids": [first_eid],
                            "recommended_block": "code_walkthrough",
                        }
                    ],
                    "new_terms": [f"Term_{len(self.inventory_calls)}"],
                    "active_artifacts": [f"Artifact_{len(self.inventory_calls)}"],
                },
                ensure_ascii=False,
            )
        if "span_id" in ev:
            return json.dumps({"topics": "課程技術重點與例題解析"}, ensure_ascii=False)
        raise AssertionError(f"Unexpected fast_client call keys: {list(ev)}")


class _PrimaryStressClient:
    def __init__(self, *, crash_after_expands: int | None = None) -> None:
        self.model = "primary-stress-pro"
        self.max_output_tokens = 12000
        self.crash_after_expands = crash_after_expands
        self.plan_calls: list[int] = []
        self.expand_calls: list[str] = []
        self.saw_rolling_memory_chapters: list[str] = []

    def chat(self, *, system, user, max_tokens, temperature=0.1, response_schema=None, single_attempt=True):
        ev = json.loads(user)
        if "spans" in ev:
            unit_idx = ev["unit_index"]
            self.plan_calls.append(unit_idx)
            span_ids = [s["span_id"] for s in ev["spans"]]
            hour_mod = (unit_idx - 1) % 4
            subject_layouts = {
                0: ["code_walkthrough", "comparison_cards"],
                1: ["relation_explorer", "comparison_cards"],
                2: ["cloze_practice", "step_walkthrough", "comparison_cards"],
                3: ["cloze_practice", "spot_and_fix", "comparison_cards"],
            }[hour_mod]
            tags = ["甲", "乙", "丙", "丁", "戊", "己"]
            # Group every 2 spans (~10 mins) into 6 equal-density micro-chapters per 1h Macro Unit -> 144 chapters total
            chapters = []
            for idx in range(0, len(span_ids), 2):
                group = span_ids[idx : idx + 2]
                tag = tags[len(chapters)] if len(chapters) < len(tags) else f"Part {len(chapters) + 1}"
                chapters.append(
                    {
                        "title": f"Unit {unit_idx:02d} 微章節 {tag}",
                        "span_ids": group,
                        "layout": subject_layouts,
                    }
                )
            return json.dumps(
                {
                    "unit_title": f"Unit {unit_idx:02d} · IT 專業單元 ({ev['unit_time_range']})",
                    "chapters": chapters,
                },
                ensure_ascii=False,
            )

        ch_title = ev["chapter"]["title"]
        self.expand_calls.append(ch_title)
        if "rolling_memory" in ev and any(ev["rolling_memory"].values()):
            self.saw_rolling_memory_chapters.append(ch_title)
        if self.crash_after_expands is not None and len(self.expand_calls) > self.crash_after_expands:
            raise _SimulatedCrash(f"Simulated crash at expand #{len(self.expand_calls)} ({ch_title})")

        all_eids = [row[0] for row in ev["transcript"]]
        # Distribute all excerpt_ids across blocks (max 8 refs per block chunk) so 100% of 2-min buckets are cited.
        mid = max(2, len(all_eids) // 4)
        refs_a = [{"excerpt_id": eid} for eid in all_eids[:mid]]
        refs_b = [{"excerpt_id": eid} for eid in all_eids[mid : mid * 2] or all_eids[:2]]
        refs_c = [{"excerpt_id": eid} for eid in all_eids[mid * 2 : mid * 3] or all_eids[-2:]]
        refs_d = [{"excerpt_id": eid} for eid in all_eids[mid * 3 :] or all_eids[-2:]]

        # Determine subject theme from chapter transcript
        joined_text = " ".join(row[1] for row in ev["transcript"])
        unit_pad = "詳細解析程式索引、正規化鍵值、二進制位元運算與學術英文銜接重點。" * 28

        blocks: list[dict] = []
        if "arr[0]" in joined_text:
            blocks.extend(
                [
                    {
                        "type": "code_walkthrough",
                        "title": f"{ch_title} · C++ 陣列與複雜度追蹤",
                        "context": "示範引入 <iostream> 後以 arr[0] 取值並分析 O(n^2) 迴圈。",
                        "code_language": "cpp",
                        "code_lines": [
                            "#include <iostream>",
                            "int arr[4] = {10, 20, 30, 40};",
                            "int first = arr[0];",
                            "std::cout << first << std::endl;",
                        ],
                        "steps": [
                            {
                                "label": "Step 1 初始化",
                                "active_lines": [1, 2],
                                "state_rows": [{"name": "arr[0]", "value": "10", "changed": True}],
                                "explanation": "在 Step 1 引入 <iostream> 並建立陣列，避免 O(n^2) 複雜度。",
                            },
                            {
                                "label": "Step 2 輸出 arr[0]",
                                "active_lines": [3, 4],
                                "state_rows": [{"name": "first", "value": "10", "changed": True}],
                                "explanation": "透過 arr[0] 讀取首個元素並輸出結果。",
                            },
                        ],
                        "source_refs": refs_a,
                    },
                    {
                        "type": "callout_quote",
                        "title": "C++ 實作筆記",
                        "label": "重點",
                        "headline": "避免 O(n^2) 效能瓶頸",
                        "body": f"使用 <iostream> 與 arr[0] 時應確認邊界條件。{unit_pad}",
                        "variant": "neutral",
                        "source_refs": refs_b,
                    },
                ]
            )
        elif "1NF" in joined_text:
            blocks.extend(
                [
                    {
                        "type": "relation_explorer",
                        "title": f"{ch_title} · 1NF 至 3NF 關聯拆表",
                        "context": "示範 1NF、2NF、3NF 與 1:N、M:N 主鍵外鍵設計。",
                        "stages": [
                            {
                                "stage_id": "s_mn",
                                "label": "M:N 概念階段",
                                "explanation": "先釐清實體間的多對多 M:N 關聯，準備拆出中介表。",
                                "entities": [
                                    {"id": "stu", "name": "Students", "badge": "PK", "fields": [{"name": "student_id", "role": "pk", "data_type": "INT"}]},
                                    {"id": "crs", "name": "Courses", "badge": "PK", "fields": [{"name": "course_id", "role": "pk", "data_type": "VARCHAR(16)"}]},
                                ],
                                "relations": [{"from_entity": "stu", "to_entity": "crs", "cardinality": "M:N", "label": "選修"}],
                            },
                            {
                                "stage_id": "s_3nf",
                                "label": "3NF 拆表階段",
                                "explanation": "拆成中介表後透過 Foreign Key 建立 1:N 參照，達成 3NF。",
                                "entities": [
                                    {"id": "stu", "name": "Students", "badge": "PK", "fields": [{"name": "student_id", "role": "pk", "data_type": "INT"}]},
                                    {
                                        "id": "enr",
                                        "name": "Enrollments",
                                        "badge": "3NF",
                                        "fields": [
                                            {"name": "student_id", "role": "pk_fk", "data_type": "INT", "ref_entity": "stu", "ref_field": "student_id"},
                                        ],
                                    },
                                ],
                                "relations": [{"from_entity": "enr", "to_entity": "stu", "cardinality": "1:N", "label": "FK 參照 PK"}],
                            },
                        ],
                        "source_refs": refs_a,
                    },
                    {
                        "type": "callout_quote",
                        "title": "資料庫正規化重點",
                        "label": "3NF",
                        "headline": "M:N 拆表與 1:N 外鍵",
                        "body": f"由 1NF、2NF 推進到 3NF 時需檢查 PK 與 FK 參照。{unit_pad}",
                        "variant": "neutral",
                        "source_refs": refs_b,
                    },
                ]
            )
        elif "0b1010" in joined_text:
            blocks.extend(
                [
                    {
                        "type": "cloze_practice",
                        "title": f"{ch_title} · 0b1010 二進制互動切換",
                        "items": [
                            {
                                "label": "二進制位元練習",
                                "mode": "bit_toggle",
                                "prompt": "請切換 0b1010 對應的 4-bit 位元開關：{{bits}}",
                                "blanks": [
                                    {"id": "bits", "blank_type": "bit_toggle", "accepted_answers": ["1010"], "bit_labels": ["8", "4", "2", "1"]},
                                ],
                                "explanation": "0b1010 由高位到低位分別為 1、0、1、0。",
                            }
                        ],
                        "source_refs": refs_a,
                    },
                    {
                        "type": "step_walkthrough",
                        "title": "邏輯閘 0/1 真值表",
                        "mode": "steps",
                        "steps": [
                            {
                                "label": "OR 邏輯閘",
                                "content": "輸入 0 與 1 在 OR 閘輸出為 1。",
                                "table_headers": ["A", "B", "OUT"],
                                "table_rows": [["0", "0", "0"], ["0", "1", "1"], ["1", "1", "1"]],
                            },
                            {
                                "label": "AND 邏輯閘",
                                "content": "兩輸入皆為 1 時 AND 閘輸出才為 1。",
                                "table_headers": ["A", "B", "OUT"],
                                "table_rows": [["0", "1", "0"], ["1", "1", "1"]],
                            },
                        ],
                        "source_refs": refs_b,
                    },
                ]
            )
        else:
            blocks.extend(
                [
                    {
                        "type": "cloze_practice",
                        "title": f"{ch_title} · EAP 第 (1) 題完形填空",
                        "items": [
                            {
                                "label": "第 (1) 題",
                                "mode": "text",
                                "prompt": "第 (1) 題：{{conj}} the algorithm converged, the latency dropped.",
                                "word_bank": ["Although", "But"],
                                "blanks": [
                                    {"id": "conj", "blank_type": "text", "label": "(1)", "accepted_answers": ["Although"]},
                                ],
                                "explanation": "第 (1) 題不可將 although 與 but 同時連用。",
                            }
                        ],
                        "source_refs": refs_a,
                    },
                    {
                        "type": "spot_and_fix",
                        "title": "英文改錯練習 (1)",
                        "cases": [
                            {
                                "label": "第 (1) 題改錯",
                                "domain": "english",
                                "prompt": "找出第 (1) 題的重複連接詞錯誤：",
                                "snippet": "Although it is fast, but memory usage is high.",
                                "candidates": [
                                    {"id": "c1", "label": "Although ... but", "is_bug": True},
                                    {"id": "c2", "label": "memory usage", "is_bug": False},
                                ],
                                "wrong_text": "Although it is fast, but memory usage is high.",
                                "error_highlight": "but",
                                "right_text": "Although it is fast, memory usage is high.",
                                "fix_highlight": "fast,",
                                "error_reason": "although 與 but 不可同時連用。",
                                "fix_explanation": "刪去多餘的 but 以維持單一從屬連接詞。",
                            }
                        ],
                        "source_refs": refs_b,
                    },
                ]
            )

        # Two grounded summary blocks covering tail excerpts uniformly across all 144 chapters
        blocks.extend(
            [
                {
                    "type": "comparison_cards",
                    "title": f"{ch_title} · 雙面重點對照",
                    "columns": 2,
                    "items": [
                        {
                            "badge": "核心原則",
                            "tone": "positive",
                            "headline": "必考概念與實作標準",
                            "body": f"{ch_title} 重點整理與實務規範。{unit_pad}",
                            "bullet_points": ["緊扣課堂實例步驟", "保留關鍵符號與寫法"],
                        },
                        {
                            "badge": "常見陷阱",
                            "tone": "highlight",
                            "headline": "考試與實作常見誤區",
                            "body": f"{ch_title} 應對策略與除錯提示。{unit_pad}",
                            "bullet_points": ["切勿遺漏邊界條件檢查", "注意前後單元概念銜接"],
                        },
                    ],
                    "source_refs": refs_c,
                },
                {
                    "type": "callout_quote",
                    "title": f"{ch_title} · 章節總結",
                    "label": "小結",
                    "headline": f"{ch_title} 完整覆蓋確認",
                    "body": f"本微章節已完成重點彙整與例題追蹤。{unit_pad}",
                    "variant": "tip",
                    "source_refs": refs_d,
                },
            ]
        )

        return json.dumps(
            {
                "schema_version": "2.0",
                "archetype": "programming_tutorial",
                "theme": "ocean_blue",
                "meta": {
                    "icon": "💻",
                    "category": "IT Associate",
                    "title": ch_title,
                    "lead": f"{ch_title} 課堂完整記錄。",
                },
                "parts": [
                    {
                        "part_number": 1,
                        "part_id": "part-1",
                        "part_title": ch_title,
                        "blocks": blocks,
                    }
                ],
            },
            ensure_ascii=False,
        )


def test_24h_hierarchical_stress_checkpoint_resume_and_ebook_integrity(tmp_path):
    vtt_text = _build_24h_vtt()
    segments = _vtt_to_segments(vtt_text)
    assert len(segments) == 864
    assert segments[0].start_time == pytest.approx(0.0)
    assert segments[-1].end_time == pytest.approx(86400.0)

    ckpt_dir = tmp_path / "stress_ckpt"

    # 1) First run: simulate crash right after 40 completed micro-chapters
    crash_primary = _PrimaryStressClient(crash_after_expands=40)
    crash_fast = _FastStressClient()
    with pytest.raises(_SimulatedCrash):
        generate_report(
            segments,
            language="zh",
            summary_kind="lesson",
            client=crash_primary,
            fast_client=crash_fast,
            hierarchical=True,
            checkpoint_dir=ckpt_dir,
            resume=True,
        )

    ckpt_files = list(ckpt_dir.glob("summary_ckpt_*.json"))
    assert len(ckpt_files) == 1
    ckpt_data = json.loads(ckpt_files[0].read_text(encoding="utf-8"))
    assert len(ckpt_data["completed_chapters"]) == 40
    assert len(ckpt_data["rolling_memory"]["glossary"]) == 40
    assert len(ckpt_data["rolling_memory"]["active_artifacts"]) >= 40
    assert len(ckpt_data["rolling_memory"]["recent_chapter_tails"]) == 40

    # 2) Second run: resume from disk; first 40 micro-chapters must make ZERO duplicate calls
    resume_primary = _PrimaryStressClient(crash_after_expands=None)
    resume_fast = _FastStressClient()
    report = generate_report(
        segments,
        language="zh",
        summary_kind="lesson",
        client=resume_primary,
        fast_client=resume_fast,
        hierarchical=True,
        checkpoint_dir=ckpt_dir,
        resume=True,
    )

    assert report.coverage == "complete"
    assert report.warnings == []
    assert len(report.parts) == 144  # 24 Macro Units x 6 Micro-Chapters
    assert report.meta.title == "IT 副學士 24 小時跨科精讀電子書"
    assert report.meta.category == "IT Associate 24H"
    assert report.meta.icon == "📚"
    assert not list(ckpt_dir.glob("summary_ckpt_*.json"))

    # Verify zero duplicate expansion or inventory calls for first 40 chapters
    assert len(resume_primary.expand_calls) == 144 - 40
    assert len(resume_fast.inventory_calls) == 144 - 40
    assert resume_fast.header_calls == 1
    tags = ["甲", "乙", "丙", "丁", "戊", "己"]
    first_40_titles = {f"Unit {((i // 6) + 1):02d} 微章節 {tags[i % 6]}" for i in range(40)}
    assert first_40_titles.isdisjoint(resume_primary.expand_calls)
    assert first_40_titles.isdisjoint(resume_fast.inventory_calls)
    assert len(resume_primary.saw_rolling_memory_chapters) == 144 - 40

    # Verify Macro Unit metadata and 24h clock labels without modulo-24 wrap
    unit_indices = {p.unit_index for p in report.parts}
    assert unit_indices == set(range(1, 25))
    assert all(p.unit_id and p.unit_title and p.time_range for p in report.parts)
    assert report.parts[0].time_range.startswith("00:00–")
    assert report.parts[-1].time_range.startswith("23:")
    assert report.parts[-1].time_range.endswith("24:00:00")

    # a) Head / Middle / Tail uniform density (Hours 0-8 vs 8-16 vs 16-24)
    def _band_stats(unit_range):
        parts = [p for p in report.parts if p.unit_index in unit_range]
        avg_blocks = sum(len(p.blocks) for p in parts) / len(parts)
        avg_chars = sum(len(json.dumps(p.model_dump(), ensure_ascii=False)) for p in parts) / len(parts)
        return len(parts), avg_blocks, avg_chars

    head_n, head_blk, head_chr = _band_stats(range(1, 9))
    mid_n, mid_blk, mid_chr = _band_stats(range(9, 17))
    tail_n, tail_blk, tail_chr = _band_stats(range(17, 25))
    assert head_n == mid_n == tail_n == 48
    assert head_blk == mid_blk == tail_blk == 4.0
    assert min(head_chr, mid_chr, tail_chr) / max(head_chr, mid_chr, tail_chr) >= 0.90

    # c) Zero false deletions of technical tokens across strict_sources=True
    serialized_report = json.dumps(report.model_dump(), ensure_ascii=False)
    for token in ("arr[0]", "<iostream>", "O(n^2)", "1NF", "2NF", "3NF", "1:N", "M:N", "0b1010", "(1)"):
        assert token in serialized_report
    truth_rows = [
        b.steps[0].table_rows
        for p in report.parts
        for b in p.blocks
        if b.type == "step_walkthrough"
    ]
    assert truth_rows and truth_rows[0] == [["0", "0", "0"], ["0", "1", "1"], ["1", "1", "1"]]

    # d) Multi-MB E-Book HTML integrity
    rev = ReportRevision(
        report_id="stress-24h",
        meeting_id="stress-24h",
        report_type="lesson",
        revision=1,
        document=report,
        created_at=NOW,
    )
    html = render_report(rev, segments)
    html_bytes = len(html.encode("utf-8"))
    assert html_bytes >= 2_000_000, f"Expected multi-MB 24h e-book HTML, got {html_bytes} bytes"

    csp_match = re.search(r"script-src 'sha256-([^']+)'", html)
    assert csp_match is not None
    script_match = re.findall(r"<script>([\s\S]*?)</script>", html)
    assert len(script_match) == 1
    expected_digest = base64.b64encode(hashlib.sha256(script_match[0].encode("utf-8")).digest()).decode()
    assert csp_match.group(1) == expected_digest

    assert re.search(r"https?://", html) is None
    assert "onclick=" not in html.lower()
    assert html.count('class="toc-unit"') == 24
    assert "24:00:00" in html
