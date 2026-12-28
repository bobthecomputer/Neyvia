# Neyvia's own tools

Neyvia is not a model. It runs the agents and models you connect, and gives all of them the same tools, the same rules for
using them and the same record of what happened. This page describes those tools: what a call goes through, and what the
search, page, video and NAS tools promise.

## What a call goes through

```text
search -> describe -> validate -> authorize -> call -> receipt
```

1. **Search.** There are more than a thousand tools, so an agent sees a few and finds the rest by a short description.
2. **Describe.** The exact inputs of a tool are loaded only when it is needed.
3. **Validate.** A call with a missing input, a wrong type or a value out of range is refused before anything runs, and the
   answer says which input was wrong.
4. **Authorize.** Your approvals and the limits of the chat apply to the tool that really runs, whichever way it was called.
5. **Call and receipt.** The result comes with a record: the tool, whether it worked, how long it took and what it made. A
   tool that failed stays failed. It is never reported as done.

Agents reach the tools through eleven names for what they want (look, find, change, run and so on), described in the
[README](../README.md). The code is `NativeToolRegistry` in `src/grant_agent/native_tools.py`.

## Searching the web

`web.search` asks several free search engines at once and merges their answers. No key is needed. With
`NEYVIA_SEARXNG_URL` it also asks your own SearXNG, and with `BRAVE_SEARCH_API_KEY` the Brave service. Each result keeps
which engine found it. A search that found nothing says so.

`web.fetch` reads one page. It takes only `http` and `https` addresses and returns readable text in parts, with a hash of
what it read.

## Looking at a page

- `preview.inspect` asks for a page and returns its text or its bytes. It does not run the page's scripts.
- `preview.screenshot` opens the page in a real browser, waits until it is ready and saves a picture. The answer has the
  picture's place, size and hash. It uses Playwright when that is installed, otherwise Chromium.

## Video

Not every model can watch a video. These tools turn one into pictures and times that a model can read.

- `video.inspect` uses FFprobe: length, size, frame rate, sound tracks and a hash of the file.
- `video.digest` uses FFmpeg: pictures at even steps and at scene changes, without blank and near-identical ones, one
  overview picture, the sound as a WAV file, and a list that ties each picture to its time.

A written transcript is added when [Whisper](https://github.com/openai/whisper) and its model are already on the computer.
Neyvia does not install them. Without them the digest is still complete, and the sound file can go to another program.

## Files and messages through a NAS

Two computers that see the same shared folder can exchange files and messages through it. There is nothing to install on
the NAS, and no password in a message.

- `nas.file.send` stores a file under its hash. The same file is not sent twice, an interrupted transfer goes on where it
  stopped, and the copy is checked before it counts.
- `nas.message.send` leaves a message, with files if you like. The other side sees it whole or not at all.
- `nas.message.receive` fetches the messages for one recipient, checks the files and can confirm them.
