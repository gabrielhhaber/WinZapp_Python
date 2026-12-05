# Old WhatsApp sounds (2016)

The sounds in this folder are the original, unmodified sound files shipped
inside WhatsApp Messenger 2.16.318 for Android (2016), extracted from the
APK's `res/raw/`. They power the "Use old WhatsApp sounds (2016)" option in
Settings > Sound Events (see `core/sound_system.py`, `CLASSIC_EVENT_FILES`).

Source APK: `WhatsApp_2.16.318.apk`,
https://archive.org/download/WhatsApp2.16.318/WhatsApp_2.16.318.apk

| File                 | APK entry                    | SHA-256 (this file)                                                |
| -------------------- | ---------------------------- | ------------------------------------------------------------------ |
| incomingshort.m4a    | res/raw/incomingshort.m4a    | eba82c7a630c6b8e60e4cdf055df6c92407f662c5c174cae49a50ccc968713e8 |
| voice_note_start.wav | res/raw/voice_note_start.wav | cc41879369bdb9d3991f55ed95b875d8a7fa5a9ce1620c2bcf0c43803e9b92cb |
| voice_note_stop.wav  | res/raw/voice_note_stop.wav  | 260929115102d29760c8f8b60f2cb87f715b2ac2779303fbab4cc84134b17589 |
| voice_note_error.wav | res/raw/voice_note_error.wav | 6f0763510a5bee1f549e05a9c126e280cd7415b6cdacd51b186776899e1f9f68 |

The APK's own file names say what WhatsApp used each sound for, except
`incomingshort.m4a`: the name only shows it is an incoming-message sound,
not exactly when it played, so the option simply assigns it to incoming
messages. The "WhatsApp sounds only" install choice (`core/sound_selection`)
leaves this folder's sounds out; the option then falls back to the active
pack for each event.

These files remain property of WhatsApp LLC. They are not shipped with
WinZapp: when the option is turned on, WinZapp offers to download them. The
download (`core/classic_sounds_download.py`) reads only these four entries out
of the APK above with HTTP range requests (https, archive.org hosts only),
checks each against the SHA-256 in the table and saves them, unmodified, in
this folder. Nothing from the APK is executed and the APK is not saved.
