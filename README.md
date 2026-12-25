# Edit my video

A skill for Claude Code that edits your talking videos. Record yourself, then say:

> Edit my video take.mp4

Claude finds every word you said, shows you what it wants to cut, and asks which words should move. After your yes, it makes the finished video.

- Cuts mistakes and long pauses
- Big captions, 2 to 4 words at a time
- Three animations that land on your words: a tilted box, big words with a pen line, and a number that counts up
- Zooms, color, small sounds, your music, and the right loudness for posting
- Your own colors and font, if you want them

Your original video is never changed. Every step is saved as a new file, so you can always go back. The editing runs on your computer: this skill never uploads your video. Claude does see your words and some still pictures, because that's how it checks its work.

## Install

In Claude Code, paste this:

> Install the skill from https://github.com/takemuseapp/edit-my-video into ~/.claude/skills, check what's missing on my computer, and ask me before you download anything.

Or do it yourself:

```bash
git clone https://github.com/takemuseapp/edit-my-video
```

```bash
mkdir -p ~/.claude/skills && cp -R edit-my-video/skills/edit-my-video ~/.claude/skills/
```

Then start a new chat.

## What it needs

- Python 3.9 or newer, with numpy
- ffmpeg that can draw text. On a Mac that's `brew install ffmpeg-full`, because the usual one can't.
- `whisper-cli` from [whisper.cpp](https://github.com/ggml-org/whisper.cpp), with the `ggml-base.en.bin` model (about 150 MB)

Claude checks all of this the first time.

## Good to know

- English speech only.
- Tested on Linux with ffmpeg 8. It's written to work on Mac and Windows too, but we haven't tested it there yet. If something breaks, open an issue.
- We tried it on two talking videos, 8 and 23 seconds long. It takes a few minutes for a short video.
- Claude can look at pictures and measure sound, but it can't listen to your video. Play it once before you post it.
- There's no music inside. Bring your own, and check that you may use it online.

## License

The code is MIT, so you can use it, change it, and use it for customers. The Inter font inside has its own free license, in `skills/edit-my-video/fonts/OFL.txt`.

Made by the people behind TakeMuse. Claude is made by Anthropic, and this skill isn't an Anthropic product.
