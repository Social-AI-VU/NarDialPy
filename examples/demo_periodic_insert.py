"""
Periodic Insert Demo
====================

Demonstrates how to insert a dialog, such as a check-in, between other
dialogs at a regular period. There are two ways to do this:

1. Within one slot: give the slot a "periodic" option. The period only runs
   while that slot runs. This demo does this for a one-minute riddle round,
   with a check-in every 20 seconds.
2. Across the whole agenda: pass inserts=[...] to SessionManager. The period
   then keeps running from one agenda item into the next. Section 5 below
   shows how.

The period is either time ("every_seconds") or a number of dialogs
("every_dialogs"). Check-ins only come between dialogs: a riddle you are
still answering is never interrupted, so a time-based check-in can come a
little later than planned. See "Inserting a dialog periodically" in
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

Riddles and fun facts run only once per participant. To run the demo
again, change participant_id below (or delete the participant's history).
"""

import sys
from pathlib import Path

from sic_framework.devices.desktop import Desktop

from nardial.agenda.periodic import PeriodicInsert
from nardial.providers.device.desktop import DesktopAdapter
from nardial.providers.tts.null import NullTTSProvider
from nardial.providers.nlu.written_keyword import WrittenKeywordNLUProvider
from nardial.providers.llm.echo import EchoLLMProvider
from nardial.conversation_agent import ConversationAgent
from nardial.session_manager import SessionManager

BASE_DIR = Path(__file__).resolve().parent
DIALOG_JSON_PATH = BASE_DIR / "dialog_json" / "periodic_insert_dialogs.json"

if __name__ == "__main__":
    # =========================
    # 1. PROVIDERS (no cloud services needed)
    # =========================
    desktop = Desktop()
    device = DesktopAdapter(desktop)

    # =========================
    # 2. CREATE THE CONVERSATION AGENT
    # =========================
    agent = ConversationAgent(
        device=device,
        tts_provider=NullTTSProvider(),
        nlu_provider=WrittenKeywordNLUProvider(),
        llm_provider=EchoLLMProvider(),
    )

    # =========================
    # 3. THE SESSION AGENDA, with a check-in inside the riddle round
    # =========================
    session_agenda = [
        "riddle_greeting",
        {
            "type": "narrative_slot",
            "thread": "riddles",
            # Keep picking the next riddle for 60 seconds. count_min/count_max
            # are set to None to remove the default "resolve exactly once".
            "bounds": {"count_min": None, "count_max": None, "duration_min": 60, "duration_max": 60},
            # Insert a check-in every 20 seconds while this slot runs. The two
            # check-in dialogs take turns. They are functional dialogs, which
            # may run more than once per session (chitchat and narrative
            # dialogs run only once).
            "periodic": {
                "dialog_ids": ["checkin_fun", "checkin_energy"],
                "every_seconds": 20,
                # Exactly 2 check-ins: if one didn't fit (e.g. because a riddle
                # ran long), it runs right after the round instead.
                "min_inserts": 2,
                "max_inserts": 2,
            },
            # Other options:
            #   "every_dialogs": 2   -> after every 2 riddles, instead of every_seconds
            #   "first_after": 10    -> the first check-in after 10 s (default: one period)
            #   "align": "spacing"   -> wait 20 s after each check-in has ended
        },
        {"type": "chitchat_slot", "bounds": {"count_min": 2, "count_max": 2}},   # two fun facts
        "riddle_farewell",
    ]

    # =========================
    # 4. RUN THE SESSION
    # =========================
    session_manager = SessionManager(
        session_agenda=session_agenda,
        agent=agent,
        dialog_json_path=str(DIALOG_JSON_PATH),
        participant_id="periodic_insert_demo_participant",
    )
    session_manager.run()

    sys.exit()

    # =========================
    # 5. ALTERNATIVE: a check-in across the whole agenda
    # =========================
    # Instead of the "periodic" option on one slot, pass the check-in to
    # SessionManager. It then counts the dialogs of every agenda item: here a
    # check-in after every 2 dialogs, from the greeting until the farewell,
    # counting only riddles (the fun facts are chitchat dialogs). To try it,
    # remove the "periodic" option above and the sys.exit(), and run this
    # instead of section 4.
    #
    # session_manager = SessionManager(
    #     session_agenda=session_agenda,
    #     agent=agent,
    #     dialog_json_path=str(DIALOG_JSON_PATH),
    #     participant_id="periodic_insert_demo_participant",
    #     inserts=[
    #         PeriodicInsert(
    #             ["checkin_fun", "checkin_energy"],
    #             every_dialogs=2,                # or every_seconds=30
    #             start_after="riddle_greeting",  # start counting after this dialog
    #             stop_before="riddle_farewell",  # no check-ins from this dialog on
    #             exclude_types=["chitchat"],     # these dialog types don't count
    #         ),
    #     ],
    # )
    # session_manager.run()
    #
    # In a session plan file, the same goes in a template next to its agenda:
    #   "inserts": [{"dialog_ids": ["checkin_fun", "checkin_energy"], "every_dialogs": 2,
    #                "start_after": "riddle_greeting", "stop_before": "riddle_farewell",
    #                "exclude_types": ["chitchat"]}]
