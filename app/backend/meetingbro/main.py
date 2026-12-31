from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
import sqlite3
import urllib.error
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Optional
from weakref import WeakValueDictionary

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel

from .asr.base import ASRAdapter
from .asr.factory import build_formal_asr, qwen_model_size
from .audio import AudioSource, MicrophoneSource, MixedAudioSource, SystemAudioLoopbackSource, WavFileSource
from .audio.devices import enumerate_audio_devices
from .exporter import export_meeting
from .hardware import HardwareProfile, detect_hardware_profile
from .jobs.final_summary import FinalSummaryWorker
from .local_access import LocalAccessMiddleware, matches_token, valid_token
from .llm.connection_check import ModelEndpointError, endpoint_parts, open_public_https
from .llm.openai_compatible import (
    LLMResponseError,
    OpenAICompatibleClient,
    OpenAICompatibleConfig,
    _load_dotenv_if_present,
    _open_local_model,
    is_local_ollama_url,
    list_lm_studio_models,
    lm_studio_base_url,
    lm_studio_selected_in_env,
    uses_lm_studio,
)
from .reports.progress import Progress, current_progress
from .reports.scene import infer_summary_kind
from .reports.generator import ReportGenerationError, generate_report
from .resources.coordinator import InferenceCoordinator
from .schemas import (
    CreateNoteRequest,
    ErrorPayload,
    ExportMeetingRequest,
    ExportMeetingResponse,
    GenerateReportRequest,
    ImportTextRequest,
    LanguageCode,
    MeetingListItem,
    Note,
    ReportRevision,
    SessionStatePayload,
    SummaryKind,
    SummarySnapshot,
    TranscriptSegment,
)
from .session.manager import SessionConfig, SessionManager
from .session.registry import SessionRegistry
from .session.profiles import DEFAULT_RUNTIME_PROFILE, normalize_runtime_profile, runtime_profile_defaults
from .storage.db import Storage
from .summarization.llm import LLMSummarizer
from .translation.llm import LLMTranslator

logger = logging.getLogger("meetingbro")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "meetingbro.db"
DEFAULT_EXPORT_ROOT = PROJECT_ROOT / "exports"
DEFAULT_CHECKPOINT_DIR = PROJECT_ROOT / "data" / "checkpoints"
MAX_TEXT_IMPORT_BYTES = 256 * 1024
MAX_SUBTITLE_IMPORT_BYTES = 16 * 1024 * 1024
TEXT_IMPORT_SEGMENT_CHARS = 8_000
DEFAULT_DIARIZATION_MODEL = (
    PROJECT_ROOT / "models" / "speaker-embedding" / "3dspeaker_campplus_sv_zh-cn_16k-common.onnx"
)
DEFAULT_PREVIEW_QWEN_DIR = PROJECT_ROOT / "models" / "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25"


def _resolve_qwen_model_dir() -> Path:
    """Resolve the Qwen3 preview model dir (env override or the bundled default)."""
    env = os.environ.get("MEETINGBRO_PREVIEW_QWEN3_MODEL_DIR", "").strip()
    if not env:
        return DEFAULT_PREVIEW_QWEN_DIR
    path = Path(env)
    return path if path.is_absolute() else PROJECT_ROOT / path


def _recommended_asr_executor_workers() -> int:
    # SessionManager drives at most one ASR call at a time per session, so more
    # than one ASR worker per session adds thread overhead without throughput gain.
    return 1


def _llm_resource_mode() -> str:
    mode = os.environ.get("MEETINGBRO_LLM_RESOURCE_MODE", "balanced").strip().lower()
    return mode if mode in {"realtime", "balanced", "post_recording"} else "balanced"


def _recommended_preview_asr_executor_workers() -> int:
    return 1


def _build_diarizer(hardware: HardwareProfile | None):
    """Build the speaker diarizer, or None when disabled (the default).

    Speaker diarization is opt-in (MEETINGBRO_DIARIZATION_ENABLED). The neural
    backend uses a sherpa-onnx speaker-embedding model for reliable cross-window
    identity; if the model is missing or fails to load it falls back to the
    dependency-free energy heuristic so a session never breaks over diarization.
    """
    if not _env_bool("MEETINGBRO_DIARIZATION_ENABLED", False):
        return None

    backend = os.environ.get("MEETINGBRO_DIARIZATION_BACKEND", "neural").strip().lower()
    if backend == "neural":
        model = os.environ.get("MEETINGBRO_DIARIZATION_MODEL", "").strip() or str(DEFAULT_DIARIZATION_MODEL)
        if Path(model).exists():
            try:
                from .diarization.neural import NeuralDiarizer

                diarizer = NeuralDiarizer(
                    model_path=model,
                    threshold=_env_float("MEETINGBRO_DIARIZATION_THRESHOLD", 0.5),
                    num_threads=_env_int("MEETINGBRO_DIARIZATION_NUM_THREADS", 1),
                    provider=_env_str_auto("MEETINGBRO_DIARIZATION_PROVIDER", "cpu"),
                )
                diarizer.ensure_loaded()
                logger.info("speaker diarization enabled (neural, model=%s)", Path(model).name)
                return diarizer
            except Exception as exc:
                logger.warning("neural diarizer load failed (%s); falling back to energy", exc)
        else:
            logger.warning(
                "diarization model not found at %s; falling back to energy diarizer", model
            )

    from .diarization.energy import EnergyDiarizer

    logger.info("speaker diarization enabled (energy heuristic)")
    return EnergyDiarizer()


def _recommended_summary_executor_workers() -> int:
    cores = os.cpu_count() or 4
    if cores >= 12:
        return 2
    return 1


def _recommended_translation_executor_workers() -> int:
    return 2


def _env_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        logger.warning("invalid %s=%r, using default %.3f", name, value, default)
        return default


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        logger.warning("invalid %s=%r, using default %d", name, value, default)
        return default


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    logger.warning("invalid %s=%r, using default %s", name, value, default)
    return default


def _env_str_auto(name: str, default: str) -> str:
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip()
    if not normalized or normalized.lower() == "auto":
        return default
    return normalized


def _profile_value(profile: dict[str, object], key: str, env_name: str, default: object) -> object:
    if env_name in os.environ:
        return os.environ[env_name]
    return profile.get(key, default)


def _profile_float(profile: dict[str, object], key: str, env_name: str, default: float) -> float:
    value = _profile_value(profile, key, env_name, default)
    try:
        return float(value)
    except (TypeError, ValueError):
        logger.warning("invalid %s/%s=%r, using default %.3f", key, env_name, value, default)
        return default


def _profile_bool(profile: dict[str, object], key: str, env_name: str, default: bool) -> bool:
    value = _profile_value(profile, key, env_name, default)
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    logger.warning("invalid %s/%s=%r, using default %s", key, env_name, value, default)
    return default


def _runtime_settings_from_profile(profile_name: str) -> dict[str, object]:
    profile = runtime_profile_defaults(profile_name)
    return {
        "asr_accumulation_seconds": _profile_float(profile, "asr_accumulation_seconds", "MEETINGBRO_ASR_ACCUM_SECONDS", 1.5),
        "asr_early_flush_enabled": _profile_bool(profile, "asr_early_flush_enabled", "MEETINGBRO_ASR_EARLY_FLUSH_ENABLED", True),
        "asr_early_flush_min_seconds": _profile_float(profile, "asr_early_flush_min_seconds", "MEETINGBRO_ASR_EARLY_FLUSH_MIN_SECONDS", 0.8),
        "silence_commit_min_confidence": _profile_float(profile, "silence_commit_min_confidence", "MEETINGBRO_SILENCE_COMMIT_MIN_CONFIDENCE", 0.75),
        "silence_commit_min_duration_seconds": _profile_float(profile, "silence_commit_min_duration_seconds", "MEETINGBRO_SILENCE_COMMIT_MIN_DURATION_SECONDS", 0.6),
        "pre_vad_enabled": _profile_bool(profile, "pre_vad_enabled", "MEETINGBRO_PRE_VAD_ENABLED", True),
        "pre_vad_trailing_silence_seconds": _profile_float(profile, "pre_vad_trailing_silence_seconds", "MEETINGBRO_PRE_VAD_TRAILING_SILENCE_SECONDS", 0.45),
        "pre_vad_adaptive_trailing_silence_enabled": _profile_bool(profile, "pre_vad_adaptive_trailing_silence_enabled", "MEETINGBRO_PRE_VAD_ADAPTIVE_TRAILING_SILENCE_ENABLED", True),
        "pre_vad_adaptive_fast_trailing_silence_seconds": _profile_float(profile, "pre_vad_adaptive_fast_trailing_silence_seconds", "MEETINGBRO_PRE_VAD_ADAPTIVE_FAST_TRAILING_SILENCE_SECONDS", 0.30),
        "language_lock_enabled": _profile_bool(profile, "language_lock_enabled", "MEETINGBRO_LANGUAGE_LOCK_ENABLED", False),
        "weak_speech_rescue_enabled": _profile_bool(profile, "weak_speech_rescue_enabled", "MEETINGBRO_WEAK_SPEECH_RESCUE_ENABLED", True),
        "weak_speech_rescue_fast_window_seconds": _profile_float(profile, "weak_speech_rescue_fast_window_seconds", "MEETINGBRO_WEAK_SPEECH_RESCUE_FAST_WINDOW_SECONDS", 2.5),
        "resource_governor_policy": str(_profile_value(profile, "resource_governor_policy", "MEETINGBRO_RESOURCE_GOVERNOR_POLICY", "balanced")),
        "resource_pressure_rtf_threshold": _profile_float(profile, "resource_pressure_rtf_threshold", "MEETINGBRO_RESOURCE_PRESSURE_RTF_THRESHOLD", 0.9),
        "resource_critical_rtf_threshold": _profile_float(profile, "resource_critical_rtf_threshold", "MEETINGBRO_RESOURCE_CRITICAL_RTF_THRESHOLD", 1.25),
        "resource_pressure_backlog_seconds": _profile_float(profile, "resource_pressure_backlog_seconds", "MEETINGBRO_RESOURCE_PRESSURE_BACKLOG_SECONDS", 3.0),
        "resource_critical_backlog_seconds": _profile_float(profile, "resource_critical_backlog_seconds", "MEETINGBRO_RESOURCE_CRITICAL_BACKLOG_SECONDS", 6.0),
        "rolling_window_seconds": _profile_float(profile, "rolling_window_seconds", "MEETINGBRO_ROLLING_WINDOW_SECONDS", 180.0),
        "summary_tail_seconds": _profile_float(profile, "summary_tail_seconds", "MEETINGBRO_SUMMARY_TAIL_SECONDS", 120.0),
        "rolling_interval_seconds": _profile_float(profile, "rolling_interval_seconds", "MEETINGBRO_ROLLING_INTERVAL_SECONDS", 60.0),
        "memory_interval_seconds": _profile_float(profile, "memory_interval_seconds", "MEETINGBRO_MEMORY_INTERVAL_SECONDS", 120.0),
        "cumulative_interval_seconds": _profile_float(profile, "cumulative_interval_seconds", "MEETINGBRO_CUMULATIVE_INTERVAL_SECONDS", 180.0),
        "refinement_interval_seconds": _profile_float(profile, "refinement_interval_seconds", "MEETINGBRO_REFINEMENT_INTERVAL_SECONDS", 180.0),
        "min_segments_for_rolling": int(_profile_value(profile, "min_segments_for_rolling", "MEETINGBRO_MIN_SEGMENTS_FOR_ROLLING", 1)),
        "min_segments_for_memory": int(_profile_value(profile, "min_segments_for_memory", "MEETINGBRO_MIN_SEGMENTS_FOR_MEMORY", 3)),
        "min_segments_for_cumulative": int(_profile_value(profile, "min_segments_for_cumulative", "MEETINGBRO_MIN_SEGMENTS_FOR_CUMULATIVE", 3)),
        "min_segments_for_refinement": int(_profile_value(profile, "min_segments_for_refinement", "MEETINGBRO_MIN_SEGMENTS_FOR_REFINEMENT", 2)),
        "live_translation_backfill_limit": int(_profile_value(profile, "live_translation_backfill_limit", "MEETINGBRO_LIVE_TRANSLATION_BACKFILL_LIMIT", 20)),
        "live_translation_max_pending": int(_profile_value(profile, "live_translation_max_pending", "MEETINGBRO_LIVE_TRANSLATION_MAX_PENDING", 12)),
        "live_translation_safeguard_max_pending": int(_profile_value(profile, "live_translation_safeguard_max_pending", "MEETINGBRO_LIVE_TRANSLATION_SAFEGUARD_MAX_PENDING", 4)),
        "fast_preview_enabled": _profile_bool(profile, "fast_preview_enabled", "MEETINGBRO_FAST_PREVIEW_ENABLED", True),
    }


def _chunk_seconds_for_profile(profile_name: str) -> float:
    profile = runtime_profile_defaults(profile_name)
    return _profile_float(profile, "chunk_seconds", "MEETINGBRO_CHUNK_SECONDS", 0.5)


def _language_lock_enabled_for_speech(forced_language: Optional[str]) -> bool:
    return forced_language in {"zh", "en", "de"}


def _resolve_preview_runtime(
    *,
    profile_settings: dict[str, object],
    preview_asr: Optional[ASRAdapter],
    preview_backend_name: str,
    preview_device: Optional[str],
    formal_device: str,
) -> tuple[Optional[ASRAdapter], str, Optional[str]]:
    if bool(profile_settings.get("fast_preview_enabled", True)):
        return preview_asr, preview_backend_name, preview_device
    return None, "shared", formal_device


def _configured_preview_runtime(
    hardware: HardwareProfile | None,
    *,
    formal_device: str,
) -> tuple[str, str]:
    return "shared", formal_device


def _should_load_preview_asr(
    *,
    profile_settings: dict[str, object],
    preview_backend_name: str,
) -> bool:
    return bool(profile_settings.get("fast_preview_enabled", True)) and preview_backend_name != "shared"


def _enforce_performance_requires_qwen(
    profile_name: str,
    *,
    preview_backend_name: str,
) -> tuple[str, Optional[str]]:
    if profile_name == "performance" and preview_backend_name != "qwen3":
        return (
            "balanced",
            "performance mode requires Qwen preview backend; switched to Balanced",
        )
    return profile_name, None


def _maybe_start_preview_prewarm(
    app: FastAPI,
    *,
    preview_asr: Optional[ASRAdapter],
    preview_backend_name: str,
    profile_name: str,
    reason: str,
) -> None:
    if not (
        preview_backend_name == "qwen3"
        and preview_asr is not None
        and _env_bool("MEETINGBRO_PREVIEW_QWEN3_PREWARM", True)
        and hasattr(preview_asr, "prewarm")
    ):
        app.state.preview_asr_prewarm_future = None
        return

    loop = asyncio.get_running_loop()
    prewarm_future = loop.run_in_executor(None, preview_asr.prewarm)  # type: ignore[attr-defined]

    def _log_preview_prewarm_done(task) -> None:
        try:
            task.result()
        except Exception as exc:
            logger.warning("Qwen3 preview ASR prewarm failed: %s", exc)
        else:
            logger.info("Qwen3 preview ASR prewarm completed")

    prewarm_future.add_done_callback(_log_preview_prewarm_done)
    app.state.preview_asr_prewarm_future = prewarm_future
    logger.info(
        "starting Qwen3 preview ASR prewarm reason=%s runtime_profile=%s",
        reason,
        profile_name,
    )


async def _ensure_preview_asr_loaded(app: FastAPI, *, profile_name: str) -> None:
    if getattr(app.state, "preview_asr", None) is not None:
        return
    if getattr(app.state, "preview_asr_backend_name", "shared") == "shared":
        return

    async with app.state.preview_asr_build_lock:
        if getattr(app.state, "preview_asr", None) is not None:
            return

        preview_asr = _build_preview_asr(
            getattr(app.state, "hardware_profile", None),
            formal_asr=getattr(app.state, "asr", None),
        )
        app.state.preview_asr = preview_asr
        if preview_asr is None:
            app.state.preview_asr_backend_name = "shared"
            app.state.preview_asr_device = getattr(app.state, "formal_asr_device", "cpu")
            app.state.preview_asr_prewarm_future = None
            return

        logger.info(
            "loaded preview ASR on demand runtime_profile=%s backend=%s device=%s",
            profile_name,
            app.state.preview_asr_backend_name,
            app.state.preview_asr_device,
        )
        _maybe_start_preview_prewarm(
            app,
            preview_asr=preview_asr,
            preview_backend_name=app.state.preview_asr_backend_name,
            profile_name=profile_name,
            reason="on_demand",
        )


def _build_preview_asr(hardware=None, formal_asr=None):
    # Qwen preview always reuses the selected formal model.
    return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    _load_dotenv_if_present()
    hardware = detect_hardware_profile()
    startup_runtime_profile = normalize_runtime_profile(
        os.environ.get("MEETINGBRO_RUNTIME_PROFILE")
        or getattr(hardware, "recommended_runtime_profile", DEFAULT_RUNTIME_PROFILE)
    )
    startup_profile_settings = _runtime_settings_from_profile(startup_runtime_profile)
    storage = Storage(Path(os.environ.get("MEETINGBRO_DB", str(DEFAULT_DB_PATH))))
    asr_size = "1.7B" if os.environ.get("MEETINGBRO_ASR_MODEL") == "cantonese-hk-gguf" else qwen_model_size()
    asr, asr_engine, asr_device, asr_compute_type = build_formal_asr(hardware)
    _preview_asr_backend_name, _preview_asr_device = _configured_preview_runtime(
        hardware,
        formal_device=asr_device,
    )
    preview_asr = None
    if _should_load_preview_asr(
        profile_settings=startup_profile_settings,
        preview_backend_name=_preview_asr_backend_name,
    ):
        preview_asr = _build_preview_asr(hardware, formal_asr=asr)
    app.state.storage = storage
    app.state.sessions = SessionRegistry()
    backlog_limit = max(0.0, _env_float("MEETINGBRO_LLM_ASR_BACKLOG_SECONDS", 0.5))
    if _llm_resource_mode() == "realtime":
        backlog_limit = min(backlog_limit, 0.1)
    app.state.inference_coordinator = InferenceCoordinator(
        minimum_free_percent=max(0.0, min(100.0, _env_float("MEETINGBRO_LLM_MIN_MEMORY_FREE_PERCENT", 10.0))),
        backlog_seconds=backlog_limit,
    )
    app.state.inference_coordinator.start()
    # Launching the app must not resume legacy paid jobs without a user request.
    storage.suspend_pending_final_summary_jobs()
    app.state.report_locks = WeakValueDictionary()
    app.state.final_summary_worker = FinalSummaryWorker(
        storage, LLMSummarizer, app.state.inference_coordinator, report_only=True,
        report_locks=app.state.report_locks,
    )
    app.state.final_summary_worker.start()
    app.state.hardware_profile = hardware
    app.state.asr = asr
    app.state.asr_engine = asr_engine
    app.state.runtime_hardware_label = f"{asr_device}/{hardware.cpu_count}c"
    app.state.runtime_hardware_summary = f"{asr_engine} / {asr_device}; preview {_preview_asr_backend_name}"
    app.state.formal_asr_device = asr_device
    app.state.asr_size = asr_size
    app.state.asr_compute_type = asr_compute_type
    app.state.preview_asr = preview_asr
    app.state.preview_asr_backend_name = _preview_asr_backend_name
    app.state.preview_asr_device = _preview_asr_device
    app.state.preview_asr_build_lock = asyncio.Lock()
    # Speaker diarization is opt-in and shared across sessions (reset per session
    # in the WS handler); None when disabled.
    app.state.diarizer = _build_diarizer(hardware)
    # Readiness state surfaced via /health so the desktop app can show a
    # "preparing speech model" screen instead of a hung UI on first run (the
    # Qwen model loads lazily and can take time on the first run).
    app.state.ready = False
    app.state.ready_phase = "loading_model"
    app.state.ready_detail = None
    if preview_asr is not None:
        _maybe_start_preview_prewarm(
            app,
            preview_asr=preview_asr,
            preview_backend_name=_preview_asr_backend_name,
            profile_name=startup_runtime_profile,
            reason="startup",
        )
    else:
        if _preview_asr_backend_name != "shared" and not bool(startup_profile_settings.get("fast_preview_enabled", True)):
            logger.info(
                "skipping preview ASR load because runtime profile %s disables fast preview",
                startup_runtime_profile,
            )
        app.state.preview_asr_prewarm_future = None
    logger.info(
        "MeetingBro backend starting db=%s hardware=%s hardware_summary=%s asr_size=%s asr_device=%s compute=%s beam=%d cpu_threads=%d asr_workers=%d preview_backend=%s preview_device=%s preview_compute=%s preview_asr_workers=%d preview_loaded=%s chunk=%.2fs accum=%.2fs silence_rms=%.4f audio_conditioning=%s denoise=%s pre_vad=%s pre_vad_conditioning=%s pre_vad_threshold=%.2f pre_vad_energy_rms=%.4f pre_vad_max=%.1fs weak_rescue=%s weak_rescue_rms=%.4f..%.4f language_lock=%s asr_retry=%s asr_safeguard=%s safeguard_rtf=%.2f suspicious_no_speech=%.2f suspicious_avg_logprob=%.2f suspicious_compression=%.2f mixed_mic_gain=%.2f mixed_system_gain=%.2f mixed_auto_balance=%s mixed_max_mic_boost=%.2f asr_workers=%d summary_workers=%d translation_workers=%d translation_backfill=%d translation_max_pending=%d",
        storage._db_path,
        hardware.label,
        hardware.summary,
        asr_size,
        asr_device,
        asr_compute_type,
        _env_int("MEETINGBRO_ASR_BEAM_SIZE", 1),
        _env_int("MEETINGBRO_ASR_CPU_THREADS", 0),
        _env_int("MEETINGBRO_ASR_NUM_WORKERS", 1),
        _preview_asr_backend_name,
        _preview_asr_device,
        _env_str_auto("MEETINGBRO_PREVIEW_WHISPER_COMPUTE_TYPE", "int8"),
        _env_int(
            "MEETINGBRO_PREVIEW_ASR_EXECUTOR_WORKERS",
            _recommended_preview_asr_executor_workers(),
        ),
        preview_asr is not None,
        _env_float("MEETINGBRO_CHUNK_SECONDS", 0.5),
        _env_float("MEETINGBRO_ASR_ACCUM_SECONDS", 1.5),
        _env_float("MEETINGBRO_SILENCE_RMS_THRESHOLD", 0.002),
        _env_bool("MEETINGBRO_AUDIO_CONDITIONING_ENABLED", True),
        _env_bool("MEETINGBRO_DENOISE_ENABLED", False),
        _env_bool("MEETINGBRO_PRE_VAD_ENABLED", True),
        _env_bool("MEETINGBRO_PRE_VAD_CONDITIONING_ENABLED", True),
        _env_float("MEETINGBRO_PRE_VAD_THRESHOLD", 0.38),
        _env_float("MEETINGBRO_PRE_VAD_ENERGY_RMS_THRESHOLD", 0.005),
        _env_float("MEETINGBRO_PRE_VAD_MAX_SEGMENT_SECONDS", 8.0),
        _env_bool("MEETINGBRO_WEAK_SPEECH_RESCUE_ENABLED", True),
        _env_float("MEETINGBRO_WEAK_SPEECH_RESCUE_RMS_MIN", 0.0008),
        _env_float("MEETINGBRO_WEAK_SPEECH_RESCUE_RMS_MAX", 0.02),
        _env_bool("MEETINGBRO_LANGUAGE_LOCK_ENABLED", False),
        _env_bool("MEETINGBRO_ASR_RETRY_ENABLED", True),
        _env_bool("MEETINGBRO_ASR_SAFEGUARD_ENABLED", True),
        _env_float("MEETINGBRO_ASR_SAFEGUARD_RTF_THRESHOLD", 0.9),
        _env_float("MEETINGBRO_SUSPICIOUS_SEGMENT_NO_SPEECH_PROB", 0.6),
        _env_float("MEETINGBRO_SUSPICIOUS_SEGMENT_AVG_LOGPROB", -0.9),
        _env_float("MEETINGBRO_SUSPICIOUS_SEGMENT_COMPRESSION_RATIO", 2.1),
        _env_float("MEETINGBRO_MIXED_MIC_GAIN", 1.2),
        _env_float("MEETINGBRO_MIXED_SYSTEM_GAIN", 1.0),
        _env_bool("MEETINGBRO_MIXED_AUTO_BALANCE_ENABLED", True),
        _env_float("MEETINGBRO_MIXED_MAX_MIC_BOOST", 1.8),
        _env_int("MEETINGBRO_ASR_EXECUTOR_WORKERS", _recommended_asr_executor_workers()),
        _env_int("MEETINGBRO_SUMMARY_EXECUTOR_WORKERS", _recommended_summary_executor_workers()),
        _env_int("MEETINGBRO_TRANSLATION_EXECUTOR_WORKERS", _recommended_translation_executor_workers()),
        _env_int("MEETINGBRO_LIVE_TRANSLATION_BACKFILL_LIMIT", 20),
        _env_int("MEETINGBRO_LIVE_TRANSLATION_MAX_PENDING", 12),
    )
    async def _warm_up_formal_asr() -> None:
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(None, asr.ensure_loaded)
            preview_warmup = getattr(app.state, "preview_asr_prewarm_future", None)
            if preview_warmup is not None:
                await asyncio.shield(preview_warmup)
        except Exception as exc:  # noqa: BLE001 - surface any load/download failure
            app.state.ready_phase = "error"
            app.state.ready_detail = str(exc)
            logger.warning("formal ASR warm-up failed: %s", exc)
        else:
            app.state.ready = True
            app.state.ready_phase = "ready"
            app.state.ready_detail = None
            logger.info("formal ASR ready (model=%s device=%s)", asr_size, asr_device)

    warm_up_task = asyncio.create_task(_warm_up_formal_asr())
    try:
        yield
    finally:
        warm_up_task.cancel()
        try:
            await warm_up_task
        except (asyncio.CancelledError, Exception):
            pass
        await app.state.sessions.close()
        await app.state.final_summary_worker.close()
        await app.state.inference_coordinator.close()
        if hasattr(asr, "close"):
            await asyncio.get_running_loop().run_in_executor(None, asr.close)
        storage.close()
        logger.info("MeetingBro backend stopping")


app = FastAPI(title="MeetingBro backend", version="0.1.0", lifespan=lifespan)
app.state.report_locks = WeakValueDictionary()

CLIENT_ORIGIN = (
    "meetingbro://app" if os.environ.get("MEETINGBRO_CLIENT_ORIGIN") == "meetingbro://app"
    else "http://localhost:5173"
)
app.add_middleware(LocalAccessMiddleware, origin=CLIENT_ORIGIN)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[CLIENT_ORIGIN],
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.get("/health")
async def health() -> dict:
    asr = getattr(app.state, "asr", None)
    error = asr.runtime_error() if hasattr(asr, "runtime_error") else None
    if error:
        app.state.ready = False
        app.state.ready_phase = "error"
        app.state.ready_detail = error
    # ``ready`` becomes true once the formal ASR model is materialized. ``phase``
    # is one of: loading_model | ready | error. The desktop supervisor keys its
    # startup gate off these fields (process-alive + ready), never a fixed timeout.
    return {
        "status": "ok",
        "authenticated": True,
        "version": "0.1.0",
        "ready": bool(getattr(app.state, "ready", False)),
        "phase": getattr(app.state, "ready_phase", "loading_model"),
        "detail": getattr(app.state, "ready_detail", None),
        "asr_model": os.environ.get("MEETINGBRO_ASR_MODEL", "qwen3"),
        "speech_language_mode": "auto" if getattr(app.state, "asr_engine", "") == "qwen3-gguf" else "selectable",
        "asr_engine": getattr(app.state, "asr_engine", "qwen3"),
        "asr_device": getattr(app.state, "formal_asr_device", "cpu"),
        "preview_backend": getattr(app.state, "preview_asr_backend_name", "shared"),
    }


def _mask_secret(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    return "••••" if len(value) <= 4 else f"••••{value[-4:]}"


@app.get("/audio/devices")
async def audio_devices() -> dict:
    # Read-only enumeration for the in-app device picker. Safe to call anytime.
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, enumerate_audio_devices)


@app.get("/config")
async def get_config() -> dict:
    # Effective startup config + hardware recommendations. Never returns the LLM
    # key value — only whether one is configured and a masked tail.
    hardware = getattr(app.state, "hardware_profile", None)
    llm_base_url = os.environ.get("MEETINGBRO_LLM_BASE_URL", "")
    llm_model = os.environ.get("MEETINGBRO_LLM_MODEL")
    llm_key = os.environ.get("MEETINGBRO_LLM_API_KEY")
    if lm_studio_selected_in_env():
        llm_configured = bool(lm_studio_base_url(llm_base_url, allow_custom_port=True) and (llm_model or "").strip())
    else:
        llm_key = llm_key or os.environ.get("LONGCAT_API_KEY")
        llm_configured = bool(llm_key or is_local_ollama_url(llm_base_url))
    return {
        "asr_model": os.environ.get("MEETINGBRO_ASR_MODEL", "qwen3"),
        "speech_language_mode": "auto" if getattr(app.state, "asr_engine", "") == "qwen3-gguf" else "selectable",
        "asr_engine": getattr(app.state, "asr_engine", "qwen3"),
        "metal_available": bool(getattr(hardware, "apple_metal_available", False)),
        "asr_size": getattr(app.state, "asr_size", "auto"),
        "asr_device": getattr(app.state, "formal_asr_device", "cpu"),
        "asr_compute_type": getattr(app.state, "asr_compute_type", "auto"),
        "preview_backend": getattr(app.state, "preview_asr_backend_name", "shared"),
        "port": _env_int("MEETINGBRO_PORT", 8765),
        "cuda_available": bool(getattr(hardware, "cuda_available", False)),
        "llm_configured": llm_configured,
        "llm_key_masked": _mask_secret(llm_key),
        "llm_model": llm_model,
        "fast_llm_model": os.environ.get("MEETINGBRO_FAST_LLM_MODEL") or None,
        "llm_base_url": os.environ.get("MEETINGBRO_LLM_BASE_URL"),
        "hardware": {
            "label": getattr(app.state, "runtime_hardware_label", "unknown"),
            "summary": getattr(app.state, "runtime_hardware_summary", None),
            "recommended_asr_size": "0.6B",
            "recommended_asr_device": "metal" if getattr(hardware, "apple_metal_available", False) else "cpu",
            "recommended_runtime_profile": getattr(hardware, "recommended_runtime_profile", DEFAULT_RUNTIME_PROFILE),
        },
    }


class LlmEndpointRequest(BaseModel):
    api_key: Optional[str] = None
    base_url: Optional[str] = None


class TestLlmRequest(LlmEndpointRequest):
    model: Optional[str] = None
    provider: str = ""


def _endpoint_identity(url: str) -> str:
    normalized = lm_studio_base_url(url, allow_custom_port=True) or url.strip().rstrip("/")
    if normalized.startswith("http://localhost:"):
        return "http://127.0.0.1:" + normalized.removeprefix("http://localhost:")
    return normalized


def _connection_api_key(req: LlmEndpointRequest, base_url: str, *, lm_studio: bool) -> str:
    if req.api_key is not None:
        return req.api_key.strip()
    longcat_key = "" if lm_studio else os.environ.get("LONGCAT_API_KEY", "")
    configured_url = os.environ.get("MEETINGBRO_LLM_BASE_URL") or (
        "https://api.longcat.chat/openai" if longcat_key else "https://api.openai.com/v1"
    )
    if _endpoint_identity(base_url) == _endpoint_identity(configured_url):
        return (os.environ.get("MEETINGBRO_LLM_API_KEY") or longcat_key).strip()
    return ""


@app.post("/config/test-llm")
async def test_llm(req: TestLlmRequest) -> dict:
    # Validate credentials with one tiny chat call. Does not touch global state
    # and never restarts the backend.
    base_url = (req.base_url or "https://api.openai.com/v1").strip().rstrip("/")
    try:
        endpoint = endpoint_parts(base_url)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    lm_studio = uses_lm_studio(base_url, req.provider)
    api_key = _connection_api_key(req, base_url, lm_studio=lm_studio)
    model = (req.model or "").strip()
    open_request = None
    if lm_studio:
        if not lm_studio_base_url(base_url, allow_custom_port=True):
            return {"ok": False, "error": "Enter a local LM Studio URL, such as http://127.0.0.1:1234/v1."}
        if not model:
            return {"ok": False, "error": "Choose an LM Studio model first."}
    else:
        ollama = is_local_ollama_url(base_url)
        configured_local = (
            endpoint.scheme == "http" and endpoint.hostname in {"127.0.0.1", "localhost", "::1"}
            and _endpoint_identity(base_url) == _endpoint_identity(os.environ.get("MEETINGBRO_LLM_BASE_URL", ""))
        )
        if ollama or configured_local:
            base_url = _endpoint_identity(base_url)
            open_request = _open_local_model
        elif endpoint.scheme == "https":
            open_request = open_public_https
        else:
            return {"ok": False, "error": "Use a public HTTPS model endpoint or a supported local model server."}
        if not api_key and ollama:
            api_key = "ollama"
        if not api_key:
            return {"ok": False, "error": "API key is required."}
        model = model or "gpt-4o-mini"
    client = OpenAICompatibleClient(
        OpenAICompatibleConfig(
            api_key=api_key, base_url=base_url, model=model,
            timeout_seconds=60.0 if lm_studio else 20.0, provider=req.provider,
        ),
        open_request=open_request,
    )

    loop = asyncio.get_running_loop()
    start = datetime.now(timezone.utc)
    try:
        await loop.run_in_executor(
            None,
            lambda: client.chat(
                system="You are a connectivity check.", user="Reply with OK.",
                max_tokens=1024 if lm_studio else 256, single_attempt=lm_studio,
            ),
        )
    except (LLMResponseError, ModelEndpointError) as exc:
        return {"ok": False, "model": model, "error": str(exc)}
    except Exception:
        return {"ok": False, "model": model, "error": "Could not connect to the model with these settings."}
    latency_ms = int((datetime.now(timezone.utc) - start).total_seconds() * 1000)
    return {"ok": True, "model": model, "latency_ms": latency_ms}


@app.post("/config/lm-studio-models")
async def lm_studio_models(req: LlmEndpointRequest) -> dict:
    base_url = req.base_url or ""
    api_key = _connection_api_key(req, base_url, lm_studio=True)
    if any(ord(char) < 32 or ord(char) > 126 for char in api_key):
        return {"ok": False, "models": [], "error": "Check the LM Studio API token in Settings."}
    try:
        models = await asyncio.to_thread(list_lm_studio_models, base_url, api_key)
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403}:
            error = "Check the LM Studio API token in Settings."
        else:
            error = f"LM Studio returned HTTP {exc.code}."
    except OSError:
        error = "Could not reach LM Studio. Start its local server and check the Base URL."
    except ValueError as exc:
        error = str(exc)
    else:
        return {"ok": True, "models": models}
    return {"ok": False, "models": [], "error": error}


@app.get("/config/ollama-models")
async def ollama_models() -> dict:
    """List models only from the local Ollama instance, without blocking ASR."""
    import urllib.request

    def fetch() -> list[str]:
        with _open_local_model(urllib.request.Request("http://127.0.0.1:11434/api/tags"), timeout=3) as response:
            data = json.load(response)
        return [item["name"] for item in data.get("models", []) if isinstance(item, dict) and isinstance(item.get("name"), str)]

    try:
        return {"ok": True, "models": await asyncio.to_thread(fetch)}
    except Exception as exc:
        return {"ok": False, "models": [], "error": str(exc)}


@app.post("/notes", response_model=Note)
async def create_note(req: CreateNoteRequest) -> Note:
    storage: Storage = app.state.storage
    note = Note(
        id=str(uuid.uuid4()),
        meeting_id=req.meeting_id,
        content=req.content,
        source_type=req.source_type,
        source_id=req.source_id,
        created_at=datetime.now(tz=timezone.utc),
    )
    storage.insert_note(note)
    return note


def _split_import_text(text: str):
    start = 0
    while start < len(text):
        end = min(len(text), start + TEXT_IMPORT_SEGMENT_CHARS)
        if end < len(text):
            # Prefer a line boundary near the end without losing any whitespace.
            boundary = text.rfind("\n", start + TEXT_IMPORT_SEGMENT_CHARS // 2, end)
            if boundary != -1:
                end = boundary + 1
        yield text[start:end]
        start = end


@app.post("/imports/text", response_model=MeetingListItem, status_code=201)
async def import_text(req: ImportTextRequest) -> MeetingListItem:
    filename = req.filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    suffix = Path(filename).suffix.lower()
    if "\x00" in filename or len(filename) > 255 or suffix not in {".txt", ".md", ".vtt", ".srt"}:
        raise HTTPException(status_code=422, detail="invalid_text_file_type")
    try:
        byte_count = len(req.text.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise HTTPException(status_code=422, detail="invalid_text_file_content") from exc
    size_limit = MAX_SUBTITLE_IMPORT_BYTES if suffix in {".vtt", ".srt"} else MAX_TEXT_IMPORT_BYTES
    if byte_count > size_limit:
        raise HTTPException(status_code=413, detail="text_file_too_large")
    text = req.text.removeprefix("\ufeff")
    if "\x00" in text:
        raise HTTPException(status_code=422, detail="invalid_text_file_content")
    if not text.strip():
        raise HTTPException(status_code=422, detail="empty_text_file")

    meeting_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    if suffix in {".vtt", ".srt"}:
        from .reports.vtt import compress_subtitle_cues, parse_subtitle_transcript

        raw_cues = parse_subtitle_transcript(text, ext=suffix)
        cues = compress_subtitle_cues(raw_cues)
        if not cues:
            raise HTTPException(status_code=422, detail="invalid_text_file_content")
        segments = [
            TranscriptSegment(
                id=str(uuid.uuid4()),
                meeting_id=meeting_id,
                start_time=cue["start_time"],
                end_time=cue["end_time"],
                text=cue["text"],
                speaker_id=cue["speaker_id"],
                original_language="unknown",
                confidence=1,
                created_at=now,
                sequence=sequence,
            )
            for sequence, cue in enumerate(cues, 1)
        ]
    else:
        segments = [
            TranscriptSegment(
                id=str(uuid.uuid4()),
                meeting_id=meeting_id,
                start_time=0,
                end_time=0,
                text=part,
                original_language="unknown",
                confidence=1,
                created_at=now,
                sequence=sequence,
            )
            for sequence, part in enumerate(_split_import_text(text), 1)
        ]
    kind = req.summary_kind or await asyncio.to_thread(infer_summary_kind, segments)
    await app.state.final_summary_worker.enqueue_text_import(segments, filename, req.language, kind)
    return MeetingListItem(
        id=meeting_id,
        started_at=now,
        ended_at=now,
        preferred_summary_language=req.language,
        segment_count=len(segments),
        title=filename,
        source_filename=filename,
        summary_kind=kind,
    )


@app.get("/meetings", response_model=list[MeetingListItem])
async def list_meetings_endpoint(
    limit: int = Query(default=100, ge=1, le=500),
) -> list[MeetingListItem]:
    """List past meetings (newest first) for the history browser."""
    storage: Storage = app.state.storage
    items: list[MeetingListItem] = []
    for m in storage.list_meetings(limit=limit):
        first_text = str(m.get("first_text") or "").strip()
        filename = m.get("source_filename")
        title = str(m.get("report_title") or filename or "").strip() or (first_text[:80] if first_text else None)
        items.append(
            MeetingListItem(
                id=str(m["id"]),
                started_at=m["started_at"],  # type: ignore[arg-type]
                ended_at=m["ended_at"],  # type: ignore[arg-type]
                preferred_summary_language=str(m["preferred_summary_language"]),
                segment_count=int(m["segment_count"] or 0),
                title=title,
                source_filename=str(filename) if filename is not None else None,
                summary_kind=m.get("summary_kind"),
            )
        )
    return items


@app.delete("/meetings/{meeting_id}")
async def delete_meeting_endpoint(meeting_id: str) -> dict[str, bool]:
    """Delete a past meeting and all of its data (transcript, summaries, notes)."""
    storage: Storage = app.state.storage
    async with _report_lock(meeting_id):
        if storage.get_meeting(meeting_id) is None:
            raise HTTPException(status_code=404, detail="meeting not found")
        registry = getattr(app.state, "sessions", None)
        if registry is not None and registry.contains_meeting(meeting_id):
            raise HTTPException(status_code=409, detail="Stop the recording before deleting it")
        storage.delete_meeting(meeting_id)
    return {"deleted": True}


@app.get("/meetings/{meeting_id}/notes", response_model=list[Note])
async def list_notes(meeting_id: str) -> list[Note]:
    storage: Storage = app.state.storage
    return storage.list_notes(meeting_id)


@app.get("/meetings/{meeting_id}/transcript", response_model=list[TranscriptSegment])
async def list_transcript(meeting_id: str) -> list[TranscriptSegment]:
    storage: Storage = app.state.storage
    return storage.list_segments(meeting_id)


@app.get("/meetings/{meeting_id}/summaries", response_model=list[SummarySnapshot])
async def list_summaries(
    meeting_id: str,
    summary_type: Optional[str] = Query(default=None),
) -> list[SummarySnapshot]:
    storage: Storage = app.state.storage
    return [snap for snap in storage.list_snapshots(meeting_id, summary_type=summary_type)  # type: ignore[arg-type]
            if snap.generation_method == 'llm']


@app.get("/meetings/{meeting_id}/reports", response_model=list[ReportRevision])
async def list_reports(meeting_id: str) -> list[ReportRevision]:
    storage: Storage = app.state.storage
    if storage.get_meeting(meeting_id) is None:
        raise HTTPException(status_code=404, detail="meeting not found")
    return [report for report in storage.list_report_revisions(meeting_id)
            if report.document.generation_method == 'llm']


@app.get("/meetings/{meeting_id}/reports/{report_id}/{revision}/html", response_class=HTMLResponse)
async def report_html(meeting_id: str, report_id: str, revision: int) -> HTMLResponse:
    from .reports.v2_schema import SummaryReportV2
    from .reports.v2_render import render_report
    storage: Storage = app.state.storage
    reports = await asyncio.to_thread(storage.list_report_revisions, meeting_id)
    report = next((r for r in reports if r.report_id == report_id and r.revision == revision), None)
    if report is None or not isinstance(report.document, SummaryReportV2):
        raise HTTPException(status_code=404, detail="report not found")
    transcript = await asyncio.to_thread(storage.list_segments, meeting_id)
    return HTMLResponse(render_report(report, transcript), headers={"Cache-Control": "no-store"})


@app.get("/meetings/{meeting_id}/reports/{report_id}/{revision}/markdown", response_class=PlainTextResponse)
async def report_markdown_text(meeting_id: str, report_id: str, revision: int) -> PlainTextResponse:
    from .reports.v2_schema import SummaryReportV2
    from .reports.v2_markdown import report_markdown
    reports = await asyncio.to_thread(app.state.storage.list_report_revisions, meeting_id)
    report = next((r for r in reports if r.report_id == report_id and r.revision == revision), None)
    if report is None or not isinstance(report.document, SummaryReportV2):
        raise HTTPException(status_code=404, detail="report not found")
    return PlainTextResponse(report_markdown(report.document))


@app.get("/meetings/{meeting_id}/final-summary-job")
async def get_final_summary_job(meeting_id: str) -> dict:
    storage: Storage = app.state.storage
    job = await asyncio.to_thread(storage.get_final_summary_job, meeting_id)
    if job is None:
        raise HTTPException(status_code=404, detail="final summary job not found")
    return {key: value for key, value in job.items() if key != "vocabulary"}


def _report_lock(meeting_id: str) -> asyncio.Lock:
    lock = app.state.report_locks.setdefault(meeting_id, asyncio.Lock())
    if lock.locked():
        raise HTTPException(status_code=409, detail="A summary is already being generated for this meeting")
    return lock


@app.post("/meetings/{meeting_id}/final-summary-job/retry")
async def retry_final_summary_job(meeting_id: str) -> dict:
    storage: Storage = app.state.storage
    async with _report_lock(meeting_id):
        job = await asyncio.to_thread(storage.get_final_summary_job, meeting_id)
        if job is None:
            raise HTTPException(status_code=404, detail="final summary job not found")
        if job['status'] != 'failed':
            raise HTTPException(status_code=409, detail="only failed jobs can be retried")
        result = await app.state.final_summary_worker.enqueue(meeting_id, job['language'], job['vocabulary'])
    return {key: value for key, value in result.items() if key != "vocabulary"}


@app.get("/meetings/{meeting_id}/reports/progress")
async def report_progress(meeting_id: str) -> dict | None:
    return current_progress(meeting_id)


@app.post("/meetings/{meeting_id}/reports/generate", response_model=ReportRevision)
async def generate_meeting_report(meeting_id: str, req: GenerateReportRequest | None = None) -> ReportRevision:
    """Generate a new revision off the event loop; recording remains independent."""
    storage: Storage = app.state.storage
    async with _report_lock(meeting_id):
        meeting = await asyncio.to_thread(storage.get_meeting, meeting_id)
        if meeting is None:
            raise HTTPException(status_code=404, detail="meeting not found")
        segments = await asyncio.to_thread(storage.list_segments, meeting_id)
        if not any(s.text.strip() for s in segments):
            raise HTTPException(status_code=422, detail="meeting has no transcript")
        selected_kind = req.summary_kind if req is not None else None
        stored_kind = meeting.get("summary_kind")
        if selected_kind is not None and stored_kind is not None and selected_kind != stored_kind:
            raise HTTPException(status_code=409, detail="The summary type is already set for this recording")
        summary_kind = stored_kind or selected_kind or await asyncio.to_thread(infer_summary_kind, segments)
        # A live snapshot may predate the actual lesson. Re-evaluate at stop.
        persist_kind = selected_kind or (summary_kind if meeting.get("ended_at") else None)
        language = meeting.get("preferred_summary_language")
        if language not in ("zh", "en", "de"):
            language = "en"
        job = await asyncio.to_thread(storage.get_final_summary_job, meeting_id)
        if job is not None and job["status"] in {"queued", "running"}:
            raise HTTPException(status_code=409, detail="A summary is already being generated for this meeting")
        client = OpenAICompatibleClient.from_env()
        if client is None:
            raise HTTPException(status_code=503, detail="No summary model is configured. Open model settings to configure one; only the transcript is available.")
        extra_kwargs = {}
        gen_params = inspect.signature(generate_report).parameters
        if "fast_client" in gen_params:
            fast_from_env = getattr(OpenAICompatibleClient, "from_env_fast", None)
            extra_kwargs["fast_client"] = fast_from_env() if callable(fast_from_env) else None
        if "checkpoint_dir" in gen_params:
            ckpt_env = os.environ.get("MEETINGBRO_CHECKPOINT_DIR", "").strip()
            extra_kwargs["checkpoint_dir"] = Path(ckpt_env) if ckpt_env else DEFAULT_CHECKPOINT_DIR
        progress = Progress(meeting_id)
        try:
            try:
                document = await app.state.inference_coordinator.run(
                    lambda: generate_report(segments, language=language, client=client, summary_kind=summary_kind, progress=progress, **extra_kwargs))
            except ReportGenerationError as exc:
                detail = {'code': exc.code, 'message': str(exc)}
                if exc.location:
                    detail['location'] = exc.location
                raise HTTPException(status_code=502, detail=detail) from exc
            progress.begin("saving")
            report_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"meetingbro:report:{meeting_id}"))
            existing = await asyncio.to_thread(storage.list_report_revisions, meeting_id)
            revision = max((r.revision for r in existing if r.report_id == report_id), default=0) + 1
            report = ReportRevision(report_id=report_id, meeting_id=meeting_id, report_type="meeting",
                                    revision=revision, document=document, created_at=datetime.now(timezone.utc))
            try:
                await asyncio.to_thread(storage.insert_report_revision, report, persist_kind if stored_kind is None else None)
            except (ValueError, sqlite3.IntegrityError) as exc:
                raise HTTPException(status_code=409, detail="Meeting or report changed during generation") from exc
            return report
        finally:
            progress.close()


@app.post("/meetings/{meeting_id}/export", response_model=ExportMeetingResponse)
async def export_meeting_endpoint(
    meeting_id: str,
    bilingual: bool = Query(False),
    target_language: Optional[LanguageCode] = Query(None),
    req: ExportMeetingRequest | None = None,
    desktop_export: Annotated[str, Header(alias="X-MeetingBro-Export-Token")] = "",
) -> ExportMeetingResponse:
    storage: Storage = app.state.storage
    req_data = req.model_dump(exclude_none=True) if req is not None else {}
    requested_export_root = req_data.pop("export_root", None)
    requested_export_dir = req_data.pop("export_dir", None)
    try:
        root = Path(os.environ.get("MEETINGBRO_EXPORT_ROOT", str(DEFAULT_EXPORT_ROOT))).expanduser().resolve()
        export_root = _path_under_export_root(root, requested_export_root) if requested_export_root else root
        export_dir = None
        if requested_export_dir:
            if matches_token(desktop_export, os.environ.get("MEETINGBRO_EXPORT_TOKEN", "")):
                export_dir = Path(requested_export_dir)
                if not export_dir.is_absolute() or export_dir.name in {"", ".."}:
                    raise ValueError("Choose an absolute export folder")
                export_dir = export_dir.parent.resolve() / export_dir.name
            else:
                export_dir = _path_under_export_root(root, requested_export_dir)
                if export_dir == root:
                    raise ValueError("Choose an export folder inside the configured export root")
        return await asyncio.to_thread(
            export_meeting,
            storage,
            meeting_id=meeting_id,
            export_root=export_root,
            export_dir=export_dir,
            client_metadata=req_data,
            bilingual=bilingual,
            target_language=target_language,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="meeting not found")
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"export failed: {exc}")


def _path_under_export_root(root: Path, requested: str) -> Path:
    candidate = (root / Path(requested).expanduser()).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError("Export path is outside the configured export root")
    return candidate


def _normalize_mic_device(device: Optional[str]) -> "int | str | None":
    # sounddevice accepts an int index or a name string. The picker sends the
    # query_devices index as a string, so coerce numeric ids back to int.
    if device is None or device == "":
        return None
    return int(device) if str(device).isdigit() else device


def _build_audio_source(
    source: str,
    *,
    chunk_seconds: Optional[float] = None,
    mic_device: Optional[str] = None,
    speaker_name: Optional[str] = None,
) -> AudioSource:
    """Build an AudioSource from a URI-like spec.

    - "mic" or empty: microphone capture (offline / in-person mode).
    - "loopback" / "system": platform system-audio loopback (Windows WASAPI,
      macOS virtual loopback device, Linux PulseAudio/PipeWire monitor).
    - "mixed": microphone + system loopback mixed together.
    - "sample": replay the bundled demo clip (``data/sample_en.wav``) at natural
      pace so a first-time user / tester can see the full transcribe → summarize
      pipeline without configuring any audio device or meeting platform.
    - "file:<path>": replay a WAV file for the E2E vertical-slice test.

    ``mic_device`` / ``speaker_name`` optionally pin a specific input / output
    device chosen in the UI; when omitted the platform default is used.
    """
    chunk_seconds = chunk_seconds if chunk_seconds is not None else _env_float("MEETINGBRO_CHUNK_SECONDS", 0.5)
    mic = _normalize_mic_device(mic_device)
    speaker = speaker_name or None
    if not source or source == "mic":
        return MicrophoneSource(sample_rate=16_000, chunk_seconds=chunk_seconds, device=mic)
    if source in ("loopback", "system"):
        return SystemAudioLoopbackSource(sample_rate=16_000, chunk_seconds=chunk_seconds, speaker_name=speaker)
    if source == "mixed":
        return MixedAudioSource(
            sample_rate=16_000,
            chunk_seconds=chunk_seconds,
            microphone_gain=_env_float("MEETINGBRO_MIXED_MIC_GAIN", 1.2),
            system_gain=_env_float("MEETINGBRO_MIXED_SYSTEM_GAIN", 1.0),
            auto_balance_enabled=_env_bool("MEETINGBRO_MIXED_AUTO_BALANCE_ENABLED", True),
            max_microphone_boost=_env_float("MEETINGBRO_MIXED_MAX_MIC_BOOST", 1.8),
            microphone_activity_floor=_env_float("MEETINGBRO_MIXED_MIC_ACTIVITY_FLOOR", 0.008),
            balance_smoothing=_env_float("MEETINGBRO_MIXED_BALANCE_SMOOTHING", 0.35),
            microphone_device=mic,
            speaker_name=speaker,
        )
    if source == "sample":
        sample_path = PROJECT_ROOT / "data" / "sample_en.wav"
        if not sample_path.exists():
            raise FileNotFoundError(sample_path)
        # realtime=True replays at natural pace: a live-feeling demo that also
        # respects the bounded input queue (offline-fast replay would flood it).
        return WavFileSource(
            sample_path,
            sample_rate=16_000,
            chunk_seconds=_env_float("MEETINGBRO_SAMPLE_CHUNK_SECONDS", 0.5),
            realtime=True,
        )
    if source.startswith("file:"):
        if os.environ.get("MEETINGBRO_ALLOW_FILE_SOURCE") != "1":
            raise ValueError("File audio sources are disabled")
        path = Path(source[len("file:") :]).expanduser().resolve()
        if path.suffix.lower() != ".wav":
            raise ValueError("File audio sources must be WAV files")
        if not path.is_file():
            raise FileNotFoundError(path)
        return WavFileSource(
            path,
            sample_rate=16_000,
            chunk_seconds=_env_float("MEETINGBRO_FILE_CHUNK_SECONDS", 5.0),
            realtime=False,
        )
    raise ValueError(f"unsupported audio source: {source}")


@app.websocket("/ws/audio-level")
async def audio_level_preview(ws: WebSocket):
    """Temporary input check: no ASR, transcript, recording or persistence."""
    await ws.accept()
    source = None
    tasks = []
    iterator = None
    try:
        name = ws.query_params.get("source", "mic")
        if name not in {"mic", "mixed", "loopback", "system", "sample"}:
            raise ValueError("Unsupported input preview source")
        source = _build_audio_source(name, chunk_seconds=0.1,
            mic_device=ws.query_params.get("mic_device"), speaker_name=ws.query_params.get("speaker_name"))
        from .audio.level import audio_level
        iterator = source.stream()
        disconnected = asyncio.create_task(ws.receive())
        tasks.append(disconnected)
        while True:
            chunk_task = asyncio.create_task(anext(iterator))
            tasks.append(chunk_task)
            done, _ = await asyncio.wait([disconnected, chunk_task], return_when=asyncio.FIRST_COMPLETED)
            if disconnected in done:
                break
            try:
                chunk = chunk_task.result()
            except StopAsyncIteration:
                break
            tasks.remove(chunk_task)
            await ws.send_json(audio_level(chunk.samples))
    except WebSocketDisconnect:
        pass
    except Exception:
        try:
            await ws.send_json({"error": "Could not monitor this audio input. Check the device and microphone permission."})
        except (RuntimeError, WebSocketDisconnect):
            pass
    finally:
        if source is not None:
            await source.aclose()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if iterator is not None:
            await iterator.aclose()
        try:
            await ws.close()
        except (RuntimeError, WebSocketDisconnect):
            pass


async def _forward_events(manager: SessionManager, ws: WebSocket, *, after: int = 0) -> None:
    async for ev in manager.events():
        if after and ev.sequence <= after:
            continue
        await ws.send_text(json.dumps({"type": ev.type, "payload": ev.payload}))


class StopDetachedSessionRequest(BaseModel):
    session_token: str


@app.post("/sessions/stop")
async def stop_detached_session(req: StopDetachedSessionRequest) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", req.session_token):
        raise HTTPException(status_code=400, detail="invalid session token")
    if not await app.state.sessions.stop(req.session_token):
        raise HTTPException(status_code=404, detail="session not found")
    return {"stopped": True}


@app.websocket("/ws/session")
async def session_ws(
    ws: WebSocket,
    source: str = Query(default="mic"),
    summary_language: str = Query(default="zh"),
    summary_kind: Annotated[SummaryKind | None, Query()] = None,
    forced_language: Optional[str] = Query(default=None),
    vocabulary_hint: Optional[str] = Query(default=None),
    runtime_profile: Optional[str] = Query(default=None),
    audio_device: Optional[str] = Query(default=None),
    loopback_device: Optional[str] = Query(default=None),
    session_token: Optional[str] = Query(default=None),
    reconnect: bool = Query(default=False),
) -> None:
    await ws.accept()

    if getattr(app.state, "asr_engine", "") == "qwen3-gguf":
        forced_language = None
    registry: SessionRegistry = app.state.sessions
    sync_watermark = 0
    if session_token is not None and not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", session_token):
        await ws.close(code=4400, reason="Invalid session token")
        return
    if reconnect:
        if not session_token:
            await ws.close(code=4400, reason="Session token required")
            return
        status, existing = registry.attach(session_token, ws)
        if existing is None:
            await ws.close(code=4409 if status == "busy" else 4404, reason="Session unavailable")
            return
        manager = existing
        sync_watermark = manager._event_sequence
        config = manager._cfg
        profile_name = config.runtime_profile
        source = config.audio_source_name
        summary_lang = config.summary_language
        forced_language = config.forced_language
        audio_device = getattr(manager, "_active_audio_device", None)
        loopback_device = getattr(manager, "_active_loopback_device", None)
        storage: Storage = app.state.storage
        reports = storage.list_report_revisions(manager.meeting_id)
        live_reports = [report for report in reports if report.document.generation_method == 'llm']
        preview = manager._state.fast_preview_segment
        if (manager._stopped.is_set() or not manager._pause_gate.is_set()
                or (preview is not None and manager._state.last_emitted_end_time is not None
                    and preview.end_time <= manager._state.last_emitted_end_time + manager._cfg.preview_stale_tolerance_seconds)):
            preview = None
        snapshot = {
            "state": manager._session_state_payload(state="ended" if manager._stopped.is_set() else manager._active_state_name()).model_dump(mode="json"),
            "segments": [segment.model_dump(mode="json") for segment in storage.list_segments(manager.meeting_id)],
            "snapshots": [item.model_dump(mode="json") for item in storage.list_snapshots(manager.meeting_id) if item.generation_method == 'llm'],
            "notes": [item.model_dump(mode="json") for item in storage.list_notes(manager.meeting_id)],
            "report": max(live_reports, key=lambda report: report.created_at).model_dump(mode="json") if live_reports else None,
            "preview": preview.model_dump(mode="json") if preview is not None else None,
        }
        try:
            await ws.send_text(json.dumps({"type": "session_sync", "payload": snapshot}))
        except BaseException:
            registry.detach(session_token, ws)
            raise
    else:
        if session_token and not registry.reserve(session_token, ws):
            await ws.close(code=4409, reason="Session token already in use")
            return
        manager = None
        try:
            summary_lang: LanguageCode = summary_language if summary_language in ("zh", "en", "de") else "zh"  # type: ignore[assignment]
            hardware_profile = getattr(app.state, "hardware_profile", None)
            default_runtime_profile = (
                hardware_profile.recommended_runtime_profile
                if hardware_profile is not None
                else DEFAULT_RUNTIME_PROFILE
            )
            profile_name = normalize_runtime_profile(
                runtime_profile or os.environ.get("MEETINGBRO_RUNTIME_PROFILE") or default_runtime_profile
            )
            profile_settings = _runtime_settings_from_profile(profile_name)
            profile_settings["language_lock_enabled"] = _language_lock_enabled_for_speech(forced_language)
            chunk_seconds = _chunk_seconds_for_profile(profile_name)
            if _should_load_preview_asr(
                profile_settings=profile_settings,
                preview_backend_name=getattr(app.state, "preview_asr_backend_name", "shared"),
            ):
                await _ensure_preview_asr_loaded(app, profile_name=profile_name)
            session_preview_asr, session_preview_backend_name, session_preview_device = _resolve_preview_runtime(
                profile_settings=profile_settings,
                preview_asr=app.state.preview_asr,
                preview_backend_name=app.state.preview_asr_backend_name,
                preview_device=getattr(app.state, "preview_asr_device", None),
                formal_device=getattr(app.state, "formal_asr_device", "cpu"),
            )
            profile_name, performance_warning = _enforce_performance_requires_qwen(
                profile_name,
                preview_backend_name=session_preview_backend_name,
            )
            if performance_warning is not None:
                profile_settings = _runtime_settings_from_profile(profile_name)
                profile_settings["language_lock_enabled"] = _language_lock_enabled_for_speech(forced_language)
                chunk_seconds = _chunk_seconds_for_profile(profile_name)
                session_preview_asr, session_preview_backend_name, session_preview_device = _resolve_preview_runtime(
                    profile_settings=profile_settings,
                    preview_asr=app.state.preview_asr,
                    preview_backend_name=app.state.preview_asr_backend_name,
                    preview_device=getattr(app.state, "preview_asr_device", None),
                    formal_device=getattr(app.state, "formal_asr_device", "cpu"),
                )
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "error",
                            "payload": ErrorPayload(
                                code="performance_requires_qwen",
                                message=performance_warning,
                            ).model_dump(),
                        }
                    )
                )

            try:
                audio_source = _build_audio_source(
                    source,
                    chunk_seconds=chunk_seconds,
                    mic_device=audio_device,
                    speaker_name=loopback_device,
                )
            except Exception as exc:
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "error",
                            "payload": ErrorPayload(code="bad_source", message=str(exc)).model_dump(),
                        }
                    )
                )
                if session_token:
                    registry.remove(session_token, ws)
                await ws.close()
                return

            # MLX preview reuses the formal model on the same single-worker executor.
            # Other shared backends keep their existing formal-only behaviour.
            if session_preview_backend_name == "shared" and not getattr(app.state, "asr_engine", "").startswith("qwen3"):
                profile_settings["fast_preview_enabled"] = False

            # Speaker diarization is shared across sessions; reset its accumulated
            # speaker state so labels start fresh for this meeting.
            session_diarizer = getattr(app.state, "diarizer", None)
            if session_diarizer is not None:
                try:
                    session_diarizer.reset()
                except Exception as exc:
                    logger.warning("diarizer reset failed: %s", exc)

            config = SessionConfig(
                audio_source=audio_source,
                audio_source_name=source,
                audio_chunk_seconds=chunk_seconds,
                runtime_profile=profile_name,
                asr=app.state.asr,
                diarizer=session_diarizer,
                preview_asr=session_preview_asr,
                preview_asr_backend_name=session_preview_backend_name,
                reuse_formal_preview_identity=getattr(app.state, "asr_engine", "").startswith("qwen3"),
                hardware_profile_label=getattr(app.state, "runtime_hardware_label", "unknown"),
                hardware_summary=getattr(app.state, "runtime_hardware_summary", None),
                formal_asr_device=getattr(app.state, "formal_asr_device", "cpu"),
                preview_asr_device=session_preview_device,
                compute_gpu_available=(getattr(app.state.hardware_profile, "cuda_available", False) or getattr(app.state.hardware_profile, "apple_metal_available", False)),
                preview_asr_fallback_on_error=_env_bool(
                    "MEETINGBRO_PREVIEW_FALLBACK_ON_ERROR",
                    session_preview_backend_name != "qwen3",
                ),
                summarizer=LLMSummarizer(),
                translator=LLMTranslator(),
                storage=app.state.storage,
                enqueue_final_summary=app.state.final_summary_worker.enqueue,
                inference_coordinator=app.state.inference_coordinator,
                # The summary page owns periodic requests. Stopping capture
                # queues one final report after all transcript audio is flushed.
                live_summaries_enabled=False,
                final_summary_enabled=True,
                forced_language=None if getattr(app.state, "asr_engine", "") == "qwen3-gguf" else forced_language,
                summary_language=summary_lang,
                summary_kind=summary_kind,
                live_translation_language=None,
                asr_accumulation_seconds=float(profile_settings["asr_accumulation_seconds"]),
                formal_incremental_commit=_env_bool("MEETINGBRO_FORMAL_INCREMENTAL_COMMIT", getattr(app.state, "formal_asr_device", "cpu") == "metal"),
                silence_rms_threshold=_env_float("MEETINGBRO_SILENCE_RMS_THRESHOLD", 0.002),
                asr_overlap_seconds=_env_float("MEETINGBRO_ASR_OVERLAP_SECONDS", 0.0),
                vocabulary_hint=vocabulary_hint or os.environ.get("MEETINGBRO_VOCABULARY_HINT") or None,
                suspicious_segment_no_speech_prob=_env_float(
                    "MEETINGBRO_SUSPICIOUS_SEGMENT_NO_SPEECH_PROB",
                    0.6,
                ),
                suspicious_segment_avg_logprob=_env_float(
                    "MEETINGBRO_SUSPICIOUS_SEGMENT_AVG_LOGPROB",
                    -0.9,
                ),
                suspicious_segment_compression_ratio=_env_float(
                    "MEETINGBRO_SUSPICIOUS_SEGMENT_COMPRESSION_RATIO",
                    2.1,
                ),
                asr_retry_enabled=_env_bool("MEETINGBRO_ASR_RETRY_ENABLED", True),
                asr_safeguard_enabled=_env_bool("MEETINGBRO_ASR_SAFEGUARD_ENABLED", True),
                asr_safeguard_rtf_threshold=_env_float("MEETINGBRO_ASR_SAFEGUARD_RTF_THRESHOLD", 0.9),
                asr_safeguard_cooldown_windows=_env_int("MEETINGBRO_ASR_SAFEGUARD_COOLDOWN_WINDOWS", 5),
                asr_early_flush_enabled=bool(profile_settings["asr_early_flush_enabled"]),
                asr_early_flush_min_seconds=float(profile_settings["asr_early_flush_min_seconds"]),
                silence_commit_min_confidence=float(profile_settings["silence_commit_min_confidence"]),
                silence_commit_min_duration_seconds=float(profile_settings["silence_commit_min_duration_seconds"]),
                denoise_enabled=_env_bool("MEETINGBRO_DENOISE_ENABLED", False),
                denoise_strength=_env_float("MEETINGBRO_DENOISE_STRENGTH", 1.1),
                denoise_noise_update_rms_threshold=_env_float(
                    "MEETINGBRO_DENOISE_NOISE_UPDATE_RMS_THRESHOLD",
                    0.02,
                ),
                audio_conditioning_enabled=_env_bool("MEETINGBRO_AUDIO_CONDITIONING_ENABLED", True),
                audio_conditioning_target_rms=_env_float("MEETINGBRO_AUDIO_CONDITIONING_TARGET_RMS", 0.035),
                audio_conditioning_min_rms=_env_float("MEETINGBRO_AUDIO_CONDITIONING_MIN_RMS", 0.003),
                audio_conditioning_max_gain=_env_float("MEETINGBRO_AUDIO_CONDITIONING_MAX_GAIN", 2.5),
                audio_conditioning_peak_limit=_env_float("MEETINGBRO_AUDIO_CONDITIONING_PEAK_LIMIT", 0.98),
                pre_vad_enabled=bool(profile_settings["pre_vad_enabled"]),
                pre_vad_conditioning_enabled=_env_bool("MEETINGBRO_PRE_VAD_CONDITIONING_ENABLED", True),
                pre_vad_conditioning_target_rms=_env_float("MEETINGBRO_PRE_VAD_CONDITIONING_TARGET_RMS", 0.03),
                pre_vad_conditioning_min_rms=_env_float("MEETINGBRO_PRE_VAD_CONDITIONING_MIN_RMS", 0.001),
                pre_vad_conditioning_max_gain=_env_float("MEETINGBRO_PRE_VAD_CONDITIONING_MAX_GAIN", 4.0),
                pre_vad_threshold=_env_float("MEETINGBRO_PRE_VAD_THRESHOLD", 0.30),
                pre_vad_energy_rms_threshold=_env_float("MEETINGBRO_PRE_VAD_ENERGY_RMS_THRESHOLD", 0.005),
                pre_vad_trailing_silence_seconds=float(profile_settings["pre_vad_trailing_silence_seconds"]),
                pre_vad_adaptive_trailing_silence_enabled=bool(profile_settings["pre_vad_adaptive_trailing_silence_enabled"]),
                pre_vad_adaptive_fast_trailing_silence_seconds=float(profile_settings["pre_vad_adaptive_fast_trailing_silence_seconds"]),
                pre_vad_max_segment_seconds=_env_float("MEETINGBRO_PRE_VAD_MAX_SEGMENT_SECONDS", 8.0),
                rolling_window_seconds=float(profile_settings["rolling_window_seconds"]),
                refinement_interval_seconds=float(profile_settings["refinement_interval_seconds"]),
                refinement_window_seconds=_env_float("MEETINGBRO_REFINEMENT_WINDOW_SECONDS", 0.0),
                summary_tail_seconds=float(profile_settings["summary_tail_seconds"]),
                min_segments_for_refinement=int(profile_settings["min_segments_for_refinement"]),
                rolling_interval_seconds=float(profile_settings["rolling_interval_seconds"]),
                memory_interval_seconds=float(profile_settings["memory_interval_seconds"]),
                cumulative_interval_seconds=float(profile_settings["cumulative_interval_seconds"]),
                min_segments_for_rolling=int(profile_settings["min_segments_for_rolling"]),
                min_segments_for_memory=int(profile_settings["min_segments_for_memory"]),
                min_segments_for_cumulative=int(profile_settings["min_segments_for_cumulative"]),
                weak_speech_rescue_enabled=bool(profile_settings["weak_speech_rescue_enabled"]),
                weak_speech_rescue_rms_min=_env_float("MEETINGBRO_WEAK_SPEECH_RESCUE_RMS_MIN", 0.0008),
                weak_speech_rescue_rms_max=_env_float("MEETINGBRO_WEAK_SPEECH_RESCUE_RMS_MAX", 0.02),
                weak_speech_rescue_fast_window_seconds=float(profile_settings["weak_speech_rescue_fast_window_seconds"]),
                resource_governor_policy=str(profile_settings["resource_governor_policy"]),
                resource_pressure_rtf_threshold=float(profile_settings["resource_pressure_rtf_threshold"]),
                resource_critical_rtf_threshold=float(profile_settings["resource_critical_rtf_threshold"]),
                resource_pressure_backlog_seconds=float(profile_settings["resource_pressure_backlog_seconds"]),
                resource_critical_backlog_seconds=float(profile_settings["resource_critical_backlog_seconds"]),
                weak_speech_rescue_window_seconds=_env_float("MEETINGBRO_WEAK_SPEECH_RESCUE_WINDOW_SECONDS", 6.0),
                weak_speech_rescue_cooldown_seconds=_env_float("MEETINGBRO_WEAK_SPEECH_RESCUE_COOLDOWN_SECONDS", 8.0),
                language_lock_enabled=bool(profile_settings["language_lock_enabled"]),
                live_translation_backfill_limit=int(profile_settings["live_translation_backfill_limit"]),
                live_translation_max_pending=int(profile_settings["live_translation_max_pending"]),
                live_translation_safeguard_max_pending=int(profile_settings["live_translation_safeguard_max_pending"]),
                audio_input_queue_max_seconds=_env_float("MEETINGBRO_AUDIO_INPUT_QUEUE_MAX_SECONDS", 8.0),
                audio_input_queue_warning_seconds=_env_float("MEETINGBRO_AUDIO_INPUT_QUEUE_WARNING_SECONDS", 3.0),
                fast_preview_enabled=bool(profile_settings["fast_preview_enabled"]),
                fast_preview_interval_seconds=_env_float("MEETINGBRO_FAST_PREVIEW_INTERVAL_SECONDS", 0.5),
                fast_preview_window_seconds=_env_float("MEETINGBRO_FAST_PREVIEW_WINDOW_SECONDS", 3.0),
                fast_preview_max_backlog_seconds=_env_float("MEETINGBRO_FAST_PREVIEW_MAX_BACKLOG_SECONDS", 0.5),
                fast_preview_max_asr_realtime_factor=_env_float("MEETINGBRO_FAST_PREVIEW_MAX_ASR_RTF", 0.65),
                fast_preview_min_rms=_env_float("MEETINGBRO_FAST_PREVIEW_MIN_RMS", 0.002),
                qwen_orphan_max_age_seconds=_env_float("MEETINGBRO_QWEN_ORPHAN_MAX_AGE_SECONDS", 2.0),
                qwen_startup_draft_enabled=_env_bool("MEETINGBRO_QWEN_STARTUP_DRAFT_ENABLED", True),
                qwen_startup_draft_window_seconds=_env_float("MEETINGBRO_QWEN_STARTUP_DRAFT_WINDOW_SECONDS", 20.0),
                qwen_startup_draft_grace_seconds=_env_float("MEETINGBRO_QWEN_STARTUP_DRAFT_GRACE_SECONDS", 1.2),
                qwen_targeted_retry_enabled=_env_bool("MEETINGBRO_QWEN_TARGETED_RETRY_ENABLED", True),
                qwen_targeted_retry_margin_seconds=_env_float("MEETINGBRO_QWEN_TARGETED_RETRY_MARGIN_SECONDS", 0.35),
                qwen_targeted_retry_max_audio_seconds=_env_float("MEETINGBRO_QWEN_TARGETED_RETRY_MAX_AUDIO_SECONDS", 5.0),
                preview_stale_tolerance_seconds=_env_float("MEETINGBRO_PREVIEW_STALE_TOLERANCE_SECONDS", 0.30),
                asr_executor_workers=_env_int(
                    "MEETINGBRO_ASR_EXECUTOR_WORKERS",
                    _recommended_asr_executor_workers(),
                ),
                preview_asr_executor_workers=_env_int(
                    "MEETINGBRO_PREVIEW_ASR_EXECUTOR_WORKERS",
                    _recommended_preview_asr_executor_workers(),
                ),
                summary_executor_workers=_env_int(
                    "MEETINGBRO_SUMMARY_EXECUTOR_WORKERS",
                    _recommended_summary_executor_workers(),
                ),
                translation_executor_workers=_env_int(
                    "MEETINGBRO_TRANSLATION_EXECUTOR_WORKERS",
                    _recommended_translation_executor_workers(),
                ),
            )
            manager = SessionManager(config)
            manager._active_audio_device = audio_device
            manager._active_loopback_device = loopback_device
            await manager.start()
            logger.info(
                "session ws accepted meeting_id=%s source=%s profile=%s chunk=%.2fs accum=%.2fs",
                manager.meeting_id,
                source,
                profile_name,
                chunk_seconds,
                config.asr_accumulation_seconds,
            )

            if session_token:
                if not registry.activate(session_token, ws, manager):
                    await manager.stop(graceful=True)
                    await ws.close()
                    return
        except BaseException:
            if session_token:
                registry.remove(session_token, ws)
            if manager is not None:
                await manager.stop(graceful=False)
            raise

    forward_task = asyncio.create_task(_forward_events(manager, ws, after=sync_watermark))
    stop_requested = False

    try:
        while True:
            msg = await ws.receive_text()
            try:
                data = json.loads(msg)
            except json.JSONDecodeError:
                continue
            if data.get("type") == "save_note":
                payload = data.get("payload") or {}
                content = (payload.get("content") or "").strip()
                if content or payload.get("source_type") == "bookmark":
                    note = manager.save_note(
                        content=content,
                        source_type=payload.get("source_type"),
                        source_id=payload.get("source_id"),
                    )
                    await ws.send_text(
                        json.dumps(
                            {"type": "note_saved", "payload": note.model_dump(mode="json")}
                        )
                    )
            elif data.get("type") == "update_settings":
                payload = data.get("payload") or {}
                next_summary_language = payload.get("summary_language")
                summary_lang = (
                    next_summary_language
                    if next_summary_language in ("zh", "en", "de")
                    else None
                )
                next_profile = normalize_runtime_profile(payload.get("runtime_profile") or manager._cfg.runtime_profile)
                forced_language = None if getattr(app.state, "asr_engine", "") == "qwen3-gguf" else payload.get("forced_language")
                if forced_language == "auto":
                    forced_language = None
                elif forced_language not in (None, "zh", "en", "de"):
                    forced_language = manager._cfg.forced_language
                live_translation_language = payload.get("subtitle_language")
                if next_profile == "summary_only":
                    live_translation_language = None
                if live_translation_language == "off":
                    live_translation_language = None
                elif live_translation_language not in (None, "zh", "en", "de"):
                    live_translation_language = manager._cfg.live_translation_language
                if next_profile == "summary_only":
                    live_translation_language = None
                next_profile_settings = _runtime_settings_from_profile(next_profile)
                next_profile_settings["language_lock_enabled"] = _language_lock_enabled_for_speech(forced_language)
                next_chunk_seconds = _chunk_seconds_for_profile(next_profile)
                if _should_load_preview_asr(
                    profile_settings=next_profile_settings,
                    preview_backend_name=getattr(app.state, "preview_asr_backend_name", "shared"),
                ):
                    await _ensure_preview_asr_loaded(app, profile_name=next_profile)
                next_preview_asr, next_preview_backend_name, next_preview_device = _resolve_preview_runtime(
                    profile_settings=next_profile_settings,
                    preview_asr=app.state.preview_asr,
                    preview_backend_name=app.state.preview_asr_backend_name,
                    preview_device=getattr(app.state, "preview_asr_device", None),
                    formal_device=getattr(app.state, "formal_asr_device", "cpu"),
                )
                next_profile, performance_warning = _enforce_performance_requires_qwen(
                    next_profile,
                    preview_backend_name=next_preview_backend_name,
                )
                if performance_warning is not None:
                    next_profile_settings = _runtime_settings_from_profile(next_profile)
                    next_profile_settings["language_lock_enabled"] = _language_lock_enabled_for_speech(forced_language)
                    next_chunk_seconds = _chunk_seconds_for_profile(next_profile)
                    next_preview_asr, next_preview_backend_name, next_preview_device = _resolve_preview_runtime(
                        profile_settings=next_profile_settings,
                        preview_asr=app.state.preview_asr,
                        preview_backend_name=app.state.preview_asr_backend_name,
                        preview_device=getattr(app.state, "preview_asr_device", None),
                        formal_device=getattr(app.state, "formal_asr_device", "cpu"),
                    )
                    await ws.send_text(
                        json.dumps(
                            {
                                "type": "error",
                                "payload": ErrorPayload(
                                    code="performance_requires_qwen",
                                    message=performance_warning,
                                ).model_dump(),
                            }
                        )
                    )
                if next_preview_backend_name == "shared" and not getattr(app.state, "asr_engine", "").startswith("qwen3"):
                    next_profile_settings["fast_preview_enabled"] = False
                next_vocabulary_hint = payload.get("vocabulary_hint", manager._cfg.vocabulary_hint)
                if next_vocabulary_hint is not None:
                    next_vocabulary_hint = str(next_vocabulary_hint).strip() or None
                next_source = payload.get("source")
                next_audio_device = payload.get("audio_device", audio_device)
                next_loopback_device = payload.get("loopback_device", loopback_device)
                profile_changed = next_profile != manager._cfg.runtime_profile
                chunk_changed = abs(next_chunk_seconds - manager._cfg.audio_chunk_seconds) > 1e-6
                device_changed = next_audio_device != audio_device or next_loopback_device != loopback_device
                effective_source = next_source or source
                if effective_source and (next_source != source or device_changed or (profile_changed and chunk_changed)):
                    try:
                        next_audio_source = _build_audio_source(
                            effective_source,
                            chunk_seconds=next_chunk_seconds,
                            mic_device=next_audio_device,
                            speaker_name=next_loopback_device,
                        )
                    except Exception as exc:
                        await ws.send_text(
                            json.dumps(
                                {
                                    "type": "error",
                                    "payload": ErrorPayload(code="bad_source", message=str(exc)).model_dump(),
                                }
                            )
                        )
                    else:
                        manager.update_audio_source(
                            next_audio_source,
                            source_name=effective_source,
                            chunk_seconds=next_chunk_seconds,
                        )
                        source = effective_source
                        audio_device = next_audio_device
                        loopback_device = next_loopback_device
                        manager._active_audio_device = audio_device
                        manager._active_loopback_device = loopback_device
                manager.update_preview_runtime(
                    preview_asr=next_preview_asr,
                    preview_asr_backend_name=next_preview_backend_name,
                    preview_asr_device=next_preview_device,
                    preview_asr_fallback_on_error=_env_bool(
                        "MEETINGBRO_PREVIEW_FALLBACK_ON_ERROR",
                        next_preview_backend_name != "qwen3",
                    ),
                )
                manager.update_runtime_settings(
                    forced_language=None if getattr(app.state, "asr_engine", "") == "qwen3-gguf" else forced_language,
                    summary_language=summary_lang,
                    live_translation_language=live_translation_language,
                    vocabulary_hint=next_vocabulary_hint,
                    runtime_profile=next_profile,
                    runtime_settings={
                        **next_profile_settings,
                        "audio_chunk_seconds": next_chunk_seconds,
                    },
                )
            elif data.get("type") == "pause":
                await manager.pause()
            elif data.get("type") == "resume":
                await manager.resume()
            elif data.get("type") == "request_summary":
                payload = data.get("payload") or {}
                summary_type = payload.get("summary_type")
                if summary_type in {"rolling_summary", "cumulative_meeting_summary", "refined_transcript"}:
                    await manager.request_summary(summary_type)
            elif data.get("type") == "stop":
                stop_requested = True
                break
    except WebSocketDisconnect:
        pass
    finally:
        forward_task.cancel()
        try:
            await forward_task
        except (asyncio.CancelledError, Exception):
            pass
        if session_token and not stop_requested:
            registry.detach(session_token, ws)
        else:
            if session_token:
                registry.remove(session_token, ws)
            await manager.stop(graceful=stop_requested)
        try:
            await ws.close()
        except Exception:
            pass


def run() -> None:
    # Host/port are read from the environment so the Electron supervisor (or a
    # manual launcher) can pick a free port without code changes. Defaults match
    # the historical hardcoded values.
    _load_dotenv_if_present()
    if not valid_token(os.environ.get("MEETINGBRO_BACKEND_TOKEN", "")):
        logger.error("Set MEETINGBRO_BACKEND_TOKEN to a random URL-safe token (32–128 characters) before starting the backend.")
        raise SystemExit(1)
    uvicorn.run(
        "meetingbro.main:app",
        host=os.environ.get("MEETINGBRO_HOST", "127.0.0.1"),
        port=_env_int("MEETINGBRO_PORT", 8765),
        reload=False,
        log_level="info",
        access_log=False,
    )


if __name__ == "__main__":
    run()
