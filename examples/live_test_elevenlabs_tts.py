"""
=========================
Live test - ElevenLabs speech
=========================
Checks with the real ElevenLabs service what the robot says, that a pause stops it, and that the session
continues after an error. It takes about one minute and uses this computer's speakers. The script pauses and
continues by itself: you only listen. At the end it prints what was not as expected.

    python examples/live_test_elevenlabs_tts.py

Options: --voice <voice id> (default: the voice of the ElevenLabs demo).

Needed: an ElevenLabs key as ELEVENLABS_API_KEY, in the environment or in conf/.env (here or in a folder
above), and in separate terminals:

    conf/redis/redis-server.exe conf/redis/redis.conf
    run-elevenlabs-tts
=========================
"""
import argparse
import asyncio
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))  # test the code next to this script, also in a git worktree

from dotenv import load_dotenv
from sic_framework.devices.common_desktop.desktop_speakers import SpeakersConf
from sic_framework.devices.desktop import Desktop

from nardial.conversation_agent import ConversationAgent
from nardial.interaction_orchestrator import InteractionConfig
from nardial.providers.device.desktop import DesktopAdapter
from nardial.providers.nlu.written_keyword import WrittenKeywordNLUProvider
from nardial.providers.tts.cacher import TTSCacher
from nardial.providers.tts.elevenlabs import ElevenLabsTTSConf, ElevenLabsTTSProvider

SENTENCES = ["Je komt morgen?", "Je komt morgen.", "Het hek is 3,5 meter hoog.", "Heb je zo'n foto van Oma's huis?"]
LONG_TEXT = ("Dit is het eerste stuk van een lang verhaal. Nu komt het tweede stuk van het verhaal. "
             "Daarna komt het derde stuk. En dit is het laatste stuk van het verhaal.")
PAUSE_SECONDS = 8


class Recorder:
    """Remembers when text was requested and audio was played, and which errors were logged."""

    def __init__(self, tts, device):
        self.requested, self.played, self.errors = [], [], []
        request, play = tts._tts.request, device.play_audio_bytes

        def record_request(message, **kwargs):
            self.requested.append((time.monotonic(), message.text))
            return request(message, **kwargs)

        def record_play(audio, sample_rate):
            self.played.append(time.monotonic())
            play(audio, sample_rate)

        tts._tts.request, device.play_audio_bytes = record_request, record_play
        handler = logging.Handler(logging.ERROR)
        handler.emit = lambda record: self.errors.append(record.getMessage())
        logging.getLogger("nardial.providers.tts").addHandler(handler)

    def clear(self):
        for events in (self.requested, self.played, self.errors):
            events.clear()


async def run_steps(agent, recorder):
    """Do the three steps; returns what was not as expected."""
    problems = []

    print("\n----- Step 1 of 3: pronunciation -----", flush=True)
    for sentence in SENTENCES:
        print(f"  {sentence}", flush=True)
        await agent.say(sentence)
    if [text for _, text in recorder.requested] != SENTENCES:
        problems.append(f"Step 1: the service got another text: {[text for _, text in recorder.requested]}")
    if len(recorder.played) != len(SENTENCES):
        problems.append(f"Step 1: {len(recorder.played)} of {len(SENTENCES)} sentences were played")

    print(f"\n----- Step 2 of 3: a pause of {PAUSE_SECONDS} seconds in a long text -----", flush=True)
    recorder.clear()
    control = agent.orchestrator.control
    speech = asyncio.create_task(agent.say(LONG_TEXT))
    while not recorder.played and not speech.done():
        await asyncio.sleep(0.05)
    if speech.done():
        problems.append("Step 2: nothing was played")
    else:
        await asyncio.sleep(0.5)
        paused_at = time.monotonic()
        control.pause()
        print("  Paused. The current piece may finish, and then it must be silent.", flush=True)
        await asyncio.sleep(PAUSE_SECONDS)
        during_pause = ([at for at, _ in recorder.requested if at > paused_at]
                        + [at for at in recorder.played if at > paused_at])
        if during_pause:
            problems.append(f"Step 2: {len(during_pause)} new requests or pieces of audio during the pause")
        before = len(recorder.played)
        print("  Continuing. The text starts again from the beginning.", flush=True)
        control.resume()
        await speech
        if len(recorder.played) - before != 4:
            problems.append(f"Step 2: {len(recorder.played) - before} of 4 pieces were played after the pause")

    print("\n----- Step 3 of 3: a voice that does not exist, and then a normal sentence -----", flush=True)
    recorder.clear()
    await agent.say("Deze zin hoor je niet.", voice_settings={"voice_id": "does-not-exist"})
    if recorder.played or not recorder.errors:
        problems.append("Step 3: the wrong voice was played, or no error was logged")
    recorder.clear()
    await agent.say("En nu praat ik weer gewoon verder.")
    if len(recorder.played) != 1:
        problems.append("Step 3: the sentence after the error was not played")
    return problems


def main():
    parser = argparse.ArgumentParser(description="Live test of ElevenLabs speech.")
    parser.add_argument("--voice", default="9BWtsMINqrJLrRacOk9x", help="ElevenLabs voice id")
    args = parser.parse_args()
    for folder in (ROOT, *ROOT.parents):
        load_dotenv(folder / "conf" / ".env")
    if not os.getenv("ELEVENLABS_API_KEY"):
        sys.exit("No ELEVENLABS_API_KEY found in the environment or in conf/.env.")

    device = DesktopAdapter(Desktop(speakers_conf=SpeakersConf(sample_rate=22050)))
    with tempfile.TemporaryDirectory() as cache:  # an empty cache, so that every sentence is requested
        tts = ElevenLabsTTSProvider(
            conf=ElevenLabsTTSConf(api_key=os.environ["ELEVENLABS_API_KEY"], voice_id=args.voice,
                                   model_id="eleven_flash_v2_5", sample_rate=22050),
            device=device, tts_cacher=TTSCacher(cache))
        # Controls without keys: the script pauses by itself
        agent = ConversationAgent(device=device, tts_provider=tts, nlu_provider=WrittenKeywordNLUProvider(),
                                  int_config=InteractionConfig(controls={"start_paused": False}))
        problems = asyncio.run(run_steps(agent, Recorder(tts, device)))

    print("\n===== Result =====")
    for problem in problems:
        print(f"NOT OK  {problem}")
    if not problems:
        print("OK  The checks of the script passed.")
    print("Did you hear this in step 1?\n"
          "  - The first sentence sounds like a question, the second one does not\n"
          "  - \"drie komma vijf meter\", and not \"vijfendertig meter\"\n"
          "  - \"zo'n foto\" and \"Oma's huis\" sound normal")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
