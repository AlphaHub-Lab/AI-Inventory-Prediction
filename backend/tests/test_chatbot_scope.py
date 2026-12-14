import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.config import get_settings
from app.services import chatbot


def test_out_of_scope_prompt_gets_fixed_inventory_boundary_without_llm(monkeypatch):
    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("LLM must not be called for an ungrounded out-of-scope prompt")

    monkeypatch.setattr(chatbot, "retrieve", lambda _db, _message: [])
    monkeypatch.setattr(chatbot, "generate_llm_response", fail_if_called)

    response, intent, tool_data, citations = asyncio.run(chatbot.answer(object(), "Tell me a joke"))

    assert intent == "general_inventory_help"
    assert "inventory assistant" in response.lower()
    assert "can’t answer general questions" in response.lower()
    assert tool_data == {}
    assert citations == []


def test_unlicensed_restricted_model_uses_validated_response_in_production(monkeypatch):
    settings = SimpleNamespace(
        chatbot_model_local_only=True,
        chatbot_model_id="Qwen/Qwen2.5-3B-Instruct",
        environment="production",
        qwen_commercial_license_confirmed=False,
    )
    monkeypatch.setattr("app.config.get_settings", lambda: settings)

    response = asyncio.run(chatbot.generate_llm_response("Validated inventory result", "What is my stock?"))

    assert response == "Validated inventory result"


def test_local_development_can_still_use_restricted_model(monkeypatch):
    settings = SimpleNamespace(
        chatbot_model_local_only=True,
        chatbot_model_id="Qwen/Qwen2.5-3B-Instruct",
        environment="development",
        qwen_commercial_license_confirmed=False,
    )
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    monkeypatch.setattr(chatbot, "_run_local_chatbot", lambda *_args: "Formatted inventory answer")

    response = asyncio.run(chatbot.generate_llm_response("Validated inventory result", "What is my stock?"))

    assert response == "Formatted inventory answer"
