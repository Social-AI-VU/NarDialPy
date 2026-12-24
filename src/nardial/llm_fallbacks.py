"""What the robot says when the LLM gives no answer.

Each field is a text or a list of texts. It is looked up in the move or LLM dialog in the dialog JSON
first, and then in ``InteractionConfig``. An empty text or list in the JSON turns the default off.
"""

# Instead of the follow-up sentence (llm_followup) of a question
LLM_FOLLOWUP_FALLBACK = "llm_followup_fallback"
# Instead of the LLM's opening of an LLM dialog. Only in the JSON: a general text does not fit here
LLM_OPENING_FALLBACK = "llm_opening_fallback"
# Instead of a later turn of the LLM. The robot listens after it
LLM_TURN_FALLBACK = "llm_turn_fallback"
# When an LLM dialog ends because the LLM keeps failing
LLM_FAILURE_TEXT = "llm_failure_text"

LLM_DIALOG_FALLBACKS = (LLM_OPENING_FALLBACK, LLM_TURN_FALLBACK, LLM_FAILURE_TEXT)


def llm_fallbacks_from_dict(data: dict, names: tuple = LLM_DIALOG_FALLBACKS) -> dict:
    """Return the fallbacks present in a move or dialog dict."""
    return {name: data[name] for name in names if data.get(name) is not None}


def validate_llm_fallbacks(data: dict, names: tuple = LLM_DIALOG_FALLBACKS, where: str = "") -> list[str]:
    """Return errors for fallbacks in ``data`` that are not a text or a list of texts."""
    return [f"{where}{name} must be a string or a list of strings"
            for name, value in llm_fallbacks_from_dict(data, names).items()
            if not isinstance(value, str)
            and not (isinstance(value, list) and all(isinstance(text, str) for text in value))]
