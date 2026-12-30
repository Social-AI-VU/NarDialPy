"""
=========================
Live test - Google speech
=========================
Checks with the real Google Text-to-Speech service what the robot says, that a pause stops it, and that the
session continues after an error. It takes about one minute and uses this computer's speakers. The script pauses
and continues by itself: you only listen. At the end it prints what was not as expected.

    python examples/live_test_google_tts.py

Options: --voice <voice name> (default: nl-NL-Standard-D) and --gender <MALE or FEMALE>.

Needed: a Google key in conf/google/google_keyfile.json (here or in a folder above), and in separate terminals:

    conf/redis/redis-server.exe conf/redis/redis.conf
    run-google-tts
=========================
"""
import argparse
import asyncio
import sys
import tempfile

# The steps are the same as for ElevenLabs. This import also makes sure that the code next to this script is tested.
from live_test_elevenlabs_tts import ROOT, Recorder, run_steps, show_result

from sic_framework.devices.common_desktop.desktop_speakers import SpeakersConf
from sic_framework.devices.desktop import Desktop

from nardial.conversation_agent import ConversationAgent
from nardial.interaction_orchestrator import InteractionConfig
from nardial.providers.device.desktop import DesktopAdapter
from nardial.providers.nlu.written_keyword import WrittenKeywordNLUProvider
from nardial.providers.tts.cacher import TTSCacher
from nardial.providers.tts.google import GoogleTTSConf, GoogleTTSProvider


def main():
    parser = argparse.ArgumentParser(description="Live test of Google speech.")
    parser.add_argument("--voice", default="nl-NL-Standard-D", help="Google voice name")
    parser.add_argument("--gender", default="FEMALE", choices=["MALE", "FEMALE"], help="gender of the voice")
    args = parser.parse_args()
    keyfiles = [folder / "conf" / "google" / "google_keyfile.json" for folder in (ROOT, *ROOT.parents)]
    keyfile = next((path for path in keyfiles if path.is_file()), None)
    if keyfile is None:
        sys.exit("No conf/google/google_keyfile.json found.")

    device = DesktopAdapter(Desktop(speakers_conf=SpeakersConf(sample_rate=24000)))
    with tempfile.TemporaryDirectory() as cache:  # an empty cache, so that every sentence is requested
        tts = GoogleTTSProvider(
            conf=GoogleTTSConf(google_tts_voice_name=args.voice, google_tts_voice_gender=args.gender),
            device=device, keyfile_path=str(keyfile), tts_cacher=TTSCacher(cache))
        # Controls without keys: the script pauses by itself
        agent = ConversationAgent(device=device, tts_provider=tts, nlu_provider=WrittenKeywordNLUProvider(),
                                  int_config=InteractionConfig(controls={"start_paused": False}))
        # Google gets a long text in one piece
        problems = asyncio.run(run_steps(agent, Recorder(tts, device), pieces=1,
                                         wrong_voice={"voice_name": "does-not-exist"}))
    show_result(problems)


if __name__ == "__main__":
    main()
