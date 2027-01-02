"""
=========================
Live test - Yes/no questions with local Whisper
=========================
Checks with a microphone whether NarDial recognises yes, no and "I don't know" in the text of Whisper.
It takes about two minutes. The script says what to answer, and prints at the end what was not as expected.
The robot has no voice here: the questions are only printed.

    python examples/live_test_yesno_whisper.py              # Dutch
    python examples/live_test_yesno_whisper.py --english

Options: --model <size> (default: large-v3-turbo; "small" is faster on a computer without a GPU).

Needed: the extra `local-whisper-stt` of social-interaction-cloud (`local-whisper-stt-mac` on a Mac),
and in separate terminals:

    conf/redis/redis-server.exe conf/redis/redis.conf
    run-local-whisper

No key or robot is needed. The first start downloads the model.
=========================
"""
import argparse
import asyncio
import sys
import time

from sic_framework.core.sic_application import SICApplication
from sic_framework.devices.desktop import Desktop
from sic_framework.services.local_whisper_stt.local_whisper import LocalWhisperConf

from nardial.conversation_agent import ConversationAgent
from nardial.interaction_orchestrator import InteractionConfig
from nardial.providers.device.desktop import DesktopAdapter
from nardial.providers.nlu.whisper import LocalWhisperNLUProvider
from nardial.providers.tts.null import NullTTSProvider

# What to say, and the expected result. None: not clear, so the robot would ask again.
ANSWERS = {
    "nl": [("Ja.", "yes"), ("Ja, dat wil ik wel.", "yes"), ("Nee.", "no"), ("Nee, dat wil ik niet.", "no"),
           ("Dat weet ik niet.", None), ("Geen idee.", "dontknow"), ("Ja, maar liever morgen.", None)],
    "en": [("Yes.", "yes"), ("Yes, I would like that.", "yes"), ("No.", "no"), ("No, I don't want that.", "no"),
           ("I don't know.", "dontknow"), ("I do not like it.", None), ("Yes, but I would rather do it tomorrow.", None)],
}
QUESTIONS = {"nl": "Zullen we een spel spelen?", "en": "Shall we play a game?"}


async def run(agent, question, answers):
    print("\nThe robot has no voice in this test. Read the question, and say only the given sentence, once.")
    print("Then wait for the result. Whisper also hears other people and what you say in between.")
    problems = []
    for number, (sentence, expected) in enumerate(answers, start=1):
        print(f"\n[{number}/{len(answers)}] Your sentence: {sentence}")
        input("    Press Enter, wait for 'Listening...', and say it. ")
        time.sleep(0.5)  # so that Whisper does not hear the key
        answer = await agent.ask_yesno(question, max_attempts=1)
        heard = agent.last_nlu_result.transcript
        good = answer == expected
        print(f"    heard: {heard!r}, result: {answer}, expected: {expected} -> {'OK' if good else 'NOT AS EXPECTED'}")
        if not good:
            problems.append(f"{sentence!r}: heard {heard!r}, result {answer}, expected {expected}")
    return problems


def main():
    parser = argparse.ArgumentParser(description="Live test of yes/no questions with local Whisper")
    parser.add_argument("--english", action="store_true", help="English instead of Dutch")
    parser.add_argument("--model", default="large-v3-turbo", help="Whisper model size")
    args = parser.parse_args()
    language = "en" if args.english else "nl"

    device = DesktopAdapter(Desktop())
    agent = ConversationAgent(
        device=device,
        tts_provider=NullTTSProvider(),
        nlu_provider=LocalWhisperNLUProvider(
            conf=LocalWhisperConf(language=language, model_size=args.model), mic=device.get_mic(), phrase_time_limit=10),
        int_config=InteractionConfig(language=language),
    )
    try:
        problems = asyncio.run(run(agent, QUESTIONS[language], ANSWERS[language]))
        print("\nEverything was as expected." if not problems else "\nNot as expected:\n  " + "\n  ".join(problems))
        print("If Whisper heard other words than you said, that is a mistake of Whisper and not of NarDial.")
        sys.exit(1 if problems else 0)
    finally:
        # Stop here, while the agent still exists. Otherwise the Whisper service keeps the component of this run,
        # and that one gives empty answers in the next run.
        SICApplication().shutdown()


if __name__ == "__main__":
    main()
