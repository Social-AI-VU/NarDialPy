# 2: A robot that remembers

In [part 1](1_interactive_story.md), Nova forgot everything at the end. In this part, Nova remembers. You make a conversation
of two sessions. In the second session, Nova knows what the listener likes and decided in the first one.

You still type your answers. You need no robot, no microphone and no keys.

**What you need**

- The project of part 1, with `story.py` and the folder `story`.
- NarDial 0.5.5 or newer. Change the line in `requirements.txt` to `nardial>=0.5.5`. Then run this in the environment of your
  project:

```bash
pip install -r requirements.txt
```

## Step 1: remember the participant

NarDial remembers people by their participant number. Let the program ask for it. In `story.py`, add this line above `agent =`:

```python
PARTICIPANT = input("Participant number: ")
```

Replace everything from `session = SessionManager(` to the end by this:

```python
session = SessionManager(
    session_agenda=AGENDA,
    agent=agent,
    dialog_json_path=str(FOLDER / "story"),
    participant_id=PARTICIPANT,
    use_redis_datastore=False,  # remember in files, without an extra service
    print_session_history=False,
)
session.run()
```

The line `persist_state=False` is gone, so NarDial now saves what happens.

Start Redis as in part 1, and run `python story.py`. Type `P01` as the participant number, and play the whole story. Then run
it again, also with `P01`.

**What you should see:** the second time, Nova does not tell the story again. You already heard both chapters, so NarDial skips
them. Nova only asks what you like, and talks about something new. Run it with `P02`, and the story starts from the beginning.

Your project now has a folder `participants`, with the file `P01.json`. Open it. At the end, under `summary`, you find what Nova
remembers:

- `dialog_ids_seen`: the minidialogs that are done.
- `topics_of_interest`: what the listener likes.

The variables, such as `nova_sport`, are in the file too, under `user_model`.

> **These files contain answers of people.** NarDial tells Git to ignore the folder, so it does not go to GitHub. Use numbers
> and not names for your participants.

## Step 2: make two sessions

Nova needs something new to tell in the second session. A **session plan** gives each session its own agenda.

Make a file `plan.json` next to `story.py`. Do not put it in the folder `story`, because that folder is only for minidialogs.

```json
{
  "plan_id": "nova",
  "sessions": [
    {
      "session_index": 1,
      "agenda": [
        { "type": "narrative_slot", "thread": "robot_olympics" },
        { "type": "functional_slot", "functional_type": "find_interest" },
        { "type": "chitchat_slot" }
      ]
    },
    {
      "session_index": 2,
      "agenda": [
        { "type": "narrative_slot", "thread": "robot_olympics" },
        { "type": "chitchat_slot" }
      ]
    }
  ]
}
```

In `story.py`, remove `AGENDA` and its list. Then replace the line `session_agenda=AGENDA,` by these two lines:

```python
    session_agenda=[],  # the plan has the agendas
    session_plan_path=str(FOLDER / "plan.json"),
```

Run the program twice with `P03`.

**What you should see:** the first session stops after the small talk. The second session starts with the Robot Olympics, and
Nova still knows if you said jump or swim.

From now on, **use a new number each time you want to start at session 1**. In step 6 you learn another way.

## Step 3: add a second storyline

With more than one storyline, there is always something to look forward to. Nova also has strange dreams. Make a file
`story/dreams.json`:

```json
[
  {
    "id": "dream_wheels",
    "type": "narrative",
    "thread": "dreams",
    "position": 1,
    "moves": [
      { "type": "say", "text": "I had a strange dream last night. I had wheels, and I was very fast." },
      { "type": "say", "text": "But I had no brakes, and I saw stairs. Then I woke up." }
    ]
  },
  {
    "id": "dream_door",
    "type": "narrative",
    "thread": "dreams",
    "position": 2,
    "moves": [
      { "type": "say", "text": "Do you remember my dream about the wheels? I had it again, and now I had brakes!" },
      { "type": "say", "text": "I stopped just before the stairs. Below me was a small blue door. I want to know what is behind it." }
    ]
  }
]
```

Add this line to the end of **both** agendas in `plan.json`. Put a comma after the line before it:

```json
{ "type": "narrative_slot", "thread": "dreams" }
```

Run the program twice with a new number.

**What you should see:** each session now has one chapter of both storylines, with small talk in between. Each thread counts
its own chapters. So the two stories can go on at a different speed.

## Step 4: let a decision pick the chapter

In part 1, a `branch` changed one sentence in the chapter about the contest. But jumping and swimming can also be two different
chapters. For that, you write several **versions** of a chapter: minidialogs with the same `thread` and the same `position`.

Replace everything in `story/contest.json` by this:

```json
[
  {
    "id": "contest_jump",
    "type": "narrative",
    "thread": "robot_olympics",
    "position": 2,
    "variable_dependencies": [{ "variable": "nova_sport", "is": "jump" }],
    "moves": [
      { "type": "say", "text": "Today is the contest! Last time you told me to jump, so I am at the high jump." },
      { "type": "say", "text": "This time there is no ceiling. I jump, and I land on the roof of the stadium." },
      { "type": "say", "text": "They need a ladder to bring me my medal." }
    ]
  },
  {
    "id": "contest_swim",
    "type": "narrative",
    "thread": "robot_olympics",
    "position": 2,
    "variable_dependencies": [{ "variable": "nova_sport", "is": "swim" }],
    "moves": [
      { "type": "say", "text": "Today is the contest! Last time you told me to swim, so I am at the pool." },
      { "type": "say", "text": "I still sink, but I have a plan. I run over the bottom, and I pass everybody." },
      { "type": "say", "text": "I am the first winner who never saw the water from above." }
    ]
  },
  {
    "id": "contest_dance",
    "type": "narrative",
    "thread": "robot_olympics",
    "position": 2,
    "moves": [
      { "type": "say", "text": "Today is the contest! I trained with a little dance, so I dance." },
      { "type": "say", "text": "The other robots stop to watch. One of them starts to dance too." },
      { "type": "say", "text": "Nobody knows who won, so we all get a medal." }
    ]
  },
  {
    "id": "medal",
    "type": "narrative",
    "thread": "robot_olympics",
    "position": 3,
    "moves": [
      { "type": "say", "text": "I looked at my medal again. It is made of chocolate, and I cannot eat." },
      { "type": "say", "text": "I will keep it for you." }
    ]
  }
]
```

In `plan.json`, add the last chapter to the end of session 2. Put a comma after the line before it:

```json
{ "type": "narrative_slot", "thread": "robot_olympics" }
```

Run both sessions with a new number and `jump`, and then with another new number and `swim`. Also try an answer that Nova
does not understand.

**What you should see:** your decision in session 1 gives you another chapter in session 2. After that, the story comes
together again: everybody hears about the medal.

How it works:

- `variable_dependencies` is a condition. `contest_jump` can only run when `nova_sport` is `jump`.
- `contest_dance` has no condition. It is the **default version**, for when no other version fits. Always write one. Without it,
  the story can get stuck.
- Only one version runs. The others are not used any more for this listener.

When do you use which?

| Use | When |
| --- | --- |
| A `branch` | A few sentences are different |
| Several versions of a chapter | The story takes another path, with its own events and questions |

## Step 5: show that Nova remembers

People only notice that a robot remembers them when the robot says so. Now you add three things: a recap, small talk that
continues, and a look ahead.

Make a file `story/greetings.json`:

```json
[
  {
    "id": "recap",
    "type": "functional",
    "functional_type": "recap",
    "moves": [
      { "type": "say", "text": "Welcome back! It is good to see you again." },
      {
        "type": "branch",
        "on": "interest",
        "cases": {
          "animals": [{ "type": "say", "text": "You told me that you like animals. I thought of you when I saw my trainer." }],
          "space": [{ "type": "say", "text": "You told me that you like space. I looked at the moon every night." }],
          "music": [{ "type": "say", "text": "You told me that you like music. I thought of you when I heard a nice beep." }]
        }
      }
    ]
  },
  {
    "id": "look_ahead",
    "type": "functional",
    "functional_type": "look_ahead",
    "moves": [
      { "type": "say", "text": "Next time is the contest. I am nervous! Will you come and watch?" },
      { "type": "say", "text": "See you soon!" }
    ]
  }
]
```

The recap uses a `branch`, and not a sentence with `%interest%`. If Nova did not understand what you like, it says nothing
about it.

Now the small talk. Until now, somebody who likes space hears about something else in session 2, because the chitchat about
space is done. So write a second chitchat about each topic. Make a file `story/more_chitchat.json`:

```json
[
  {
    "id": "chitchat_animals_2",
    "type": "chitchat",
    "theme": "nature",
    "topics": ["animals"],
    "dependencies": ["chitchat_animals"],
    "moves": [
      { "type": "say", "text": "Do you remember my trainer, the goat who ate my towel?" },
      { "type": "say", "text": "She said sorry. Then she ate my training plan." }
    ]
  },
  {
    "id": "chitchat_space_2",
    "type": "chitchat",
    "theme": "science",
    "topics": ["space"],
    "dependencies": ["chitchat_space"],
    "moves": [
      { "type": "say", "text": "Do you remember that I want to do the long jump on the moon?" },
      { "type": "say", "text": "I found a problem. Nobody is there to measure how far I jump." }
    ]
  },
  {
    "id": "chitchat_music_2",
    "type": "chitchat",
    "theme": "art",
    "topics": ["music"],
    "dependencies": ["chitchat_music"],
    "moves": [
      { "type": "say", "text": "Do you remember my favorite song, the beep of a full battery?" },
      { "type": "say", "text": "I wrote a second part. It goes: beep beep." }
    ]
  }
]
```

With `dependencies`, a minidialog waits until another one is done. So nobody hears "do you remember" about something that Nova
never told.

Replace everything in `plan.json` by the complete plan:

```json
{
  "plan_id": "nova",
  "sessions": [
    {
      "session_index": 1,
      "agenda": [
        { "type": "narrative_slot", "thread": "robot_olympics" },
        { "type": "functional_slot", "functional_type": "find_interest" },
        { "type": "chitchat_slot" },
        { "type": "narrative_slot", "thread": "dreams" },
        { "type": "functional_slot", "functional_type": "look_ahead" }
      ]
    },
    {
      "session_index": 2,
      "agenda": [
        { "type": "functional_slot", "functional_type": "recap" },
        { "type": "narrative_slot", "thread": "robot_olympics" },
        { "type": "chitchat_slot" },
        { "type": "narrative_slot", "thread": "dreams" },
        { "type": "narrative_slot", "thread": "robot_olympics" }
      ]
    }
  ]
}
```

Run both sessions with a new number.

**What you should see:** at the end of session 1, Nova makes you curious about the next time. Session 2 starts with what you
like, and the small talk continues where it stopped.

## Step 6: run it again

Run the program a third time with the same number.

**What you should see:** Nova welcomes you back, says something about one of the other topics, and stops. This looks like an
error, but it is not. Both stories are finished.

NarDial can tell you what it skips. Add this line to `story.py`, above `session =`:

```python
logging.getLogger("nardial").setLevel(logging.INFO)
```

Run it again with the same number. Near the start you now see which session this is, and which minidialogs are done:

```text
[INFO] Participant 'P08' returns, with 3 earlier session(s). returning_participant='continue'. This is session 4.
[INFO] Minidialogs that are already done and will be skipped: chitchat_animals, ...
```

Two rules explain what happens:

- `narrative` and `chitchat` run once for each participant. `functional` runs every time, because you also greet people every
  time.
- A session that is not in the plan uses the agenda of the last session in the plan. So session 3 and 4 use the agenda of
  session 2.

You choose what happens when somebody returns. Add this line to `SessionManager`, below `participant_id=PARTICIPANT,`:

```python
    returning_participant="start_over",
```

Run it again with the same number. Now Nova has forgotten you, and session 1 starts. These are the choices:

| Value | What happens | Use it |
| --- | --- | --- |
| `"continue"` | The next session. This is the default | For a real conversation over several sessions |
| `"repeat_session"` | The same session number again. Nova still skips what is done | When a session was interrupted |
| `"start_over"` | Session 1 again. Nova forgets everything about this participant | While you write and test your story |

**Change it back to `"continue"` when you are done.** With `"start_over"`, nobody ever reaches session 2.

Before NarDial forgets somebody, it copies the old data to `participants/backups`. Does a participant ask you to remove their
data? Then delete their files in `participants` and in `participants/backups`.

## Who decides what

| Part | Who decides |
| --- | --- |
| Which storylines are in which session | You, in the plan |
| Which version of the contest comes | The listener, with a decision in an earlier session |
| Which small talk comes, and how it continues | NarDial, from the interest of the listener and from what is done |

## Save your work on GitHub

```bash
git add story.py plan.json story requirements.txt
git status
git commit -m "Let Nova remember the listener"
git push
```

Check the list of `git status`. The folder `participants` must not be in it.

## Try it yourself

- Write session 3: what is behind the small blue door? Add a third chapter to `dreams.json`, and a third session to the plan.
- Let Nova ask a question in `contest_swim`, and use the answer in the chapter about the medal.
- Add the decision of the listener to the recap, with a `branch` on `nova_sport`.
- Give the chapter about the medal two versions: one for people who like music, and a default version.

## If it does not work

- Nova says almost nothing: this number already heard the story. Use a new number, or `"start_over"`.
- It is always session 1: check that `persist_state=False` is gone, that `returning_participant` is not `"start_over"`, and that
  you type the same number.
- Nova forgot your answers, but not the chapters: the last session was interrupted. NarDial saves the variables at the end of a
  session.
- All minidialogs run after each other: NarDial could not read `plan.json`. Look for a message about the session plan. Often a
  comma is missing.
- The start takes half a minute: check that `use_redis_datastore=False` is in `SessionManager`.
- You see `No LLM provider configured`: that is fine, as in part 1.

## What to do next

- [Part 3: how much do you script?](3_how_much_do_you_script.md) adds a language model to this story.
- [When a participant returns](../../README.md#when-a-participant-returns) explains all the choices for a study.
- [Several versions of one chapter](../../README.md#several-versions-of-one-chapter) explains how NarDial picks a version.
- [The agenda guide](../AGENDA_SYSTEM_GUIDE.md) explains all the ways to choose the next minidialog.
