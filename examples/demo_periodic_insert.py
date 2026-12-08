"""
Periodic Insert Demo
====================

Demonstrates the `periodic` option of an agenda slot: a 60-second riddle
round (a narrative_slot that keeps going until the time is up) with a
check-in dialog inserted every 20 seconds. Check-ins only come between
riddles: a riddle you are still answering is never interrupted, so a
check-in can come a little later than planned. The two check-in dialogs
take turns.

See the "Inserting a dialog periodically" section of
docs/AGENDA_SYSTEM_GUIDE.md for all options.

No cloud services are required: spoken text is printed to the terminal
(NullTTSProvider) and NLU input is read from the keyboard
(WrittenKeywordNLUProvider).

Setup
-----
1. Start Redis in a separate terminal:

       # Windows
       conf/redis/redis-server.exe conf/redis/redis.conf

       # macOS / Linux
       redis-server conf/redis/redis.conf

2. Run this script:

       python examples/demo_periodic_insert.py

3. Type your answers in the terminal. Answer the check-ins with yes or no.
   At the end, the script prints when each check-in happened.
"""

import sys
import time
from pathlib import Path

from sic_framework.devices.desktop import Desktop

from nardial.agenda.items import NarrativeSlot
from nardial.agenda.periodic import PeriodicInsert
from nardial.agenda.slot_bounds import SlotBounds
from nardial.providers.device.desktop import DesktopAdapter
from nardial.providers.tts.null import NullTTSProvider
from nardial.providers.nlu.written_keyword import WrittenKeywordNLUProvider
from nardial.providers.llm.echo import EchoLLMProvider
from nardial.conversation_agent import ConversationAgent
from nardial.mini_dialogs import MiniDialog
from nardial.session_manager import SessionManager

BASE_DIR = Path(__file__).resolve().parent
DIALOG_JSON_PATH = BASE_DIR / "dialog_json" / "periodic_insert_dialogs.json"

BLOCK_SECONDS = 60      # length of the riddle round
CHECKIN_EVERY = 20      # seconds between check-ins

if __name__ == "__main__":
    # =========================
    # 1. PROVIDERS (no cloud services needed)
    # =========================
    desktop = Desktop()
    device = DesktopAdapter(desktop)

    agent = ConversationAgent(
        device=device,
        tts_provider=NullTTSProvider(),
        nlu_provider=WrittenKeywordNLUProvider(),
        llm_provider=EchoLLMProvider(),
    )

    # =========================
    # 2. THE SESSION AGENDA
    # =========================
    riddle_round = NarrativeSlot(
        thread="riddles",
        # Keep picking the next riddle until BLOCK_SECONDS have passed.
        # count_max=None removes the default "resolve exactly once" limit.
        # The riddle that is running when the time is up still finishes.
        bounds=SlotBounds(count_max=None, duration_min=BLOCK_SECONDS, duration_max=BLOCK_SECONDS),
        # Every CHECKIN_EVERY seconds, insert the next check-in between two
        # riddles. Check-ins don't count towards count_min/count_max, but
        # their time does count towards the duration.
        #   - align="schedule" (default) aims for 20, 40 s, ... from the start;
        #     align="spacing" would wait 20 s after each check-in has ended.
        #   - first_after=... would change when the first check-in comes.
        #   - every_dialogs=3 instead of every_seconds would insert a check-in
        #     after every 3 riddles.
        # To span the whole agenda instead of this one slot, pass the insert
        # to SessionManager(inserts=[PeriodicInsert(...)]).
        # The check-ins are functional dialogs: those may run more than once
        # per session (chitchat and narrative dialogs run only once).
        periodic=PeriodicInsert(
            dialog_ids=["checkin_fun", "checkin_energy"],  # take turns
            every_seconds=CHECKIN_EVERY,
            # Exactly 2 check-ins: min_inserts makes up a check-in that didn't
            # fit (e.g. because a riddle ran long) right after the round ends.
            min_inserts=2,
            max_inserts=2,
        ),
    )

    # The same slot written as JSON, e.g. for a session plan file:
    #
    # {
    #   "type": "narrative_slot",
    #   "thread": "riddles",
    #   "bounds": {"count_max": null, "duration_min": 60, "duration_max": 60},
    #   "periodic": {"dialog_ids": ["checkin_fun", "checkin_energy"], "every_seconds": 20, "min_inserts": 2, "max_inserts": 2}
    # }

    session_agenda = [
        "riddle_greeting",
        riddle_round,
        "riddle_farewell",
    ]

    # =========================
    # 3. RUN THE SESSION
    # =========================
    session_manager = SessionManager(
        session_agenda=session_agenda,
        agent=agent,
        dialog_json_path=str(DIALOG_JSON_PATH),
        participant_id="periodic_insert_demo_participant",
    )

    # Only for the summary at the end: note when each dialog starts.
    timeline = []
    block_start = None
    _original_run = MiniDialog.run

    async def run_and_note_time(self, *args, **kwargs):
        global block_start
        if self.dialog_id.startswith("riddle_") and self.dialog_id[7:].isdigit() and block_start is None:
            block_start = time.monotonic()
        if block_start is not None and self.dialog_id != "riddle_farewell":
            timeline.append((time.monotonic() - block_start, self.dialog_id))
        return await _original_run(self, *args, **kwargs)

    MiniDialog.run = run_and_note_time

    session_manager.run()

    print("\nRiddle round timeline (seconds since the first riddle):")
    for seconds, dialog_id in timeline:
        marker = "  <-- check-in" if dialog_id.startswith("checkin") else ""
        print(f"  {seconds:6.1f} s  {dialog_id}{marker}")

    sys.exit()
