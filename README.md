# NarDialPy

**NarDialPy** is a Python package for building and running **narrative-driven, structured dialog systems** — designed for social robots and conversational agents.

It lets you author complete conversations declaratively in JSON, then drive them from Python using voice, NLU, LLM, and browser-based screen services. The package handles session flow, branching logic, topic tracking, personalization, and screen output so you can focus on what the robot says and how conversations unfold.

---

## Table of Contents

1. [What is nardial?](#what-is-nardial)
2. [Prerequisites & Setup](#prerequisites--setup)
3. [Providers & Initialization](#providers--initialization)
4. [Defining Dialogs in JSON](#defining-dialogs-in-json)
   - [Dialog Structure](#dialog-structure)
   - [Dialog Types](#dialog-types)
     - [Custom dialog types](#custom-dialog-types)
   - [Move Types](#move-types)
   - [Key JSON Attributes](#key-json-attributes)
5. [Demos / Creating a Session](#demos--creating-a-session)
6. [Development](#development)

---

## What is nardial?

The `nardial` package provides the building blocks for authoring and executing multi-turn conversations:

| Component | Description |
|---|---|
| **Dialog JSON** | Conversations are written as structured JSON files. Each file holds one or more *dialogs*, each containing a sequence of *moves* that the robot performs. |
| **Session Manager** | Loads your dialog JSON, resolves a session agenda, and runs dialogs in order — checking dependencies and tracking state. |
| **ConversationAgent** | The runtime bridge to the hardware: it calls TTS, STT, LLM, and motion services on your chosen device. |
| **Screen Provider** | Optional browser-based display layer for transcripts, images, videos, HTML, buttons, and web input. |
| **Dialog Logic** | Checks eligibility rules (dependencies, variable requirements) before executing each dialog. |

Typical use case:

- A social robot (Pepper, NAO, desktop agent) runs a structured conversation with a child or adult participant.
- The conversation is broken into named dialog blocks (greeting, story, chitchat, goodbye) authored in JSON.
- Python code wires up the device, credentials, and agenda — the JSON drives the actual content and branching.

**New to NarDial?** Start with the [tutorial](docs/tutorial/README.md), in which you write an interactive story.

Additional community demos are in the [SIC demos repository](https://github.com/Social-AI-VU/sic-demos/tree/main/demos/nardial).

---

## Prerequisites & Setup

### 1. Python IDE

Recommended: [PyCharm](https://www.jetbrains.com/help/pycharm/installation-guide.html) or [VS Code](https://code.visualstudio.com/download)

### 2. Python

- Version: **3.12 or newer** (tested with 3.12, 3.13 and 3.14)
- Download: https://www.python.org/downloads/release/python-3120/
- ⚠️ Ensure Python is added to your system `PATH`

### 3. In your project, create and activate your python virtual environment 
```bash
# Windows
cd your_project_folder
python -m venv venv_myproject
venv_myproject\Scripts\activate

# macOS / Linux
cd your_project_folder
python -m venv venv_myproject
source venv_myproject/bin/activate
```

### 4. Install NarDial

Install the core package, then add extras for each service you intend to use:

```bash
pip install nardial
```

| Extra | Enables | Install command |
|---|---|---|
| `google-tts` | Google Cloud Text-to-Speech | `pip install "nardial[google-tts]"` |
| `elevenlabs` | ElevenLabs Text-to-Speech | `pip install "nardial[elevenlabs]"` |
| `dialogflow` | Google Dialogflow NLU | `pip install "nardial[dialogflow]"` |
| `llm` | LLMs of OpenAI, Google, Mistral, Hugging Face, or your own server | `pip install "nardial[llm]"` |
| `llm-anthropic` | The same, plus the Claude models of Anthropic | `pip install "nardial[llm-anthropic]"` |
| `openai` | Deprecated, use `llm`. For applications that use `OpenAIGPTProvider` | `pip install "nardial[openai]"` |
| `all` | All of the above, except `llm-anthropic` | `pip install "nardial[all]"` |

For robot devices, install the matching SIC device extra directly:

```bash
pip install "social-interaction-cloud[alphamini]"   # Alphamini
```

Pepper and NAO are included in the base SIC package.


### 5. Configure Credentials
 * Create a `conf` folder at the root of your project.
 * Create a Google cloud project (for Dialogflow and google-tts services) and save the generated keyfile to `conf/google/google_keyfile.json`. Instructions [here](https://socialrobotics.atlassian.net/wiki/spaces/CBSR/pages/2205155343/Getting+a+google+dialogflow+key).
 * Copy [`conf/.example_env`](conf/.example_env) to `conf/.env`. This file holds your keys and the Redis settings. If you installed NarDial with `pip`, create `conf/.env` with this content:
```bash
OPENAI_API_KEY=""
DB_IP=127.0.0.1
DB_PASS=changemeplease
```
 * For an LLM of OpenAI, create an OpenAI account, generate an [API key](https://developers.openai.com/api/docs/quickstart) and fill it in as `OPENAI_API_KEY` in `conf/.env`. See [Choosing an LLM](#choosing-an-llm) for other providers.
 * Change `DB_IP` and `DB_PASS` only if your Redis server runs on another computer or has another password. For another port than 6379, add `DB_PORT`. SIC, the user model and `RedisVectorStoreProvider` all use these settings.

NarDial does not read `conf/.env` by itself. Load it at the top of your program, before you create a device:

```python
from dotenv import load_dotenv

load_dotenv("conf/.env")
```

Services such as `run-llm` do not read it by themselves either. Give them the file with `--env-file`, for example `run-llm --env-file conf/.env`. They need this when you change the Redis settings.

> ⚠️ Never commit credential files to version control.

### 6. Start Required Services

Run these in separate terminals before starting any demo:

```bash
# Windows
conf/redis/redis-server.exe conf/redis/redis.conf

# macOS / Linux
redis-server conf/redis/redis.conf
```

```bash
run-dialogflow
run-google-tts
run-llm
```

To save the user model, so that a participant's data is there in the next session, also start the datastore service of SIC:

```bash
run-redis --skip-docker
```

It uses the Redis server that you started above. Without this service, the user model is only kept in memory, and you see a warning. See [`require_redis_datastore`](#storing-session-data) to stop at the start instead.

#### Using a robot

A robot must be able to reach Redis on your computer. By default, Redis only accepts connections from your computer itself.

1. Choose your own password, because the default password is public. Set it as `DB_PASS` in `conf/.env` and as `requirepass` in `conf/redis/redis.conf`.
2. Add `--bind 0.0.0.0` to the command that starts Redis, for example: `redis-server conf/redis/redis.conf --bind 0.0.0.0`
3. Start the services with your settings, for example: `run-llm --env-file conf/.env`
4. Load `conf/.env` in your program before you create the robot, as shown in step 5.

Only do this on a network that you trust. See [Connection settings](https://social-ai-vu.github.io/social-interaction-cloud/architecture/connection_settings.html) for the firewall, Docker and Redis on another computer.

---

## Providers & Initialization

NarDialPy is built around a set of provider protocols. Each protocol defines a role (device, TTS, NLU, LLM, vector store) and multiple concrete implementations are available. You pick one implementation per role, instantiate it, and pass everything into `ConversationAgent` or `SessionManager`.

### Available Providers

| Role | Provider | Import path                                  | Requires |
|---|---|----------------------------------------------|---|
| **Device** | `DesktopAdapter` | `nardial.providers.device.desktop`           | base |
| | `PepperAdapter` | `nardial.providers.device.pepper`            | base |
| | `NaoAdapter` | `nardial.providers.device.nao`               | base |
| | `AlphaminiAdapter` | `nardial.providers.device.alphamini`         | `social-interaction-cloud[alphamini]` |
| | `ReachyMiniAdapter` | `nardial.providers.reachy_mini`              | `social-interaction-cloud[reachy-mini]` | 
| **TTS** | `GoogleTTSProvider` | `nardial.providers.tts.google`               | `nardial[google-tts]` |
| | `ElevenLabsTTSProvider` | `nardial.providers.tts.elevenlabs`           | `nardial[elevenlabs]` |
| | `LocalTTSProvider` | `nardial.providers.tts.local`                | base + a server with the `TTS` service of SIC |
| | `NaoqiTTSProvider` | `nardial.providers.tts.naoqi`                | base (uses device's built-in TTS) |
| | `NullTTSProvider` | `nardial.providers.tts.null`                 | base (prints to terminal) |
| **NLU** | `DialogflowNLUProvider` | `nardial.providers.nlu.dialogflow`           | `nardial[dialogflow]` |
| | `WrittenKeywordNLUProvider` | `nardial.providers.nlu.written_keyword`      | base (keyboard input) |
| **LLM** | `SICLLMProvider` | `nardial.providers.llm.sic_llm`              | `nardial[llm]` + `run-llm` |
| | `OpenAIGPTProvider` | `nardial.providers.llm.openai_gpt`           | `nardial[openai]` + `run-gpt`. Deprecated |
| | `EchoLLMProvider` | `nardial.providers.llm.echo`                 | base (echoes user input) |
| **Screen** | `ScreenProvider` / `SICScreenAdapter` / `PepperTabletScreenAdapter` | `nardial.providers.screen`                   | browser display via SIC webserver |
| **Vector store** | `RedisVectorStoreProvider` | `nardial.providers.vector_store.redis_store` | base + running Redis |
| | `NullVectorStoreProvider` | `nardial.providers.vector_store.null`        | base |
| **VAD** (optional) | `SICVoiceDetectionProvider` | `nardial.providers.vad.sic_voice_detection` | `nardial[vad]` + `run-voice-detection` |

---

### Minimal setup (no external services)

Good for local development and testing — all I/O goes through the terminal:

```python
import logging
from sic_framework.devices.desktop import Desktop

from nardial.providers.device.desktop import DesktopAdapter
from nardial.providers.tts.null import NullTTSProvider
from nardial.providers.nlu.written_keyword import WrittenKeywordNLUProvider
from nardial.conversation_agent import ConversationAgent

desktop = Desktop()
device = DesktopAdapter(desktop)
device.setup(logger=logging.getLogger())

agent = ConversationAgent(
    device=device,
    tts_provider=NullTTSProvider(),
    nlu_provider=WrittenKeywordNLUProvider(),
)
```

---

### Desktop with cloud services

```python
import json, logging
from sic_framework.devices.desktop import Desktop
from sic_framework.services.dialogflow.dialogflow import DialogflowConf
from sic_framework.services.llm import LLMConf

from nardial.providers.device.desktop import DesktopAdapter
from nardial.providers.tts.google import GoogleTTSProvider, GoogleTTSConf
from nardial.providers.tts.cacher import TTSCacher
from nardial.providers.nlu.dialogflow import DialogflowNLUProvider
from nardial.providers.llm.sic_llm import SICLLMProvider
from nardial.conversation_agent import ConversationAgent

desktop = Desktop()
device = DesktopAdapter(desktop)
device.setup(logger=logging.getLogger())

tts = GoogleTTSProvider(
    conf=GoogleTTSConf(speaking_rate=0.9, google_tts_voice_name="en-US-Neural2-F"),
    device=device,
    keyfile_path="conf/google/google_keyfile.json",
    tts_cacher=TTSCacher(tts_cache_dir="tts_cache"),
)

nlu = DialogflowNLUProvider(
    conf=DialogflowConf(keyfile_json=json.load(open("conf/google/google_keyfile.json"))),
    mic=desktop.mic,
)

llm = SICLLMProvider(conf=LLMConf(
    provider="openai", model="gpt-6-luna", reasoning_effort="none", api_key="<YOUR_OPENAI_KEY>",
))

agent = ConversationAgent(
    device=device,
    tts_provider=tts,
    nlu_provider=nlu,
    llm_provider=llm,
)
```

---

### Choosing an LLM

`SICLLMProvider` uses the LLM service of SIC (`run-llm`). `LLMConf` says which provider and model answer:

```python
from os import environ
from sic_framework.services.llm import LLMConf
from nardial.providers.llm.sic_llm import SICLLMProvider

# OpenAI
conf = LLMConf(provider="openai", model="gpt-6-luna", reasoning_effort="none", api_key=environ["OPENAI_API_KEY"])

# Anthropic. Needs nardial[llm-anthropic].
conf = LLMConf(provider="anthropic", model="claude-haiku-5-5", reasoning_effort="none", api_key=environ["ANTHROPIC_API_KEY"])

# Google. Not for applications for people under 18.
conf = LLMConf(provider="google", model="gemini-3.5-flash-lite", reasoning_effort="minimal", api_key=environ["GEMINI_API_KEY"])

# Mistral. Use "mistral-eu" to have the requests processed in the EU and EFTA countries.
conf = LLMConf(provider="mistral", model="mistral-small-2603", reasoning_effort="none", api_key=environ["MISTRAL_API_KEY"])

# A model on a machine in the lab
conf = LLMConf(provider="local", model="gemma4")

llm = SICLLMProvider(conf=conf, timeout=20)
```

- For a service on another machine, add its address: `SICLLMProvider(conf=conf, ip="192.168.0.10")`.
- Many models reason before they answer, which is slow in a conversation. `reasoning_effort="none"` turns that off for OpenAI, Anthropic and Mistral, if the model allows it.
- The terms of Google do not allow its Gemini models in an application for people under 18, so do not use them with children. In Europe you also need a key of the paid service. For Gemini 3 and Gemini 4 models, use `reasoning_effort="minimal"`. `"none"` gives an error.
- An answer has at most 100 tokens. Set `max_tokens` in `LLMConf` if the robot has to say more, or if the model reasons.

The [SIC documentation](https://social-ai-vu.github.io/social-interaction-cloud/api/llm.html) has all providers and settings.

`OpenAIGPTProvider` is deprecated. It still works, with `nardial[openai]` and `run-gpt`, but SIC 3.0 will remove the GPT service that it uses. To replace it:

1. Install `nardial[llm]` instead of `nardial[openai]`.
2. Start `run-llm` instead of `run-gpt`.
3. Replace `OpenAIGPTProvider(timeout=20)` with `SICLLMProvider(conf=conf, timeout=20)`, with the OpenAI `conf` above. The model and its settings stay the same.

---

### Speech: time limit, failures and cached audio

`GoogleTTSProvider` and `ElevenLabsTTSProvider` wait at most 10 seconds for the audio of one request. Change this with `timeout`:

```python
tts = ElevenLabsTTSProvider(conf=tts_conf, device=device, timeout=5)
```

- When a request fails or takes too long, the error is logged. The robot skips the rest of that text and the session continues. The skipped text is still in the transcript.
- `LocalTTSProvider` uses `timeout` in another way: see [A voice on your own server](#a-voice-on-your-own-server).
- When Google Text-to-Speech cannot start, for example because of a wrong key, `GoogleTTSProvider(...)` raises a `RuntimeError` with the reason.
- With `DesktopAdapter`, `ReachyMiniAdapter` and `NaoAdapter`, a pause stops the sound at once. On a wireless Reachy Mini this takes about 0.6 seconds. A NAO needs SIC 2.7.3 or newer on the robot too, and its own voice (`NaoqiTTSProvider`) does not stop. This also stops other audio that your application plays on the speakers at that moment. On the other devices, the piece of audio that is playing finishes and nothing new starts. The sentence is spoken again when the session continues.

Audio is saved in the folder `tts_cache`, so the same sentence is only paid for once. A sentence gets new audio when its text, including capitals and punctuation, or its voice settings change. For ElevenLabs, `stability` counts too.

---

### A voice on your own server

`LocalTTSProvider` speaks with a voice that runs on your own machine, so the speech does not go to a company. It needs a server that runs the [`TTS` service of SIC](https://social-ai-vu.github.io/social-interaction-cloud/api/tts.html), version 2.7.3 or newer.

```python
from sic_framework.services.tts import TTSConf
from nardial.providers.tts.local import LocalTTSProvider

tts = LocalTTSProvider(
    conf=TTSConf(provider="local", voice="robin"),  # the voice when a move has no character
    device=device,
    ip="gx10-lab",            # the machine that runs the service
    voices_path="voices",
)
```

Every voice is two files with the same name: `voices/robin.wav` and `voices/robin.txt`. The text file has the exact words of the recording, saved as UTF-8. The name of the files is the name of the voice. Give each character its own voice in the dialog JSON:

```json
"characters": {
  "grandpa": {"voice_settings": {"voice": "opa"}}
}
```

`voice_settings` can have `voice` and `seed`, a whole number. Another seed gives another reading of the same sentence. Any other field gives a `ValueError`, and so does a voice that is not in the folder.

**Make a good recording.** Record about 10 seconds of one adult in a quiet room, in the language and the tone that the robot must have. Save it as a 16-bit mono WAV file.

> **Warning:** a recording of a voice is personal data. Only use a recording of an adult who gave written consent. Never use the voice of a child, and never put a recording in a public repository. NarDial puts a `.gitignore` in the folder with voices, so that the WAV files stay out of Git. It does not do this if the folder already has one. Share the recordings with your team in another way.

Good to know:

- **Start:** all voices in the folder are made ready when the program starts. This takes about 5.5 seconds for each voice that the server does not know yet. If something is wrong with a voice, the program stops with a clear error.
- **Speed:** with `DesktopAdapter`, `ReachyMiniAdapter` and `NaoAdapter`, the robot starts to speak while the rest of the sentence is still being made. Do you hear gaps in the sound, for example on a slow network or when the server is busy? Then set `start_delay=0.2`. The robot then waits 0.2 seconds after the first audio before it speaks (default: 0). On other devices, and with `amplified=True`, the robot waits for the complete sentence.
- **Time limit:** `timeout` is 10 seconds by default. It counts until the first audio, and then for each next piece. So a long sentence is not cut off. You can make it shorter, but a value above 10 has no effect, because the service itself never waits longer.
- **Errors:** the error is logged, and the robot skips the rest of the text. If the error comes halfway, a robot that was already speaking first says the part that did arrive.
- **Long texts:** a text of more than 400 characters is split at the end of a sentence. You hear a pause of about 0.6 seconds between the parts.
- **Another model on the server:** delete the folder `tts_cache`. NarDial cannot see that the model changed, and would play the old audio.

---

### Local Whisper

`LocalWhisperNLUProvider` stops listening when it hears a pause. Set `phrase_time_limit` to also stop after a number of seconds of speech, for example in a noisy room (default: no limit):

```python
from nardial.providers.nlu.whisper import LocalWhisperNLUProvider

nlu = LocalWhisperNLUProvider(mic=device.get_mic(), phrase_time_limit=10)
```

Whisper gives the text of an answer, and not its meaning. NarDial recognises yes, no and "I don't know" from the text, see [`ask_yesno`](#ask_yesno). Set the language of the dialog for this, for example `InteractionConfig(language="nl")`. The default is English. `LocalWhisperConf(language="nl")` only sets the language that Whisper listens for.

---

### Pepper robot

Swap the device adapter and TTS provider — everything else stays the same:

```python
import logging
from sic_framework.devices import Pepper

from nardial.providers.device.pepper import PepperAdapter
from nardial.providers.tts.naoqi import NaoqiTTSProvider

pepper = Pepper(ip="<PEPPER_IP>")
device = PepperAdapter(pepper)
device.setup(logger=logging.getLogger())

tts = NaoqiTTSProvider(device=device, language="en")
```

Then pass `device` and `tts` to `ConversationAgent` as above.

---

### Pause and skip controls

Bind keys to pause the interaction or to skip a listen that takes too long by passing `controls` in an `InteractionConfig`. Keys work globally (the terminal does not need focus), with or without `SessionManager`:

```python
from nardial.interaction_orchestrator import InteractionConfig

agent = ConversationAgent(
    ...,  # device and providers as in the setups above
    int_config=InteractionConfig(
        controls={
            "start_paused": True,          # wait for the pause key before starting
            "toggle_pause": ["space"],     # pause / resume
            "skip_listen": ["s"],          # stop a listen that takes too long
        },
    ),
)
```

| Setting | Effect |
|---|---|
| `toggle_pause` | Pauses the interaction. Speech in progress is stopped and spoken again from the beginning after resume. The audio file of a [`play`](#play) move is stopped too, and plays again from the start. Only the desktop, Reachy Mini and NAO can stop audio now. On the other robots the file finishes, is not played again, and the dialog continues after resume. Listening in progress is stopped, what was heard so far is kept, and the dialog continues after the listen once resumed. Works in every dialog type, including LLM dialogs. |
| `skip_listen` | Stops the current listen early. What was said so far is still recognised and used as the answer: Dialogflow gets a `StopListeningMessage`, and local Whisper gets an end-of-audio signal and then transcribes what it recorded (this can take a few seconds; Whisper waits up to 30 s for it, which a faster model can lower with `LocalWhisperNLUProvider(..., stop_grace_seconds=5)`). The written keyword provider cannot stop early and gives up after 3 seconds with an empty answer. |
| `start_paused` | `true` makes the interaction wait for `toggle_pause` before it starts. |

A question whose listen was stopped by a pause or skip is not asked again, even when the answer is empty: the dialog continues with whatever was heard, and an empty answer follows the move's `default_outcome`.

Key names are single characters (`"p"`) or [pynput key names](https://pynput.readthedocs.io/en/latest/keyboard.html#pynput.keyboard.Key) (`"space"`, `"enter"`, `"f5"`). Moves that are not speech, listening or an audio file (e.g. `timed_wait`, `wait_for_button`) are not paused; the pause takes effect at the next speech, listen or audio file.

---

### Keyword shortcut for short answers

Dialogflow waits for a pause after the user stops speaking before it returns an intent, which makes short answers ("ja", "no") feel slow. With the keyword shortcut, listening stops as soon as an interim transcript is a short expected answer, and the dialog continues right away with that answer:

- `ask_yesno` matches yes / no / don't know synonyms for `InteractionConfig(language=...)` (`"en"` or `"nl"`; other languages have no defaults). It returns the same `"yes"` / `"no"` / `"dontknow"` answer as when Dialogflow recognises the intent.
- `ask_options` matches the move's `options`.

Only answers of at most 3 words take the shortcut (longer ones only when they consist entirely of expected phrases, like "ik denk het niet"), and phrases that contradict each other ("yeah no", "niet goed") go to Dialogflow as usual. The shortcut needs an NLU provider that streams interim transcripts (Dialogflow); other providers ignore it.

It is on by default. Turn it off, or tune it, for the whole agent, per question type, or per move; the most specific setting wins:

```python
from nardial.interaction_orchestrator import InteractionConfig
from nardial.providers.nlu import INTENT_YESNO_NO
from nardial.providers.nlu.keywords import YESNO_KEYWORDS

InteractionConfig(
    language="nl",
    keyword_shortcut=True,                                   # whole agent
    listen_settings={"ask_options": {"keyword_shortcut": False}},  # per question type
    # Replace the synonym list of an intent, here to add a phrase to the defaults:
    yesno_keywords={INTENT_YESNO_NO: YESNO_KEYWORDS["nl"][INTENT_YESNO_NO] + ["heb ik niet"]},
)
```

```json
{ "type": "ask_yesno", "text": "Heb je een huisdier?", "keyword_shortcut": false }
```

| Setting | Default | Effect |
|---|---|---|
| `keyword_shortcut` | `true` | Turns the shortcut on or off |
| `keyword_max_words` | `3` | Longer answers are not matched ("yes, but…"), unless they consist entirely of expected phrases |
| `keyword_confirm_delay` | `0.3` | Seconds a match must stay unchanged before it is accepted; a final transcript is accepted at once |

All three settings can be used in `InteractionConfig` (`keyword_shortcut` as an argument, the others in `listen_settings`) and in `ask_yesno` / `ask_options` moves.

---

### End-of-speech detection (VAD)

The keyword shortcut only helps for short, expected answers. For any answer, including open questions and LLM conversations, a voice activity detector (VAD) can stop listening shortly after the user stops speaking, instead of waiting for Dialogflow to decide the user is done (which often takes until the listen timeout). It uses SIC's Silero-based voice detection service:

```bash
pip install "nardial[vad]"     # installs torch
run-voice-detection            # in a separate terminal, next to run-dialogflow
```

```python
from nardial.providers.vad.sic_voice_detection import SICVoiceDetectionProvider

agent = ConversationAgent(
    ...,  # device and providers as in the setups above
    vad_provider=SICVoiceDetectionProvider(mic=device.get_mic()),
    int_config=InteractionConfig(
        vad_endpointing=True,                                       # whole agent
        vad_silence_delay=0.5,                                      # seconds of silence after speech
        listen_settings={"ask_llm": {"vad_silence_delay": 1.0}},    # per question type
    ),
)
```

```json
{ "type": "ask_open", "text": "Wat heb je vandaag gedaan?", "vad_silence_delay": 1.2 }
```

Listening stops once the user has spoken and then been silent for `vad_silence_delay` seconds; what Dialogflow heard so far is used as the answer. The user counts as having spoken once Dialogflow has transcribed at least one word, so the robot's own voice or background noise picked up by the VAD cannot end the listen. Silence before the user starts speaking never stops listening, so the `timeout` still applies to users who do not answer. The SIC service judges speech over a one-second window, so it reports the end of speech about 1 s late; `vad_silence_delay` comes on top of that. With the default 0.5 s, answers on a desktop came in about 1.5–1.8 s after the user stopped speaking, against 6–9 s when Dialogflow decided on its own. Too short a delay cuts off users who pause mid-sentence, so open questions usually need a longer delay than yes/no questions.

| Setting | Default | Effect |
|---|---|---|
| `vad_endpointing` | `false` | Turns VAD end-of-speech detection on or off. Needs a `vad_provider`; without one it has no effect |
| `vad_silence_delay` | `0.5` | Seconds of silence after speech before listening stops |

Both settings can be used in `InteractionConfig` (as arguments or in `listen_settings`) and in `ask_yesno`, `ask_open`, `ask_options` and `ask_llm` moves. They combine with the keyword shortcut: whichever stops listening first wins.

---

### When the LLM fails

An error of the LLM never stops the session. It is logged with its reason. You decide what the robot says instead of the LLM: general texts in Python, and a specific text in the dialog JSON where one is needed.

| Setting | Said when | Then |
|---|---|---|
| `llm_followup_fallback` | The LLM gives no follow-up sentence (`llm_followup`) | The dialog continues with the next move |
| `llm_opening_fallback` | The LLM does not open the LLM dialog. Only in the JSON | The robot listens and the LLM dialog continues |
| `llm_turn_fallback` | The LLM gives no answer later in the LLM dialog | The robot listens and the LLM dialog continues |
| `llm_failure_text` | The LLM fails twice in a row, or in the last turn when there is no text for that turn | The LLM dialog ends and the session continues |

Each setting is a text or a list of texts. From a list, the robot picks a random text that it used least in this session. Texts can contain `%variable%` placeholders.

**General texts** go in `InteractionConfig`. They are used everywhere, so choose texts that always fit:

```python
agent = ConversationAgent(
    ...,  # device and providers as in the setups above
    llm_provider=SICLLMProvider(conf=llm_conf, timeout=20),
    int_config=InteractionConfig(
        llm_followup_fallback=["Thanks for telling me!", "Good to know!"],
        llm_turn_fallback=["Can you tell me more about that?", "What makes you say that?"],
        llm_failure_text="My head is a bit fuzzy. Let's do something else!",
    ),
)
```

**Specific texts** go in the JSON, in the move or `llm_based` dialog that uses the LLM. They replace the general texts there. An empty text (`""`) turns the general text off.

```json
{
  "type": "ask_open",
  "text": "What did you have for breakfast?",
  "llm_followup": "Respond warmly to the breakfast of the child.",
  "llm_followup_fallback": "Yummy! I only eat electricity."
}
```

```json
{
  "type": "ask_llm",
  "prompt": "You are a baker. Let the child order a cake.",
  "llm_opening_fallback": "Welcome to my bakery! What cake would you like?",
  "llm_turn_fallback": ["Good choice! What should be on top?", "And who is the cake for?"],
  "llm_failure_text": "Oh, my oven is beeping! I have to close the bakery."
}
```

Without an opening or turn text, the robot is silent and asks the LLM once more. Without any texts, it skips the follow-up sentence, and it ends a failed LLM dialog without saying anything.

`SICLLMProvider(conf=..., timeout=20)` sets how many seconds the robot waits for an answer. After that the request counts as failed.

---

### Logging

| `InteractionConfig` setting | Default | Effect |
|---|---|---|
| `log_level` | `sic_logging.INFO` | Lowest level of NarDialPy and SIC log messages shown in the terminal, and of SIC log messages written to SIC's log file. Use `sic_logging.DEBUG` (from `sic_framework.core`) to see everything |
| `log_to_file` | `True` | Writes SIC's log, including transcripts of what was heard, to `./logs` |

`log_level` applies once the agent is created. Until then, while the device and providers connect, the level is `INFO`. To see everything from the start, run this after importing `nardial` and before creating the device:

```python
import logging
from sic_framework.core import sic_logging
sic_logging.set_log_level(sic_logging.DEBUG)
logging.getLogger("nardial").setLevel(logging.DEBUG)
```

At `INFO` level the terminal also shows what participants said, so you can check it during a session. To hide it, set `log_level=sic_logging.WARNING` and `SessionManager(print_session_history=False)`. This does not change what is saved in `participants/<participant_id>.json`.

NarDialPy uses Python's `logging` with loggers named `nardial.*`, so you can also send its messages to a file or format them yourself. If your program shows log messages in the terminal itself (e.g. with `logging.basicConfig()`), NarDialPy leaves that to your program.

---

### Using SessionManager

`SessionManager` wraps `ConversationAgent` and adds dialog loading, eligibility checking, and session state:

```python
from nardial.session_manager import SessionManager

manager = SessionManager(
    agent=agent,
    dialog_file="dialogs/my_dialogs.json",
    participant_id="user_42",
)
manager.run()
```

If a previous run crashed mid-session, pass `resume=True` to continue that same incomplete session (one without a completed `session_end` event: stopped with Ctrl+C, crashed or killed) instead of starting a new one — dialogs already completed in it are skipped:

```python
manager = SessionManager(
    agent=agent,
    dialog_file="dialogs/my_dialogs.json",
    participant_id="user_42",
    resume=True,
)
manager.run()
```

The session continues where it was on the agenda: at the agenda item of the last dialog that started. Agenda items before it are not run again, and a slot continues with what it has left: a slot with `count_max: 3` that already finished 2 dialogs runs 1 more, and a timed slot only runs for its remaining time (worked out from the timestamps in the log). A dialog that was interrupted (a `dialog_start` without a `dialog_end`) does not count as done: it can be picked again and starts from the beginning. Variables (`set_variable`) are kept in the Redis datastore; without it, a name asked before the stop is not known after it. Pass the same agenda as in the stopped run, since the position is stored as an index into it. Sessions logged by earlier versions (without `agenda_index`) continue after the last plain dialog id on the agenda that already ran.

See [Developer Flow](docs/DEVELOPER_README.md) for more on session/state handling.

### When a participant returns

Another `participant_id` always gives a new participant. When you run the program again with the same `participant_id`, `returning_participant` decides what happens:

```python
manager = SessionManager(agent=agent, ..., participant_id="P01", returning_participant="repeat_session")
```

| Value | What happens |
|---|---|
| `"continue"` (default) | The next session. The robot remembers the participant |
| `"repeat_session"` | The last session again, with the same session number. The robot remembers the participant. The log of the earlier attempt stays |
| `"start_over"` | Session 1 again. Everything that was stored about this participant is removed: sessions, finished minidialogs, interests and variables |

The session number decides which agenda of a session plan is used.

**Why is a minidialog skipped?** With `"continue"` and `"repeat_session"`, the robot also remembers which minidialogs are done. Chitchat, narrative and LLM minidialogs run only once per participant. Functional ones, such as a greeting, run every time. This is not an error. At the start, the terminal shows the session number and which minidialogs will be skipped. When one is skipped, it shows why:

```text
Participant 'P01' returns, with 1 earlier session(s). returning_participant='continue'. This is session 2.
Minidialogs that are already done and will be skipped: pets
Skipped minidialog pets: already done in an earlier session
```

To test your program from the beginning each time, use `"start_over"`, or `persist_state=False` with a new `participant_id`.

**Your data is copied first.** Before `"start_over"` removes anything, the old sessions and variables are copied to `participants/backups/<participant_id>_<date>_<time>.json`. To remove a participant completely, for example when they ask for it, delete these copies too. The program stops with an error if the old data cannot be copied or removed. Remove `"start_over"` from your code before you start a study, because it starts over at every run.

**Going back to an earlier session.** `reset_history_from_session=3` removes session 3 and later. The finished minidialogs, interests and variables go back to the end of session 2. The old data is copied first here too. An interrupted session has no saved variables. If the last session that is kept was interrupted, the variables of the last completed session before it are used.

**Without the Redis datastore** (`run-redis --skip-docker`), the robot remembers what is in `participants/<participant_id>.json`. That file only has the variables of sessions that were completed. `"start_over"` then needs `use_redis_datastore=False`, because variables that are still in the datastore cannot be removed.

`"repeat_session"` and `"start_over"` cannot be combined with `resume`, `reset_history_from_session` or `session_index`.

### Storing session data

These `SessionManager` options are on by default:

| Option | Effect when `False` |
|---|---|
| `persist_state` | The session log, user model and completed dialogs are only kept in memory: nothing is written to `participants/` or to the Redis datastore. The session cannot be resumed, and the participant's next session does not know which dialogs were done |
| `print_session_history` | The session history and topics of interest are not printed at the end of the session |
| `use_redis_datastore` | The user model is kept in memory, without connecting to SIC's Redis datastore component. The session log is still written, and the next session reads the finished minidialogs, interests and variables from it |

By default, a session continues in memory when the Redis datastore is not available, with a warning. It starts with what the participant file has. For a study where variables must be saved, set `require_redis_datastore=True` (off by default, needs a `participant_id`). `SessionManager` then raises a `RuntimeError` at the start if the user model cannot be read or saved, before the conversation begins:

```python
manager = SessionManager(agent=agent, ..., participant_id="P01", require_redis_datastore=True)
```

If saving fails later in the session, a warning names the variables that were not saved. The session continues, and they are saved again with the next variable or at the end of the session.

`persist_state` and `use_redis_datastore` do not affect the Redis server that SIC itself needs to run. To keep transcripts out of the files, combine `persist_state=False` with `InteractionConfig(log_to_file=False)`:

```python
agent = ConversationAgent(..., int_config=InteractionConfig(log_to_file=False))
manager = SessionManager(agent=agent, ..., persist_state=False, print_session_history=False)
```

#### Keeping participant data out of Git

NarDial puts a `.gitignore` in `participants/`, `logs/` and the folder of the speech cache (`tts_cache/`). That audio can contain a name that the robot said. Git then ignores the data in these folders, so it does not go to GitHub. The recordings in the folder with voices of `LocalTTSProvider` are ignored in the same way. You do not have to do anything for this.

- Files that you committed before stay in Git. Remove them with `git rm -r --cached --ignore-unmatch participants logs tts_cache`, and commit that. They are then still in the history of the repository.
- If the folder already has a `.gitignore`, NarDial does not change it. So you can share prepared audio on purpose, with an own `.gitignore` in `tts_cache/`.
- Other folders are not protected, such as a copy of the data.

### Session log

Everything that happens in a session is logged in `participants/<participant_id>.json`. The file is saved after every event, so if you stop the interaction at any point (Ctrl+C, a crash, closing the terminal) it still holds everything up to that moment. After Ctrl+C or a crash the last event is `session_end` with the reason; if the program is killed outright (closing the window, or PyCharm's stop button on Windows) there is no `session_end` at all. To stop a session cleanly from PyCharm, run it in PyCharm's Terminal (`python main.py`) and press Ctrl+C. After Ctrl+C the program ends within `SessionManager.STOP_GRACE_SECONDS` (5 s) even if the shutdown hangs, and pressing Ctrl+C again ends it at once. A session that did not complete is what `resume=True` looks for. Each new session is added to the same file, after the sessions of earlier runs.

If another program keeps the file open so that it cannot be saved (on Windows), the log is saved next to it as `<participant_id> (1).json`, or the next free number. NarDialPy reads that file as well, and merges it into the participant file as soon as that can be saved again.

Each session holds its moves as `events`, each with a `timestamp` in local time:

```json
{
  "session_id": "sess_0001",
  "participant_id": "P01",
  "run_id": "run_373632",
  "metadata": {},
  "started_at": "2026-05-06 15:46:58",
  "events": [
    {"timestamp": "2026-05-06 15:46:58", "role": "system", "type": "dialog_start", "dialog_id": "riddle_1", "agenda_index": 1},
    {"timestamp": "2026-05-06 15:46:59", "role": "robot", "type": "say", "character": "eddy", "text": "Riddle 1: What has keys but can't open locks?"},
    {"timestamp": "2026-05-06 15:47:02", "role": "robot", "type": "ask_open", "character": "eddy", "question": "What's your answer?"},
    {"timestamp": "2026-05-06 15:47:03", "role": "system", "type": "control", "action": "skip_listen"},
    {"timestamp": "2026-05-06 15:47:04", "role": "user", "type": "answer_open",
     "text": "I think it's a piano", "intent": "answer_riddle", "entity": null,
     "interrupted": true},
    {"timestamp": "2026-05-06 15:47:05", "role": "robot", "type": "ask_yesno", "character": null, "question": "Shall we do another one?"},
    {"timestamp": "2026-05-06 15:47:08", "role": "user", "type": "answer_yesno",
     "text": "yeah sure", "intent": "yesno_yes", "entity": null, "interrupted": false,
     "attempts": [
       {"timestamp": "2026-05-06 15:47:06", "text": "hmm", "intent": null, "interrupted": false},
       {"timestamp": "2026-05-06 15:47:08", "text": "yeah sure", "intent": "yesno_yes", "interrupted": false}
     ]},
    {"timestamp": "2026-05-06 15:47:08", "role": "system", "type": "dialog_end", "dialog_id": "riddle_1"},
    {"timestamp": "2026-05-06 15:52:10", "role": "system", "type": "session_end", "completed": true, "reason": "completed"}
  ],
  "dialog_ids": ["riddle_1"],
  "summary": {"user_model": {}, "topics_of_interest": []}
}
```

| Field | Meaning |
|---|---|
| `timestamp` | When the robot started the move (speech, question) or, for answers, when the answer was heard. |
| `character` | On robot speech and questions: the `character` of the move that spoke, or `null` for the default voice. |
| `text` | What the robot said (`say`, `say_options`, `llm_followup`); for answers, what the NLU heard in the attempt that was used (`null` when nothing was heard); for system events, a description. |
| `question` | The question the robot asked (`ask_open`, `ask_yesno`, `ask_options`, `ask_llm`). It is logged when the robot asks it, so it is in the log even if the session is stopped while listening. |
| `intent` | The intent the NLU recognised in that attempt: how the answer was understood (e.g. `yesno_yes`). |
| `entity` | The entity found by the NLU (e.g. a Dialogflow parameter) or extracted by the LLM (`llm_extract_entity`). |
| `interrupted` | `true` when listening was stopped early by pause or `skip_listen` (on the answer and on each attempt). |
| `fallback` | `true` when the robot said a prepared text because the [LLM failed](#when-the-llm-fails). Only present then. |
| `attempts` | Every try, with its own `timestamp`, `text`, `intent` and `interrupted`. Only present when the question was asked more than once. |

Every time the robot speaks and every time it listens also adds a `system` event with precise times (local time, in milliseconds), to tune the listen settings and measure response times. A listen or sentence that is cut off by stopping the program is not logged.

```json
{"timestamp": "2026-05-06 15:47:02", "role": "system", "type": "robot_speech",
 "requested_at": "2026-05-06 15:47:00.120", "audio_started_at": "2026-05-06 15:47:00.655",
 "ended_at": "2026-05-06 15:47:02.310", "interrupted": false},
{"timestamp": "2026-05-06 15:47:05", "role": "system", "type": "listen", "listen_type": "ask_open",
 "started_at": "2026-05-06 15:47:02.312",
 "vad": [{"at": "2026-05-06 15:47:03.105", "speaking": true}, {"at": "2026-05-06 15:47:04.480", "speaking": false}],
 "first_transcript_at": "2026-05-06 15:47:03.390", "last_transcript_at": "2026-05-06 15:47:04.215",
 "stopped_at": "2026-05-06 15:47:04.985", "ended_at": "2026-05-06 15:47:05.240", "end_reason": "silence"}
```

| Field of `robot_speech` | Meaning |
|---|---|
| `requested_at` | When the robot was told to say the text or play the audio file. The time until `audio_started_at` is spent on generating the speech. |
| `audio_started_at` | When the audio was sent to the device's speakers. For audio that is played while it is still arriving: when the speakers started to play it. `null` when no audio was played, e.g. with `NullTTSProvider`. |
| `ended_at` | When the device reported that it was done, or when the speech was interrupted. |
| `interrupted` | `true` when a pause, a stop or an error ended the speech early. |

| Field of `listen` | Meaning |
|---|---|
| `listen_type` | The kind of question (`ask_open`, `ask_yesno`, `ask_options`, `ask_llm`). |
| `started_at` / `ended_at` | When listening started, and when its result was in. |
| `vad` | When the VAD reported that speech started or stopped. Empty without [`vad_endpointing`](#end-of-speech-detection-vad). |
| `first_transcript_at` / `last_transcript_at` | When the first interim transcript arrived, and when the transcript last changed. `null` when nothing was heard, or when the NLU provider gives no interim transcripts (Whisper). |
| `stopped_at` | When NarDialPy decided to stop listening. `null` when the NLU provider ended it itself or the time was up. |
| `end_reason` | `silence` (`vad_endpointing`), `keyword_shortcut`, `nlu_provider` (it decided that the user was done), `timeout`, `skip`, `pause`, `cancelled` or `error`. |

Other system events:

| Event | Meaning |
|---|---|
| `dialog_start` / `dialog_end` | A dialog starts or ends. `dialog_start` has the `agenda_index` of the agenda item the dialog came from (0 is the first item). For a periodic insert it also has `inserted_by`: `"slot"` or `"agenda:<n>"`. `dialog_end` has an `error` field when the dialog failed (the session then continues with the next dialog). |
| `control` | The researcher used a [pause or skip control](#pause-and-skip-controls): `action` is `pause`, `resume` or `skip_listen`. A session that starts paused begins with `"action": "pause", "start_paused": true`. |
| `session_resume` | The session continues after it was stopped (`resume=True`), at agenda item `agenda_index`. When that item is a slot, `slot_dialogs` and `slot_seconds` say how many dialogs it already finished and how long it ran. |
| `session_end` | Always the last event of a run. `completed` is `true` with `"reason": "completed"` when the agenda finished; otherwise `false`, with `"reason": "stopped"` (Ctrl+C, also when the SIC framework handles it) or `"error: <type>: <message>"` when the program crashed. A session killed outright has no `session_end`. Sessions saved by earlier versions have an `ended_at` field instead. |

---

## Defining Dialogs in JSON

All conversation content lives in a JSON file (or directory of JSON files). The file is a JSON array of dialog objects.

### Dialog Structure

Every dialog has the following shared fields:

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | string | ✅ | Unique identifier referenced in `session_agenda` and `dependencies` |
| `type` | string | ✅ | Dialog type: `"functional"`, `"chitchat"`, `"narrative"`, `"llm_based"`, or a [custom type](#custom-dialog-types) |
| `moves` | array | ✅ | Ordered list of move objects the robot will perform |
| `dependencies` | array of strings | | Dialog IDs that must have been completed before this dialog may run |
| `variable_dependencies` | array | | Variables that must exist in the user model, or must have a certain value, before this dialog may run. See [Depending on an earlier answer](#depending-on-an-earlier-answer). Functional dialogs ignore this field |
| `prerequisites` | array | | Actions run just before the dialog's first move: call a registered Python function, or set user-model variables (see [below](#optional-top-level-prerequisites)) |

Example: 
```json
{
  "id": "greeting",
  "type": "functional",
  "functional_type": "greeting",
  "moves": [
    { "type": "say", "text": "Hi! I am your robot assistant." }
  ]
}
```

##### Depending on an earlier answer

Each entry of `variable_dependencies` is a variable name, or an object:

| Field | Type | Required | Description |
|---|---|---|---|
| `variable` | string | ✅ | Name of the variable, for example one stored with `set_variable` |
| `is` | value or array | | The dialog may only run when the variable has this value, or one of these values |
| `is_not` | value or array | | The dialog may only run when the variable has another value. Use `is` or `is_not`, not both |
| `required` | boolean | | If `true` (default), the variable must be set, also for `is_not`. If `false`, the dialog may also run when it is not set |

```json
"variable_dependencies": [
  "first_name",
  { "variable": "path", "is": ["cave", "deep sea"] },
  { "variable": "likes_scary", "is_not": "no" }
]
```

All entries must fit. Capitals do not matter, and the number `4` is the same as the text `"4"`. Variables are kept for later sessions when Redis is used, so a dialog can depend on an answer from an earlier session.

The best questions for a decision are `ask_options`, `ask_yesno` (stores `yes`, `no` or `dontknow`) and `wait_for_web_input`, because their values are known. `ask_open` and `keyboard_input` only store the last word of an answer.

---

### Dialog Types

#### Optional Top-Level `characters`

Dialogs can define reusable character voices:

```json
{
  "characters": {
    "narrator": {
      "voice_settings": {
        "voice_id": "KTPVrSVAEUSJRClDzBw7",
        "language": "en"
      }
    }
  }
}
```

- `characters` is optional.
- Each key is a character name.
- Each value must contain a `voice_settings` object.
- `voice_settings` is validated at runtime against the active TTS provider.

#### Optional Top-Level `prerequisites`

Dialogs can list actions to run just before their first move, each time the dialog runs:

```json
{
  "id": "multiplication",
  "type": "chitchat",
  "prerequisites": [
    { "execute": "choose_math_level", "args": [true, false] , "skip_dialog":  true},
    { "set_variable": { "math_left": 4, "math_right": 3 } }
  ],
  "moves": [
    { "type": "say", "text": "What is %math_left% times %math_right%?" }
  ]
}
```

Each entry does one of two things:

| Key | Value | What happens |
|---|---|---|
| `execute` | name of a registered function | Calls that Python function. Optional `args`: a list is passed as separate arguments (`[3, 4]` calls `f(3, 4)`), any other value as a single argument, and without `args` the function is called with none. |
| `set_variable` | object | Merges the object into the user model, so its values can be used in `%variable%` placeholders and later dialogs. |

In every prerequisite, `"skip_dialog` can be set to `true` of `false`, based on whether the dialog needs to be skipped if the prerequisite cannot be completed. `"skip_dialog:true` means that the dialog will be skipped if the prerequisite is not completed. If `"skip_dialog: false` is chosen, the dialog will still run, even if the prerequisite could not be completed. The default is `false`.
Functions are registered in Python under the name used in `execute`, before the session runs:

```python
from nardial.mini_dialogs import MiniDialog

@MiniDialog.register("choose_math_level")
def choose_math_level(last_correct, needed_help):
    if last_correct and not needed_help:
        level = 2
    else:
        level = 1
    return level

```

- Prerequisites run in the order listed, after the dialog has been picked. They can't change whether the dialog itself is eligible, only what happens once it runs.
- Registered functions must be regular (not `async`) functions. They get only the `args` from the JSON, not the dialog or the user model.
- If a function isn't registered or raises an error, the error is logged and the remaining prerequisites and the dialog still run.

---

#### 1.`functional`

Utility dialogs for session management — greetings, farewells, and structural transitions.

| Extra field | Type | Required | Description |
|---|---|---|---|
| `functional_type` | string | ✅ | `"greeting"` or `"farewell"` |

```json
{
  "id": "welcome",
  "type": "functional",
  "functional_type": "greeting",
  "moves": [
    { "type": "say", "text": "Hello! What is your name?" },
    {
      "type": "ask_open",
      "text": "Please tell me your name.",
      "set_variable": "first_name"
    }
  ]
}
```

---

#### 2. `chitchat`

Short, theme-based conversations on everyday topics. Chitchat dialogs can be seeded with topics of interest so the system selects contextually relevant ones.

| Extra field | Type | Required | Description |
|---|---|---|---|
| `theme` | string | ✅ | Broad category (e.g. `"nature"`, `"animals"`, `"robots"`) |
| `topics` | array of strings | | Specific keywords used to drive relevance matching |

```json
{
  "id": "favorite_animal",
  "type": "chitchat",
  "theme": "animals",
  "topics": ["animals", "pets"],
  "moves": [
    {
      "type": "ask_open",
      "text": "What is your favorite animal?",
      "set_variable": "favorite_animal",
      "add_interest_from_answer": true
    },
    { "type": "say", "text": "I like %favorite_animal% too!" }
  ]
}
```

---

#### 3. `narrative`

Story-based dialogs that belong to a named thread and must be delivered in a specific order. Use `position` to sequence them and `dependencies` to enforce ordering. Dialogs with the same `position` are versions of one chapter, see [Several versions of one chapter](#several-versions-of-one-chapter).

| Extra field | Type | Required | Description |
|---|---|---|---|
| `thread` | string | ✅ | Story thread name (e.g. `"dreams"`) — groups related narrative dialogs |
| `position` | integer | ✅ | Order within the thread (1, 2, 3, …) |

```json
{
  "id": "dream_intro",
  "type": "narrative",
  "thread": "dreams",
  "position": 1,
  "moves": [
    { "type": "say", "text": "Sometimes I make up stories when I'm turned off." },
    {
      "type": "ask_yesno",
      "text": "Do you ever dream?",
      "set_variable": "dreams_yesno",
      "outcomes": { "yes": "dreams_yes" },
      "default_outcome": "dreams_no"
    },
    {
      "type": "branch",
      "on": "outcome",
      "cases": {
        "dreams_yes": [
          { "type": "say", "text": "That's great! Dreams are fascinating." }
        ],
        "dreams_no": [
          { "type": "say", "text": "No problem, I'll tell you about mine!" }
        ]
      }
    }
  ]
}
```

##### Several versions of one chapter

Narrative dialogs with the same `thread` and `position` are versions of one chapter. Only one of them runs, and then the story continues with the next position. The other versions are not offered any more, also not in a later session.

In this example the participant chooses a path in chapter 1, and the answer picks the version of chapter 2:

```json
[
  {
    "id": "story_start", "type": "narrative", "thread": "story", "position": 1,
    "moves": [
      { "type": "ask_options", "text": "Shall we go to the cave or to the deep sea?",
        "options": ["cave", "deep sea"], "set_variable": "path" }
    ]
  },
  {
    "id": "story_cave", "type": "narrative", "thread": "story", "position": 2,
    "variable_dependencies": [{ "variable": "path", "is": "cave" }],
    "moves": [{ "type": "say", "text": "It is dark in the cave." }]
  },
  {
    "id": "story_sea", "type": "narrative", "thread": "story", "position": 2,
    "variable_dependencies": [{ "variable": "path", "is": "deep sea" }],
    "moves": [{ "type": "say", "text": "The water is cold." }]
  },
  {
    "id": "story_home", "type": "narrative", "thread": "story", "position": 2,
    "moves": [{ "type": "say", "text": "Let's stay at home today." }]
  },
  {
    "id": "story_end", "type": "narrative", "thread": "story", "position": 3,
    "moves": [{ "type": "say", "text": "What an adventure!" }]
  }
]
```

Run the thread with a `narrative_slot` on the agenda. It picks a version like this:

1. A version that fits what happened earlier goes first. It has `variable_dependencies` that fit, or `dependencies` on one version of an earlier chapter. A version with both goes before a version with one of them.
2. Otherwise it takes the default version: one without these conditions. Here that is `story_home`, for example when the question was not answered.
3. If several versions are left, one of them is picked at random.
4. If no version fits and there is no default, the story stops at this chapter with a warning in the log. It continues in a later session if a version fits by then. Always add a default version to prevent this.

So a path can also go on without a variable. With `"dependencies": ["story_cave"]`, a version of chapter 3 is used after `story_cave`. A dependency on a dialog that is not one of several versions, such as `story_start`, only sets the order and gives no priority.

With plain dialog ids on the agenda instead of a slot, the first version on the agenda that may run is used. Put the default version last.

NarDial warns when it loads a story that may not continue:

- A chapter with conditions has no default version.
- A condition uses a variable that no dialog sets, or a value that the questions cannot give.
- A condition is on a dialog type that ignores `variable_dependencies`.
- A chapter depends on a dialog that does not exist, or on only one version of an earlier chapter.

---

#### 4. `llm_based`

A fully LLM-driven dialog where the robot and user engage in a free-form multi-turn exchange guided by a system prompt. No `moves` array is needed — the LLM generates all responses.

| Extra field | Type | Required | Description |
|---|---|---|---|
| `prompt` | string | ✅ | System prompt guiding the LLM's behavior |
| `max_turns` | integer | | Maximum back-and-forth turns (default: 5) |
| `speak_first` | boolean | | If `true` (default), the robot speaks first; if `false`, it listens first |
| `opening_instruction` | string | | Only with `speak_first: true`: the first user message sent to the LLM, telling it how to open (e.g. `"Open the scene: say who you are and ask a question."`). Can contain `%variable%` placeholders. It is not spoken or logged. Default: a short neutral instruction to start the conversation |
| `duration` | number | | Time limit in seconds for the whole exchange |
| `quit_phrases` | array of strings | | User utterances that end the exchange early |
| `quit_signal` | string | | Token the LLM can embed to signal it wants to end (default: `"<<QUIT>>"`) |
| `rag_enabled` | boolean | | Enable Retrieval-Augmented Generation (RAG). When `true`, the LLM retrieves context from a vector index before generating responses. Requires configuring a compatible RAG backend through `social-interaction-cloud`. |
| `index_name` | string | Required when `rag_enabled` is `true` | Name of the RAG index to query |
| `llm_opening_fallback` | string or array of strings | | What the robot says when the LLM gives no opening. See [When the LLM fails](#when-the-llm-fails) |
| `llm_turn_fallback` | string or array of strings | | What the robot says when the LLM gives no answer later in the conversation |
| `llm_failure_text` | string or array of strings | | What the robot says when the conversation ends because the LLM keeps failing |

```json
{
  "id": "free_chat",
  "type": "llm_based",
  "prompt": "You are a friendly robot. Chat warmly with the child about their day. Ask follow-up questions. End with <<QUIT>> when the topic is exhausted.",
  "max_turns": 6,
  "speak_first": true,
  "quit_signal": "<<QUIT>>",
  "quit_phrases": ["goodbye", "stop", "done"],
  "moves": []
}
```

#### Custom dialog types

You can define your own dialog type in JSON. A custom type is based on an existing type and changes the rules that decide when its dialogs may run.

Type definitions go in their own JSON file (or a directory of them), separate from your dialogs. Mixing them is an error: a type definition in a dialog file, or a dialog in a types file, is reported and skipped. Pass the types file to `SessionManager` as `dialog_types_path`. It is loaded before the dialogs, so dialogs can use the new types:

```python
manager = SessionManager(
    session_agenda=[...],
    agent=agent,
    dialog_types_path="dialog_types/my_types.json",
    dialog_json_path="dialog_json/my_dialogs.json",
)
```

Without `SessionManager`, call `load_dialog_types(path)` (from `nardial.authoring`) before loading the dialogs. Within the types file(s), the order of definitions doesn't matter, even when one type extends another.

A type definition looks like this:

```json
{
  "define_type": "repeatable_chitchat",
  "extends": "chitchat",
  "description": "Chitchat that may come back in later sessions, but runs at most once per session.",
  "remove_rules": ["exclude_if_seen"],
  "add_rules": [{ "rule": "exclude_if_seen", "scope": "session" }]
}
```

| Field | Type | Required | Description |
|---|---|---|---|
| `define_type` | string | ✅ | Name of the new type, used as `type` in dialogs |
| `extends` | string | ✅ | Type it is based on: a built-in type or another custom type |
| `description` | string | | Free-text description |
| `remove_rules` | array of strings | | Names of the base type's rules to drop |
| `add_rules` | array | | Rules to add: a rule name, or an object with `"rule"` plus that rule's settings |

Dialogs of the new type use the same fields as dialogs of the type it extends:

```json
{
  "id": "music_lately",
  "type": "repeatable_chitchat",
  "topics": ["music"],
  "moves": [{ "type": "say", "text": "What music have you been listening to lately?" }]
}
```

They are also picked by the same agenda slots. For example, a `chitchat_slot` can choose a `repeatable_chitchat` dialog.

To limit which chitchat types a `chitchat_slot` may choose, give it `include_types` and/or `exclude_types` (lists of type names). Names match exactly: `"chitchat"` means plain chitchat dialogs only, not types that extend it. A type listed in both is excluded.

```json
{ "type": "chitchat_slot", "include_types": ["repeatable_chitchat"] }
{ "type": "chitchat_slot", "exclude_types": ["repeatable_chitchat"] }
```

**Built-in types and their rules:**

| Type | Rules |
|---|---|
| `functional` | `dependency_met` |
| `narrative` | `exclude_if_seen`, `dependency_met`, `variable_dependency_met`, `narrative_ordering` |
| `chitchat` | `exclude_if_seen`, `dependency_met`, `variable_dependency_met` |
| `llm_based` | `exclude_if_seen`, `dependency_met`, `variable_dependency_met` |

**Available rules.** A dialog may run only when all of its type's rules allow it.

| Rule | Settings | Allows the dialog to run when |
|---|---|---|
| `exclude_if_seen` | `scope`: `"participant"` (default) or `"session"` | it hasn't been completed before (by this participant, or in this session) |
| `dependency_met` | | every dialog in its `dependencies` has been completed |
| `variable_dependency_met` | | every required variable in its `variable_dependencies` is set in the user model, and every `is` / `is_not` in it fits the value |
| `narrative_ordering` | | every earlier `position` in its `thread` has been completed (one version is enough), and no other version at its own `position` has |

**Your own rules.** Any other rule is written in Python and registered under a name, which `add_rules` can then use. Settings from the JSON are passed to the constructor:

```python
from nardial.eligibility import EligibilityRule, register_rule

@register_rule("from_session")
class FromSessionRule(EligibilityRule):
    def __init__(self, min):
        self.min = min

    def is_eligible(self, dialog, context):
        # context.session_index: session number starting at 1, or None when unknown
        return context.session_index is not None and context.session_index >= self.min
```

```json
{ "define_type": "returning_chitchat", "extends": "chitchat", "add_rules": [{ "rule": "from_session", "min": 2 }] }
```

Import the module that registers the rule before loading your dialogs. A rule can read `context.user_model`, `context.completed_ids`, `context.session_completed_ids`, `context.session_index` and `context.registry`. See `docs/DEVELOPER_README.md` for more, including defining types directly in Python.

---

### Move Types

Moves are the individual steps inside a dialog's `moves` array. The robot executes them in order.

---

#### `say`

Speaks a piece of text. Variable placeholders (`%variable_name%`) are replaced at runtime.

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"say"` |
| `text` | string | ✅ | Text to speak. Use `%var%` to insert stored variables. |
| `character` | string | | Optional character name from top-level `characters`; if omitted, default provider voice settings are used. |

```json
{ "type": "say", "text": "Nice to meet you, %first_name%!" }
```

---

#### `say_options`

Speaks one randomly chosen response from a predefined list.

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"say_options"` |
| `options` | array of strings | ✅ | Candidate utterances to choose from at runtime |
| `character` | string | | Optional character name from top-level `characters` |

```json
{ "type": "say_options", "options": ["Hi!", "Hello!", "Hey there!"] }
```

---

#### `ask_open`

Asks a free-text question and listens for any spoken reply. The answer can be stored in a variable and used to drive branching.

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"ask_open"` |
| `text` | string | ✅ | The question to ask |
| `set_variable` | string | | Stores the extracted answer in the user model under this name: the part between quotes, or else the last word ("my favorite animal is a zebra" gives `zebra`, and "the deep sea" gives `sea`). If the NLU provider returns an entity (e.g. a Dialogflow parameter), the entity is stored instead |
| `context` | string | | Dialogflow input context to activate while listening (lifespan 1), so intents for this question can match and return their entities. Ignored by providers without intent support (Whisper, keyboard) |
| `outcomes` | object | | Maps answer values to outcome labels. Use `"*"` as a wildcard for any non-empty answer. |
| `default_outcome` | string | | Outcome label when no answer or no match is found |
| `add_interest_from_answer` | boolean | | If `true`, adds the answer to the user's topics of interest |
| `llm_followup` | string | | System prompt for an LLM-generated follow-up sentence after the user replies. Can contain `%variable%` placeholders. See [LLM follow-ups](#llm-follow-ups) |
| `llm_followup_fallback` | string or array of strings | | What the robot says when the LLM gives no follow-up sentence. See [When the LLM fails](#when-the-llm-fails) |
| `llm_extract_entity` | boolean | | If `true`, the LLM extracts the key entity from the answer (e.g. `"dog"` from `"my favorite animal is a dog"`) before it is stored; unrelated answers store nothing. Default `false` |
| `timeout` | number | | Seconds to listen for an answer. Defaults to `InteractionConfig(listen_timeout=...)` (10 s) |

```json
{
  "type": "ask_open",
  "text": "What is your favorite color?",
  "set_variable": "favorite_color",
  "add_interest_from_answer": true
}
```

With Dialogflow, give the question a context and annotate the training phrases of the matching intent with an entity type (e.g. `@dier`). "een hamster" then stores `huisdier = "hamster"`. To branch on the entity, use a `branch` move on the variable (`"on": "huisdier"`); `outcomes` still match the spoken answer.

```json
{ "type": "ask_open", "text": "Wat is je favoriete huisdier?", "context": "animals", "set_variable": "huisdier" }
```

---

#### `ask_yesno`

Asks a yes/no question. The detected intent (`"yes"`, `"no"`, `"dontknow"`) drives branching.

An intent from the NLU provider always wins. When there is none, as with local Whisper, NarDial looks at the text, with the synonyms for `InteractionConfig(language=...)`:

- A short answer (at most `keyword_max_words`, 3 by default) must contain a synonym, such as "sure" or "geen idee".
- A longer answer must start with a clear yes or no, such as "Yes, I would like that". Doubtful answers such as "Yes, but..." do not count.

The robot asks the question again when the answer is not clear. This also works when `keyword_shortcut` is off. To add synonyms, see [Keyword shortcut](#keyword-shortcut-for-short-answers).

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"ask_yesno"` |
| `text` | string | ✅ | The yes/no question to ask |
| `set_variable` | string | | Stores the answer in the user model |
| `outcomes` | object | | Maps `"yes"` / `"no"` / `"dontknow"` to outcome labels |
| `default_outcome` | string | | Outcome label used as fallback |
| `add_interest` | string | | Topic added to interest list when the user answers `"yes"` |
| `llm_followup` | string | | System prompt for an LLM-generated follow-up sentence. Can contain `%variable%` placeholders. See [LLM follow-ups](#llm-follow-ups) |
| `llm_followup_fallback` | string or array of strings | | What the robot says when the LLM gives no follow-up sentence. See [When the LLM fails](#when-the-llm-fails) |
| `timeout` | number | | Seconds to listen for an answer. Defaults to `InteractionConfig(listen_timeout=...)` (10 s) |
| `keyword_shortcut` | boolean | | Stop listening as soon as a short yes/no/don't know synonym is recognised. Overrides `InteractionConfig`; see [Keyword shortcut](#keyword-shortcut-for-short-answers) |

```json
{
  "type": "ask_yesno",
  "text": "Do you like dogs?",
  "set_variable": "likes_dogs",
  "add_interest": "dogs",
  "outcomes": { "yes": "likes_dogs_yes" },
  "default_outcome": "likes_dogs_no"
}
```

---

#### `ask_options`

Presents a multiple-choice question. The selected option drives branching and can be stored as a variable. Capitals do not matter when the answer is compared with the options.

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"ask_options"` |
| `text` | string | ✅ | The question to ask |
| `options` | array of strings | ✅ | The choices presented to the user |
| `set_variable` | string | | Stores the selected option in the user model, exactly as it is written in `options` |
| `outcomes` | object | | Maps option values to outcome labels |
| `default_outcome` | string | | Outcome label when nothing matches |
| `add_interest_from_variable` | string | | After storing, adds the named variable's value as a topic of interest |
| `llm_followup` | string | | System prompt for an LLM-generated follow-up sentence. Can contain `%variable%` placeholders. See [LLM follow-ups](#llm-follow-ups) |
| `llm_followup_fallback` | string or array of strings | | What the robot says when the LLM gives no follow-up sentence. See [When the LLM fails](#when-the-llm-fails) |
| `timeout` | number | | Seconds to listen for an answer. Defaults to `InteractionConfig(listen_timeout=...)` (10 s) |
| `keyword_shortcut` | boolean | | Stop listening as soon as a short answer naming one of the options is recognised. Overrides `InteractionConfig`; see [Keyword shortcut](#keyword-shortcut-for-short-answers) |

```json
{
  "type": "ask_options",
  "text": "Which activity do you prefer — reading, walking, or cooking?",
  "options": ["reading", "walking", "cooking"],
  "set_variable": "preferred_activity",
  "outcomes": {
    "reading": "chose_reading",
    "walking": "chose_walking",
    "cooking": "chose_cooking"
  },
  "default_outcome": "chose_other"
}
```

---

#### LLM follow-ups

With `llm_followup`, the robot reacts to the answer of an `ask_open`, `ask_yesno` or `ask_options` move with a sentence from the LLM.

```json
{
  "type": "ask_open",
  "text": "What do you like to read about?",
  "set_variable": "interest",
  "llm_followup": "You are a friendly robot. React in one short sentence, and name something fun about %interest%."
}
```

The LLM gets:

- **Your prompt**, with the variables filled in. The variable of the question itself (`set_variable`) works too, if an answer was stored.
- **The conversation of this session**. What the robot said is sent as `assistant`. What the participant said, typed or chose on the screen is sent as `user`. Other events, such as animations and waits, are not sent.
- **The last answer**, as the words that were heard. For "yeah sure" on an `ask_yesno`, the LLM gets "yeah sure" and not `yes`. To give it the recognised answer too, store it with `set_variable` and use it in the prompt.

When nothing was heard, the LLM gets "(The user did not say anything.)" as the answer.

---

#### `ask_llm`

Starts a multi-turn LLM-driven exchange *within* an otherwise scripted dialog. Useful for a single free-form segment inside a structured conversation.

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"ask_llm"` |
| `prompt` | string | ✅ | System prompt for the LLM |
| `max_turns` | integer | | Maximum turns (default: 5) |
| `set_variable` | string | | Stores the user's last reply in the user model |
| `quit_phrases` | array of strings | | User phrases that end the exchange early |
| `quit_signal` | string | | Token the LLM emits to signal it wants to stop |
| `llm_opening_fallback` | string or array of strings | | What the robot says when the LLM gives no opening. See [When the LLM fails](#when-the-llm-fails) |
| `llm_turn_fallback` | string or array of strings | | What the robot says when the LLM gives no answer later in the conversation |
| `llm_failure_text` | string or array of strings | | What the robot says when the conversation ends because the LLM keeps failing |

```json
{
  "type": "ask_llm",
  "prompt": "Ask one follow-up question to help the user commit to their plan for today. Keep it short and friendly.",
  "max_turns": 1,
  "set_variable": "plan_commitment"
}
```

---

#### `branch`

Selects and executes a list of sub-moves based on the current outcome or the value of a user model variable.

| Field       | Type | Required | Description                                                                                                                                                                                        |
|-------------|---|---|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `type`      | string | ✅ | `"branch"`                                                                                                                                                                                         |
| `on`        | string | ✅ | `"outcome"` to branch on the last question's result, `"variables"` to branch based on whether to variabels in the user model have the same value, or a variable name to branch on its stored value |
| `cases`     | object | ✅ | Maps condition values to arrays of sub-moves                                                                                                                                                       |
| `variables` | list | | In case of branching on `"variables"`, a list of the variables that need to be compared | 

```json
{
  "type": "branch",
  "on": "outcome",
  "cases": {
    "chose_reading": [
      { "type": "say", "text": "Reading is a wonderful way to relax." }
    ],
    "chose_walking": [
      { "type": "say", "text": "A walk sounds refreshing!" }
    ]
  }
}
```

Branching on a stored variable (e.g. to react to an answer from an earlier dialog):

```json
{
  "type": "branch",
  "on": "energy_level",
  "cases": {
    "high": [{ "type": "say", "text": "Start with a longer session." }],
    "low":  [{ "type": "say", "text": "Begin with just 10 calm minutes." }]
  }
}
```

Branching on comparison of two stored variables (e.g. to check whether a given answer is correct). Chooses branch "true" if the values of the variables are the same, branch "false" if not.

```json
{
  "type": "branch",
  "on": "variables",
  "variables": ["given_answer", "correct_answer"],
  "cases": {
    "true": [{ "type":  "say", "text":  "That's correct!"}],
    "false": [{ "type":  "say", "text":  "That's incorrect. Let's try again."}]
  }
}
```

---

#### `play`

Plays an audio file through the device's speakers.

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"play"` |
| `audio` | string | ✅ | Path to the audio file (`.wav` or `.mp3`) |

```json
{ "type": "play", "audio": "audio/chime.wav" }
```

---

#### `motion_sequence`

Plays a predefined motion sequence on the robot (Pepper / NAO).

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"motion_sequence"` |
| `motion_sequence` | string | ✅ | Path or name of the motion sequence file |

```json
{ "type": "motion_sequence", "motion_sequence": "motions/Stand/Emotions/Positive/Happy_1" }
```

---

#### `animation`

Triggers a named animation behavior on the robot.

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"animation"` |
| `animation_name` | string | ✅ | Name of the animation to play |

```json
{ "type": "animation", "animation_name": "animations/Stand/Gestures/Enthusiastic_4" }
```

---

#### `timed_wait`

Pause execution for a fixed duration before proceeding to the next move. Useful to add natural pauses or give the user time to look at the screen.

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"timed_wait"` |
| `duration_seconds` | number | ✅ | Seconds to wait. (Alias: `duration` is also accepted.) |

```json
{ "type": "timed_wait", "duration_seconds": 2.5 }
```

---

#### `wait_for_web_input`

Suspend dialog execution until a matching web input event arrives or until a timeout elapses. The web UI can present buttons or a short input and emit `web_input` events which this move listens for.

| Field | Type | Required | Description                                                                     |
|---|---|---|---------------------------------------------------------------------------------|
| `type` | string | ✅ | `"wait_for_web_input"`                                                          |
| `prompt` | string | | Hint text shown in the web UI (not spoken)                                      |
| `options` | array of strings | | Accepted `value` strings from the web event (if omitted, any value is accepted) |
| `timeout` | number | | Seconds to wait before falling back (omit for indefinite wait)                  |
| `outcomes` | object | | Maps option value → outcome label for branching                                 |
| `default_outcome` | string | | Outcome used on timeout or when no event matches                                |
| `set_variable` | string | | Stores the user's choice in the user model                                      |

```json
{
  "type": "wait_for_web_input",
  "prompt": "Choose a sticker to show",
  "options": ["smile","thumbs","surprised"],
  "timeout": 15,
  "outcomes": {"smile": "picked_smile"},
  "default_outcome": "no_choice",
  "set_variable": "sticker"
}
```

---

#### `show_image`

Display an image on the connected screen (browser / tablet). Accepts a full URL, or `assets/<path>` for a file in your project's assets folder.

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"show_image"` |
| `src` | string | ✅ | Path or URL to the image (aliases: `image`, `path`) |

```json
{ "type": "show_image", "src": "assets/images/robot_pet.png" }
```

Pass the assets folder when you create the webserver. In this example, the image is `my_project/assets/images/robot_pet.png`:

```python
from sic_framework.services.webserver.webserver_service import Webserver
from nardial.providers.screen.sic_adapter import SICScreenAdapter
from nardial.providers.screen.webserver import screen_webserver_conf

webserver = Webserver(conf=screen_webserver_conf(assets_root="my_project/assets", port=5000))
screen = SICScreenAdapter(webserver=webserver)
```

The webserver (`run-webserver`) serves the folder at `/assets/`, so it must run on a computer that has the folder, in an environment where `nardial` is installed. Everyone who can reach the webserver can open the files in it. Other `WebserverConf` options, such as `cors_allowed_origins`, can be passed to `screen_webserver_conf()` too.

---

#### `show_video`

Display a video on the screen. Accepts a video URL, or `assets/<path>` for a file in your project's assets folder (see `show_image`).

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"show_video"` |
| `src` | string | ✅ | Video file path or embeddable URL (aliases: `video`, `path`) |

```json
{ "type": "show_video", "src": "https://www.youtube.com/embed/VIDEO_ID" }
```

---

#### `show_iframe`

Embed an external web page inside an iframe on the screen. Use this for interactive web content served from a trusted origin.

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"show_iframe"` |
| `url` | string | ✅ | URL to embed (aliases: `src`, `iframe_url`) |

```json
{ "type": "show_iframe", "url": "https://example.com/mini-game" }
```

---

#### `show_html`

Render a raw HTML snippet directly into the display area. The frontend inserts this via innerHTML — treat content as trusted and avoid injecting untrusted user data.

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"show_html"` |
| `html` | string | ✅ | HTML snippet to render |

```json
{ "type": "show_html", "html": "<div class=\"card\">Hi there!</div>" }
```

---

#### `black_screen`

Clear the display (show a blank/black screen). No parameters — the next display move will restore content.

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | string | ✅ | `"black_screen"` |

```json
{ "type": "black_screen" }
```

---

#### `keyboard_input`

Display keyboard input on screen. Suspend dialog execution until keyboard input is given or until a timeout elapses.

| Field | Type | Required | Description                                                    |
|---|---|---|----------------------------------------------------------------|
| `type` | string | ✅ | `"keyboard_input"`                                             |
| `prompt` | string | | Hint text shown in the web UI (not spoken)                     |
| `timeout` | number | | Seconds to wait before falling back (omit for indefinite wait) |
| `outcomes` | object | | Maps option value → outcome label for branching                |
| `default_outcome` | string | | Outcome used on timeout or when no event matches               |
| `set_variable` | string | | Stores the user's choice in the user model                     |

```json
{
  "type": "keyboard_input",
  "prompt": "How old are you?",
  "timeout": 15,
  "default_outcome": "no_age_given",
  "set_variable": "age"
}
```

---

#### `go_to_dialog`

Move to a specified new minidialog.

| Field             | Type | Required | Description                                                    |
|-------------------|---|----------|----------------------------------------------------------------|
| `type`            | string | ✅        | `"go_to_dialog"`                                               |
| `dialog_id`       | string |✅          | ID of the dialog to go to                                      |

```json
{
  "type": "go_to_dialog",
  "dialog_id": "favorite_animal"
}
```

---

### Key JSON Attributes

| Attribute | Where used | Description |
|---|---|---|

---

## Demos / Creating a Session

All you need is a minimal Python script that wires up the device, loads the dialog JSON, and runs the session. You can follow the included demos to get started quickly.

Ready-to-run demos are included in the `examples/` directory:
* Demo 1 — General Conversation (`demo_general_conversation.py`): A simple four-step conversation using a mix of narrative and functional dialogs
* Demo 2 — Structured Conversation (`demo_structured_conversation.py`): A more complete example that demonstrates all dialog types and move types, including `ask_llm`, `play`, `motion_sequence`, and `animation`
* Demo 3 — Screen Display (`demo_screen_provider.py`): Shows the browser-based screen UI with transcripts, images, iframes, HTML snippets, buttons, and text input
* Demo 4 — Pepper Tablet (`demo_pepper_tablet.py`): Uses the same screen UI on Pepper's tablet through the SIC webserver
* Demo 5 — Agenda System (`demo_agenda_system.py`): Uses every agenda-item type (`narrative_slot`, `chitchat_slot`, `functional_slot`, `llm_dialog_ref`, plain dialog ids) so `SessionManager` picks the next dialog dynamically instead of following a fixed list — see the [Agenda System Guide](docs/AGENDA_SYSTEM_GUIDE.md) for a plain-language walkthrough
* Demo 6 — Custom Dialog Type (`demo_custom_dialog_type.py`): Writes a custom eligibility rule in Python and defines two new dialog types in JSON (see [Custom dialog types](#custom-dialog-types)): a chitchat that comes back every session, and one that only runs for participants who said they have a pet
* Demo 7 — Keyword Shortcut (`demo_keyword_shortcut.py`): Asks Dutch (or `--english`) yes/no and option questions and prints how fast each answer is accepted; run it with and without `--no-shortcut` to compare (see [Keyword shortcut for short answers](#keyword-shortcut-for-short-answers)); add `--vad` to also try [VAD end-of-speech detection](#end-of-speech-detection-vad), including on an open question
* Demo 8 — Periodic Insert (`demo_periodic_insert.py`): A one-minute riddle round with a short joke inserted every 20 seconds, using the slot's `"periodic"` option; a commented-out alternative inserts them across the whole agenda with `SessionManager(inserts=[...])` (see "Inserting a dialog periodically" in the [Agenda System Guide](docs/AGENDA_SYSTEM_GUIDE.md))

You can find additional demos in the [SIC demos repository](https://github.com/Social-AI-VU/sic-demos/tree/main/demos/nardial)

---

## Development

For an architecture-level explanation of how JSON dialogs become running conversations, see [Developer Flow](docs/DEVELOPER_README.md). If you're building an application and want to understand dynamic session agendas rather than runtime internals, see the [Agenda System Guide](docs/AGENDA_SYSTEM_GUIDE.md) instead.

Run tests from the repository root:

```bash
python -m pytest -q
```

GitHub runs the same tests for every pull request, with Python 3.12, 3.13 and 3.14.

## License

NarDial has the [Apache License 2.0](LICENSE). Versions up to and including 0.5.2 have the AGPL-3.0 license. See [NOTICE](NOTICE) for included work of others.
