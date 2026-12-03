import asyncio
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from meetingbro import main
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
            assert source["text"] == text.strip()
            return json.dumps({
                "title": title,
                "blocks": [{"type": "bullet", "text": "Review the draft.", "source_segment_ids": [source["id"]]}],
            })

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
            assert "<small>&lt;agenda&gt;.txt</small>" in html
            assert "&lt;script&gt;before publishing&lt;/script&gt;" in html
        finally:
            await worker.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("kind", ["meeting", "lesson"])
def test_import_keeps_summary_kind_for_automatic_and_manual_generation(text_import_backend, monkeypatch, kind):
    storage, worker = text_import_backend
    generated_kinds = []

    def generate(segments, *, language, client, summary_kind):
        generated_kinds.append(summary_kind)
        return ReportDocument(title="Saved report", generation_method="llm")

    monkeypatch.setattr(main.OpenAICompatibleClient, "from_env", classmethod(lambda cls: object()))
    monkeypatch.setattr(main, "generate_report", generate)
    monkeypatch.setattr(final_summary, "generate_report", generate)
    monkeypatch.setattr(main.app.state, "inference_coordinator", InferenceCoordinator(), raising=False)

    async def exercise():
        worker.start()
        try:
            meeting = await main.import_text(ImportTextRequest(filename="notes.txt", text="Original text", summary_kind=kind))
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

    def generate(segments, *, language, client, summary_kind=None):
        generated_kinds.append(summary_kind)
        if len(generated_kinds) == 2:
            raise main.ReportGenerationError("Model failed")
        return ReportDocument(title="Saved report", generation_method="llm")

    monkeypatch.setattr(main.OpenAICompatibleClient, "from_env", classmethod(lambda cls: object()))
    monkeypatch.setattr(main, "generate_report", generate)
    monkeypatch.setattr(main.app.state, "inference_coordinator", InferenceCoordinator(), raising=False)

    async def exercise():
        meeting = await main.import_text(ImportTextRequest(filename="notes.txt", text="Original text"))
        storage.suspend_pending_final_summary_jobs()
        old_report = await main.generate_meeting_report(meeting.id)
        assert storage.get_meeting(meeting.id)["summary_kind"] is None
        with pytest.raises(HTTPException, match="502"):
            await main.generate_meeting_report(meeting.id, GenerateReportRequest(summary_kind="meeting"))
        assert storage.get_meeting(meeting.id)["summary_kind"] is None
        new_report = await main.generate_meeting_report(meeting.id, GenerateReportRequest(summary_kind="lesson"))
        assert storage.get_meeting(meeting.id)["summary_kind"] == "lesson"
        assert await main.list_reports(meeting.id) == [old_report, new_report]
        assert generated_kinds == [None, "meeting", "lesson"]

    asyncio.run(exercise())
