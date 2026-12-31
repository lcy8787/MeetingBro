"""Shared test isolation for MeetingBro unit tests."""
import os
import pytest


@pytest.fixture(autouse=True)
def _isolate_local_dotenv(monkeypatch):
    """Prevent local developer .env credentials from leaking into unit tests."""
    from meetingbro.llm import openai_compatible

    monkeypatch.setattr(openai_compatible, "_DOTENV_LOADED", True)
    for key in list(os.environ):
        if key.startswith(("MEETINGBRO_LLM_", "MEETINGBRO_FAST_LLM_")):
            monkeypatch.delenv(key, raising=False)
