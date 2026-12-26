# Live call translation audio

`client/core/live_translation.py` (sessions, voice-over, speaker clock) and
`client/core/live_translation_playout.py` (the buffer between Gemini's bursts
and the speaker or the microphone frame). One Gemini Live Translate session per
direction, each on its own thread. Individual calls only.

## It is a stream, not a turn

Live Translate interprets while the speaker is talking. Audio goes up all the
time, pauses included, and the interpretation is used as it arrives. **Neither
direction may wait for somebody to stop speaking.** The first version did, for
what the other person hears: it sent the interpretation only after 300 ms with
the microphone below an RMS of 150, and gave the microphone back at the first
80 ms pause of the interpreter. In continuous speech the interpretation fell
further behind with every phrase until the 15 s buffer threw the oldest away,
and background noise above that level held it back for the whole call.

Now the other person hears the user's voice until the interpretation begins and
then the interpretation over that voice at 0.15 (`MICROPHONE_DUCKED_GAIN`),
which comes back after the interpreter has been quiet for 0.6 s. `VoiceOver` is
the one place that mixes them; the user's own "Lower original voice" option uses
it too, at 0.35.

Same design elsewhere: Google's and LiveKit's Live Translate samples forward the
translated track as it arrives, and OpenAI's realtime translation guide warns
against turn-based designs, lowers the source track to 0.15 and keeps sending
the silence between phrases.

- <https://ai.google.dev/gemini-api/docs/live-api/live-translate> (100 ms chunks)
- <https://github.com/google-gemini/gemini-live-translate-livekit>
- <https://github.com/livekit-examples/gemini-live-translate>
- <https://developers.openai.com/cookbook/examples/voice_solutions/realtime_translation_guide>

## The buffer adapts where nobody hears it

Packets come late, slower than real time, a phrase at once, or many seconds at
once after a stall. `TranslationPlayout`:

- starts with 0.3 s; a gap in the middle of speech raises the target by 0.15 s,
  up to 0.75 s, and 30 s of clean playback lower it again;
- rebuilds the reserve in the pauses of the translated speech, so a source a
  little slower than real time lengthens pauses instead of chopping words;
- works a delay off by cutting pauses to 0.12 s and, past 1.2 s, by removing one
  pitch period at a time (the idea of Accelerate in WebRTC's NetEQ). The delay
  is the *least* the buffer held over the last seconds: a phrase delivered whole
  is a full buffer but not a delay, and hurrying it opens a gap;
- drops speech only past 15 s.

## Replacing a session

Gemini closes a connection every few minutes (`goAway`). For up to 3 s
(`RESUME_SECONDS`) the direction stays in charge: translated speech goes on
playing and new speech waits for the next session. After that the call's own
audio returns and "Reconnecting" is announced. Speech that the old session had
received and not yet translated is lost.

## Measured (synthetic, no device and no Gemini)

What the app adds after a packet arrives; the model's own delay, a few seconds,
comes on top and is not the app's to remove.

| | before | after |
|---|---|---|
| Other person: 40 s of speech with pauses of 0.12-0.28 s | 15 s late, 58 % lost | 0.6 s late, nothing lost |
| Other person: pauses of 0.3-0.8 s | 12 s late, 10 % lost | 0.6 s late, nothing lost |
| Other person: background noise at RMS 300 | never heard | 0.6 s late, nothing lost |
| User: packets 6 % slower than real time, gaps inside phrases in 70 s | 43 | 0.4 |
| User: jitter with 0.3-0.7 s stalls, gaps inside phrases in 70 s | 3.0 | 1.4 |
| User: jitter with 0.4-1.3 s stalls, silence inside phrases in 70 s | 0.9 s | 0.7 s |
| User: an 8 s stall, then everything at once | 4 s behind for good, words lost | nothing lost, 1.2 s behind after 40 s |

A stall longer than the reserve is still heard: no buffer hides a second of
missing network without adding a second of delay to the whole call.

## Reading a report

Every 30 s each direction logs `[call translation] incoming|outgoing: buffered
peak gaps hurried dropped`. A user who hears a delay or gaps while `buffered` is
low and `gaps` stays still is hearing the model or the network, not this buffer.
No speech, language or key is logged.
