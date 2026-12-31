"""Single-worker, restartable final summary jobs."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import math
import os
from pathlib import Path
import uuid
from collections.abc import MutableMapping
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import Callable

from ..reports.progress import Progress
from ..reports.scene import infer_summary_kind
from ..reports.live import update_live_report
from ..reports.generator import ReportGenerationError, generate_report
from ..llm.openai_compatible import OpenAICompatibleClient
from ..schemas import ReportRevision, SummaryKind, TranscriptSegment
from ..resources.coordinator import InferenceCoordinator
from ..schemas import SummarySnapshot
from ..storage.db import Storage
from ..summarization.base import Summarizer

logger = logging.getLogger(__name__)
DEFAULT_CHECKPOINT_DIR = Path(__file__).resolve().parents[3] / "data" / "checkpoints"


def _checkpoint_dir() -> Path:
    env = os.environ.get("MEETINGBRO_CHECKPOINT_DIR", "").strip()
    return Path(env) if env else DEFAULT_CHECKPOINT_DIR


def _report_extra_kwargs() -> dict:
    extra = {}
    params = inspect.signature(generate_report).parameters
    if "fast_client" in params:
        fast_from_env = getattr(OpenAICompatibleClient, "from_env_fast", None)
        extra["fast_client"] = fast_from_env() if callable(fast_from_env) else None
    if "checkpoint_dir" in params:
        extra["checkpoint_dir"] = _checkpoint_dir()
    return extra


def _snapshots(meeting_id: str, language: str, segments, result: dict) -> list[SummarySnapshot]:
    if not isinstance(result, dict) or not isinstance(result.get('final_summary'), str) or not result['final_summary'].strip():
        raise ValueError('Final summary is empty or invalid')
    end = max(segment.end_time for segment in segments)
    chapters = []
    for item in result.get('chapters', []):
        if not isinstance(item, dict):
            continue
        try:
            start, finish = float(item.get('time_start', 0)), float(item.get('time_end', end))
            if not math.isfinite(start) or not math.isfinite(finish):
                continue
        except (TypeError, ValueError):
            continue
        start = max(0.0, min(start, end))
        finish = max(start, min(finish, end))
        chapters.append({'title': str(item.get('title') or 'Untitled chapter'), 'time_start': start,
                         'time_end': finish, 'summary': str(item.get('summary') or '')})
    actions = []
    for item in result.get('action_items', []):
        if not isinstance(item, dict) or not isinstance(item.get('text'), str) or not item['text'].strip():
            continue
        actions.append({'text': item['text'].strip(),
                        'assignee': str(item['assignee']) if item.get('assignee') else None,
                        'due': str(item['due']) if item.get('due') else None})
    now = datetime.now(timezone.utc)
    sources = [segment.id for segment in segments]
    return [SummarySnapshot(id=str(uuid.uuid4()), meeting_id=meeting_id, summary_type=kind,
                            time_start=0, time_end=end, language=language, content=content,
                            source_segment_ids=sources, is_latest=True, created_at=now, generation_method='llm')
            for kind, content in (('final_summary', result['final_summary'].strip()),
                                  ('chapter_list', json.dumps(chapters, ensure_ascii=False)),
                                  ('action_item_list', json.dumps(actions, ensure_ascii=False)))]


class FinalSummaryWorker:
    def __init__(self, storage: Storage, summarizer_factory: Callable[[], Summarizer],
                 coordinator: InferenceCoordinator | None = None, *, report_only: bool = False,
                 report_locks: MutableMapping[str, asyncio.Lock] | None = None):
        self.storage = storage
        self._factory = summarizer_factory
        self._coordinator = coordinator
        self._report_only = report_only
        self._report_locks = report_locks
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self.storage.recover_final_summary_jobs()
        self._task = asyncio.create_task(self._run())
        self._wake.set()

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def enqueue(self, meeting_id: str, language: str, vocabulary: str | None = None) -> dict:
        job = self.storage.queue_final_summary(str(uuid.uuid4()), meeting_id, language, vocabulary)
        self._wake.set()
        return job

    async def enqueue_text_import(self, segments: list[TranscriptSegment], filename: str, language: str,
                                  summary_kind: SummaryKind | None = None) -> None:
        await asyncio.to_thread(self.storage.create_text_import, segments, filename, language, str(uuid.uuid4()),
                                summary_kind)
        self._wake.set()

    async def _run(self) -> None:
        while True:
            self._wake.clear()
            if (self._coordinator is not None and self._coordinator.waiting_reason() is not None
                    and self.storage.has_queued_final_summary_job()):
                await asyncio.sleep(0.25)
                continue
            job = self.storage.claim_final_summary_job()
            if job is None:
                await self._wake.wait()
                continue
            lock = (self._report_locks.setdefault(job['meeting_id'], asyncio.Lock())
                    if self._report_locks is not None else nullcontext())
            async with lock:
                progress = Progress(job["meeting_id"])
                try:
                    segments = self.storage.list_segments(job['meeting_id'])
                    if not segments:
                        raise ValueError('Meeting has no saved transcript')
                    memory = [snap for snap in self.storage.list_snapshots(job['meeting_id'], 'meeting_memory')
                              if snap.generation_method == 'llm']
                    previous = memory[-1].content if memory else None
                    summarizer = self._factory() if not self._report_only else None
                    def finalize():
                        if self._report_only:
                            client = OpenAICompatibleClient.from_env()
                            if client is None:
                                raise ReportGenerationError('No summary model is configured', code='model_not_configured')
                            # The interactive document is the final summary. Do not
                            # pay for a second, parallel summary of the same meeting.
                            kind = job['summary_kind'] or infer_summary_kind(segments)
                            return None, generate_report(segments, language=job['language'], client=client,
                                                         summary_kind=kind, progress=progress, **_report_extra_kwargs())
                        # An unconfigured provider is a retryable failure, not a successful LLM job.
                        assert summarizer is not None
                        ensure = getattr(summarizer, '_ensure_client', None)
                        if ensure is not None and ensure() is None:
                            raise ReportGenerationError('No summary model is configured', code='model_not_configured')
                        if getattr(summarizer, 'generation_method', 'unknown') != 'llm':
                            raise RuntimeError('A model-backed summarizer is required')
                        result = summarizer.finalize_meeting(segments, language=job['language'],
                                                           vocabulary=job['vocabulary'], meeting_memory=previous)
                        client = OpenAICompatibleClient.from_env()
                        document = generate_report(segments, language=job['language'], client=client, summary_kind=job['summary_kind'] or infer_summary_kind(segments), progress=progress, **_report_extra_kwargs()) if client else None
                        return result, document
                    result, document = (await self._coordinator.run(finalize) if self._coordinator is not None
                              else await asyncio.to_thread(finalize))
                    progress.begin("saving")
                    snapshots = _snapshots(job['meeting_id'], job['language'], segments, result) if result is not None else []
                    # Commit the HTML document, snapshots and success status together.
                    report = None
                    if document is not None:
                        report = ReportRevision(report_id=str(uuid.uuid4()), meeting_id=job['meeting_id'],
                            report_type='meeting', revision=1, document=document, created_at=datetime.now(timezone.utc))
                    if self.storage.complete_final_summary_job(job['id'], snapshots, report) and document is None and snapshots:
                        try:
                            update_live_report(self.storage, snapshots[0])
                        except Exception:
                            logger.exception('Final summary saved but report update failed')
                except asyncio.CancelledError:
                    raise
                except ReportGenerationError as exc:
                    logger.warning('Final summary job failed code=%s location=%s', exc.code, exc.location)
                    self.storage.fail_final_summary_job(job['id'], str(exc), error_code=exc.code, error_location=exc.location)
                except Exception as exc:
                    logger.warning('Final summary job failed: %s', exc)
                    self.storage.fail_final_summary_job(job['id'], f'{type(exc).__name__}: {exc}')
                finally:
                    progress.close()
            del lock  # The next wait should not keep this meeting's lock alive.
