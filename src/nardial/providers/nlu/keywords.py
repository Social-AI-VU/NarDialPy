"""Keyword matching of (interim) transcripts against expected answers.

Used for the keyword shortcut, which stops listening as soon as a short answer such as
"ja" or "no" is recognised instead of waiting for the NLU provider's end-of-speech detection.
Also used to recognise yes/no answers when the provider only gives text, such as Whisper.
"""
import re
from typing import Iterable, Mapping

from nardial.providers.nlu import INTENT_YESNO_YES, INTENT_YESNO_NO, INTENT_YESNO_DONTKNOW

# Default yes/no/don't know synonyms per language. Longer phrases win over the words they
# contain, so "zeker niet" is a no and "weet ik niet" a don't know.
YESNO_KEYWORDS: dict[str, dict[str, list[str]]] = {
    "en": {
        INTENT_YESNO_YES: [
            "yes", "yeah", "yep", "yup", "yes please", "sure", "of course", "ok", "okay", "correct",
            "right", "absolutely", "definitely", "certainly", "i do", "i think so",
        ],
        INTENT_YESNO_NO: [
            "no", "nope", "nah", "not really", "not right", "never", "no way", "not at all", "i don't", "wrong",
            "no thanks", "of course not", "absolutely not", "definitely not", "certainly not",
            "i don't think so",
        ],
        INTENT_YESNO_DONTKNOW: [
            "i don't know", "don't know", "dont know", "not sure", "i'm not sure", "maybe", "perhaps",
            "dunno", "no idea", "idk",
        ],
    },
    "nl": {
        INTENT_YESNO_YES: [
            "ja", "jazeker", "jawel", "ja hoor", "oké", "oke", "ok", "okay", "prima", "goed", "natuurlijk",
            "tuurlijk", "absoluut", "zeker", "zeker weten", "klopt", "graag", "inderdaad",
            "denk het wel", "ik denk het wel", "denk van wel", "volgens mij wel",
        ],
        INTENT_YESNO_NO: [
            "nee", "neen", "nah", "nope", "nee hoor", "niet", "nooit", "liever niet", "zeker niet",
            "helemaal niet", "natuurlijk niet", "absoluut niet", "niet echt", "echt niet",
            "denk het niet", "ik denk het niet", "denk van niet", "volgens mij niet",
        ],
        INTENT_YESNO_DONTKNOW: [
            "weet ik niet", "weet niet", "ik weet het niet", "weet het niet", "geen idee", "geen flauw idee",
            "twijfel", "ik twijfel", "misschien",
        ],
    },
}


# Words that can decide a longer answer when they come first ("yes, I would like that").
_CLEAR_YESNO = {"yes", "yeah", "yep", "yup", "ja", "jazeker", "jawel", "no", "nope", "nee", "neen"}
_BUT = {"but", "maar"}


def yesno_keywords(language: str | None, overrides: Mapping[str, Iterable[str]] | None = None
                   ) -> dict[str, list[str]]:
    """Yes/no/don't know synonyms for ``language`` ("nl", "en", "nl-NL", ...).

    ``overrides`` replaces the list of each intent it names, e.g. to add a phrase:
    ``{INTENT_YESNO_NO: YESNO_KEYWORDS["nl"][INTENT_YESNO_NO] + ["heb ik niet"]}``.
    Unknown languages have no defaults.
    """
    base = (language or "").replace("_", "-").split("-")[0].lower()
    keywords = {intent: list(words) for intent, words in YESNO_KEYWORDS.get(base, {}).items()}
    for intent, words in (overrides or {}).items():
        keywords[intent] = list(words)
    return keywords


def _tokens(text: str) -> list[str]:
    return re.sub(r"[^\w'\s]", " ", text.lower().replace("’", "'")).split()


def match_keywords(text: str, keywords: Mapping[str, Iterable[str]], max_words: int | None = None) -> str | None:
    """Return the label whose phrases occur in ``text``, or None.

    Phrases match whole words, longest phrase first; words used by a match cannot match again.
    Returns None when nothing matches, when phrases of different labels match ("yeah no"),
    or when ``text`` has more than ``max_words`` words that are not all part of matched
    phrases ("ik denk het niet" matches, "ja maar eigenlijk niet" does not).
    """
    tokens = _tokens(text)
    if not tokens:
        return None
    phrases = sorted(((tuple(_tokens(p)), label) for label, ps in keywords.items() for p in ps),
                     key=lambda item: len(item[0]), reverse=True)
    used = [False] * len(tokens)
    labels = set()
    for phrase, label in phrases:
        n = len(phrase)
        if n == 0:
            continue
        for i in range(len(tokens) - n + 1):
            if tuple(tokens[i:i + n]) == phrase and not any(used[i:i + n]):
                used[i:i + n] = [True] * n
                labels.add(label)
    if max_words is not None and len(tokens) > max_words and not all(used):
        return None
    return labels.pop() if len(labels) == 1 else None


def match_yesno(text: str, keywords: Mapping[str, Iterable[str]], max_words: int = 3) -> str | None:
    """Return the yes/no/don't know intent of a complete answer, or None when it is not clear.

    Short answers are matched with :func:`match_keywords`. In a longer answer the other words can
    change the meaning ("I do not like it" contains "I do"), so it only counts when it starts with
    a clear yes or no, and nothing after it makes that doubtful ("yes, but...", "no, I don't know").

    :param keywords: The phrases of each intent, from :func:`yesno_keywords`.
    """
    label = match_keywords(text, keywords, max_words)
    tokens = _tokens(text)
    if label is not None or len(tokens) <= max_words:
        return label

    clear = {word: intent for intent in (INTENT_YESNO_YES, INTENT_YESNO_NO)
             for word in keywords.get(intent, ()) if word in _CLEAR_YESNO}
    label = clear.get(tokens[0])
    if label is None or _BUT & set(tokens) or any(clear.get(word, label) != label for word in tokens):
        return None
    # "No, that is not a good idea" stays a no, but "yes, I don't want that" is not a clear yes.
    doubtful = [INTENT_YESNO_DONTKNOW] if label == INTENT_YESNO_NO else [INTENT_YESNO_DONTKNOW, INTENT_YESNO_NO]
    if any(match_keywords(text, {intent: keywords.get(intent, ())}) for intent in doubtful):
        return None
    if label == INTENT_YESNO_YES and "not" in tokens:
        return None
    return label
