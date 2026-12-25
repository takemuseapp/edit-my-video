---
name: edit-my-video
description: >-
  Edits a video of the user talking to the camera, from raw recording to ready to post: finds the time of every word, cuts mistakes and long pauses, adds big captions, animates the words the user picks (tilted box, big words with a hand-drawn line, a number that counts up), in the user's own colors and font if they want, zooms, colour, quiet music, small sounds and the right loudness, then checks the result. Works with any words and any length. Use it when the user says "edit my video", "edit this take", "cut my video", "add captions to my video", "make this ready to post" or names a recording of themself, even if they ask for only one of these steps. English speech only. Not for screen recordings without speech, and not for making a video from nothing.
---

# Edit my video

Two rules above all:

- **Never change the original.** The tool only reads it, and checks at every step that it is still the same.
- **Every step is a new video**, next to the original: `NAME-1-clean.mp4` … `NAME-7-final.mp4`. If a name is taken, the tool adds `-v2`. Never overwrite or delete an earlier one, so the user can always go back.

The tool is `scripts/edit.py` in this skill's folder, called `$E` below. Put its working files in an empty temporary folder, called `$W`, one for each video. It takes a few minutes for a short video, so run long commands with a long timeout.

## 0. First time on this computer

```bash
python3 $E tools
```

Three lines with `ok` mean it's ready. If it stops, tell the user in plain words what is missing, and ask before you install or download anything:

- **ffmpeg that can draw text.** Mac: `brew install ffmpeg-full` (the usual `ffmpeg` from Homebrew can't draw text; the tool finds the full one by itself). Linux: the normal `ffmpeg` package. Windows: a full build of ffmpeg.
- **whisper-cli**, from whisper.cpp, which listens on this computer. Mac: `brew install whisper-cpp`. Others: a release from github.com/ggml-org/whisper.cpp.
- **The English speech model**, `ggml-base.en.bin`, from huggingface.co/ggerganov/whisper.cpp, about 150 MB. It goes in `~/.cache/whisper.cpp/`.
- **numpy**: `python3 -m pip install numpy`. If Python says it is managed by something else, make a virtual environment and use its `python3` for every command here.

If something is in an unusual place, set `FFMPEG`, `WHISPER_CLI` or `WHISPER_MODEL` to its full path.

## 1. Find the words

```bash
python3 $E words "VIDEO" $W
```

This prints every word with its number and time, and marks with ⚠ what it is not sure of. Words that sound wrong in the sentence are also unsure, even without a mark. The tool cannot hear "um" well: it lists sounds without a word separately.

Correct clear mistakes in `text` in `$W/words.json` (names, spelling, sentence ends). Leave `heard` as it is. Full stops matter: captions never go past one. Where a number should be read as words, write it as words.

## 2. Plan the cuts

Write `$W/plan.json` with only the takes for now. A take is the first and last word number to keep. If the user started over, keep the last complete try. Then print the cuts:

```json
{"takes": [[15, 58]], "max_pause": 0.5}
```
```bash
python3 $E cuts $W/plan.json
```

If it warns that a pause has sound in it, find out what it is before cutting: an "um" can go, a word cannot. To keep it, make the `end` of the word before it later in `words.json`.

## 3. Ask the user, then wait

Show, in one message:

1. The text that stays, with ⚠ on unsure words, and a question about any that change the meaning, like an amount or a name.
2. The list of cuts: from, to, what goes, and the old and new length.
3. **Which words to animate.** Always ask, and never choose for the user, because the words that mattered in the last video mean nothing in this one. Suggest two or three from this text, with the kind that fits:
   - **box**: dark words on a tilted yellow box that slides open. For who or what it's about. One or two words look best.
   - **big**: large words with a yellow line drawn under them. For the surprise.
   - **count**: a number that counts up from zero and lands as the user finishes saying it.

   Also ask how long each stays, if it isn't clear: normally until the end of the phrase. Only one can be on screen at a time, so if two are in the same phrase, tell the user the first goes away when the second starts.
4. Which music, if there is a music file next to the video or the user named one. No music file, no music: don't look for one.

Don't build anything until the user answers. If the user already answered some of this in the request, don't ask that part again.

## 4. Find the free space

```bash
python3 $E look $W/plan.json
```

Look at every picture it makes. The lines are parts of the height (0.70 is 70% down). Find the lowest point of the neck or collar in the whole video: text starts a little below that, never on the face or neck. Add 0.02 when the user leans in, because the zoom makes the head bigger. Aim to end at about 0.90, because apps put names and buttons at the bottom.

## 5. Finish the plan

Everything is in word numbers, so the times are always right:

```json
{
  "takes": [[15, 58]],
  "max_pause": 0.5,
  "zone": [0.70, 0.92],
  "face_x": 0.5,
  "music": "music.mp3",
  "animations": [
    {"type": "box", "words": [21, 22], "until": 30, "zone": [0.64, 0.91]},
    {"type": "big", "words": [36, 37], "above": [34, 35], "until": 43},
    {"type": "count", "words": [48, 48], "value": 250, "suffix": " kg", "above": [47, 47], "until": 52}
  ]
}
```

- `zone`: top and bottom of the free space. An animation can have its own, where the head is higher or it needs more room.
- `face_x`: middle of the face, from left (0) to right (1). `music`: a path, or a name next to the video.
- Colors and letters: white, black and yellow with the Inter font, unless the user has their own. Then add `"style": {"text": "#FFFFFF", "edge": "#000000", "accent": "#FFD60A", "on_accent": "#000000", "font": "/path/MyFont.ttf"}`, with only what changes. `text` is the captions, `edge` the line around them, `accent` the box, the pen line and the number, `on_accent` the words in the box. Look for a style guide if the user names one. The font is a .ttf or .otf file, not .woff.
- `"name": "shop"` puts that word in the file names, for a second version of the same video.
- `above`: words just before, shown small above. `until`: the last word it stays for. Words said while it stays appear under it by themselves.
- If a word is left alone just before an animation, put it in `above`.
- A wide video has less height: use one-line captions, or a taller zone for the animations. The tool says how much it needs.
- `count`: `value` is a plain number, with `prefix` ("$", "£") or `suffix` ("%", " kg", " orders"). If the user says the unit ("320 pounds"), include that word in `words`, or it shows twice.
- Everything else becomes captions of 2 to 4 words. If one breaks badly, set all of them yourself with `"captions": [[15, 17], [18, 20], …]`, without the animated words.
- If the user doesn't want something: `"zoom": false`, `"zoom_end": false`, `"color": false`, `"sounds": false`, no `music`. Others: `zoom_amount` (0.10), `music_below` (17, higher is quieter), `tilt` (4).

## 6. Build

```bash
python3 $E build $W/plan.json clean captions animations zoom color sound final
```

Read the list of text it prints: each caption should make sense alone. A `NOTE` says an animation ends earlier than planned: tell the user. If the user asked for only some steps, build only up to there. Each step includes the ones before it.

## 7. Check, fix, check again

```bash
python3 $E check $W/plan.json "NAME-7-final.mp4"
```

No line may say `WRONG`. `LOOK` means a second listen heard other words: decide whether the caption or the listener is wrong. If the caption is right, that is fine. If a word is missing altogether, a cut probably took it: compare the cut list with the sound before going on. Then look at every picture it made, for text on the face or neck, words that run together, wrong words, and skin that looks orange. If something is wrong, change the plan, build from that step up to `final` again (so the steps between match), and check the new file. Don't say it is done before this passes.

## 8. Tell the user

Short, in plain words: which file to post, what the length was and is, the measured loudness and peak, and what you found and fixed. Say what is still unsure. Say that you checked pictures and measured the sound but cannot watch or hear it, so the user should play it once on a phone. If there is music, remind the user to check they may use it online. Send the final video, not all seven.

For a change afterwards ("make the box bigger"), change the plan, build from that step up to `final` again, check, and keep the old ones. Posting is the user's job: never upload it anywhere.
