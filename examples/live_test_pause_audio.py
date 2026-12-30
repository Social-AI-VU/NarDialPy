"""
=========================
Live test - pause an audio file
=========================
Checks that a pause stops an audio file on this computer's speakers, and that the file plays again from the
start. The sound is made by the script: eight tones that go up. It takes about 30 seconds. At the end the
script prints what was not as expected.

    python examples/live_test_pause_audio.py

Needed: Redis, in a separate terminal:

    conf/redis/redis-server.exe conf/redis/redis.conf

Step 1: only listen. The script pauses and continues by itself.
Step 2: press the space bar during the tones, and press it again after a few seconds.
=========================
"""
import asyncio
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))  # test the code next to this script, also in a git worktree

from sic_framework.devices.common_desktop.desktop_speakers import SpeakersConf
from sic_framework.devices.desktop import Desktop

from nardial.conversation_agent import ConversationAgent
from nardial.interaction_orchestrator import InteractionConfig
from nardial.providers.device.desktop import DesktopAdapter
from nardial.providers.nlu.written_keyword import WrittenKeywordNLUProvider
from nardial.providers.tts.null import NullTTSProvider

SAMPLE_RATE = 22050
TONES = 8
TONE_SECONDS = 0.75
FILE_SECONDS = TONES * TONE_SECONDS
MAX_STOP_SECONDS = 0.5
MAX_LOOP_DELAY = 0.3


def write_tones(path):
    t = np.arange(int(SAMPLE_RATE * TONE_SECONDS)) / SAMPLE_RATE
    fade = np.minimum(1, np.minimum(t, t[::-1]) / 0.02)
    tones = [np.sin(2 * np.pi * 262 * 2 ** (2 * i / 12) * t) * fade for i in range(TONES)]
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes((np.concatenate(tones) * 6000).astype(np.int16).tobytes())


async def play(agent, path, events, script_pauses):
    """Play the file with one pause; returns what was not as expected."""
    problems, actions = [], []
    control = agent.orchestrator.control
    events.clear()

    def on_action(action):
        actions.append((action, time.monotonic()))

    control.add_listener(on_action)
    playing = asyncio.create_task(agent.play_audio_async(path))
    started = last = time.monotonic()
    longest_delay = 0
    paused_by_script = resumed_by_script = False
    while not playing.done():
        await asyncio.sleep(0.02)
        now = time.monotonic()
        longest_delay, last = max(longest_delay, now - last), now
        if script_pauses and not paused_by_script and now - started > 2:
            paused_by_script = True
            print("  Paused. It must be silent now.", flush=True)
            control.pause()
        elif script_pauses and paused_by_script and not resumed_by_script and now - started > 5:
            resumed_by_script = True
            print("  Continuing. The tones start again from the lowest one.", flush=True)
            control.resume()
    control.remove_listener(on_action)
    await playing

    if longest_delay > MAX_LOOP_DELAY:
        problems.append(f"the session stood still for {longest_delay:.1f} s")
    if [action for action, _ in actions] != ["pause", "resume"]:
        return problems + [f"expected one pause and one resume, but got {[action for action, _ in actions]}"]
    if [event["interrupted"] for _, event in events] != [True, False]:
        return problems + [f"expected a stopped and a complete playback, but got {[e for _, e in events]}"]
    (_, paused_at), (_, resumed_at) = actions
    (stopped_at, _), (ended_at, _) = events
    print(f"  Stopped {stopped_at - paused_at:.2f} s after the pause.")
    if stopped_at - paused_at > MAX_STOP_SECONDS:
        problems.append(f"the file stopped {stopped_at - paused_at:.1f} s after the pause")
    if ended_at - resumed_at < FILE_SECONDS - 0.5:
        problems.append(f"after resume the file played for {ended_at - resumed_at:.1f} of {FILE_SECONDS} s")
    return problems


async def run_steps(agent, path):
    events = []
    agent.orchestrator.on_turn_event = lambda event: events.append((time.monotonic(), event))
    try:
        await agent.orchestrator.start_controls()
        print("\n----- Step 1 of 2: only listen -----", flush=True)
        problems = [f"Step 1: {p}" for p in await play(agent, path, events, script_pauses=True)]
        print("\n----- Step 2 of 2: press space during the tones, and again after a few seconds -----", flush=True)
        await asyncio.sleep(3)
        print("  Now!", flush=True)
        return problems + [f"Step 2: {p}" for p in await play(agent, path, events, script_pauses=False)]
    finally:
        await agent.orchestrator.stop_controls()


def main():
    device = DesktopAdapter(Desktop(speakers_conf=SpeakersConf(sample_rate=SAMPLE_RATE)))
    agent = ConversationAgent(device=device, tts_provider=NullTTSProvider(),
                              nlu_provider=WrittenKeywordNLUProvider(),
                              int_config=InteractionConfig(controls={"toggle_pause": ["space"]}, log_to_file=False))
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "tones.wav"
        write_tones(path)
        problems = asyncio.run(run_steps(agent, str(path)))

    print("\n===== Result =====")
    for problem in problems:
        print(f"NOT OK  {problem}")
    if not problems:
        print("OK  The checks of the script passed.")
    print("Did you hear this in both steps?\n"
          "  - The tones stopped at once at the pause, and it stayed silent\n"
          "  - After the pause, the tones started again from the lowest one")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
