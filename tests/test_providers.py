"""Tests for provider protocols and their null/echo implementations."""
import importlib
import sys
from types import ModuleType
from unittest.mock import Mock

import pytest

from nardial.providers.tts import TTSProvider
from nardial.providers.tts.null import NullTTSProvider
from nardial.providers.nlu import (
    NLUProvider,
    INTENT_YESNO_YES, INTENT_YESNO_NO, INTENT_YESNO_DONTKNOW,
)
from nardial.providers.nlu.written_keyword import WrittenKeywordNLUProvider
from nardial.providers.llm import LLMProvider, Message
from nardial.providers.llm.echo import EchoLLMProvider
from nardial.providers.vector_store import VectorStoreProvider
from nardial.providers.vector_store.null import NullVectorStoreProvider


# ---------------------------------------------------------------------------
# Protocol conformance
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("provider, protocol", [
    (NullTTSProvider(), TTSProvider),
    (NullVectorStoreProvider(), VectorStoreProvider),
    (EchoLLMProvider(), LLMProvider),
    (WrittenKeywordNLUProvider(), NLUProvider),
])
def test_provider_satisfies_its_protocol(provider, protocol):
    assert isinstance(provider, protocol)


# WrittenKeywordNLUProvider uses stdin so we test protocol conformance via duck-typing
# ---------------------------------------------------------------------------
# EchoLLMProvider
# ---------------------------------------------------------------------------

def test_echo_llm_returns_last_user_message_from_conversation():
    llm = EchoLLMProvider()
    messages = [
        Message(role="user", content="first"),
        Message(role="assistant", content="reply"),
        Message(role="user", content="second"),
    ]
    assert llm.complete(messages) == "second"


def test_echo_llm_empty_messages_returns_empty():
    llm = EchoLLMProvider()
    assert llm.complete([]) == ""


# ---------------------------------------------------------------------------
# WrittenKeywordNLUProvider intent matching (no stdin required)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected_intent", [
    ("yes",           INTENT_YESNO_YES),
    ("yeah sure",     INTENT_YESNO_YES),
    ("yep",           INTENT_YESNO_YES),
    ("no",            INTENT_YESNO_NO),
    ("nope",          INTENT_YESNO_NO),
    ("i don't know",  INTENT_YESNO_DONTKNOW),
    ("not sure",      INTENT_YESNO_DONTKNOW),
    ("idk",           INTENT_YESNO_DONTKNOW),
    ("I love pizza",  None),
    ("",              None),
])
def test_written_keyword_intent_mapping(text, expected_intent):
    nlu = WrittenKeywordNLUProvider()
    assert nlu._match_intent(text.lower()) == expected_intent


# ---------------------------------------------------------------------------
# SICLLMProvider and OpenAIGPTProvider
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("module_name, class_name, args", [
    ("sic_llm", "SICLLMProvider", {"conf": "conf"}),
    ("openai_gpt", "OpenAIGPTProvider", {"api_key": "key"}),
])
def test_sic_llm_providers(monkeypatch, module_name, class_name, args):
    sic_llm = Mock()  # LLM, GPT and their messages
    monkeypatch.setitem(sys.modules, "sic_framework.services", ModuleType("sic_framework.services"))
    monkeypatch.setitem(sys.modules, "sic_framework.services.llm", sic_llm)
    for name in ("sic_llm", "openai_gpt"):
        monkeypatch.delitem(sys.modules, "nardial.providers.llm." + name, raising=False)
    provider = getattr(importlib.import_module("nardial.providers.llm." + module_name), class_name)(timeout=3, **args)

    connector, request = (sic_llm.LLM, sic_llm.LLMRequest) if module_name == "sic_llm" else (sic_llm.GPT, sic_llm.GPTRequest)
    connector.return_value.request.return_value = Mock(response=" Hello ", error=None)
    messages = [Message(role="assistant", content="Hi"), Message(role="user", content="Hey")]
    assert provider.complete(messages, "Be nice") == "Hello"
    request.assert_called_once_with(
        prompt="Hey", context_messages=[{"role": "assistant", "content": "Hi"}], system_message="Be nice")
    connector.return_value.request.assert_called_once_with(request.return_value, timeout=3)

    # An error is not an answer
    connector.return_value.request.return_value = Mock(response="", error="wrong key")
    with pytest.raises(RuntimeError, match="wrong key"):
        provider.complete(messages)
