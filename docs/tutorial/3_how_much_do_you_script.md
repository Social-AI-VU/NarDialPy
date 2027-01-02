# 3: How much do you script?

Until now, you wrote every sentence of Nova. A language model can also make sentences. In this part you tell the same scene in
three ways: all scripted, all by a language model, and a mix. Then you can choose what fits your own conversation.

You still type your answers. You need no robot and no microphone.

**What you need**

- The project of [part 2](2_a_robot_that_remembers.md), with `story.py`, `plan.json` and the folder `story`.
- A key of a language model in `conf/.env`, as in step 1 of
  [Talk with a Language Model](https://social-ai-vu.github.io/social-interaction-cloud/tutorials/language_model.html). Each
  answer of the model costs a little money.
- NarDial 0.5.6 or newer, with the part for language models. Change the line in `requirements.txt` to
  `nardial[llm]>=0.5.6`, or to `nardial[llm-anthropic]>=0.5.6` if you use Anthropic. Then run this in the environment of your
  project:

```bash
pip install -r requirements.txt
```

## Step 1: connect the language model

In `story.py`, add these lines to the imports:

```python
from nardial.providers.llm.sic_llm import SICLLMProvider
from sic_framework.services.llm import LLMConf
```

Add these lines above `agent =`:

```python
MODEL = LLMConf(
    provider="openai",
    model="gpt-6-luna",
    reasoning_effort="none",
    max_tokens=150,
)
```

This is for OpenAI. For another provider, change the settings as in the
[table of the SIC tutorial](https://social-ai-vu.github.io/social-interaction-cloud/tutorials/language_model.html#step-3-let-the-model-answer).

Then add this line to `ConversationAgent`, below `nlu_provider=`:

```python
    llm_provider=SICLLMProvider(conf=MODEL, timeout=20),
```

Check that `returning_participant` is `"continue"`, or that the line is gone.

From now on you need three terminals. Start Redis in the first one, as before. Activate the environment in the second one, and
start the service for language models. It reads your key from `conf/.env`:

```bash
run-llm --env-file conf/.env
```

You start the story in the third one. Nothing changes in the conversation yet, because no minidialog uses the model.

## Step 2: write the scene yourself

In session 3, Nova goes to the party of the winners. Make a file `story/party_scripted.json`:

```json
[
  {
    "id": "party_scripted",
    "type": "functional",
    "functional_type": "party",
    "moves": [
      { "type": "say", "text": "Tonight is the party for all the winners, and you are my guest!" },
      {
        "type": "ask_options",
        "text": "Do we start with the cake or with the music?",
        "options": ["cake", "music"],
        "outcomes": { "cake": "cake", "music": "music" },
        "default_outcome": "unclear"
      },
      {
        "type": "branch",
        "on": "outcome",
        "cases": {
          "cake": [{ "type": "say", "text": "The cake has my face on it. Please do not eat my nose." }],
          "music": [{ "type": "say", "text": "They play my favorite beep! Everybody dances like a robot." }],
          "unclear": [{ "type": "say", "text": "You cannot choose? Then we do both at the same time." }]
        }
      },
      { "type": "say", "text": "This was a great night. Thank you for coming with me!" }
    ]
  }
]
```

Add a third session to the end of the list `sessions` in `plan.json`. Put a comma after the `}` before it:

```json
{
  "session_index": 3,
  "agenda": [
    { "type": "functional_slot", "functional_type": "recap" },
    "party_scripted"
  ]
}
```

This agenda has the id of a minidialog, and not a slot. So you choose exactly which one runs.

Run `python story.py` with a number that did two sessions or more in part 2. With a new number, run it three times.

**What you should see:** a short party. It is the same each time, and you know every sentence before Nova says it.

The party is `functional` for now. You can then play it as often as you want, with the same number.

## Step 3: let the model make everything up

Make a file `story/party_free.json`:

```json
[
  {
    "id": "party_free",
    "type": "functional",
    "functional_type": "party",
    "moves": [
      {
        "type": "ask_llm",
        "prompt": "You are Nova, a cheerful robot. You won a medal at the Robot Olympics. You are at the party for the winners, and the listener is your guest. Talk with the listener about the party. Use at most two short sentences. Ask one question at a time.",
        "max_turns": 4
      }
    ]
  }
]
```

In `plan.json`, change `"party_scripted"` to `"party_free"`. Run the story a few times with the same number, and talk with Nova.
Ask strange things. Also ask: "Which sport did you do?"

**What you should see:** Nova reacts to everything you say, and each party is different. But look closely:

- Nova does not know if it jumped or swam. It can make something up that does not fit your story.
- Nova does not know what you like, although it told you so a moment ago.
- After four turns the conversation stops, also in the middle of a topic.

How it works:

- `ask_llm` starts a conversation between the listener and the model. The `prompt` tells the model who it is and what to do.
- `max_turns` is how many times Nova speaks.
- The model only knows the `prompt` and this conversation. It does not know the rest of the story.

## Step 4: make a mix

Now you write the lines that matter, and leave room in between. Make a file `story/party_mix.json`:

```json
[
  {
    "id": "party_mix",
    "type": "functional",
    "functional_type": "party",
    "moves": [
      { "type": "say", "text": "Tonight is the party for all the winners, and you are my guest!" },
      {
        "type": "ask_open",
        "text": "I want to look good. What should I wear?",
        "llm_followup": "You are Nova, a cheerful robot. You go to a party, and the listener just told you what to wear. The listener likes %interest%. If you see a word between percent signs, you do not know it, so do not talk about it. React to the advice in one short sentence. Do not ask a question.",
        "llm_followup_fallback": "Good idea! I will wear that."
      },
      { "type": "say", "text": "We are inside. Look, there is a cake with my face on it!" },
      {
        "type": "ask_llm",
        "prompt": "You are Nova, a cheerful robot. You won a medal at the Robot Olympics. You are at the party for the winners, and the listener is your guest. There is a cake with your face on it. What you know: the listener told you to %nova_sport% at the contest, and the listener likes %interest%. If you see a word between percent signs, you do not know it, so do not talk about it. Talk with the listener about the party. Use at most two short sentences. Ask one question at a time. Do not invent other things about the contest.",
        "max_turns": 3,
        "llm_opening_fallback": "Everybody wants a piece of the cake. Which piece do you want?",
        "llm_turn_fallback": "The music is so loud! Can you tell me more?",
        "llm_failure_text": "It is too loud to talk here. Let's dance!"
      },
      { "type": "say", "text": "Wait, they ask me to give a speech." },
      {
        "type": "branch",
        "on": "nova_sport",
        "cases": {
          "jump": [{ "type": "say", "text": "Dear robots, my friend here told me to jump. I am still a little bit on the roof." }],
          "swim": [{ "type": "say", "text": "Dear robots, my friend here told me to swim. There is still water in my knees." }]
        }
      },
      { "type": "say", "text": "This was a great night. Thank you for coming with me!" }
    ]
  }
]
```

In `plan.json`, change `"party_free"` to `"party_mix"`, and run the story a few times.

**What you should see:** the party always starts and ends in your way. In between, Nova reacts to what you say, and knows your
decision and what you like.

There are two ways to use the model here:

| | `llm_followup` | `ask_llm` |
| --- | --- | --- |
| What it does | One sentence after an answer | A short conversation |
| What the model knows | The prompt, and everything that was said in this session | The prompt, and this short conversation |

Both can use variables. `%nova_sport%` becomes `jump` or `swim` before the text goes to the model. So variables are how you tell
the model what happened in your story.

Look at the end of `ask_llm` too. The listener says the last words, and Nova does not react to them any more. So write a `say`
after it that always fits, such as "Wait, they ask me to give a speech."

## Step 5: prepare for when it fails

A model on the internet sometimes fails. Try it: in `story.py`, change the name of the model to `"no-such-model"`, and run the
story.

**What you should see:** error messages, but the party goes on. Nova says the texts that you wrote for this:

| Text | When Nova says it |
| --- | --- |
| `llm_followup_fallback` | There is no sentence after an answer |
| `llm_opening_fallback` | The model cannot start the conversation |
| `llm_turn_fallback` | There is no answer later in the conversation |
| `llm_failure_text` | The model failed twice in a row, so this part stops |

You do not hear `llm_turn_fallback` now, because the model already fails at the start. It is for a model that works, and then
fails once.

Now change `"party_mix"` to `"party_free"` in `plan.json`, and run the story again. This time there is no party at all, because
`party_free` has no such texts. Always write them, certainly for a study.

Change the name of the model and `plan.json` back.

## Which one do you choose?

| | All scripted | Mix | All by the model |
| --- | --- | --- | --- |
| Who decides what Nova says | You | You, and the model in between | The model |
| Reacts to unexpected answers | No | In some places | Yes |
| Every listener gets the same story | Yes | The main lines | No |
| Can say something wrong or unsuitable | No | In some places | Yes |
| Needs internet and a key | No | Yes | Yes |

Start with a script. Then look for the places where the listener wants to say something that you cannot predict. Leave room
there, and only there.

When you have chosen, give the party a place in the story. Change its `type` to `narrative`, and give it a `thread` and a
`position` in place of `functional_type`. Then Nova celebrates only once.

## Before you use this with other people

- **The text goes to a company.** With `llm_followup`, that is everything that was said in this session. NarDial also sends the
  interests, to make that list shorter. Tell people this before they start.
- **Check what the model says.** It can make things up, also with a good prompt. Play your story many times, and read the
  answers in `participants`.
- **A study needs more.** Read
  [the advice in the SIC tutorial](https://social-ai-vu.github.io/social-interaction-cloud/tutorials/language_model.html#before-you-use-this-with-other-people),
  certainly for a study with children.

## Save your work on GitHub

```bash
git add story.py plan.json story requirements.txt
git status
git commit -m "Let a language model help with the story"
git push
```

`conf/.env` and the folder `participants` must not be in the list of `git status`.

## Try it yourself

- Give Nova another personality. Change it in every prompt, or Nova becomes two different robots.
- Add a `llm_followup` to the question about interests in `interests.json`.
- Let the listener decide how long the conversation is, with
  [`quit_phrases`](../../README.md#ask_llm).
- Write the same party for a robot that lost the contest.

## If it does not work

- `Could not connect to LLMComponent`: start `run-llm --env-file conf/.env` in its own terminal, and wait until it runs.
- Nova only says the texts for when it fails: read the error above it. Often the key or the name of the model is wrong. See
  [the end of the SIC tutorial](https://social-ai-vu.github.io/social-interaction-cloud/tutorials/language_model.html#if-it-does-not-work).
- Nova talks about percent signs: a variable in the prompt has no value, for example because this listener gave an unclear
  answer. Keep the sentence about percent signs in your prompt.
- You do not see the party: this number did not do two sessions yet, or `returning_participant` is still `"start_over"`.
- Nova does not stop talking: write in the prompt how long an answer can be, as in the examples.

## What to do next

- [Part 4: speak and listen](4_speak_and_listen.md) lets you talk with Nova, on your computer or on a robot.
- [When the LLM fails](../../README.md#when-the-llm-fails) explains the texts for when the model gives no answer.
- [`ask_llm`](../../README.md#ask_llm) and [`llm_based`](../../README.md#4-llm_based) have all settings. An `llm_based`
  minidialog is a conversation with the model without other moves.
- [Choosing an LLM](../../README.md#choosing-an-llm) shows other providers, and a model on your own computer.
