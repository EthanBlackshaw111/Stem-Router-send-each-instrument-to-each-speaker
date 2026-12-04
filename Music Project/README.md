# Stem Router

Split a song into instruments, then choose which of your speakers plays each one.

## Install (Windows)
    pip install -r requirements.txt
    python stem_router.py
(Install ffmpeg too if you want to open MP3s: `winget install ffmpeg`.)

## Use
1. Open song... (Demucs splits it; first run downloads the model and takes a few minutes)
   or Open stems folder... (WAV/FLAC files, same sample rate).
2. Set how many speakers you have, name them, choose output device + channel + Left/Right/Mono source.
3. Tick the matrix: which instruments go to which speakers.
4. Play. Routing, levels and volumes change live. Save setup keeps your layout.

## Getting speakers to line up
- Best: one multichannel device (an audio interface, or a virtual mixer such as Voicemeeter)
  so every speaker is a channel on the same clock.
- Separate devices (USB DAC + Bluetooth + onboard) work but drift slightly over a long
  track and have different latencies. Use the Delay column to compensate, and press
  Stop/Play to re-align.

## Why

I was thinking about how MIDI files work, where every instrument has its own
track, and wondered what it would be like if each speaker in a room played
just one instrument. Stem Router does this: it splits a song into instruments
using AI, then lets you assign each one to specific speakers.

It could be useful for audiophiles, or for larger events where you want
instruments to come from particular places to emphasise their role in a song.

This is an experimental project. It was built with the help of Claude.
