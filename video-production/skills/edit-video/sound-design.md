# Sound design

Make shots that belong to one scene sound like one place. Use it when each shot brings its own ambience, so the edit sounds like several places stitched together (typical of AI-generated clips).

Matching gain is not enough: it makes clips equally loud, not the same place. The fix is layers: one room tone under the whole scene, each shot's own small sounds on top, and effects reused across shots to tie them together.

## 1. Measure first

You can't listen, so measure, and line every measurement up with the picture (the contact sheet).

- **Loudness per clip** (`loudnorm=print_format=summary`). A spread of 10 dB or more within one scene is the sign this file applies.
- **Steady or eventful** (`astats`). A noise floor close to the RMS level is a constant bed; a big gap means events.
- **Band energy over time.** Short slices (about 0.25 s) with energy in low (<200 Hz), mid (200 Hz–2 kHz) and high (>2 kHz) bands, plus a crest value to spot hits.
- **Spectrograms** (`showspectrumpic`, log scale). Horizontal bands are beds, vertical lines are hits, a bright wide column is a burst.

Write one line per clip (what is bed, what is event, and when) before building anything. That summary decides every split.

## 2. Split by pitch and time

Without a separation model, cut each layer out with a filter, a time window, or both. This works when each sound mostly has its own band or its own moment.

- **Room tone:** the lows of the calmest, widest shots (low-pass around 1.5 kHz).
- **Foley:** each clip's own sound with its rumble removed (high-pass around 180 Hz), so it doesn't fight the shared bed.
- **Effects:** a time window around the event, filtered to its band. Take each effect from the clip where it is cleanest, then reuse it.
- **Variations:** a low-passed tail of a burst, or a reversed sparkle as a swell that grows into an event.

Name pieces by what they do in the story (`vfx-02-staff-swell`), not by their source clip.

## 3. Build the layers

| Track | Holds |
|---|---|
| V1 | Footage, its audio hidden |
| A1 Room tone | One continuous bed under every cut, no gaps |
| A2 Foley | Each clip's filtered sound in its slot |
| A3+ Effects | Effect pieces; overlapping pieces go on separate tracks |

- **Room tone bed:** alternate the room-tone pieces of two or more clips with short crossfades until it covers the timeline, then trim and fade the ends. Playing under every cut is what makes the shots one place.
- **Reuse effects:** a quiet copy under earlier shots where the same thing appears, a build-up that starts before a big event, a tail carried over the next cut, fades that follow the picture.

Aim for one arc: quiet place, build, peak, settle back.

## 4. Levels

Set levels relative to the main event, quietest to loudest: distant reused effects, foley, room tone, lead-ins, main event (about 10 dB above the bed, dynamics kept).

Check before rendering:

- **At cuts:** momentary loudness across each cut changes by 3 dB or less, unless the picture changes on purpose.
- **Per section:** loudness follows the story arc, not jumps.
- **Boosts:** don't raise a quiet piece by more than about 18 dB, or its hiss shows. Flag it.
- **Peaks:** true peak under −1 dBTP. The −14 LUFS target applies to the final mix with voice or music, not the bed alone.

## 5. Project and files

- Layer files go in `02 Edit/Audio/` as 48 kHz stereo WAV with gain applied, so the project plays what you measured. The user fine-tunes with a Gain filter.
- Sound design is a new project version; the previous one stays.
- Make each piece a whole number of frames long and place it on a frame.
- List every piece's start and end frame before writing the `.mlt`: no two pieces overlap on one track.
- Give each audio producer a `shotcut:comment` saying where it came from and why it sits there.

## 6. Limits

- **Overlapping sounds:** two sounds in the same band at the same moment can't be split by filters. Say so in the report.
- **Speech** is not foley. Keep dialogue on its own track, unfiltered, with the bed under it.
- **No listening:** name the one or two pieces most likely to sound wrong (a reversed swell, a big boost) so the user listens there first.
- **Stem separation models** (e.g. Demucs) exist but are trained mostly on music and are hit-or-miss on effects. They need an install, so ask first.

## Commands

```bash
# Loudness and true peak
ffmpeg -hide_banner -nostats -i clip.mp4 -af loudnorm=print_format=summary -f null - 2>&1 | grep -E "Input Integrated|Input True Peak"
# Steady or eventful
ffmpeg -hide_banner -nostats -i clip.mp4 -af astats -f null - 2>&1 | grep -E "RMS level dB|Noise floor dB"
# Spectrogram
ffmpeg -v error -y -i clip.mp4 -lavfi "showspectrumpic=s=600x200:legend=1:scale=log:fscale=log" spec.png
# Momentary loudness over time, to check cuts
ffmpeg -hide_banner -nostats -i mix.wav -af "ebur128=metadata=1,ametadata=print:key=lavfi.r128.M:file=-" -f null -
```

## ffmpeg gotchas (verified)

- `atrim` doesn't take fractions like `124/24`. Use decimals, or `start_sample`/`end_sample` (at 48 kHz and 24 fps, one frame is 2000 samples).
- `amix` lowers every input unless you pass `normalize=0`.
- An `fps=` filter on footage already at that rate can drop the last frame. Leave it out and set `-r` on the output.
- `-shortest` with AAC audio can cut about 0.08 s off the end. Leave it out when the audio is already the right length.
