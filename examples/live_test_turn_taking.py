"""
=========================
Live test - Turn-taking times in the session log
=========================
Checks on a real robot whether the `robot_speech` and `listen` events in the session log are right.
It takes about two minutes: five short steps, with instructions in the terminal. At the end it prints
the measured times and what was not as expected.

    python examples/live_test_turn_taking.py --robot reachy --ip <robot ip>    # wireless Reachy Mini
    python examples/live_test_turn_taking.py --robot reachy                    # Reachy Mini on USB
    python examples/live_test_turn_taking.py --robot nao --ip <robot ip>       # or pepper
    python examples/live_test_turn_taking.py                                   # this computer, without robot

Options: --english (English instead of Dutch), --no-vad (without run-voice-detection),
--keyfile <path> (default: conf/google/google_keyfile.json, here or in a folder above).

Needed: a Google key for Dialogflow and Text-to-Speech, and in separate terminals:

    conf/redis/redis-server.exe conf/redis/redis.conf
    run-dialogflow
    run-google-tts
    run-voice-detection         (not needed with --no-vad)

For NAO and Pepper, add --bind 0.0.0.0 to the Redis command. Choose your own password first, see
"Using a robot" in the README. This script does not load conf/.env, so also set DB_PASS in its
terminal and in those of the services.
=========================
"""
import argparse
import json
import os
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))  # test the code next to this script, also in a git worktree

from nardial.conversation_agent import ConversationAgent
from nardial.interaction_orchestrator import InteractionConfig
from nardial.mini_dialogs import MiniDialog
from nardial.session_manager import SessionManager

TEXTS = {
    "nl": {
        "voice": "nl-NL-Standard-D",
        "speech": "Hallo! Dit is een test. Ik zeg nu een wat langere zin, zodat je goed kunt horen wanneer ik klaar ben.",
        "short": "Vind je honden leuk?", "short_answer": "ja",
        "long": "Wat heb je vandaag gedaan?",
        "nothing": "Heb je honger?",
        "skip": "Zullen we stoppen?",
    },
    "en": {
        "voice": "en-US-Neural2-C",
        "speech": "Hello! This is a test. I am now saying a longer sentence, so that you can hear when I am done.",
        "short": "Do you like dogs?", "short_answer": "yes",
        "long": "What did you do today?",
        "nothing": "Are you hungry?",
        "skip": "Shall we stop?",
    },
}

# Pressing Enter at the end of step 1 takes a moment; more than this apart means the logged end is wrong.
MAX_REACTION_SECONDS = 1.0


class EnterPress:
    """Remembers when Enter was pressed, while the session goes on."""

    def __init__(self):
        self.at = None
        self._thread = threading.Thread(target=self._wait, daemon=True)

    def start(self):
        self._thread.start()

    def _wait(self):
        input()
        self.at = datetime.now()

    def finish(self):
        if self._thread.is_alive():
            print("(Press Enter if you have not done so yet.)", flush=True)
            self._thread.join()


speech_end = EnterPress()


@MiniDialog.register("live_test_instruct")
def instruct(number, text):
    if number == 2:
        speech_end.finish()
    print(f"\n----- Step {number} of 5 -----\n{text}", flush=True)
    input("Press Enter to start this step... ")
    if number == 1:
        speech_end.start()


def make_dialogs(texts):
    steps = [
        ("speech", "The robot says a few sentences. Press Enter AGAIN at the moment it stops speaking.",
         {"type": "say", "text": texts["speech"]}),
        ("short", f"The robot asks a question. Answer only: \"{texts['short_answer']}\".",
         {"type": "ask_yesno", "text": texts["short"]}),
        ("long", "The robot asks a question. Answer with one full sentence, then be silent.",
         {"type": "ask_open", "text": texts["long"]}),
        ("nothing", "The robot asks a question. Say nothing, for 5 seconds.",
         {"type": "ask_yesno", "text": texts["nothing"], "timeout": 5}),
        ("skip", "The robot asks a question. Say nothing, and press the S key once it has finished speaking.",
         {"type": "ask_yesno", "text": texts["skip"], "timeout": 15}),
    ]
    return [{"id": name, "type": "functional", "functional_type": "live_test", "moves": [move],
             "prerequisites": [{"execute": "live_test_instruct", "args": [number, text]}]}
            for number, (name, text, move) in enumerate(steps, start=1)]


def make_device(args):
    if args.robot == "reachy":
        from sic_framework.devices.reachy_mini import ReachyMiniDevice
        from nardial.providers.device.reachy_mini import ReachyMiniAdapter
        if args.ip:
            return ReachyMiniAdapter(ReachyMiniDevice(mode="wireless", robot_ip=args.ip))
        return ReachyMiniAdapter(ReachyMiniDevice(mode="local"))
    if args.robot == "nao":
        from sic_framework.devices import Nao
        from nardial.providers.device.nao import NaoAdapter
        return NaoAdapter(Nao(ip=args.ip))
    if args.robot == "pepper":
        from sic_framework.devices import Pepper
        from nardial.providers.device.pepper import PepperAdapter
        return PepperAdapter(Pepper(ip=args.ip))
    from sic_framework.devices.common_desktop.desktop_speakers import SpeakersConf
    from sic_framework.devices.desktop import Desktop
    from nardial.providers.device.desktop import DesktopAdapter
    return DesktopAdapter(Desktop(speakers_conf=SpeakersConf(sample_rate=22050)))


def make_agent(args, language, voice):
    from sic_framework.services.dialogflow.dialogflow import DialogflowConf
    from nardial.providers.nlu.dialogflow import DialogflowNLUProvider
    from nardial.providers.tts.google import GoogleTTSConf, GoogleTTSProvider

    with open(args.keyfile, encoding="utf-8") as f:
        keyfile_json = json.load(f)
    device = make_device(args)
    # Must match the microphone, or Dialogflow understands nothing: 44.1 kHz on the desktop, 16 kHz on the robots.
    sample_rate = 44100 if args.robot == "desktop" else 16000
    vad = None
    if not args.no_vad:
        from nardial.providers.vad.sic_voice_detection import SICVoiceDetectionProvider
        vad = SICVoiceDetectionProvider(mic=device.get_mic())
    return ConversationAgent(
        device=device,
        tts_provider=GoogleTTSProvider(conf=GoogleTTSConf(google_tts_voice_name=voice), device=device,
                                       keyfile_path=str(args.keyfile)),
        nlu_provider=DialogflowNLUProvider(conf=DialogflowConf(keyfile_json=keyfile_json, language=language,
                                                               sample_rate_hertz=sample_rate),
                                           mic=device.get_mic()),
        vad_provider=vad,
        int_config=InteractionConfig(language=language, vad_endpointing=not args.no_vad,
                                     controls={"skip_listen": ["s"]}),
    )


def seconds(start, end):
    """Seconds between two logged times, or None when one is missing."""
    if start is None or end is None:
        return None
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def show(value):
    return "     -" if value is None else f"{value:5.2f}s"


def check(events, vad, pressed_at):
    """Print the times of each step; returns what was not as expected."""
    steps, current = {}, None
    for event in events:
        if event["type"] == "dialog_start":
            current = steps.setdefault(event["dialog_id"], {"robot_speech": [], "listen": []})
        elif event["type"] in ("robot_speech", "listen") and current is not None:
            current[event["type"]].append(event)

    problems = []
    print("\n===== Measured times =====")
    print("Speech    request > audio   audio > end")
    for name, step in steps.items():
        for speech in step["robot_speech"]:
            print(f"{name:9} {show(seconds(speech['requested_at'], speech['audio_started_at'])):>14}"
                  f"{show(seconds(speech['audio_started_at'], speech['ended_at'])):>14}")
            if speech["audio_started_at"] is None:
                problems.append(f"{name}: the start of the audio is missing")
        if not step["robot_speech"]:
            problems.append(f"{name}: the robot's speech was not logged")

    print("\nListen    ended because      total   last transcript > result   VAD changes")
    # A late or misheard answer can end in another way, so this is worth a look rather than always an error.
    expected = {"short": "keyword_shortcut", "long": "silence" if vad else "nlu_provider",
                "nothing": "timeout", "skip": "skip"}
    for name, reason in expected.items():
        listens = steps.get(name, {}).get("listen", [])
        if not listens:
            problems.append(f"{name}: no listen was logged")
        for listen in listens:
            print(f"{name:9} {listen['end_reason']:17}{show(seconds(listen['started_at'], listen['ended_at']))}"
                  f"{show(seconds(listen['last_transcript_at'], listen['ended_at'])):>27}   {len(listen['vad'])}")
            order = [listen[key] for key in ("started_at", "first_transcript_at", "last_transcript_at", "ended_at")
                     if listen[key]]
            if order != sorted(order):
                problems.append(f"{name}: the times are not in order: {order}")
            if name in ("short", "long") and listen["first_transcript_at"] is None:
                problems.append(f"{name}: no transcript arrived. Did you answer, and does the microphone work?")
            if vad and name == "long" and not any(change["speaking"] for change in listen["vad"]):
                problems.append("long: the VAD did not report speech")
        if listens and listens[-1]["end_reason"] != reason:
            problems.append(f"{name}: ended because of '{listens[-1]['end_reason']}', expected '{reason}'")

    speech = steps.get("speech", {}).get("robot_speech")
    if speech and pressed_at is not None:
        difference = seconds(speech[0]["ended_at"], pressed_at.isoformat())
        print(f"\nYou pressed Enter {difference:+.2f}s after the logged end of the robot's speech in step 1.")
        if abs(difference) > MAX_REACTION_SECONDS:
            problems.append(f"speech: the logged end is {difference:+.2f}s from when you pressed Enter")
    return problems


def find_keyfile():
    """The Google key of this folder, or of the main folder when this is a worktree inside it."""
    for folder in (ROOT, *ROOT.parents):
        path = folder / "conf" / "google" / "google_keyfile.json"
        if path.exists():
            return path
    return None


def main():
    parser = argparse.ArgumentParser(description="Live test of the turn-taking times in the session log.")
    parser.add_argument("--robot", choices=["desktop", "reachy", "nao", "pepper"], default="desktop")
    parser.add_argument("--ip", help="IP address of the robot")
    parser.add_argument("--english", action="store_true")
    parser.add_argument("--no-vad", action="store_true", help="do not use run-voice-detection")
    parser.add_argument("--keyfile", type=lambda p: Path(p).resolve(), default=find_keyfile())
    args = parser.parse_args()
    if args.robot in ("nao", "pepper") and not args.ip:
        parser.error(f"--robot {args.robot} needs --ip")
    if args.keyfile is None:
        parser.error("no conf/google/google_keyfile.json found; use --keyfile")

    os.chdir(ROOT)  # the session log goes to participants/ in this folder
    language = "en" if args.english else "nl"
    participant_id = f"live_test_{datetime.now():%Y%m%d_%H%M%S}"
    dialogs = make_dialogs(TEXTS[language])
    agent = make_agent(args, language, TEXTS[language]["voice"])
    with tempfile.TemporaryDirectory() as folder:
        dialog_path = Path(folder) / "dialogs.json"
        dialog_path.write_text(json.dumps(dialogs, ensure_ascii=False), encoding="utf-8")
        manager = SessionManager(session_agenda=[dialog["id"] for dialog in dialogs], agent=agent,
                                 dialog_json_path=str(dialog_path), participant_id=participant_id,
                                 use_redis_datastore=False, print_session_history=False)
    manager.run()

    log_path = (Path("participants") / f"{participant_id}.json").resolve()
    events = json.loads(log_path.read_text(encoding="utf-8"))["sessions"][-1]["events"]
    problems = check(events, vad=not args.no_vad, pressed_at=speech_end.at)
    print("\n===== Result =====")
    print("Everything as expected." if not problems else "Worth a look:")
    for problem in problems:
        print(f"- {problem}")
    print(f"\nSession log: {log_path}", flush=True)


if __name__ == "__main__":
    main()
