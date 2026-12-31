import asyncio
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from meetingbro import main
from summary_fixtures import summary_response
from meetingbro.jobs import final_summary
from meetingbro.jobs.final_summary import FinalSummaryWorker
from meetingbro.resources.coordinator import InferenceCoordinator
from meetingbro.schemas import ExportMeetingRequest, GenerateReportRequest, ImportTextRequest, ReportDocument
from meetingbro.storage.db import Storage
from meetingbro.summarization.llm import LLMSummarizer


@pytest.fixture
def text_import_backend(tmp_path, monkeypatch):
    storage = Storage(tmp_path / "meetingbro.sqlite")
    worker = FinalSummaryWorker(storage, LLMSummarizer, report_only=True)
    monkeypatch.setattr(main.app.state, "storage", storage, raising=False)
    monkeypatch.setattr(main.app.state, "final_summary_worker", worker, raising=False)
    monkeypatch.setattr(main.app.state, "report_locks", {}, raising=False)
    yield storage, worker
    storage.close()


@pytest.mark.parametrize(
    ("filename", "text", "status", "code"),
    [
        ("agenda.pdf", "A real agenda", 422, "invalid_text_file_type"),
        ("agenda.txt", "\ufeff\n\t　", 422, "empty_text_file"),
        ("agenda.md", "a\x00b", 422, "invalid_text_file_content"),
        ("agenda.md", "會" * (main.MAX_TEXT_IMPORT_BYTES // 3 + 1), 413, "text_file_too_large"),
    ],
)
def test_invalid_text_import_never_creates_history(text_import_backend, filename, text, status, code):
    storage, _ = text_import_backend
    with pytest.raises(HTTPException) as error:
        asyncio.run(main.import_text(ImportTextRequest(filename=filename, text=text)))
    assert (error.value.status_code, error.value.detail) == (status, code)
    assert not storage.list_meetings()
    assert not storage.has_queued_final_summary_job()


def test_import_keeps_original_text_and_blocks_concurrent_report(text_import_backend):
    storage, _ = text_import_backend
    text = "# 會議\r\n\r\n" + "- 原文內容和空格 \r\n" * 900 + "  "

    async def exercise():
        meeting = await main.import_text(
            ImportTextRequest(filename=r"C:\inbox\Agenda.MD", text="\ufeff" + text, language="de")
        )
        assert meeting.ended_at == meeting.started_at
        assert meeting.preferred_summary_language == "de"
        assert meeting.source_filename == meeting.title == "Agenda.MD"
        transcript = await main.list_transcript(meeting.id)
        assert meeting.segment_count == len(transcript) > 1
        assert "".join(segment.text for segment in transcript) == text
        assert all(segment.start_time == segment.end_time == 0 for segment in transcript)
        assert [segment.sequence for segment in transcript] == list(range(1, len(transcript) + 1))
        job = await main.get_final_summary_job(meeting.id)
        assert job["status"] == "queued" and job["language"] == "de"
        with pytest.raises(HTTPException) as error:
            await main.generate_meeting_report(meeting.id)
        assert error.value.status_code == 409

        storage.create_meeting("old-recording")
        history = {item.id: item for item in await main.list_meetings_endpoint(limit=100)}
        assert history[meeting.id] == meeting
        assert history["old-recording"].source_filename is None

    asyncio.run(exercise())


def test_text_import_retries_with_configured_model_and_exports_html(text_import_backend, tmp_path, monkeypatch):
    storage, worker = text_import_backend
    monkeypatch.setenv("MEETINGBRO_EXPORT_ROOT", str(tmp_path / "exports"))
    quote = "Review the draft <script>before publishing</script>."
    text = f"# Launch notes\n\n{quote}\n"
    title = "Launch notes"

    class Model:
        def chat(self, *, user, **kwargs):
            source, = json.loads(user)["transcript"]
            assert source == [1, text.strip()]
            return json.dumps(summary_response("Review the draft.", title=title))

    async def finished(meeting_id):
        async with asyncio.timeout(3):
            while True:
                job = await main.get_final_summary_job(meeting_id)
                if job["status"] in {"failed", "succeeded"}:
                    return job
                await asyncio.sleep(0.01)

    async def exercise():
        worker.start()
        try:
            monkeypatch.setattr(main.OpenAICompatibleClient, "from_env", classmethod(lambda cls: None))
            meeting = await main.import_text(ImportTextRequest(filename="<agenda>.txt", text=text, language="en"))
            failed = await finished(meeting.id)
            assert failed["status"] == "failed" and failed["error_code"] == "model_not_configured"
            assert (await main.list_transcript(meeting.id))[0].text == text
            assert not storage.list_report_revisions(meeting.id)

            monkeypatch.setattr(main.OpenAICompatibleClient, "from_env", classmethod(lambda cls: Model()))
            await main.retry_final_summary_job(meeting.id)
            complete = await finished(meeting.id)
            assert complete["status"] == "succeeded"
            report, = await main.list_reports(meeting.id)
            assert report.document.title == title
            exported = await main.export_meeting_endpoint(
                meeting.id, bilingual=False, target_language=None,
                req=ExportMeetingRequest(export_root=str(tmp_path / "exports")),
            )
            assert "meeting-report.html" in exported.files
            html = (Path(exported.export_dir) / "meeting-report.html").read_text(encoding="utf-8")
            assert f"<title>{title}</title>" in html
            assert "Review the draft." in html and "<script>before publishing" not in html
            assert report.document.parts[0].blocks[0].source_refs[0].quote == text.strip()
        finally:
            await worker.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("kind", ["meeting", "lesson"])
def test_import_keeps_summary_kind_for_automatic_and_manual_generation(text_import_backend, monkeypatch, kind):
    storage, worker = text_import_backend
    generated_kinds = []

    def generate(segments, *, language, client, summary_kind, progress):
        generated_kinds.append(summary_kind)
        return ReportDocument(title="Saved report", generation_method="llm")

    monkeypatch.setattr(main.OpenAICompatibleClient, "from_env", classmethod(lambda cls: object()))
    monkeypatch.setattr(main, "generate_report", generate)
    monkeypatch.setattr(final_summary, "generate_report", generate)
    monkeypatch.setattr(main.app.state, "inference_coordinator", InferenceCoordinator(), raising=False)

    async def exercise():
        worker.start()
        try:
            text = "老師：今堂講例題。" if kind == "lesson" else "開會決定下週上線。"
            meeting = await main.import_text(ImportTextRequest(filename="notes.txt", text=text))
            async with asyncio.timeout(3):
                while storage.get_final_summary_job(meeting.id)["status"] not in {"failed", "succeeded"}:
                    await asyncio.sleep(0.01)
            assert storage.get_final_summary_job(meeting.id)["status"] == "succeeded"
            history = await main.list_meetings_endpoint(limit=100)
            assert history[0].summary_kind == meeting.summary_kind == kind
            await main.generate_meeting_report(meeting.id)
            with pytest.raises(HTTPException) as error:
                other_kind = "meeting" if kind == "lesson" else "lesson"
                await main.generate_meeting_report(meeting.id, GenerateReportRequest(summary_kind=other_kind))
            assert error.value.status_code == 409
            assert generated_kinds == [kind, kind]
        finally:
            await worker.close()

    asyncio.run(exercise())


def test_legacy_regeneration_sets_kind_when_report_is_saved(text_import_backend, monkeypatch):
    storage, _ = text_import_backend
    generated_kinds = []

    def generate(segments, *, language, client, summary_kind, progress):
        generated_kinds.append(summary_kind)
        if len(generated_kinds) == 1:
            raise main.ReportGenerationError("Model failed")
        return ReportDocument(title="Saved report", generation_method="llm")

    monkeypatch.setattr(main.OpenAICompatibleClient, "from_env", classmethod(lambda cls: object()))
    monkeypatch.setattr(main, "generate_report", generate)
    monkeypatch.setattr(main.app.state, "inference_coordinator", InferenceCoordinator(), raising=False)

    async def exercise():
        meeting = await main.import_text(ImportTextRequest(filename="notes.txt", text="Original text"))
        storage.suspend_pending_final_summary_jobs()
        # Simulate a pre-classification record.
        with storage._conn:
            storage._conn.execute("UPDATE meetings SET summary_kind=NULL WHERE id=?", (meeting.id,))
        with pytest.raises(HTTPException, match="502"):
            await main.generate_meeting_report(meeting.id)
        assert storage.get_meeting(meeting.id)["summary_kind"] is None
        new_report = await main.generate_meeting_report(meeting.id)
        assert storage.get_meeting(meeting.id)["summary_kind"] == "meeting"
        assert await main.list_reports(meeting.id) == [new_report]
        assert generated_kinds == ["meeting", "meeting"]

    asyncio.run(exercise())


def test_vtt_and_srt_import_compress_cues_and_keep_real_timestamps(text_import_backend):
    from meetingbro.reports.figures import recording_line
    from meetingbro.reports.v2_schema import SummaryReportV2
    from meetingbro.reports.v2_validation import validate_v2

    vtt = (
        "WEBVTT\n\n"
        "NOTE internal comment\n\n"
        "00:00:05.000 --> 00:00:08.000\n"
        "<v Teacher>同學今日學</v>\n\n"
        "00:00:08.500 --> 00:00:12.000\n"
        "<v Teacher>語法同病句修改。</v>\n\n"
        "00:02:10.000 --> 00:02:15.000\n"
        "<v Student>請問定語點樣判斷？</v>\n"
    )
    srt = (
        "1\n"
        "00:00:03,200 --> 00:00:05,500\n"
        "<i>Hello team</i>\n\n"
        "2\n"
        "00:00:06,000 --> 00:00:09,000\n"
        "let us review budget.\n"
    )

    async def exercise():
        vtt_meeting = await main.import_text(ImportTextRequest(filename="lecture.vtt", text=vtt, language="zh"))
        assert vtt_meeting.summary_kind == "lesson"
        vtt_segments = await main.list_transcript(vtt_meeting.id)
        assert len(vtt_segments) == 2
        assert vtt_segments[0].speaker_id == "Teacher"
        assert vtt_segments[0].start_time == 5.0
        assert vtt_segments[0].end_time == 12.0
        assert vtt_segments[0].text == "同學今日學語法同病句修改。"
        assert vtt_segments[1].speaker_id == "Student"
        assert vtt_segments[1].start_time == 130.0

        # Real timestamps produce MM:SS citation labels and chapter jump links
        raw = dict(
            schema_version="2.0",
            archetype="language_drill",
            theme="jade_teal",
            meta=dict(icon="語", category="課堂", title="語法課", lead=""),
            parts=[
                dict(
                    part_id="p1",
                    part_number=1,
                    part_title="病句簡介",
                    blocks=[
                        dict(
                            type="callout_quote",
                            label="",
                            headline="病句修改",
                            body="今日學病句修改。",
                            variant="neutral",
                            source_refs=[dict(segment_id=vtt_segments[0].id, quote="語法同病句修改。")],
                        )
                    ],
                ),
                dict(
                    part_id="p2",
                    part_number=2,
                    part_title="學生發問",
                    blocks=[
                        dict(
                            type="callout_quote",
                            label="",
                            headline="定語判斷",
                            body="學生問定語點樣判斷。",
                            variant="neutral",
                            source_refs=[dict(segment_id=vtt_segments[1].id, quote="請問定語點樣判斷？")],
                        )
                    ],
                ),
            ],
        )
        doc = validate_v2(
            raw,
            [(s.id, s.text) for s in vtt_segments],
            {s.id: s for s in vtt_segments},
            "zh",
            lambda *_: None,
            strict_sources=True,
        )
        assert doc.parts[0].blocks[0].source_refs[0].timestamp_label == "00:05"
        assert doc.parts[1].blocks[0].source_refs[0].timestamp_label == "02:10"
        line = recording_line(doc.parts, {s.id: s for s in vtt_segments})
        assert "00:05" in line and "02:10" in line and "#chapter-1" in line

        srt_meeting = await main.import_text(ImportTextRequest(filename="sync.srt", text=srt, language="en"))
        srt_segments = await main.list_transcript(srt_meeting.id)
        assert len(srt_segments) == 1
        assert srt_segments[0].start_time == 3.2
        assert srt_segments[0].end_time == 9.0
        assert srt_segments[0].text == "Hello team let us review budget."

        with pytest.raises(HTTPException) as err:
            await main.import_text(ImportTextRequest(filename="broken.vtt", text="WEBVTT\n\nno cues here"))
        assert err.value.status_code == 422

    asyncio.run(exercise())


def test_teams_split_voice_tags_keep_speaker_and_cjk_spacing():
    from meetingbro.reports.vtt import compress_subtitle_cues, parse_subtitle_transcript

    teams_vtt = (
        "WEBVTT\n\n"
        "id-1/0\n"
        "00:03:46.758 --> 00:03:51.339\n"
        "<v Mr Ming Ho CHEUNG>OK，\n"
        "你哋儘量去做啦你Part\n\n"
        "id-1/1\n"
        "00:03:51.339 --> 00:03:57.598\n"
        "B裡邊叫你去arrange個argument啦。</v>\n"
    )
    raw = parse_subtitle_transcript(teams_vtt, ext=".vtt")
    assert len(raw) == 2
    assert raw[0]["speaker_id"] == "Mr Ming Ho CHEUNG"
    assert raw[1]["speaker_id"] == "Mr Ming Ho CHEUNG"
    assert raw[0]["text"] == "OK，你哋儘量去做啦你Part"
    merged = compress_subtitle_cues(raw)
    assert len(merged) == 1
    assert merged[0]["speaker_id"] == "Mr Ming Ho CHEUNG"
    assert merged[0]["start_time"] == 226.758
    assert merged[0]["end_time"] == 237.598
    assert "OK，你哋儘量去做啦你Part B裡邊" in merged[0]["text"]
