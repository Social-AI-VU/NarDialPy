"""
=========================
Live test - a voice on our own server
=========================
Measures how soon the robot speaks with a voice of the TTS service of SIC, and checks the cache, a pause and an
answer of a language model. It takes about two minutes. The script pauses and continues by itself: you only listen.
At the end it prints what was not as expected.

    python examples/live_test_local_tts.py --voices <folder>                            # this computer's speakers
    python examples/live_test_local_tts.py --voices <folder> --robot nao --ip <robot ip>

Options:
    --node <name>          the machine that runs the services, its SIC_IP (default: gx10-lab)
    --voices <folder>      a folder with robin.wav (16-bit mono, about 10 seconds) and robin.txt (its exact words)
    --voice <name>         which voice to use (default: the first one in the folder)
    --start-delay 0 0.2    one or more delays to compare. Steps 2 to 4 use the last one

Needed: a node that hosts "tts" and "llm", and the package nardial[llm]. This computer, the node and the robot must use
the same Redis. Set its DB_IP, DB_PORT and DB_PASS in the environment or in conf/.env (here or in a folder above).

Is that Redis on another machine, and do you use the workspace with tools/task.py? Then set DB_IP, DB_PORT and DB_PASS,
and run this script with the Python of the task (.venv in the task folder). Do not use "task.py run", because it uses
its own Redis port for each task.
=========================
"""
import argparse
import asyncio
import logging
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))  # test the code next to this script, also in a git worktree

from dotenv import load_dotenv
from sic_framework.services.llm import LLMConf
from sic_framework.services.tts import TTSConf

from nardial.conversation_agent import ConversationAgent
from nardial.interaction_orchestrator import InteractionConfig
from nardial.providers.llm.sic_llm import SICLLMProvider
from nardial.providers.nlu.written_keyword import WrittenKeywordNLUProvider
from nardial.providers.tts.cacher import TTSCacher
from nardial.providers.tts.local import LocalTTSProvider

SENTENCES = ["Hoi! Wat leuk dat je er bent.",
             "Zullen we samen een verhaal maken over een robot en een heel klein vogeltje?",
             "Ik ben benieuwd wat jij vandaag allemaal hebt gedaan."]
LONG_SENTENCE = ("Er was eens een robot die elke ochtend naar het bos liep om daar naar de vogels te luisteren, en op een "
                 "dag hoorde hij een vogeltje dat zo mooi zong dat hij helemaal vergat om weer naar huis te gaan.")
QUESTION = "Vertel in twee korte zinnen waarom vogels zingen."
PAUSE_AFTER_SECONDS = 2
PAUSE_SECONDS = 4
STOP_SECONDS = 0.5  # the sound must have stopped this soon after a pause


class MeasuredTTS(LocalTTSProvider):
    """Remembers when each piece of audio arrived."""

    def __init__(self, *args, **kwargs):
        self.pieces = []  # (time of arrival, seconds of audio)
        super().__init__(*args, **kwargs)

    def _on_chunk(self, chunk):
        if chunk.waveform:
            self.pieces.append((time.monotonic(), len(chunk.waveform) / 2 / chunk.sample_rate))
        super()._on_chunk(chunk)

    def needed_delay(self):
        """The start delay that was needed to have no gap: how late the latest piece was."""
        needed, audio, first = 0.0, 0.0, self.pieces[0][0]
        for arrived, seconds in self.pieces:
            needed = max(needed, arrived - first - audio)
            audio += seconds
        return needed


class LiveTest:
    def __init__(self, agent, tts):
        self.agent, self.tts = agent, tts
        self.problems, self.events, self.errors, self.stream_ends = [], [], [], []
        agent.orchestrator.on_turn_event = self.events.append

        play_stream = agent.orchestrator.device.play_audio_stream

        def record_end(chunks, sample_rate):
            play_stream(chunks, sample_rate)
            self.stream_ends.append(time.monotonic())

        agent.orchestrator.device.play_audio_stream = record_end
        handler = logging.Handler(logging.ERROR)
        handler.emit = lambda record: self.errors.append(record.getMessage())
        logging.getLogger("nardial").addHandler(handler)

    async def say(self, name, text, **kwargs):
        """Say a text, and return the seconds until the sound started. None if there was no sound."""
        for remembered in (self.events, self.errors, self.stream_ends, self.tts.pieces):
            remembered.clear()
        await self.agent.say(text, **kwargs)
        self.problems.extend(f"{name}: {error}" for error in self.errors)
        seconds = self.time_to_sound(self.events[-1])
        if seconds is None:
            self.problems.append(f"{name}: no sound")
        return seconds

    @staticmethod
    def time_to_sound(event):
        if event["audio_started_at"] is None:
            return None
        return (datetime.fromisoformat(event["audio_started_at"])
                - datetime.fromisoformat(event["requested_at"])).total_seconds()

    async def compare_delays(self, delays):
        print("\n----- Step 1 of 4: new sentences. Listen for gaps in the sound -----", flush=True)
        for delay in delays:
            self.tts._start_delay = delay
            print(f"  --start-delay {delay:g}", flush=True)
            for sentence in SENTENCES:
                seconds = await self.say("Step 1", sentence, always_regenerate=True)
                if seconds is None:
                    continue
                first_audio = "" if not self.tts.pieces else (
                    f", a delay of {self.tts.needed_delay():.2f} s was needed for no gap")
                print(f"    {show(seconds)} until the sound{first_audio}: {sentence}", flush=True)
                await asyncio.sleep(0.5)

    async def use_cache(self):
        print("\n----- Step 2 of 4: a sentence from the cache -----", flush=True)
        seconds = await self.say("Step 2", SENTENCES[0])
        print(f"    {show(seconds)} until the audio was sent to the speakers", flush=True)
        if self.tts.pieces:
            self.problems.append("Step 2: the sentence was made again")

    async def pause(self):
        print(f"\n----- Step 3 of 4: a pause of {PAUSE_SECONDS} seconds in a long sentence -----", flush=True)
        control = self.agent.orchestrator.control
        speech = asyncio.create_task(self.say("Step 3", LONG_SENTENCE))
        while not speech.done() and not self.tts.pieces:
            await asyncio.sleep(0.02)
        await asyncio.sleep(PAUSE_AFTER_SECONDS)
        if speech.done():
            self.problems.append("Step 3: the sentence ended before the pause")
            return await speech
        paused_at = time.monotonic()
        control.pause()
        print("    Paused. It must be silent at once.", flush=True)
        await asyncio.sleep(PAUSE_SECONDS)
        if not self.stream_ends:
            self.problems.append("Step 3: the sound did not stop")
        else:
            stopped_after = self.stream_ends[0] - paused_at
            print(f"    The sound stopped after {show(stopped_after)}.", flush=True)
            if stopped_after > STOP_SECONDS:
                self.problems.append(f"Step 3: the sound stopped {stopped_after:.1f} seconds after the pause")
        print("    Continuing. The sentence starts again from the beginning.", flush=True)
        control.resume()
        seconds = await speech
        print(f"    {show(seconds)} until the sound after the pause", flush=True)
        if [event["interrupted"] for event in self.events] != [True, False]:
            self.problems.append("Step 3: the sentence was not spoken again after the pause")

    async def answer(self):
        print("\n----- Step 4 of 4: an answer of the language model -----", flush=True)
        print(f"    Question: {QUESTION}", flush=True)
        start = time.monotonic()
        answer = await self.agent.ask_llm(QUESTION, [], "Je bent een vrolijke robot. Antwoord in het Nederlands.")
        thinking = time.monotonic() - start
        if not answer:
            self.problems.append("Step 4: the language model gave no answer")
            return
        print(f"    Answer: {answer}", flush=True)
        seconds = await self.say("Step 4", answer)
        print(f"    {show(thinking)} for the answer, and then {show(seconds)} until the sound", flush=True)

    async def run(self, delays):
        await self.compare_delays(delays)
        await self.use_cache()
        await self.pause()
        await self.answer()


def show(seconds):
    return "no sound" if seconds is None else f"{1000 * seconds:.0f} ms"


def make_device(args):
    if args.robot == "nao":
        from sic_framework.devices import Nao
        from nardial.providers.device.nao import NaoAdapter
        return NaoAdapter(Nao(ip=args.ip))
    from sic_framework.devices.common_desktop.desktop_speakers import SpeakersConf
    from sic_framework.devices.desktop import Desktop
    from nardial.providers.device.desktop import DesktopAdapter
    return DesktopAdapter(Desktop(speakers_conf=SpeakersConf(sample_rate=24000)))


def main():
    parser = argparse.ArgumentParser(description="Live test of a voice on our own server.")
    parser.add_argument("--robot", choices=["desktop", "nao"], default="desktop")
    parser.add_argument("--ip", help="IP address of the robot")
    parser.add_argument("--node", default="gx10-lab", help="the SIC_IP of the machine that runs the services")
    parser.add_argument("--voices", type=Path, default=Path("voices"), help="folder with the recordings and their texts")
    parser.add_argument("--voice", help="name of the voice (default: the first one in the folder)")
    parser.add_argument("--start-delay", type=float, nargs="+", default=[0, 0.2], help="delays to compare, in seconds")
    args = parser.parse_args()
    if args.robot == "nao" and not args.ip:
        parser.error("--robot nao needs --ip")
    voice = args.voice or next((path.stem for path in sorted(args.voices.glob("*.wav"))), None)
    if voice is None:
        parser.error(f"there is no WAV file in {args.voices.absolute()}. Use --voices")
    for folder in (ROOT, *ROOT.parents):
        load_dotenv(folder / "conf" / ".env")

    device = make_device(args)
    llm = SICLLMProvider(ip=args.node, conf=LLMConf(
        provider="local", model="gemma4", temp=0.7, max_tokens=60,
        extra_body={"chat_template_kwargs": {"enable_thinking": False}}))
    with tempfile.TemporaryDirectory() as cache:  # an empty cache
        start = time.monotonic()
        tts = MeasuredTTS(conf=TTSConf(provider="local", voice=voice), device=device, ip=args.node,
                          voices_path=args.voices, tts_cacher=TTSCacher(cache))
        print(f"The voices were ready after {time.monotonic() - start:.1f} seconds")
        # Controls without keys: the script pauses by itself
        agent = ConversationAgent(device=device, tts_provider=tts, nlu_provider=WrittenKeywordNLUProvider(),
                                  llm_provider=llm, int_config=InteractionConfig(controls={"start_paused": False}))
        test = LiveTest(agent, tts)
        asyncio.run(test.run(args.start_delay))

    print("\n===== Result =====")
    for problem in test.problems:
        print(f"NOT OK  {problem}")
    if not test.problems:
        print("OK  The checks of the script passed.")
    if args.robot == "nao":
        print("On a NAO you hear the sound about 0.1 seconds after the time that is shown.")
    print("Did you hear this?\n"
          "  - The voice sounds like the recording\n"
          "  - Step 1 has no gaps or clicks. Which --start-delay was the shortest without gaps?\n"
          "  - In step 3 it was silent at once, and the sentence started again from the beginning")
    sys.exit(1 if test.problems else 0)


if __name__ == "__main__":
    main()
