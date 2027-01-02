# 1: An interactive story

In this part you write a short story about Nova, a robot that trains for the Robot Olympics. The listener decides how Nova
trains. Nova also finds out what the listener likes, and talks about that.

You type your answers, and the robot prints what it says. So you need no robot, no microphone and no keys.

**What you need**

- Your own project from [sic-app-template](https://github.com/Social-AI-VU/sic-app-template), as in
  [the first tutorial of SIC](https://social-ai-vu.github.io/social-interaction-cloud/tutorials/1_installation.html).
- Python 3.12 or newer. Check it with `python --version` in the environment of your project. The template also works with
  older versions, but NarDial does not.

## Step 1: install NarDial

Add this line to `requirements.txt` in your project:

```text
nardial>=0.5.4
```

Activate the environment of your project, and install the packages:

```bash
pip install -r requirements.txt
```

## Step 2: write the first minidialog

Make a folder `story` in your project. Make a file `story/training.json` in it:

```json
[
  {
    "id": "training",
    "type": "narrative",
    "thread": "robot_olympics",
    "position": 1,
    "moves": [
      { "type": "say", "text": "Hi! I am Nova. I am training for the Robot Olympics." },
      { "type": "say", "text": "My knees make a strange noise, but I will not give up." }
    ]
  }
]
```

This is one minidialog. `thread` is the name of the storyline, and `position` is the number of the chapter. The `moves` are
what the robot does, from top to bottom.

Now make the program that runs it. Make a file `story.py` next to `app.py`:

```python
import logging
from pathlib import Path

from dotenv import load_dotenv
from nardial.conversation_agent import ConversationAgent
from nardial.interaction_orchestrator import InteractionConfig
from nardial.providers.device.desktop import DesktopAdapter
from nardial.providers.nlu.written_keyword import WrittenKeywordNLUProvider
from nardial.providers.tts.null import NullTTSProvider
from nardial.session_manager import SessionManager
from sic_framework.devices.desktop import Desktop

FOLDER = Path(__file__).resolve().parent
load_dotenv(FOLDER / "conf" / ".env")

AGENDA = [
    {"type": "narrative_slot", "thread": "robot_olympics"},
]

agent = ConversationAgent(
    device=DesktopAdapter(Desktop()),
    tts_provider=NullTTSProvider(),  # prints what the robot says
    nlu_provider=WrittenKeywordNLUProvider(),  # you type your answers
    int_config=InteractionConfig(log_level=logging.WARNING, log_to_file=False),
)
session = SessionManager(
    session_agenda=AGENDA,
    agent=agent,
    dialog_json_path=str(FOLDER / "story"),
    persist_state=False,  # forget everything at the end
    print_session_history=False,
)
session.run()
```

Start Redis in one terminal, as in the README of your project. Start the story in a second terminal:

```bash
python story.py
```

**What you should see:** between the messages of SIC, Nova says two sentences:

```text
Robot: Hi! I am Nova. I am training for the Robot Olympics.
Robot: My knees make a strange noise, but I will not give up.
```

The agenda does not say "run the minidialog `training`". It says: run the next chapter of `robot_olympics`. So you can add
chapters later, and the agenda stays correct.

## Step 3: let the listener decide

A story is more fun when you can change it. Replace everything in `story/training.json` by this:

```json
[
  {
    "id": "training",
    "type": "narrative",
    "thread": "robot_olympics",
    "position": 1,
    "moves": [
      { "type": "say", "text": "Hi! I am Nova. I am training for the Robot Olympics." },
      {
        "type": "ask_options",
        "text": "Should I jump or swim?",
        "options": ["jump", "swim"],
        "set_variable": "nova_sport",
        "outcomes": { "jump": "jump", "swim": "swim" },
        "default_outcome": "unclear"
      },
      {
        "type": "branch",
        "on": "outcome",
        "cases": {
          "jump": [
            { "type": "say", "text": "Here I go. One, two, three... Ouch! That was the ceiling." }
          ],
          "swim": [
            { "type": "say", "text": "Splash! Oh. Nobody told me that robots sink." }
          ],
          "unclear": [
            { "type": "say", "text": "I did not understand you, so I will dance a little. That is also training." }
          ]
        }
      }
    ]
  }
]
```

Run `python story.py` again, and type an answer after `Your reply:`. Run it a second time, and give the other answer.

**What you should see:** the story changes with your answer. You do not have to type one exact word. NarDial also finds
`swim` in "I think you should swim".

How it works:

- `ask_options` asks a question, and looks for one of the `options` in the answer. Write the options in small letters.
- `set_variable` remembers the answer under the name `nova_sport`. We use it in step 5.
- `outcomes` gives each answer a label. `default_outcome` is the label when no option was found. If the listener
  says nothing at all, NarDial first asks the question a second time.
- `branch` continues with the moves of that label. Always write a case for an unclear answer. People say unexpected things.

## Step 4: find out what the listener likes

Until now, you decided everything. Now you leave something open: Nova asks what the listener likes, and NarDial picks a
minidialog that fits.

Make a file `story/interests.json`:

```json
[
  {
    "id": "find_interest",
    "type": "functional",
    "functional_type": "find_interest",
    "moves": [
      { "type": "say", "text": "Time for a break. Let's talk about something else." },
      {
        "type": "ask_options",
        "text": "What do you like most: animals, space or music?",
        "options": ["animals", "space", "music"],
        "set_variable": "interest",
        "add_interest_from_variable": "interest"
      }
    ]
  }
]
```

`add_interest_from_variable` adds the answer to the **topics of interest**. NarDial uses that list to choose.

Make a file `story/chitchat.json` with three minidialogs to choose from:

```json
[
  {
    "id": "chitchat_animals",
    "type": "chitchat",
    "theme": "nature",
    "topics": ["animals"],
    "moves": [
      {
        "type": "branch",
        "on": "interest",
        "cases": { "animals": [{ "type": "say", "text": "You said that you like animals, so I have to tell you this." }] }
      },
      { "type": "say", "text": "My trainer is a goat. She is very strict, and she ate my towel." }
    ]
  },
  {
    "id": "chitchat_space",
    "type": "chitchat",
    "theme": "science",
    "topics": ["space"],
    "moves": [
      {
        "type": "branch",
        "on": "interest",
        "cases": { "space": [{ "type": "say", "text": "You like space! Then you will understand my dream." }] }
      },
      { "type": "say", "text": "I want to do the long jump on the moon. I would land next week." }
    ]
  },
  {
    "id": "chitchat_music",
    "type": "chitchat",
    "theme": "art",
    "topics": ["music"],
    "moves": [
      {
        "type": "branch",
        "on": "interest",
        "cases": { "music": [{ "type": "say", "text": "Music, just like you said! I always train with music." }] }
      },
      { "type": "say", "text": "My favorite song is the beep of a full battery." }
    ]
  }
]
```

Change the agenda in `story.py`:

```python
AGENDA = [
    {"type": "narrative_slot", "thread": "robot_olympics"},
    {"type": "functional_slot", "functional_type": "find_interest"},
    {"type": "chitchat_slot"},
]
```

Run the story a few times, each time with another interest.

**What you should see:** Nova talks about what you like. You did not write "if the answer is space, run `chitchat_space`".
NarDial compared the `topics` of each chitchat with the topics of interest. Add a fourth chitchat to the file, and NarDial can
choose it too.

At the end you can see `No LLM provider configured`. That is fine. With a language model, NarDial also makes the list of
interests shorter. This story does not need that.

Each chitchat starts with a `branch` on the variable `interest`. If you like space, Nova says why it talks about space. If
Nova did not understand your answer, NarDial picks any chitchat. Nova then leaves that sentence out, because it would not be
true.

## Step 5: refer back to the decision

A story feels like one story when the end remembers the beginning. Make a file `story/contest.json` with the second chapter:

```json
[
  {
    "id": "contest",
    "type": "narrative",
    "thread": "robot_olympics",
    "position": 2,
    "moves": [
      { "type": "say", "text": "It is time! The Robot Olympics begin." },
      {
        "type": "branch",
        "on": "nova_sport",
        "cases": {
          "jump": [
            { "type": "say", "text": "You told me to jump, so I jump. This time there is no ceiling!" }
          ],
          "swim": [
            { "type": "say", "text": "You told me to swim. I still sink, but now I walk over the bottom. I am fast!" }
          ]
        }
      },
      { "type": "say", "text": "I won a medal! Thank you for your help." }
    ]
  }
]
```

Add the next chapter to the end of the agenda:

```python
AGENDA = [
    {"type": "narrative_slot", "thread": "robot_olympics"},
    {"type": "functional_slot", "functional_type": "find_interest"},
    {"type": "chitchat_slot"},
    {"type": "narrative_slot", "thread": "robot_olympics"},
]
```

**What you should see:** after the small talk, the story goes on, and Nova remembers what you decided. The agenda has the same
line twice. The first one gives chapter 1, and the second one gives chapter 2.

This `branch` looks at the variable `nova_sport`, and not at the last question. So you can use a decision at any moment later
in the conversation.

## Who decides what

| Part | Who decides |
| --- | --- |
| The sentences, and the order of the chapters | You |
| How Nova trains | The listener, from the options that you wrote |
| Which chitchat comes next | NarDial, from the interest of the listener |

This is the main idea of NarDial. The story stays yours, and every listener still gets their own conversation.

## Save your work on GitHub

```bash
git add story.py story requirements.txt
git status
git commit -m "Tell an interactive story"
git push
```

With `persist_state=False` and `log_to_file=False`, NarDial saves nothing that the listener says.

## Try it yourself

- Write a third chapter, and let the listener decide what Nova does with the medal.
- Add a chitchat about a new topic. Add that topic to the question in `interests.json` too.
- Put a decision inside a case of a `branch`, so that one path has an extra choice.
- Let Nova say something different each time, with `say_options`. See [the list of all moves](../../README.md#move-types).

## If it does not work

- `Redis is not running at this address`: start Redis, as in the README of your project.
- `No matching distribution found for nardial`: your Python is older than 3.12. Make the environment again with a newer one.
- A minidialog does not run: look for a warning about its file. Often a comma or a bracket is missing in the JSON. An editor
  such as VS Code shows where.
- Nova does not understand an answer: the answer must contain one of the `options`, written in the same way. "Animal" does not
  contain "animals".
- You see a name between percent signs, such as `%interest%`: that variable has no value yet.

## What to do next

- [Part 2: a robot that remembers](2_a_robot_that_remembers.md) continues with this story, in a second session.
- [The agenda guide](../AGENDA_SYSTEM_GUIDE.md) explains all the ways to choose the next minidialog.
- [Defining Dialogs in JSON](../../README.md#defining-dialogs-in-json) has all types and moves.
