# Tutorial: tell a story with NarDial

In this tutorial you write a conversation for a robot. It tells a story, listens to what people decide, and remembers what
they like.

NarDial is short for *Narrative Dialogs*. It is made for three kinds of conversations:

- **An interactive story in one session.** The listener decides what happens.
- **A social conversation over several sessions.** The robot refers to what you told it before.
- **Several storylines that develop over the sessions**, with small talk in between.

## The idea

You do not write one long script. You write **minidialogs**: small parts of a conversation, like the paragraphs of a text.
There are three main types:

| Type | What it is for | In our story |
| --- | --- | --- |
| `narrative` | A chapter of a storyline. The chapters have a fixed order | Nova trains for the Robot Olympics |
| `chitchat` | Small talk about a topic | Animals, space and music |
| `functional` | A part with a practical job | A greeting or a goodbye |

A list, the **agenda**, tells NarDial what comes next. You choose how much you decide yourself:

- **You decide everything.** You write every sentence, and what happens after each answer.
- **You leave room.** You write the minidialogs, and NarDial picks one that fits what it knows about the listener.
- **A language model decides.** You describe the robot and the topic, and the model makes the sentences.

You can mix these in one conversation. The main story is then yours, and there is still room for the listener.

## The parts

1. [An interactive story](1_interactive_story.md): write a story with a decision, and let NarDial choose the small talk.
2. [A robot that remembers](2_a_robot_that_remembers.md): make two sessions, in which Nova refers to what the listener said and
   decided before.
3. [How much do you script?](3_how_much_do_you_script.md): tell the same scene with your own sentences, with a language model,
   and with a mix.
4. [Speak and listen](4_speak_and_listen.md): talk with Nova in place of typing, on your computer or on a robot.

## Background

These ideas come from studies with children and robots:

- [Memory-based personalization for fostering a long-term child-robot relationship](https://doi.org/10.1109/HRI53351.2022.9889446)
  (2022). Children stayed interested in a robot that remembered their interests and their decisions in the story.
- [Back to School: sustaining recurring child-robot educational interactions after a long break](https://doi.org/10.1145/3610977.3635001)
  (2024). A robot that told
  what it remembered gave children the feeling that it knew them, also after nine months.
- [The Robot Bookworm: fostering children's reading motivation through personalized book discussions](https://doi.org/10.1145/3757279.3785618)
  (2026). A conversation that is partly written by people and partly by a language model.
