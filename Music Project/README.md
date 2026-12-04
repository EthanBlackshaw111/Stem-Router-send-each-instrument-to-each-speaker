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




I made this app just as a little experiment,
I thought about how Midi files work and imagined if in certain setups could specific speakers perform a specific instruments task, so this program splices the audio tracks using AI and enables specific speakers to only play one instrument! It works as expected and as imagined.
This could be useful for audiophiles or large events where specific instruments can be routed to specific speakers to emphasize their role in songs.



 Claude was used to make it.