"""
Periodic Insert Demo
====================

Demonstrates `PeriodicInsert`: a check-in dialog inserted between other
dialogs at a regular period. Pick one of six scenarios; together they show
every option:

    1  slot_time       one slot, every 20 seconds, exactly 2 check-ins
                       (every_seconds, min_inserts, max_inserts)
    2  slot_spacing    one slot, 15 seconds after the previous check-in ended
                       (align="spacing", first_after)
    3  slot_dialogs    one slot, after every 2 riddles, at least 3 check-ins
                       (every_dialogs, min_inserts made up at the end)
    4  agenda_time     whole agenda of short slots, every 30 seconds
                       (SessionManager(inserts=...), start_after, stop_before)
    5  agenda_dialogs  whole agenda, after every 2 riddles; greeting and fun
                       facts don't count (exclude_types, max_inserts)
    6  both            a slot's own check-in plus an agenda-wide one
                       (one insert per gap, the slot's first)

Check-ins only come between dialogs: a riddle you are still answering is
never interrupted, so a time-based check-in can come a little later than
planned. When there are two check-in dialogs, they take turns.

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

2. Run this script, with the scenario's number or name (or none, to get a menu):

       python examples/demo_periodic_insert.py 4

3. Type your answers in the terminal. Answer the check-ins with yes or no.
   At the end, the script prints when each dialog started, marking the
   check-ins.
"""

import sys
import time
from pathlib import Path

from nardial.agenda.items import ChitchatSlot, NarrativeSlot
from nardial.agenda.periodic import PeriodicInsert
from nardial.agenda.slot_bounds import SlotBounds

BASE_DIR = Path(__file__).resolve().parent
DIALOG_JSON_PATH = BASE_DIR / "dialog_json" / "periodic_insert_dialogs.json"

CHECKINS = ["checkin_fun", "checkin_energy"]   # functional dialogs: they may run more than once


def riddles(count=None, seconds=None, periodic=None):
    """A slot of riddles, bounded by a number of riddles or by time.

    count_max=None removes the default "resolve exactly once" limit. With a
    time bound, the riddle that is running when the time is up still finishes.
    """
    if seconds is not None:
        bounds = SlotBounds(count_max=None, duration_min=seconds, duration_max=seconds)
    else:
        bounds = SlotBounds(count_min=count, count_max=count)
    return NarrativeSlot(thread="riddles", bounds=bounds, periodic=periodic)


def fun_facts(count):
    return ChitchatSlot(bounds=SlotBounds(count_min=count, count_max=count))


def mixed_agenda():
    """Short slots of different kinds after each other."""
    return ["riddle_greeting", riddles(count=2), fun_facts(2), riddles(count=2), "riddle_farewell"]


# Each scenario returns (agenda, agenda-wide inserts).

def slot_time():
    # Check-ins every 20 s within a 60-second riddle round. align="schedule"
    # (the default) aims for 20, 40 s, ... from the start of the round.
    # min_inserts=max_inserts=2 gives exactly 2: a check-in that didn't fit
    # (e.g. because a riddle ran long) is made up right after the round.
    # Check-ins don't count towards count_min/count_max, but their time does
    # count towards the duration.
    #
    # The same slot in JSON:
    #   {"type": "narrative_slot", "thread": "riddles",
    #    "bounds": {"count_max": null, "duration_min": 60, "duration_max": 60},
    #    "periodic": {"dialog_ids": ["checkin_fun", "checkin_energy"], "every_seconds": 20,
    #                 "min_inserts": 2, "max_inserts": 2}}
    round_ = riddles(seconds=60, periodic=PeriodicInsert(CHECKINS, every_seconds=20, min_inserts=2, max_inserts=2))
    return ["riddle_greeting", round_, "riddle_farewell"], None


def slot_spacing():
    # The first check-in after 10 s, then each one 15 s after the previous
    # check-in has ended (however long that check-in took).
    periodic = PeriodicInsert(CHECKINS, every_seconds=15, first_after=10, align="spacing")
    return ["riddle_greeting", riddles(seconds=60, periodic=periodic), "riddle_farewell"], None


def slot_dialogs():
    # A check-in after every 2 riddles of a 5-riddle round. That gives 2
    # check-ins between riddles; min_inserts=3 adds the third after the round.
    periodic = PeriodicInsert(CHECKINS, every_dialogs=2, min_inserts=3)
    return ["riddle_greeting", riddles(count=5, periodic=periodic), "riddle_farewell"], None


def agenda_time():
    # One clock across all slots: riddles, fun facts, riddles. It starts after
    # the greeting and stops before the farewell; if fewer than 2 check-ins
    # came by then, the missing ones run just before the farewell.
    #
    # In a session plan template: "inserts": [{"dialog_ids": [...], "every_seconds": 30,
    #   "start_after": "riddle_greeting", "stop_before": "riddle_farewell", "min_inserts": 2}]
    insert = PeriodicInsert(CHECKINS, every_seconds=30, start_after="riddle_greeting",
                            stop_before="riddle_farewell", min_inserts=2)
    return mixed_agenda(), [insert]


def agenda_dialogs():
    # Counting across slots, but only riddles count: the greeting (functional)
    # and the fun facts (chitchat) are left out. At most 2 check-ins.
    insert = PeriodicInsert(CHECKINS, every_dialogs=2, exclude_types=["functional", "chitchat"], max_inserts=2)
    return mixed_agenda(), [insert]


def both():
    # The riddle round has its own check-in after every 2 riddles, and an
    # agenda-wide one comes after every dialog. When both are due, the slot's
    # runs and the other waits for the next gap: there is never more than one
    # check-in between two dialogs.
    round_ = riddles(count=4, periodic=PeriodicInsert("checkin_fun", every_dialogs=2))
    insert = PeriodicInsert("checkin_energy", every_dialogs=1, start_after="riddle_greeting",
                            stop_before="riddle_farewell")
    return ["riddle_greeting", round_, "riddle_farewell"], [insert]


SCENARIOS = [slot_time, slot_spacing, slot_dialogs, agenda_time, agenda_dialogs, both]


def pick_scenario(argv):
    choice = argv[1] if len(argv) > 1 else None
    while True:
        if choice is None:
            print("Scenarios:")
            for number, scenario in enumerate(SCENARIOS, start=1):
                print(f"  {number}  {scenario.__name__}")
            choice = input("Which scenario? ").strip()
        for number, scenario in enumerate(SCENARIOS, start=1):
            if choice in (str(number), scenario.__name__):
                return scenario
        print(f"Unknown scenario {choice!r}")
        choice = None


def main():
    from sic_framework.devices.desktop import Desktop

    from nardial.conversation_agent import ConversationAgent
    from nardial.mini_dialogs import MiniDialog
    from nardial.providers.device.desktop import DesktopAdapter
    from nardial.providers.llm.echo import EchoLLMProvider
    from nardial.providers.nlu.written_keyword import WrittenKeywordNLUProvider
    from nardial.providers.tts.null import NullTTSProvider
    from nardial.session_manager import SessionManager

    scenario = pick_scenario(sys.argv)
    agenda, inserts = scenario()

    # =========================
    # 1. PROVIDERS (no cloud services needed)
    # =========================
    agent = ConversationAgent(
        device=DesktopAdapter(Desktop()),
        tts_provider=NullTTSProvider(),
        nlu_provider=WrittenKeywordNLUProvider(),
        llm_provider=EchoLLMProvider(),
    )

    # =========================
    # 2. RUN THE SESSION
    # =========================
    session_manager = SessionManager(
        session_agenda=agenda,
        agent=agent,
        dialog_json_path=str(DIALOG_JSON_PATH),
        inserts=inserts,
        # Riddles and fun facts run once per participant, so every run gets a
        # new participant.
        participant_id=f"periodic_insert_demo_{int(time.time())}",
    )

    # Only for the summary at the end: note when each dialog starts.
    timeline = []
    start = time.monotonic()
    original_run = MiniDialog.run

    async def run_and_note_time(self, *args, **kwargs):
        timeline.append((time.monotonic() - start, self.dialog_id))
        return await original_run(self, *args, **kwargs)

    MiniDialog.run = run_and_note_time

    session_manager.run()

    print(f"\nScenario {scenario.__name__} (seconds since the start):")
    for seconds, dialog_id in timeline:
        marker = "  <-- check-in" if dialog_id in CHECKINS else ""
        print(f"  {seconds:6.1f} s  {dialog_id}{marker}")

    sys.exit()


if __name__ == "__main__":
    main()
