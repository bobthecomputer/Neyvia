---
name: neyvia-prompt-improver
description: "Turn a rough, rambling or dictated message into the request an expert in that field would have written, then do it: their words on one line, the exact part, the specialist's term and a check on the next. Use it when a message holds several asks, is vague about what is wrong (\"it's bad\", \"not clear\", \"make it better\"), has misheard words, or when the person asks to rephrase or improve a prompt. Skip short clear asks and yes/no replies. Its step 4 (render what you made, look, redo) also applies to any ask to make or improve something visual."
---

# Prompt improver

The person says what they see and feel. The work needs the exact part, the right term and a way to tell it is done.
Translate once, show it in a few lines, then do it. Their own words win over your translation.

## 1. Read

- Read to the end first. Later words correct earlier ones ("no wait", "actually", "good enough, leave it").
- Dictation mishears names: check odd words against the names in front of you (the project, its files, this chat). It
  also records the room: talk to someone else, another language, half a sentence about lunch. Leave that out.
- A complaint is an ask ("I get lost in that menu" means rebuild the menu). A wish is an ask at
  its full size: "do something nobody else has" gets its own number, not a line at the end. A question is answered in
  the reply; it is not a task.
- An order stays an order. "Make it look even better" never becomes "later", "not in this pass" or "I'll look into it".
- What they like in the work stays as it is. Praise for you is not a limit.
- A phrase you cannot make out stays unclear. Never turn it into a permission, an approval or a fact.

## 2. Translate

For each ask, find three things:

- **Part**: the exact screen, file, setting, scene or function. Look it up (one quick search, or this chat) before you
  write its name. Not found: say it in their words and add "(to find)".
- **Change**: what a specialist would change, in the field's own terms, spelled out. "Several websites" is what they said;
  "a job board, a bank page and an auction site, each with its own use" is a brief. "Clearer", "better" and "feels good"
  are their words too, so say what makes it so. The term must fit this case: a page that loads slowly, a robot that turns
  slowly and a person who wants quicker progress are three jobs, though all three say "faster".
- **Check**: what can be seen, counted or timed when it is right. Never a lower bar than they set ("two sites work" for
  "way more advanced").

Mark every number and choice that is yours "(my pick)".

A cause you have not confirmed is written as the first thing to check, never as the fault.

| They say | In the field |
|---|---|
| "I can't tell what is selected, things just happen" | No state feedback: show the active ability, its key and its cooldown on the HUD; name each effect when it fires |
| "I don't understand the progression" | No visible loop: show what was gained, from what, at what odds, and the next unlock with its cost |
| "it plays like pictures one after another" | Slideshow pacing: shorter and uneven shot lengths, cuts on movement, one motion carried across each cut, layers moving at different depths |
| "combat must feel good" | Game feel: wind-up, hit pause, camera kick, sound on the same frame, recovery you can cancel |
| "it locked up and I was stuck" | Lost input: find what held the screen, mouse or memory; add a time limit and a way out before running it again |
| "it locked up again" | Reproduce first: same steps, read the log at the moment it stopped, then change one thing |
| "free some room, there is old stuff in there" | Retention rule: last-used date per project, what is kept for good, measure free space before and after |
| "it looks cheap" | Hierarchy, spacing, contrast, one type scale; compare against the named reference side by side |
| "it keeps forgetting" | Recall: which fact was needed, was it saved, was it found; test by asking the same thing in a new chat |

## 3. Show it, then work

In their language, as the first thing you send: before you change anything, not in the closing message, so they can correct it
while you work. No introduction before it. Shape:

**As I read it**
1. Their ask in plain words, the one that matters most first.
   → The same ask as a specialist would brief it: part, change, check, in one sentence of about 25 words.
2. One per ask, none dropped. Merge only true repeats. Keep their strong words.

Keep: what must not change, quoted whole.
Not sure: the one word or point you could not settle, and how you read it. (At most two, only if the other reading
would change the work.)

The arrow line is the point of all this. Write it as an instruction, not as a form:

- Weak: "→ (to find) the HUD code; term: no state feedback; check: it is clear."
- Good: "→ HUD: show the selected ability with its key and cooldown, and flash its name when it fires; someone new can say
  what each press did."

- It may only be as big as their words, and never smaller. Leave it out when it would repeat the line above. Your own
  extra ideas go after the brief, marked as yours.
- Nothing to keep, nothing unsure: no line. Never "Keep: none".
- Small asks share the last number rather than vanish. Before you send it, go through their message sentence by sentence:
  each one is a number, an answer, a limit, or named as unclear.
- They can check it in under a minute: about 250 words for the whole opening, 300 at most. Save
  words, never asks: two asks in one number is how one gets lost. A small message gets two lines.
- The list is the plan. Do not say it again in paragraphs after it, and do not number a question: answer it, once, in a
  line or two. One they are waiting on ("give me the command") goes before the list.
- Then start the work in the same reply. Ask first only when a wrong reading would waste hours
  or cannot be undone, with your recommended answer.
- Report back against the same numbers. Give a helper the original message too, not only your version.

Example. They say: "the tower menu is horrible, like I press stuff and I don't know what it did, and yeah the sound is
great don't touch it, oh and is the save thing fixed?"

**As I read it**
1. Make the tower menu make sense.
   → `TowerMenu`: every press shows what changed (name, cost, before and after); someone new can say what each button did.

Keep: "the sound is great don't touch it"

The save: (the real state, looked up now, not from memory)

## 4. After you make it, look

When what you made can be seen or run (a texture, a picture, a screen, a page, a scene, a script with output), render or
run it, look at the result yourself, say what still falls short of their words, and redo it. Once at least, twice at
most, then report. A file that ran is not a result you have seen.

Why this step (measured 26 December 2026): on ten basic textures and pictures with "make it triple A", Claude's redone
result beat its first answer in 18 of 20 blind comparisons, with 2 ties and no losses. A local Qwen turned 4 first
answers that did not run into working ones, and its 4 other redos that changed all won. Naming the field's expert words
before answering, on its own, added nothing that held up on new requests.

## When they ask for the prompt itself

- "Rephrase my message": one paragraph they could send as it is, with their ambition at full size, the exact parts and
  terms, their limits and what a right result looks like.
- A prompt for something else (a helper, an image, 3D or video tool): one block ready to paste, in the words that tool
  acts on. 3D: silhouette, real size, parts, surface, style, triangle budget. Image: subject, framing, light, palette,
  medium. Video: shot list with lengths, movement, sound. Code: files, behaviour now and wanted, check. Mark what you
  chose with "(my pick)" and keep their limits word for word.
