# 4: Speak and listen

Until now, you typed your answers and read what Nova said. In this part you talk with Nova. First on your computer, and then on a
robot. You do not change one sentence of your story.

**What you need**

- The project of [part 3](3_how_much_do_you_script.md). The project of [part 2](2_a_robot_that_remembers.md) also works. Then
  you have no `llm_provider` in `story.py`.
- The tutorial [Listen and Speak](https://social-ai-vu.github.io/social-interaction-cloud/tutorials/listen_and_speak.html)
  of SIC. You need its packages, the model of Whisper, and the key in `conf/google/google-key.json`.
- A microphone and speakers.
- For step 4: a NAO or a Reachy Mini. You can try both without the robot.

## How it fits together

In `story.py`, `ConversationAgent` gets three parts, the **providers**:

| Part | What it does | Until now | In this part |
| --- | --- | --- | --- |
| `device` | The computer or the robot | `DesktopAdapter` | Also `NaoAdapter` or `ReachyMiniAdapter` |
| `nlu_provider` | Listens | You type | Whisper |
| `tts_provider` | Speaks | Prints the text | The voice of Google or of the NAO |

The story does not know which parts you use. So you can write it at your desk, and play it on a robot.

## Step 1: listen

In `story.py`, add these lines to the imports:

```python
from nardial.providers.nlu.whisper import LocalWhisperNLUProvider
from sic_framework.services.local_whisper_stt.local_whisper import LocalWhisperConf
```

Add these lines above `agent =`:

```python
device = DesktopAdapter(Desktop())
ears = LocalWhisperNLUProvider(
    conf=LocalWhisperConf(language="en", model_size="base"),
    mic=device.get_mic(),
    phrase_time_limit=15,
)
```

Then change two lines in `ConversationAgent`:

```python
    device=device,
    nlu_provider=ears,  # you say your answers
```

Start Redis, and `run-llm` if you use a language model. Open one more terminal, activate the environment, and start the service
that listens:

```bash
run-local-whisper
```

Run `python story.py` with a new number. You still type the participant number. After that, Nova prints its questions, and you
say your answers.

**What you should see:** the story goes on after each answer. If you still have the line with `setLevel(logging.INFO)` of part 2,
you also see what NarDial understood:

```text
[INFO] User answered: swim
```

**Answer with a few words**, such as "I think you should swim". One short word, such as "jump", is sometimes too short to be
noticed. Nova then asks the question again.

## Step 2: speak

Add these lines to the imports:

```python
from nardial.providers.tts.google import GoogleTTSConf, GoogleTTSProvider
from sic_framework.devices.common_desktop.desktop_speakers import SpeakersConf
```

Replace the line `device = DesktopAdapter(Desktop())` by these lines:

```python
# The voices of Google that we use have 24000 sound samples per second
device = DesktopAdapter(Desktop(speakers_conf=SpeakersConf(sample_rate=24000)))
voice = GoogleTTSProvider(
    conf=GoogleTTSConf(google_tts_voice_name="en-US-Standard-C"),
    device=device,
    keyfile_path=str(FOLDER / "conf" / "google" / "google-key.json"),
)
```

Change the line with `tts_provider` in `ConversationAgent`:

```python
    tts_provider=voice,
```

Open one more terminal, activate the environment, and start the service that speaks:

```bash
run-google-tts
```

Run `python story.py` with a new number.

**What you should hear:** Nova tells the story, and you answer. Nova waits until it is silent before it listens, so it does not
hear itself.

NarDial saves the sound of each sentence in the folder `tts_cache`. The next time, it does not have to ask Google again. Git
ignores this folder.

## Step 3: write for the ear

Play the whole story, and listen to it as if it is new. Talking is different from typing:

- **Short sentences.** A listener cannot read a sentence again.
- **Say the options in the question.** "Should I jump or swim?" works. "Which sport should I do?" does not.
- **Choose options that sound different.** Whisper can confuse words that sound the same.
- **Use longer words as options**, or ask for a sentence. People often answer with one word, and Whisper can miss a short one.
- **Expect wrong words.** Whisper makes mistakes, so an unclear answer happens more often now. That is why each `branch` needs
  a case for it, and each chapter a default version.
- **Do not ask too much.** The listener waits a moment after each answer, because Whisper needs time.

Typing stays useful while you write. Use the old lines for `nlu_provider` and `tts_provider` again, and you can test a new
chapter in seconds.

## Step 4: play it on a robot

Choose your robot. You only change the device, and for the NAO also the voice.

### NAO

The NAO has its own voice, so you do not need Google here. First use `NaoStub`, the stand-in of
[the NAO tutorial](https://social-ai-vu.github.io/social-interaction-cloud/tutorials/nao.html). It uses the microphone of your
computer, and prints what the robot would do. Add these lines to the imports:

```python
from nardial.providers.device.nao import NaoAdapter
from nardial.providers.tts.naoqi import NaoqiTTSProvider
from sic_framework.devices.common_naoqi.naoqi_autonomous import NaoRestRequest
from sic_framework.devices.common_naoqi.naoqi_motion import NaoPostureRequest
from sic_framework.devices.nao_stub import NaoStub
```

Replace the lines of `device` and `voice` by these:

```python
robot = NaoStub()
device = NaoAdapter(robot)
voice = NaoqiTTSProvider(device=device, language="English")
```

NarDial lets a NAO move its arms while it speaks. So it must stand first, and sit down at the end. Replace the last line,
`session.run()`, by these lines:

```python
robot.motion.request(NaoPostureRequest("Stand", 0.5))
try:
    session.run()
finally:
    robot.autonomous.request(NaoRestRequest())
```

Change `logging.WARNING` to `logging.INFO` in the line with `int_config`. Without this, you do not see what the stand-in does.
Then run the story.

**What you should see:** between many other messages, you see what the robot would say and do:

```text
NaoStub.motion: NaoPostureRequest
NaoStub.motion: NaoqiAnimationRequest
NaoStub.tts: Would say 'Hi! I am Nova. I am training for the Robot Olympics.'
```

Now use the real robot. Do step 3 of the NAO tutorial first, so that the robot can reach your computer, and prepare the robot as
in step 4 there. Then change two lines, with the IP address of your robot:

```python
from sic_framework.devices import Nao
```

```python
robot = Nao(ip="192.168.0.10")
```

The first line replaces the import of `NaoStub`. Start each service with your new password, for example
`run-local-whisper --env-file conf/.env`. Change `logging.INFO` in `int_config` back to `logging.WARNING`.

**What you should see:** the NAO stands up and tells the story. Its eyes are green when it listens. At the end it sits down. Stay
close to the robot, so that you can catch it.

### Reachy Mini

The Reachy Mini has no voice of its own, so you keep the voice of Google. Do
[the Reachy Mini tutorial](https://social-ai-vu.github.io/social-interaction-cloud/tutorials/reachy_mini.html) first. Add these
lines to the imports:

```python
from nardial.providers.device.reachy_mini import ReachyMiniAdapter
from sic_framework.devices.reachy_mini import ReachyMiniDevice
```

Replace the line that starts with `device =` by this one:

```python
device = ReachyMiniAdapter(ReachyMiniDevice(mode="sim"))
```

Run the story. This is the simulation, which uses the microphone and speakers of your computer. The start can take up to two
minutes. For the real robot, change `mode`, as in the Reachy Mini tutorial.

**What you should see:** the robot wakes up, tells the story, and moves its head while it speaks.

## Before you use this with other people

- **Voices stay on your computer.** Whisper runs there, and NarDial saves the text and not the sound.
- **Google gets everything that Nova says.** With a sentence such as "You told me that you like space", it also gets what your
  listener said. The voice of the NAO does not use the internet.
- **Practice first.** Play the whole story a few times in the room that you will use. Noise and other voices make Whisper worse.

## Save your work on GitHub

```bash
git add story.py
git status
git commit -m "Speak and listen"
git push
```

`google-key.json`, `conf/.env`, `participants` and `tts_cache` must not be in the list of `git status`. Do not add
`conf/redis/redis.conf` if you changed the password.

## Try it yourself

- Choose another voice from
  [the voices of Google](https://cloud.google.com/text-to-speech/docs/voices), or let Nova speak slower with
  `speaking_rate=0.9` in `GoogleTTSConf`.
- Try `model_size="small"`. Whisper then understands you better, but it is slower.
- Translate the story to Dutch. Change `language` of Whisper to `"nl"`, and choose a Dutch voice. Add `language="nl"` to
  `InteractionConfig` too.
- Let the NAO play a movement in the story, with an [`animation`](../../README.md#animation) move.

## If it does not work

- `Could not connect to LocalWhisperComponent`: start `run-local-whisper` in its own terminal, and wait until it runs.
- `Google TTS did not start`: read the reason after it. Check that `run-google-tts` runs, and check your key.
- Nova asks each question twice, and then does something for an unclear answer: it does not hear you. Check which microphone your
  computer uses. Wait until Nova is silent before you speak, and answer with a few words.
- Nova understands another word: come closer to the microphone, or try `model_size="small"`.
- Nova speaks Dutch: check `google_tts_voice_name`. Without it, NarDial uses a Dutch voice.
- The NAO does not move in the story, but it does speak: check that it stands.
- For errors about the robot, see the end of its tutorial.

## What to do next

- You now have a complete conversation: a story, a memory, a language model and a voice. Write your own.
- [Defining Dialogs in JSON](../../README.md#defining-dialogs-in-json) has all moves, also for movements, sounds and screens.
- [Providers](../../README.md#providers--initialization) lists other voices and devices, such as ElevenLabs and Pepper.
