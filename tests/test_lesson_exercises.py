import asyncio
import copy
import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request

from meetingbro.exercises import ExerciseRequest, _chapter_evidence, _completed_lesson, generate_exercise, list_exercises
from meetingbro.llm.openai_compatible import OpenAICompatibleClient
from meetingbro.main import app
from meetingbro.reports.v2_schema import SummaryReportV2
from meetingbro.resources.coordinator import InferenceCoordinator
from meetingbro.schemas import ReportRevision, TranscriptSegment
from meetingbro.storage.db import Storage


EVIDENCE = {
    "intro": "Das Verb steht im Hauptsatz an zweiter Stelle.",
    "followup": "Im Nebensatz steht das Verb am Ende.",
    "complaint": "投訴信嘅標題，首先投訴兩個字要出到嚟。",
}
VALID = {
    "question": "Wo steht das Verb im Hauptsatz?",
    "options": ["An erster Stelle", "An zweiter Stelle", "Am Ende", "An dritter Stelle"],
    "correct_index": 1,
    "explanation": "Im Hauptsatz folgt das Verb auf das erste Satzglied.",
    "excerpt_id": 0,
}


@pytest.fixture
def exercise_context(tmp_path, monkeypatch):
    storage = Storage(tmp_path / "exercises.sqlite")
    storage.create_meeting("lesson", "de", "lesson")
    for i, (segment_id, text) in enumerate(EVIDENCE.items()):
        storage.insert_segment(TranscriptSegment(
            id=segment_id, meeting_id="lesson", start_time=i * 10, end_time=(i + 1) * 10,
            text=text, original_language="de", confidence=1, created_at=datetime.now(timezone.utc),
        ))
    doc = SummaryReportV2(
        archetype="lecture_knowledge", theme="ocean_blue", language="de", summary_kind="lesson",
        meta={"icon": "DE", "category": "Grammatik", "title": "Satzstellung", "lead": "Haupt- und Nebensätze"},
        parts=[{
            "part_id": part_id,
            "part_number": i,
            "part_title": part_id,
            "blocks": [{
                "type": "callout_quote", "label": "Satzstellung", "headline": "Das Verb", "body": text,
                "variant": "primary", "source_refs": [{"segment_id": part_id, "quote": text}],
            }],
        } for i, (part_id, text) in enumerate(EVIDENCE.items(), 1)],
    )

    def save_revision(number, document=doc):
        storage.insert_report_revision(ReportRevision(
            report_id="report", meeting_id="lesson", report_type="meeting", revision=number,
            document=document, created_at=datetime.now(timezone.utc),
        ))

    save_revision(1)
    storage.end_meeting("lesson")
    save_revision(2)
    save_revision(3)
    save_revision(4, doc.model_copy(update={"summary_kind": None}))
    monkeypatch.setattr(app.state, "storage", storage, raising=False)
    monkeypatch.setattr(app.state, "inference_coordinator", InferenceCoordinator(), raising=False)
    monkeypatch.setattr(app.state, "exercise_tasks", {}, raising=False)
    request = Request({"type": "http", "app": app})
    yield storage, request
    storage.close()


def test_lesson_accepts_legacy_naive_timestamps(exercise_context, monkeypatch):
    storage, _ = exercise_context
    meeting = storage.get_meeting("lesson")
    meeting["ended_at"] = datetime.fromisoformat(meeting["ended_at"]).replace(tzinfo=None).isoformat()
    monkeypatch.setattr(storage, "get_meeting", lambda _: meeting)
    monkeypatch.setattr(storage, "get_final_summary_job", lambda _: {"created_at": "2100-01-01T00:00:00+00:00"})
    assert _completed_lesson(storage, "lesson", "report", 2).summary_kind == "lesson"


def test_evidence_budget_stops_before_cutting_a_quote(exercise_context, monkeypatch):
    from meetingbro import exercises

    storage, _ = exercise_context
    doc = _completed_lesson(storage, "lesson", "report", 2)
    first, second = doc.parts[:2]
    chapter = first.model_copy(update={"blocks": first.blocks + second.blocks})
    monkeypatch.setattr(exercises, "MAX_EVIDENCE_CHARS", len(EVIDENCE["intro"]) + 3)
    assert _chapter_evidence(storage, "lesson", chapter) == [EVIDENCE["intro"]]


def test_exercise_generation_and_revision_scoped_storage(exercise_context, monkeypatch, tmp_path):
    storage, request = exercise_context
    prompts = []
    verifications = []

    class Client:
        def chat(self, *, system, user, single_attempt, **kwargs):
            assert single_attempt
            payload = json.loads(user)
            if "excerpt" in payload:
                verifications.append(payload)
                assert set(payload) == {"excerpt", "question", "options"}
                assert payload["excerpt"] == EVIDENCE["intro"]
                return json.dumps({"supported_indices": [1]})
            assert "German" in system
            prompts.append(payload)
            return json.dumps(VALID)

    monkeypatch.setattr(OpenAICompatibleClient, "from_env", classmethod(lambda cls: Client()))
    body = ExerciseRequest(part_id="intro", request_id=uuid4())

    async def run():
        assert await list_exercises(request, "lesson", "report", 2) == []
        assert prompts == verifications == []
        one, two = await asyncio.gather(
            generate_exercise(request, "lesson", "report", 2, body),
            generate_exercise(request, "lesson", "report", 2, body),
        )
        assert one == two
        assert one["source_quote"] == EVIDENCE["intro"]
        assert len(prompts) == len(verifications) == 1
        assert prompts[0]["evidence"] == [[0, EVIDENCE["intro"]]]
        assert "excerpt_id" not in one
        assert await generate_exercise(request, "lesson", "report", 2, body) == one
        with pytest.raises(HTTPException) as error:
            await generate_exercise(request, "lesson", "report", 2, body.model_copy(update={"part_id": "followup"}))
        assert error.value.status_code == 409
        assert len(prompts) == len(verifications) == 1
        assert await list_exercises(request, "lesson", "report", 2) == [one]
        assert await list_exercises(request, "lesson", "report", 3) == []
        other_revision = await generate_exercise(request, "lesson", "report", 3, body)
        assert other_revision["id"] != one["id"]
        later = await generate_exercise(request, "lesson", "report", 2, ExerciseRequest(part_id="intro", request_id=uuid4()))
        assert later["id"] != one["id"]
        assert prompts[-1]["previous_questions"] == [one["question"]]
        assert await list_exercises(request, "lesson", "report", 2) == [one, later]
        reopened = Storage(tmp_path / "exercises.sqlite")
        try:
            assert reopened.list_lesson_exercises("report", 2) == [one, later]
        finally:
            reopened.close()
        storage.delete_meeting("lesson")
        assert storage.list_lesson_exercises("report", 2) == []

    asyncio.run(run())


@pytest.mark.parametrize("updates", [
    {"options": ["", "Two"]},
    {"options": ["two", "TWO"]},
    {"correct_index": 6},
    {"correct_index": True},
    {"excerpt_id": -1},
    {"excerpt_id": 1},
    {"excerpt_id": True},
    {"excerpt_id": "0"},
])
def test_exercise_rejects_invalid_model_output(exercise_context, monkeypatch, updates):
    _, request = exercise_context
    candidate = copy.deepcopy(VALID)
    candidate.update(updates)

    class Client:
        def chat(self, **kwargs):
            return json.dumps(candidate)

    monkeypatch.setattr(OpenAICompatibleClient, "from_env", classmethod(lambda cls: Client()))

    async def run():
        body = ExerciseRequest(part_id="intro", request_id=uuid4())
        with pytest.raises(HTTPException) as error:
            await generate_exercise(request, "lesson", "report", 2, body)
        assert error.value.status_code == 502
        assert error.value.detail == "invalid_exercise_response"
        assert await list_exercises(request, "lesson", "report", 2) == []

    asyncio.run(run())


@pytest.mark.parametrize("supported", [[], [0, 1], [1]])
def test_exercise_requires_one_matching_supported_option(exercise_context, monkeypatch, supported):
    _, request = exercise_context
    candidate = {
        "question": "投訴信標題必須包含哪兩個關鍵字？",
        "options": ["投訴與理由", "投訴與對象", "投訴與事件", "投訴與態度"],
        "correct_index": 0,
        "explanation": "投訴與理由是最符合教材的選項。",
        "excerpt_id": 0,
    }
    calls = []

    class Client:
        def chat(self, *, system, user, single_attempt, **kwargs):
            assert single_attempt
            payload = json.loads(user)
            calls.append(payload)
            if "excerpt" in payload:
                assert set(payload) == {"question", "options", "excerpt"}
                assert payload["excerpt"] == EVIDENCE["complaint"]
                return json.dumps({"supported_indices": supported})
            assert ("previous draft" in system) == (len(calls) > 1)
            return json.dumps(candidate)

    monkeypatch.setattr(OpenAICompatibleClient, "from_env", classmethod(lambda cls: Client()))

    async def run():
        body = ExerciseRequest(part_id="complaint", request_id=uuid4())
        with pytest.raises(HTTPException) as error:
            await generate_exercise(request, "lesson", "report", 2, body)
        assert error.value.status_code == 502
        assert error.value.detail == "invalid_exercise_response"
        assert len(calls) == 4
        assert await list_exercises(request, "lesson", "report", 2) == []
        assert len(calls) == 4

    asyncio.run(run())


def test_exercise_saves_only_the_verified_replacement(exercise_context, monkeypatch):
    _, request = exercise_context
    calls = []

    class Client:
        def chat(self, *, system, user, **kwargs):
            payload = json.loads(user)
            calls.append(payload)
            if "excerpt" in payload:
                return json.dumps({"supported_indices": [] if len(calls) == 2 else [1]})
            candidate = {**VALID, "question": "Unverified question"} if len(calls) == 1 else VALID
            return json.dumps(candidate)

    monkeypatch.setattr(OpenAICompatibleClient, "from_env", classmethod(lambda cls: Client()))

    async def run():
        body = ExerciseRequest(part_id="intro", request_id=uuid4())
        exercise = await generate_exercise(request, "lesson", "report", 2, body)
        assert exercise["question"] == VALID["question"]
        assert await list_exercises(request, "lesson", "report", 2) == [exercise]
        assert await generate_exercise(request, "lesson", "report", 2, body) == exercise
        assert len(calls) == 4

    asyncio.run(run())


def test_only_completed_lesson_revisions_offer_exercises(exercise_context, monkeypatch):
    storage, request = exercise_context
    storage.create_meeting("other", summary_kind="meeting")

    def unexpected_model(cls):
        pytest.fail("Reading or rejecting invalid exercises must not initialize the model")

    monkeypatch.setattr(OpenAICompatibleClient, "from_env", classmethod(unexpected_model))
    assert "/meetings/{meeting_id}/reports/{report_id}/{revision}/exercises" in app.openapi()["paths"]

    async def run():
        body = ExerciseRequest(part_id="intro", request_id=uuid4())
        for meeting_id, revision, status in [("lesson", 1, 409), ("lesson", 4, 409), ("other", 2, 404)]:
            with pytest.raises(HTTPException) as error:
                await list_exercises(request, meeting_id, "report", revision)
            assert error.value.status_code == status
            with pytest.raises(HTTPException) as error:
                await generate_exercise(request, meeting_id, "report", revision, body)
            assert error.value.status_code == status
        with pytest.raises(HTTPException) as error:
            await generate_exercise(request, "lesson", "report", 2, body.model_copy(update={"part_id": "unknown"}))
        assert error.value.status_code == 404
        assert await list_exercises(request, "lesson", "report", 2) == []

    asyncio.run(run())
