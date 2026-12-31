# Building neonize for the Neonize bridge

> How WinZapp builds the neonize package (Python + the Go DLL with whatsmeow)
> that `neonize_bridge/` runs, how to change it, and how to move it to a new
> upstream release. The same model as WPPConnect Server: official upstream at
> an approved version, WinZapp's changes as patches.

## What is built from what

| Piece | Upstream | Pinned in `neonize_bridge/neonize_upstream.json` | WinZapp's patches |
| --- | --- | --- | --- |
| neonize (Python package + `goneonize/` Go glue) | github.com/krypton-byte/neonize (Apache-2.0) | `neonize.approved[-1]`: version and full commit | `neonize_patches/neonize/` |
| whatsmeow (WhatsApp protocol, inside the DLL) | go.mau.fi/whatsmeow (MPL-2.0) | `whatsmeow.version`, the one neonize's go.mod requires | `neonize_patches/whatsmeow/` |
| meowcaller (voice calls, inside the DLL) | github.com/purpshell/meowcaller (MIT) | `meowcaller.commit` | `neonize_patches/meowcaller/` |
| protobuf toolchain | protoc, protoc-gen-go, mypy-protobuf | `toolchain` (protoc checked by SHA-256) | none |

The patches are plain `git format-patch` files (`--zero-commit`, so an
unchanged export is byte for byte the same). Each tree's patches apply in
order on top of its pin. Generated protobuf code (`Neonize.pb.go`,
`Neonize_pb2.py/.pyi`) is never in a patch: the build regenerates it from
`Neonize.proto` with the pinned toolchain, which reproduces upstream's own
generated files exactly (checked on 0.6.0; on 0.10.0 and 0.12.4 only the "protoc v7.36.0" version
stamp in the header comments differs, upstream generated with a newer protoc).

What the patches carry today:

- **neonize 0037 / meowcaller 0040**: optional protocol 2 timed PCM, carrying
  the source/codec epoch and sample timeline into the device-clock NetEq
  component. Protocol 1 remains compatible. The sidecar is built from
  `native/call_neteq` with Rust 1.91.1 (`x86_64-pc-windows-msvc`), Cargo.lock,
  and Visual C++ Build Tools. It uses a static CRT and ships its notices.
  Sources, lockfile and helper invalidate the installed artifact identity.
  `uv run setup-neonize` prepares only Go and MinGW; the NetEq toolchain is
  opt-in because Visual C++ Build Tools weigh several GB.
  `uv run setup-neonize --with-neteq` also prepares Rustup, the pinned Rust
  toolchain and the Visual C++ Build Tools, using winget for missing
  installers. Existing installations are reused; the default Rust toolchain
  is not changed. The sidecar is optional for direct `build_neonize.py`
  builds: source builders who want it run `rustup toolchain
  install 1.91.1-x86_64-pc-windows-msvc --profile minimal`; without that
  toolchain the build skips it with a warning and calls keep the compatible
  playback (release workflows install it). A build without Rust reuses the
  sidecar the previous `dist/` held, and `install` keeps the one already in
  the venv when `dist/` has none, so a copied CI sidecar survives a rebuild.
  A built sidecar carries `NETEQ_SOURCE.sha256` (hash of the sources above);
  one stamped with other sources is stale and is dropped, an unstamped one is
  kept (its ABI is checked when loaded). Published artifacts need no Rust. CI builds/tests the component with one Cargo worker.

  The component is also an optional download (Settings > Calls > Call
  playback component; `client/core/call_neteq_component.py`), so a WinZapp
  without it stays light. `load_library()` tries the downloaded copy first,
  only when its SHA-256 is the pinned one, then the bridge-folder copies
  above; any copy must answer ABI 1, and none at all keeps the compatible
  playback. To publish one: run the **NetEq DLL** workflow
  (`.github/workflows/neteq-dll.yml`, workflow_dispatch) with a tag starting
  `neteq-` (never containing `alpha`); it builds the DLL with the pinned
  Rust, joins its notices into `winzapp_call_neteq_NOTICES.txt` and drafts
  the release. Check and publish the draft, then paste the five lines of
  `NETEQ_PIN.txt` (artifact and job log) over the pin block of
  `call_neteq_component.py`. Until that block is filled the download is not
  offered.

- **neonize 0038 / meowcaller 0042**: native protocol 3 (`NZA3`,
  `CallAudioTransportOpenV3`, `Calls.audio_protocols()`): with a protocol 3
  lease the call record is a meowcaller `MixedTimedAudioSink`, so each
  group-call sender's decoded frame reaches WinZapp timed, on its own SSRC
  (flag 3), instead of the participant mixer; WinZapp runs one NetEq per
  sender. The native queue keeps 8 frames per sender, 64 in all. Protocol 2
  clients and sinks without the capability keep the mixer. See
  [neonize-call-audio.md](neonize-call-audio.md), "Group calls: one NetEq
  per sender".

- **neonize 0035 / meowcaller 0038**: the bridge queue opts into
  `BufferedAudioSink`, delivering direct-call PCM to WinZapp's existing
  adaptive playback reservoir without a second native prefill/lookahead.
  Conventional sinks and group mixing retain their buffering policy.
  Native tests cover timestamp overlap, short frames, clock/source changes
  and sink handoff; client timing tests exercise the unchanged reservoir.

- **neonize 0034**: optional stateless `CallResamplePCM48To16`, exposed as
  `Calls.resample_pcm48_to16`. It moves the bridge's 97-tap microphone FIR to
  Go without changing its 16 kHz call contract. Each invocation includes the
  microphone owner's history; older DLLs keep the Python fallback. Synthetic
  Go and compiled-package binding tests cover the conversion.

- **neonize 0036**: optional native loopback PCM transport
  (`CallAudioTransportOpen` / `CallAudioTransportClose`). A generation- and
  stream-bound authenticated socket connects the audio session straight to
  Go, with exclusive queue ownership and Socket.IO fallback. See
  [neonize-call-audio.md](neonize-call-audio.md) for protocol and lifecycle.
- **neonize 0001**: the lock-chat app-state event (50, `events.Lock` from the
  whatsmeow patch) and media transfers to and from disk with progress and
  cancel (`DownloadAnyToFileTracked`, `UploadFile`, `TransferProgress`,
  `TransferCancel`; the bridge's `transfers.py`). The tracked download has its own
  name because neonize 0.12 took `DownloadAnyToFile` for a plain download to a path. The rest of what this patch
  carried on 0.6.0 (app-state events 46-49 and 51-53, `fetch_app_state` /
  `request_app_state_recovery`, the `DecodePatchInfo` fix and
  `update_group_request_participants`, upstream pull requests #227-#232) is in
  neonize since 0.8.0 and is no longer patched. neonize 0.6.0's SPR group-send
  patch is gone too: since 0.7.0 `SendSPRMessage` fails closed itself.
- **neonize 0002**: voice calls through meowcaller (`calls.go`, exported
  functions, no protobuf) and the session database in WAL with a 30 s busy
  timeout.
- **Event numbers.** neonize 0.12 took 54-76 for its own events and made
  `subscribers` a `[128]` array, so the events only WinZapp has start at 100:
  `AppStateMutation` (100), `NewsletterChange` (101); `ChatLock` stays 50.
  What WinZapp's old patch for the contact events added is neonize's own now:
  `ContactSyncEv` (58, was `ContactUpdateEv`), `PushNameEv` (59, was
  `PushNameUpdateEv`) and `AppStateSyncCompleteEv` (56). A full app-state sync
  (right after pairing) does not emit `ContactSyncEv`: whatsmeow stores those
  names in bulk, and `AppStateSyncComplete` for `critical_unblock_low` says
  when they are there (`contact_events.py` reloads them). The media retry
  answer is upstream's `MediaRetryEv` (29, with `Error.Code`), no longer
  patched; neither is the stopped-client crash of the contact and chat-settings
  stores (upstream answers "client not found" itself).
- **neonize 0004**: raw info queries and MEX (GraphQL) queries
  (`goneonize/rawiq.go`: `SendIQ` / `SendMexIQ`, JSON in and out; the
  client's `send_iq` / `send_mex`), `AppStateMutation` (100) for every app
  state mutation, and `MutationInfo.Remove` so `send_app_state` can send a
  REMOVE. The bridge's custom lists, community joins, channel edits, status
  privacy and contact removal use them (`neonize_bridge/COVERAGE.md`).
- **neonize 0005**: `MediaConn`, the media upload hosts and token, for the
  unencrypted upload of a catalog product's picture (`media_upload.py`).
- **neonize 0008**: the sync client's `get_linked_group_participants` reads
  the `ReturnFunctionWithError` the Go side sends (it parsed another message
  and failed with "Wire format was corrupt"; the async client was right). It
  gives `community-participants` and the community total in `group-info`.
- **whatsmeow**: `events.Lock` for lock-chat mutations; button, list and flow
  replies without the `<biz>` node (the server refuses them with 479);
  `MutationInfo.Operation` (REMOVE) and `events.AppStateMutation`, emitted for
  every mutation with its collection and version, also during a full sync
  (except the contacts a full sync stores in bulk); the `<biz>` node of a
  native flow message (buttons, Pix, orders), as WhatsApp Web sends it;
  `sendAppState` under `appStateSyncLock`, as `fetchAppState` already was
  (0008: two sends, or a send and a notification's fetch, applied a 409's
  conflicting patches on a stale version and broke the collection's LTHash;
  the bridge also serializes its own calls, `app_state_recovery.serialize`);
  the sender key only for the devices that do not hold it (0009: a group
  message used to encrypt it for every device of the group, 1250 ms against
  158 ms to a person. The memory is in RAM, so the first message to each group
  after a start still distributes it, and a failed send forgets the group. A
  remembered device whose session is gone gets the key again: whatsmeow
  deletes a number's sessions when its identity changes (a reinstall, a new
  phone), and the device comes back under the same JID without the key, while
  a retry receipt is answered only from the recent-message cache a restart
  empties. Sessions or LID mappings that cannot be read send it to everyone);
  a status goes to its recipients' numbers, each once (0010: the contact
  store keys a saved name by the JID of the mutation that carried it, and a
  `contact[lid]` mutation put a `<user>@lid` among the numbers of the status
  recipients; from the first one on, the server answered every status with
  400. A LID whose number is unknown is left out); a poll posted to a channel
  goes as `type="poll"` with `<meta polltype="creation" contenttype="text">`,
  as WhatsApp Web sends it (0012: it went as type text with no meta);
  every channel notification with no typed event (0013:
  `events.NewsletterChange`, op name, channel and JSON payload): whatsmeow
  dispatched only join, leave and mute and dropped admin promote/demote,
  invite revoke, metadata, owner, state and user-setting updates and the rest
  WhatsApp Web handles.
- **meowcaller**: go.mod/go.sum on neonize's whatsmeow pin; accept 2 s after
  Answer when no `mute_v2` arrives; resynchronize the SRTP receive ROC.
  meowcaller is pinned at 27a3c6b1, its last commit on `go.mau.fi/whatsmeow`:
  later ones move to a whatsmeow fork (hypermeow).
- **meowcaller 0019 / 0037**: the three audio payload types WhatsApp Web
  registers, all MLow at 16 kHz: PT 120 (`mlow-1`), PT 121 (`mlow-red-1`,
  decoded by its SplitRed main frame) and PT 122 (`mlow-1` on a payload type
  of its own, `enable_mlow_separate_pt_tx` in `voip_settings`). Which one a
  phone sends in a group call depends on the capabilities of who is in it
  when it joins: one who answered a call phones were already in got PT 122
  and, before 0037, heard nobody.
- **meowcaller 0039 / neonize 0033**: every group key epoch logs its
  transaction and what became of it (held, older and ignored, parked until
  its group update), and the roster and key lines are never cut by the call
  log's 8-line quota.
- **meowcaller 0043**: a one-to-one call whose relay answers the allocate and
  the keepalive (STUN) but bridges nothing (`relay traffic by kind` stays
  `rtp=0 rtcp=0`; the two sides had chosen different relays) used to stay open
  and mute. Once the peer can send (for an incoming call, once the user
  answered it, since the relay is often allocated while it rings; for an
  outgoing one, once the peer accepted), 6 s without RTP or SRTCP moves the media to the next endpoint of the
  allocation, in the order the caller chooses (non-FNA with an auth token,
  other non-FNA, FNA). A call whose last relay stays silent for 12 s ends with
  the reason `relay_no_media`, which the bridge reports as `FAILED`. Group
  calls move relays through their own allocations and are untouched. Reported
  live on 2026-11-30: four calls between two accounts, all mute both ways.
- **meowcaller 0044**: every group call sends the 10 s `<heartbeat>` that
  call-link calls already sent, from the moment its media starts, and a
  one-to-one call whose media runs starts it when it becomes a group call.
  Without it the server dropped WinZapp about 21 s into any group call with
  the reason `user_invisible` (issue #1052, checked live in two calls of
  ~170 s). The log says `call heartbeat started`; a failed heartbeat is a
  warning.
- **meowcaller 0046**: with that heartbeat the server no longer drops a
  participant without media, so a group call whose media ends with an error
  ends here with the reason `media_failed` (`FAILED` on the bridge), and one
  whose relay never delivers anything ends after 30 s (`relay_silent`). While
  the call still rings the media is only forgotten and answering starts it
  again; the heartbeat, too, waits for the answer, since the key and the relay
  can arrive before it. A one-to-one switch to video still waiting for the
  other person when the call becomes a group call is sent again the group way.
  Covered by Go tests, not seen live yet.
- **meowcaller 0047**: a group call moved to another relay by a `group_update`
  whose new relay forwards nothing (STUN answers, `rtp=0`) tries the other
  relays of the allocation, in the order of 0043, instead of staying mute, and
  subscribes again when the relay or the participants' ids change under the
  same transaction (issue #1378, third call). Covered by Go tests, not seen
  live yet.
- **meowcaller 0048**: the call's codec follows the group. A `group_update`, a
  group invite and a group ack carry their own `<voip_settings>`; only the ones
  of a one-to-one offer, its ack and a link join were read, so a group that
  moved to Opus was decoded as MLow, which is not an error but silence, with
  every packet counted as a decoded voice (the likely cause of part 3 of issue
  #1052: three people in the call and nobody heard until the third one left).
  WhatsApp Web does the same (`handle_group_info_voip_params`,
  `media.encoder.use_mlow_codec was changed, need to recreate audio stream`).
  An update that does not name the codec keeps it. Each sender is checked
  against its RTP clock too, so a change nobody announced is followed after
  six packets (`audio packets follow the other codec's clock`); what we send
  follows only the settings. CELT packets inside the MLow stream, which were
  silence with 16 kHz PCM (the default), are decoded. `silent` in the receive
  summary counts frames with no sound at all: close to `frames` while people
  speak means the wrong codec. Covered by Go tests, not seen live yet.
- **meowcaller 0049**: what the search of 0047 left the call with. When no relay
  delivers media it goes back to the one the allocation gives first (silence may
  only mean that the others are muted); nothing is searched while nobody else is
  connected; a newer allocation that still lists the relay in use, or a first
  dial that fails, no longer ends it. A channel that dies while the search is
  dialing waits for that move instead of spending its three attempts, which
  ended the call, and a dial given up on closes its socket (the DTLS handshake
  had no deadline and leaked its goroutines). `relay_search.go`.
- **meowcaller 0050**: a sender already heard changes codec when its own packets
  do, not at the announcement: MLow read as Opus is noise at full scale, and one
  that had changed before the announcement was started over, which the playout
  drops as old audio for up to 1.7 s. After an announcement two packets are
  enough; against it, still six. Packets that may be MLow are silent while Opus
  is in use. Our reception reports no longer compare times of two clocks, and
  settings of a group update that cannot be read are logged (`group update
  carries call settings that cannot be read`).
- **meowcaller 0051**: when the relay channel of a group call is replaced (0034),
  the microphone, keepalive and report loops go on in the new one. Each ended at
  its first failed send, so nobody heard the user for the rest of a call that
  looked recovered. The media also ends with the call when its relay delivers
  nothing. `engine_media_relay_test.go` runs the whole media loop against a relay
  on the loopback.
- **meowcaller 0045**: a voice group call switches to video the way WhatsApp
  Web does: `<video state=3 dec=H264 voip_settings=video
  device_orientation=0 transaction-id=N/>` to `<call-id>@call` (WPPConnect
  capture, 2026-12-05; the server then sends a `group_update` with
  `<av_upgrade>` and a new relay). The one-to-one state 11 it sent before drew
  a 403. Our video goes out at once in a group call: the others answer
  state 6 (their own camera off), never the 4 or 1 a one-to-one switch waits
  for.
- **meowcaller 0041**: a PT 121 packet's SplitRed block gives back the frame
  of a packet lost just before it, decoded as a received frame. A block
  position is trusted only once the stream proved it unambiguously (a full
  window of three main frames, exactly one equal to the block); identical
  leading frames prove nothing. The audio receive summary counts
  `concealed` and `recovered` frames.
- **neonize 0032 / meowcaller 0030**: call links. `CallLinkCreate`, `CallLinkJoin`, `CallWaitingRoom` and `CallWaitingRoomDecide` (Python `create_link`, `join_link`, `waiting_room`, `decide_waiting`; `neonize_bridge/call_links.py`). meowcaller's link join follows a WhatsApp Web capture (`datasheets/voip-call-link-join.md`): incoming with the camera off, the codec of the join ACK, a 10 s `<heartbeat>` for the whole call; rosters and waiting rooms keep each person's push name and guest flag.
- **neonize 0012**: `CallAddParticipant` adds a number or LID to the call this
  client is in (meowcaller's `Call.AddParticipant`; `RingParticipant` for someone
  already on the call's list), WhatsApp's "Add participant"; Python
  `CallClient.add_participant` (`neonize_bridge/call_invites.py`).
- **neonize 0013**: a channel update (`NewsletterMessage`) carries whatsmeow's
  `MessageID`, `Timestamp` and `Type`, which the encoder dropped: a channel's
  updates could not be deduplicated nor sorted (`neonize_bridge/channel_updates.py`).
- **neonize 0014 / whatsmeow 0011**: a channel update carries the server's
  `is_sender="true"` (`NewsletterMessage.IsSender`), the attribute WhatsApp Web keys an
  update `fromMe` from: a channel's admin sees their own updates as sent.
- **neonize 0016**: `SendNewsletterMessage` (Python
  `send_newsletter_message`), `SendMessage` with
  `SendRequestExtra.MediaHandle`: a channel's photo or video goes up
  unencrypted (`upload_newsletter`) and out with the upload's handle, which
  whatsmeow sends as the node's `media_id` (`channel_media.py`).
- **neonize 0017**: `NewsletterChange` (101, `NewsletterChangeEv`), the
  whatsmeow event above; the bridge's `channel_events.py` sends the ones the
  channels windows show as `channels-changed`.
- **neonize 0018**: `AutomaticMessageRerequestFromPhone`, off by default in
  whatsmeow: a message this device cannot decrypt (a group message without its
  sender key) is asked of the account's own phone, as WhatsApp Web does
  (`PLACEHOLDER_MESSAGE_RESEND`); it used to be lost when the sender's device
  did not resend it.
- **neonize 0019**: `send_newsletter_message`'s answer is turned into bytes like
  `send_message`'s: a channel post went out and the call raised
  `expected bytes, LP_Bytes found`, so a published post was reported as failed.
- **neonize 0010 / meowcaller 0005-0006**: bounded PCM reads without multi-frame
  truncation, on-time microphone underruns, negotiated MLow/Opus codecs and
  authenticated packet ordering, including late accepted codec settings.
  See [call audio](neonize-call-audio.md) for
  clocks, synthetic tests and quality limits. The bridge also filters the
  48-to-16 kHz microphone conversion and owns each receive reader independently
  of state-event order.
- **meowcaller 0052 / neonize 0043**: received video. Packets are put back
  in sequence order (`rtp.VideoReorderBuffer`, at most 64 held, 150 ms) and,
  while the H.264 assembler waits for a keyframe, the PLI is repeated every
  second. It was sent once per loss, so a lost request or keyframe froze the
  picture for the rest of the call (2026-12-28: 237,000 video packets
  received, under 300 frames shown). The `audio receive summary` counts
  `video_frames`, `video_frames_discarded`, `video_keyframe_requests`,
  `video_reordered`, `video_late` and `video_lost_packets`. Neonize emits
  `{"ev": "orientation"}` from the phone's RTP rotation; the bridge adds it to
  each `call:video:remote` and `ui/call_video_view.py` turns the frame upright.
  Covered by synthetic tests, not seen live yet.
- **meowcaller 0053**: an incoming one-to-one call answers the caller's
  `relaylatency` with the one relay its own media joins, once. It echoed the
  caller's entries, so when the two sides had different relays the call
  connected with no audio. A group call keeps the echo. From upstream's PR 74.
  Covered by Go tests, not seen live yet.
- **meowcaller 0054**: an offer-shaped "call ended" notice (`is_call_ended`,
  `terminate_reason`) ends an incoming one-to-one call that was not accepted
  here: answered or declined on the phone, it stops ringing. The bridge reads
  the same notice (`calls.ended_offer_reason`), which it rang as a new call. The
  `<accept>` goes out at most once and a failed one is sent again. From
  upstream's PR 74. Covered by Go and Python tests, not seen live yet.
- **meowcaller 0055**: which `<reject>` ends a call. Only one that declines our
  outgoing one-to-one call, or that leaves no rung device able to answer. A
  `busy` or `enc` speaks for one device; on an incoming call it is another
  device of this account; in a group call, that participant's; after an answer,
  a device that lost the race. All of them used to end the call. After
  upstream's PR 61 (0009 already dismissed the other devices). Covered by Go
  tests, not seen live yet.
- **meowcaller 0056**: a server error ack ends the call only for the `<offer>`,
  an ack without a type, or the `<accept>` of a group call. For any other stanza
  it is logged (`server error ack on a call stanza; keeping the call`): an
  `<accept>` acked with error 500 dropped a one-to-one call already connected.
  After upstream's PR 69. Covered by Go tests, not seen live yet.
- **meowcaller 0057**: the relay DataChannel is unordered with no
  retransmissions, as WhatsApp Web's. It was ordered and reliable, so one lost
  packet held back all the later ones until it was sent again. What arrives out
  of order goes through the audio order of 0006 and the video buffer of 0052.
  From upstream's PR 60. `relay/relay_loss_test.go` drops a packet on the
  loopback. Not seen live yet.
- **meowcaller 0058**: a relay of another region names its token `xtoken_id`,
  not `token_id`. It was read as token 0, another relay's, and the relay refused
  the allocate (452). One-to-one and group allocations. From upstream's PR 63.
  Covered by Go tests, not seen live yet.
- **meowcaller 0059**: what the review of 0053 to 0058 found. A one-to-one
  `<accept>` the server refused plus a "call ended" notice end the call here, in
  any order, and the relay watchdog then sends no `<terminate>`, which could end
  the call on the phone. The media keeps the relay the caller was told while the
  allocation lists it, and the failover tries it again last. A failed `<accept>`
  is sent up to five times. A group call placed here ends once everybody
  declined. Covered by Go tests, not seen live yet.
- **meowcaller 0060**: a one-to-one call whose first relay cannot be reached
  dials the others of the allocation (5 s each) and then the first again. It
  stayed open and silent, because the failover of 0043 only starts once a relay
  is connected. When none answers, or the media ends with an error later, an
  answered call ends with `media_failed`; before the answer the media is only
  forgotten and the answer starts it again, as 0046 does for group calls. The
  log says `could not connect the call to a relay`. Go tests on a loopback
  relay, not seen live yet.
- **meowcaller 0061**: media started again after 0060 is keyed for the device
  that answered (it kept the first one's and was silent). `media_failed`,
  `relay_no_media` and `relay_silent` share one rule (`engine_media_failed.go`):
  before the answer the media is only forgotten, and after a refused `<accept>`
  no `<terminate>` goes out. A change of relay is told to the caller at once.
  The bridge keeps a received call ringing while its media starts before the
  answer. Covered by Go and Python tests, not seen live yet.
- **meowcaller 0062**: an outgoing one-to-one call tells the callee its relay
  (`<relaylatency>` to the devices listed in the offer's ack) and answers the
  `<accept>` with a `<transport>`, both with an id on the `<call>` wrapper
  (`engine_caller_relay.go`). Without them the relay did not route the callee's
  audio to the caller on some hosts: whatsapp-rust issue 1098, fixed there by
  PR 1794 and checked on live calls. meowcaller has no equivalent. The log says
  `told the peer the relay our media joins` and `answered the callee's accept
  with our transport`. Go tests only here, not seen live yet.
- **meowcaller 0063**: an outgoing one-to-one call sends `<mute_v2>` (microphone
  on) to each device that starts ringing, as phones do. 0002 holds our own
  `<accept>` for it up to 2 s, so a call between two WinZapps was answered late.
  Caller part of upstream PR 58. Go tests only, not seen live yet.
- **meowcaller 0064**: a keyframe request (PLI/FIR) of the other side no longer
  holds back our video until the next keyframe, up to 1 s each time; and while
  the relay channel holds more than 15000 bytes not acknowledged (WhatsApp's own
  limit) a video frame is dropped whole, so the microphone, which shares the
  channel, does not wait behind it. The video goes on from the next keyframe,
  also after a move to another relay. The log says `relay channel congested`.
  Video parts of upstream PR 73. Go tests only, not seen live yet.
- **meowcaller 0065**: the `<accept>` of a video group call carries `<video>`;
  the server ends an audio-only join of one about 0.4 s later. From upstream
  PR 73. Go tests only, not seen live yet.
- **meowcaller 0066**: the heartbeat of a call link's waiting room goes out
  every 10 s, as WhatsApp Web's (it was 15 s), and three in a row that cannot
  be sent end the wait with `waiting_room_heartbeat_failed` instead of leaving
  it open for ever. Upstream PR 67. It took effect only with 0079: the function it
  changed was no longer called. Go tests only, not seen live yet.
- **meowcaller 0067**: the MLow encoder builds its FFT and DCT tables once
  instead of on every frame. Same output bit for bit (200 frames hashed before
  and after); a 60 ms frame took 5.9 ms and takes 2.7 ms (`go test -bench
  MlowEncode ./mlow`, 4 runs of 300 frames). Upstream PR 72. PRs 80 to 82, open
  there, go further and were left out until they are reviewed.
- **meowcaller 0068**: review of the whole series. After a refused `<accept>`
  no path sends a `<terminate>` (the rule moved into `hangupWithReason`); a
  relay closed on purpose while a group call rings is not reconnected; a
  repeated `<offer>` of the call in progress is ignored; a `busy` reject ends an
  outgoing call after 5 s when no other device preaccepted (0055 waited for
  devices that are switched off); a received call nobody answered whose end
  never arrived is dropped after 3 min, with nothing sent.
- **meowcaller 0069**: an answered one-to-one call whose relay channel dies opens
  another one, on the relay in use and then on the others (the dials of 0060),
  instead of ending with `media_failed`; it ends when none answers. Group calls
  already did (0034). The failover of 0043 records the relay it moved to. The
  log says `relay channel of the call failed; opening another`. Go tests on a
  loopback relay, not seen live yet.
- **meowcaller 0070**: review of 0069. After a reconnection the media has to come
  again within 30 s, or the call ends with `relay_no_media`: a relay answers the
  keepalive for ever after the other side hung up. On another relay than the one
  the media came from, it goes back there after 6 s (`directMediaWatch`). Only
  RTP or SRTCP clears the count of reconnections (a relay that answered once and
  closed was dialed without end). A send that fails closes the channel, since
  SCTP stops at the first failed write and `Recv` never returns; the dials are
  repeated for 30 s. A dead channel is closed at once (it leaked a socket when the
  call ended within 5 s), and a `<relaylatency>` that could not be sent is
  repeated. Go tests on loopback relays, not seen live yet.
- **meowcaller 0071**: corrects the limit of 0064, which counted bytes sent and
  not acknowledged: on a path of 100 ms the camera fell to 1 frame per second with
  nothing congested. It counts what waits to be sent (pion's `BufferedAmount`
  less the congestion window) and, because a slow link queues in the router, a
  round trip 100 ms above the shortest of the last 10 s. Measured on a shaped
  loopback path, 10 frames per second for 14 s, frames that could be shown and
  median delay of the voice: 5 Mbit/s and 100 ms, 14 of 140 before and 140 now;
  500 kbit/s, 14 and 90 ms before, 40 and 490 ms with the first limit alone, 65
  and 200 ms with both. Below 300 kbit/s the video does not fit in any case: its
  bit rate is fixed.
- **meowcaller 0072**: review of 0068. A call whose `<accept>` was refused but
  that got media runs here (0056), so hanging up sends its `<terminate>` again; it
  is held back only when no media came. Only the phone's `busy` ends an outgoing
  call after 5 s, not the one of a companion.
- **meowcaller 0073**: a relay channel that delivers nothing for 10 s, not even
  the answers to the keepalive sent every second, is closed, and the reconnection
  of 0034 (group) or 0069 (one-to-one) opens another. A change of network leaves
  such a channel, with no error to start them, and the call ended after 30 s
  (`relay_silent`, still the limit when no relay answers). In a call that still
  rings the answer starts the media again. The log says `relay delivers nothing any
  more`. Go tests on a loopback relay, not seen live yet.
- **meowcaller 0074**: a group call whose computer has no route for some seconds
  is dialed again for 30 s, as a one-to-one call since 0070, not three times. The
  dials failed at once and the call ended after 8 s without a network. Go tests.
- **meowcaller 0075**: corrects the round trip of 0071, whose 10 s window took a
  lasting queue for the path and let the voice get later all the time. The path is
  the shortest round trip seen on the relay in use, renewed after 20 s without
  video (sooner, 3 to 12 s, crept again on some link). Measured for 100 s on the
  shaped loopback path, median delay of the voice in the last 10 s: 500 kbit/s, 1 s
  with the 10 s window and 0.2 s now; 5 Mbit/s and 2 Mbit/s, no delay added and
  every frame shown, as before. The price: at 500 kbit/s about one frame in four
  can be shown, and a path that gets 200 ms longer for good stops the video for up
  to 20 s. At 350 kbit/s the voice still reached 0.5 s, and 1.2 s once.
- **meowcaller 0076**: an outgoing call that ends because the person is on another
  call gives `OnEnd` the reason `busy`, not `rejected`. The bridge still records it
  as declined, and adds `endReason: busy` to the `callstate` the client speaks from
  (`client/core/call_end_words.py`).
- **meowcaller 0077 / neonize 0044**: `Call.SetMuted` sends the `<mute_v2>` of a
  phone, so the others see this microphone as muted (`CallSetMuted`,
  `neonize.calls.Calls.set_muted`, route `call/mute`). It silences nothing: the
  client does. A DLL without it answers 501 and the client stops asking
  (`client/core/call_mute_state.py`).
- **meowcaller 0078**: four corrections of 0053-0077. An outgoing call also tries the
  first relay again last, since it is the one the callee was told. Media that arrives
  while the next relay is dialed (seconds) keeps the call where it is. Of two devices
  that answer at the same moment, the first has the call: the second's `<accept>` no
  longer takes the media and the hang-up. And somebody rung again after declining a
  group call counts as able to join, so another's decline does not end it.
- **meowcaller 0079**: three corrections of 0066-0073. The waiting room's failed
  heartbeats are counted by the heartbeat that runs (`startCallLinkHeartbeat`); once in
  the call they end nothing. A group call whose relay channel died or went silent is
  opened again on the relay in use first, then on the others of the allocation in turn
  (`relayToReconnect`), and its media is looked for even though the silence was only
  noticed 10 s later. A STUN binding request that cannot be answered no longer ends
  the call.
- **meowcaller 0080**: a relay that a one-to-one call leaves is closed at once. It was
  kept for 5 s, and what the peer began to send there counted as media of the next
  relay: the search ended and the call stayed mute. A group call's search that finds
  nothing goes back to the relay it started from.
- **meowcaller 0081 and 0082**: when the channel of a group call dies or goes silent, the
  first two relays are dialed for 5 s each instead of 12 (`groupRedialLimit`), so that a
  third is reached early too. From the third try on, or with a single relay, a slow network has the
  whole 12 s. The 30 s of silence that end a call are not counted meanwhile
  (`relayTraffic.reconnecting`): the reconnection has its own `relayReconnectLimit`,
  and a group call none of whose relays answers ends after about 50 s.
- **meowcaller 0083**: the same silence is not counted while a one-to-one call
  reconnects (`reconnectDirectRelay`); one that went silent and whose relays are all
  gone ends after about 40 to 60 s with up to six relays.
- **meowcaller 0008**: an info-level `audio receive summary` every 5 s while
  relay packets arrive (RTP by kind, payload types, authentication failures,
  packets that released no frame, frames and samples out). A call whose log
  shows `quadros do outro lado=0` says there where inbound audio stops; no
  summary at all means the relay delivered nothing.
- **meowcaller 0009**: the caller stops the callee's other devices when one
  answers or declines, one `<terminate>` per rung device (`accepted_elsewhere`,
  `rejected_elsewhere`). WhatsApp leaves this to the caller; without it the
  phone went on ringing beside the device that answered. A callee that already
  saw the caller's `<mute_v2>` also accepts on Answer, without the two seconds
  of patch 0002, because the caller only stops those devices on `<accept>`.
  **Not yet validated on a live call.** The device that answered is told by
  its device number; an `<accept>` with a bare `from` while the call's peer is
  still bare counts as the phone (device 0). Before a release, call a contact
  with a phone and a companion device and answer on each in turn.
- **meowcaller 0027**: adding someone to a one-to-one call. The roster the
  inviter sends names the peer's device that answered: every device that rings
  sends a `<preaccept>` with its capability and the last one (usually the
  phone) was kept, because meowcaller's own `<accept>` carries none. With the
  phone named, the server took the companion really in the call for a device
  that had not answered: it got the group invite as a new offer, no PIDs and
  no group key, so it rang again and went silent (user logs, 2026-11-14).
  WhatsApp Web's `<accept>` carries none either, and the inviter loses too:
  its group receiver is keyed by the device the roster names, so every packet
  of the companion fails to unprotect (`unprotect_failed` climbs while
  `frames` stops; logs of both sides, 2026-11-16). A `<preaccept>` that
  arrives after the answer (a phone woken by a push) does not replace the
  device that answered. And
  the device in the call no longer rings again when that invite arrives:
  `onGroupOffer` replaced the live `Call` with a ringing one; it now applies
  the invite as a group update. **Not yet validated on a live call**: call a
  contact on Neonize, let them answer on the computer, add a third person and
  check that the second one keeps hearing and is not rung.
- **meowcaller 0028**: adding someone to a call that is already a group call.
  Every invite went out as the first one does: an offer to the invited person
  with a `<destination>` and the whole roster in `<group_info>`. That offer is
  what turns a one-to-one call into a group call; once the server holds the
  group call it answers nothing to it, so the bridge logged "participante
  convidado" and nobody rang (user logs, 2026-11-16: the first person added
  joined, the next six invites got no ack and no group update). WhatsApp Web
  (2.3000.1052669929, captured over CDP on 2026-11-17 with
  `diagnostico_cdp/callstanza_out.js`) sends
  `<call to="<call-id>@call"><offer call-id call-creator><audio enc="opus" rate="16000"/><net medium="2"/><invite><user jid user_pn><device jid/>…</user></invite></offer></call>`:
  to the call, only the invited user and their devices, no roster, no
  capability. The server acks it with the roster, the user in state
  `outgoing`, then `receipt` when a device rings. `participantInviteNode`
  (`engine_group_invite.go`) picks the form: the group one as soon as a group
  update arrived for the call (the ack of the first invite is one). Ringing
  someone already on the list takes the same stanza. What Web puts in its
  first invite (one-to-one to group) was not captured: only that it goes to
  the call too, so that form is left as it was, since it works. **Not yet
  validated on a live call**: on Neonize, call someone, add a third person,
  wait for them to join and add a fourth.
- **meowcaller 0029**: an invite is confirmed by the server before it is
  reported. `AddParticipant` / `RingParticipant` returned as soon as the stanza
  left, so the invites the server dropped answered `invited` and WinZapp said
  so. `sendParticipantInvite` sends the invite as a request and waits up to
  15 s for the ack with its id; it succeeds only when the ack's roster lists
  the person (what WhatsApp Web got: the user in state `outgoing`). No ack, an
  error ack, no roster or a roster without the person fail, and none of them
  ends the call. whatsmeow gives an awaited ack to the waiter, not to the
  node handlers, so `onCallAck` no longer sees it: the roster is applied
  there. `call/add-participants` therefore answers only after the server did,
  one person at a time, and the client waits `request_timeout(people)`
  (`client/core/call_invites.py`), saying "Calling <names>..." meanwhile.
  WPPConnect is unchanged: WhatsApp Web's own `inviteToCall` resolves before
  its offer is acked.
- **meowcaller 0010**: diagnostics only, no behaviour change. For every call it
  logs the relay endpoints (name, `is_fna`, token ids; never an address), the
  one media runs on (`*`), the first STUN packets the relay sends back, and
  whether relay data arriving after media started would have picked another
  endpoint. Added for issue #689: on an inbound call the native layer reported
  `quadros do outro lado=0` for the whole call and never saw a peer SRTCP.
- **meowcaller 0011**: diagnostics only. Each group roster received logs
  "group roster received": participants by state, connected devices and how
  many carry a PID (no names). Added for issue #689: a callee heard nobody in
  a group call, with every roster applied as `remote_participants=0`.
- **meowcaller 0012**: a connected group device keeps the PID it got in the
  update where it joined. The server sends the PID only there; later full
  rosters list the same device without it, and receivers rebuilt only from
  devices carrying a PID dropped everyone but the fallback peer (issue #689:
  neonize callees heard only the creator).
- **meowcaller 0013**: diagnostics only. Every 5 seconds a call logs "relay
  traffic by kind": the RTP, RTCP, STUN and other packets the relay delivered in
  the window and in total, zeros included. The receive summary prints only when
  a packet arrives, so a relay gone quiet logged nothing. Added for issue #689:
  a call from an Android caller received 3 RTP packets, then none for 38 s.
- **meowcaller 0014**: a device in a connected group participant's roster
  entry with no PID and none learned earlier is registered without one, unless
  another device of the same person has a PID (that one is the device in the
  call). The PID only travels in the update where a device joins; the roster
  an account gets when it rejoins a call going on has none, so every remote
  device was skipped and the call was digital silence (issue #689, Gustavo's
  rejoin). Audio is told apart by the SSRC and keys derived from the device id,
  not by the PID.
- **neonize 0020**: the "chamadas: meowcaller" log writer counted repeated
  messages (first 8, then every 200) for the whole process; it now counts per
  `call_id`, so a later call keeps its roster, key epoch and summary lines.
- **neonize 0021**: media retry. `SendMediaRetry` / `DecryptMediaRetry`
  (`goneonize/mediaretry.go`, JSON in and out like `rawiq.go`; Python
  `send_media_retry` / `decrypt_media_retry`) wrap whatsmeow's
  `SendMediaRetryReceipt` and `DecryptMediaRetryNotification`, and the phone's
  answer is neonize's own `MediaRetryEv` (29). When a download
  fails with an expired link the bridge (`media_retry.py`, called by
  `get-media-by-message`) asks the phone to upload the file again, waits for
  the answer and downloads from the new direct path; "not found" answers 410.
- **neonize 0022**: `DownloadRetriedMedia` (`goneonize/mediaretry_download.go`,
  Python `download_retried_media`). The retry notification brings only the new
  direct path, and the phone's new upload can encrypt to other bytes, so
  whatsmeow's check of the old `fileEncSHA256` refused all 7 hosts (issue #756).
  The ciphertext is authenticated by the media key's HMAC and the plaintext by
  `fileSHA256` (`mediaretry_decrypt.go`, tested alone with `go test`).
- **neonize 0031**: `applyDeviceProps` (`goneonize/device_props.go`, tested in
  `device_props_test.go`) resets `store.DeviceProps` from a clean clone of
  `baseDeviceProps` before merging each session's `DeviceProps` in `Neonize()`
  (`goneonize/main.go`), so one session's `FullSyncDaysLimit` and unknown protobuf
  fields (`supportOmittedConversationMetadata`) do not accumulate across
  `Neonize()` calls. `store.DeviceProps` stays process-global: the reset
  is per call, not per session, so sessions that pair concurrently in one
  process still share it.
- **whatsmeow 0017**: `omittedHistoryConversations` and
  `storeConversationPNLIDMappings` (`omitted_history.go`, tested in
  `omitted_history_test.go`) decode `HistorySync.omittedConversationMetadata`
  (field 25) via `protowire`, store PN↔LID mappings from
  `PhoneNumberToLidMappings` and regular/omitted `Conversation` entries
  synchronously before `DownloadHistorySync` dispatches `events.HistorySync`,
  and pass omitted conversations to `storeHistoricalMessageSecrets` for
  `tcToken` privacy-token storage (`docs/traps/sync-completion.md`). A
  conversation's LID is read as `lidJID`, then an `@lid` ID, then `accountLid`
  (the account's, so possibly the user's own); a derived pair never overrides
  an explicit mapping of the same sync and never gives the own LID to another
  phone (the bridge's `omitted_history.block_lid_mappings` does the same).

- **whatsmeow 0019**: the offline backlog is asked for in batches
  (`offline_batch.go`, tested in `offline_batch_test.go`). The login payload
  says `Pull=true`: the server announces the backlog
  (`<ib><offline_preview count="N"/>`), sends a primer of a few stanzas and
  then waits for `<ib><offline_batch count="200"/>`, which WhatsApp Web's
  `WAWebOfflineHandler` sends. whatsmeow never sent it, and the backlog came
  a handful of stanzas per network round trip: 5,992 messages (12,568
  stanzas) took 7 minutes on 2026-12-21. The preview asks for the first
  batch; the first `offline`-flagged stanza of each batch asks for the next
  one 100 ms later; while more than a batch of offline stanzas waits for its
  handler (the handler queue holds 2048 nodes), the request waits for them.
  The `offline` completion and a disconnect stop the requests. The bridge's
  `offline delivery completed` line in `bridge.log` says how long it took.
- **whatsmeow 0020**: the media retry receipt carries
  `ServerErrorReceipt.keepMediaKey = true` (field 2, written as an unknown field
  because whatsmeow's schema lacks it; `mediaretry_keep_key_test.go`). The phone
  otherwise encrypts what it uploads again under a new random key that its
  answer does not carry: right size, `invalid media hmac` (issues #766, #1254).
  Measured on a live account on 2026-12-23, the same 15 files each time: 0
  opened without the field, 13 with it (three runs), byte for byte the original
  upload; the phone no longer had the other 2. WhatsApp Web has the field in its
  schema and does not send it, so it fails too: on WPPConnect the page's request
  is patched the same way (`client/api_patches/src/util/mediaReuploadBridge.ts`), and
  the media route asks the phone itself when everything else failed
  (`mediaReupload.ts`): that also recovers what WhatsApp Web gave up on after a
  failed try and messages its page does not hold (23 of 27 files; the phone no
  longer had the other 4).
- **whatsmeow 0021**: `Client.SecurityCodeKeys` gives the identity keys of
  every device of the account and of a contact, for the chat's security code.
  They come from the store (`SQLStore.GetIdentity`); a device never talked to
  has its key fetched and stored by opening a session. A device that has no key
  after that is an error, never a shorter list: the code would be wrong.
- **whatsmeow 0022**: the same function leaves this device out of the list it
  reads from the store. `GetUserDevices` includes it, whatever its comment says,
  and its key was counted twice: no code matched (`identitykeys_test.go`).
- **neonize 0042**: `SecurityCodeKeys` exports it as JSON
  (`client.security_code_keys`; used by `neonize_bridge/security_code.py`).

- **meowcaller 0026**: `go.mod` / `go.sum` follow neonize's whatsmeow pin
  (`neonize_upstream.json` `whatsmeow.version`), as meowcaller 0001 did for the
  previous one. A new whatsmeow pin needs this patch redone: `go get
  go.mau.fi/whatsmeow@<pin>` and `go mod tidy` in the meowcaller tree.

## Toolchain (once)

```powershell
winget install GoLang.Go BrechtSanders.WinLibs.POSIX.UCRT
```

Go must be at least the `go` line of neonize's `goneonize/go.mod`, and gcc a
64-bit MinGW (`gcc -dumpmachine` starts with `x86_64`). Open a new terminal
afterwards so both are on the PATH. protoc, protoc-gen-go and mypy-protobuf
are fetched by the build into `neonize_bridge/neonize_build/tools/`.

### macOS

The same build makes neonize's dylib (`neonize-darwin-arm64.dylib` on Apple
Silicon, `neonize-darwin-amd64.dylib` on Intel), the name neonize loads it by.
It needs the Xcode command line tools (`xcode-select --install`: Apple's
clang is cgo's compiler), Go (`brew install go`) and libmagic
(`brew install libmagic`, for python-magic). The library is built for the
architecture of the Python that runs `build_neonize.py`, so an Intel Python
under Rosetta gets the Intel one. `neonize_platform.py` holds these rules;
protoc's macOS downloads are checked against `protoc_platforms` in the
manifest (outside `toolchain`, so a build's identity is the same on every
system). The bridge's requirements come from `requirements-macos.lock`
(python-magic instead of python-magic-bin, the same versions as
`requirements.lock`). After a change to `requirements.txt` or
`requirements.lock`, regenerate it from `neonize_bridge/`:

```sh
grep -oE "^[A-Za-z0-9_.-]+==[^ \\]+" requirements.lock > windows-pins.txt
uv pip compile requirements.txt -c windows-pins.txt --generate-hashes \
  --python-version 3.13 --python-platform aarch64-apple-darwin -o requirements-macos.lock
rm windows-pins.txt
```

(uv's hashes cover every wheel of each version, Intel's included.) Nobody on the team needs a Mac for it:
`neonize-dll.yml`'s `build-macos` job builds and tests both architectures on
GitHub's macOS runners, and keeps each build as an artifact. In a pull request the
Intel one is built under Rosetta too, with libmagic and a native compiler from
`macos/intel_on_apple_silicon.sh` (`ci-workflows.md`, "The Intel app of a pull
request").

### Linux

The same build makes `neonize-linux-amd64.so` (or `arm64`) with the system's
gcc and Go; python-magic uses the distribution's libmagic. There is no
separate lock: `requirements-macos.lock` and `requirements-build-macos.lock`
serve Linux too (same packages, hashes of every wheel).
`build-linux.yml` compiles it, freezes the bridge into the Linux bundle and
runs the bridge's tests.

## Building

```powershell
neonize_bridge\.venv\Scripts\python.exe neonize_bridge\build_neonize.py all --install
```

`all` prepares the workspace if it is missing, regenerates the protobuf
code, compiles the DLL and, with `--install`, puts the package in
`neonize_bridge/.venv` (removing the metadata a PyPI neonize left there).
`requirements.txt` and its lock carry neonize's own dependencies, never
neonize: every place the bridge runs or is tested (`prepare.py`, the release
build, `ci.yml`'s bridge job, `neonize-dll.yml`) uses this build. A throwaway
test virtualenv takes the lock and then
`build_neonize.py install --venv <that venv>`. **Close WinZapp first**:
the running bridge keeps the DLL open, and `install` refuses rather than
leave half a package. `prepare.py` does the same for a fresh checkout
(downloading the published build instead when `release` is set).

`inputs` prints one SHA-256 of everything that decides the package: the patches and
pins, the build's scripts, the target, the exact Go, the C compiler, the system and the
settings cgo reads. On Windows the system is GitHub's image, which brings the C runtime
of Microsoft that is linked into the call playback: no tool answers with its version (on
a developer's PC, `--force` after updating Visual Studio). A whole build of the committed
patches leaves it in
`dist/INPUTS.sha256`. Where there is no workspace, `all` installs what `dist/` holds
when that record and `SHA256SUMS.txt` still match: so the apps' builds on CI use the
package `main` compiled (`ci-workflows.md`, "Caches"). With a workspace, `--ref` or
`--force` it always compiles. What the package starts to depend on goes into `inputs()`
(`neonize_reuse.py`) in the same change.

Output in `neonize_bridge/neonize_build/dist/`: `neonize/` (the package with
`neonize-windows-amd64.dll`, or the dylib on macOS), the zip, `SHA256SUMS.txt` and
`BUILD_INFO.json` (the exact inputs: neonize commit, whatsmeow, meowcaller,
a hash of each tree's patches, the zip's SHA-256).

## Changing neonize, whatsmeow or meowcaller

`neonize_bridge/neonize_build/` (git-ignored) holds three git checkouts:
`neonize/`, `whatsmeow/`, `meowcaller/`. In each, tag `upstream` is the pin
and branch `winzapp` has one commit per patch.

1. `build_neonize.py prepare` (only when the workspace is missing or should
   be rebuilt from the patches; it refuses to discard uncommitted changes or
   commits not exported yet, unless `--force`).
2. Edit in the checkout and commit (a new commit for a new change; amend or
   `git rebase` to change an existing patch). A new event takes the next
   free id in `Neonize.proto` (`//57`...), a `case` in `main.go` and the
   registry in `neonize/events.py` and `neonize/aioze/events.py`.
3. `build_neonize.py all --install`, then the bridge's tests.
4. `build_neonize.py export` and commit `neonize_bridge/neonize_patches/`
   with the bridge change that uses it.

A pull that changes `neonize_patches/` leaves an existing workspace behind:
same pinned version, older commits. `export` then refuses with exit code 5
instead of writing those older commits over the new patches, and `all`
prepares the workspace again from the patches (its commits kept in
`neonize_build/stale-backup/`) instead of building the older code. Measured
after #732: the version check passed, `export` put the old 0002 back and the
DLL had no calls. The test is `patches_moved()`, by content: `prepare` and
`export` note the hash of every patch file they left
(`neonize_build/<tree>.synced.json`), and a tree has moved when the export
would change or delete a patch whose repository copy is no longer the one
noted. Per file: new patches, commits added after exporting some, and
amending a patch this workspace exported itself all export fine. Commit
times are not used: `main` is squash-merged, so a patch's commit time is
the merge's, and they missed a teammate's patch merged before an older
branch's prepare and refused amending a patch just exported (review,
2026-11-10). A workspace prepared before the note existed falls back to
them, against the tree's oldest commit of its own (its newest let a new
commit on a stale workspace hide it on 2026-11-08).

A bridge handler for an event only WinZapp's build has registers behind
`if hasattr(nev, "...")`, so an install still on an older build keeps
starting (`contact_events.register_events`).

## Moving to a new upstream neonize

```powershell
neonize_bridge\.venv\Scripts\python.exe neonize_bridge\build_neonize.py check --ref 0.10.1
```

`check` rebuilds the workspace on that ref (a tag, branch or commit),
applies every patch, regenerates and builds. The "Neonize DLL" workflow runs
it weekly on upstream `master`; red there means "time to port", nothing
else depends on it.

- A patch that no longer applies stops `git am` in
  `neonize_build/<tree>/`: resolve it there (`git am --continue`), finish
  the build, `export`.
- When upstream's go.mod moves whatsmeow, update `whatsmeow.version` and port
  the whatsmeow patches the same way; `prepare` refuses a go.mod whose
  whatsmeow differs from the manifest.
- A patch upstream merged becomes empty: drop it from the series.

Then approve it, which records the commit the tag resolves to:

```powershell
neonize_bridge\.venv\Scripts\python.exe neonize_bridge\build_neonize.py approve --ref 0.10.1 --version 0.10.1
```

Commit the manifest, the patches and the bridge's tests run against the new
build (the workflow does that on the pull request).

## Publishing a build

`prepare.py` installs a published build so that people without Go can run
the bridge. To publish one:

1. Run the "Neonize DLL" workflow by hand with `release_tag` (it must start
   with `neonize-` and not contain `alpha`: this repository's releases are
   also WinZapp's update channel, and `tests/test_alpha_updates.py` pins that
   the updater ignores such a tag). It builds, runs the bridge's tests and
   creates a **draft** release with the zip, `SHA256SUMS.txt` and
   `BUILD_INFO.json`.
2. Review and publish the draft.
3. Record it in `neonize_upstream.json`:
   `"release": {"tag": "...", "asset": "neonize-<version>-winzapp-windows-amd64.zip", "sha256": "<from BUILD_INFO.json>"}`.

Until `release` names one, `prepare.py` builds from source.
