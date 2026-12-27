# User-controlled storage management

Settings > Storage > Storage manager accounts for known WinZapp locations and
offers explicit local-copy operations. It never calls a message deletion API,
logs out an account, removes a database/key or searches a user's whole disk.
Old or large is a filter, not evidence that a file is unnecessary.

## Ownership and measurement

`core/storage_manager/roots.py` obtains paths from `app_paths`, the Neonize
bridge owner and the transcription model catalogs. More-specific roots own
their subtree; `(device, inode)` deduplication counts a hard link once.
Counts are **logical lengths**, not allocated space or freed disk bytes.
Program, shared, current-account, external-model and other-account scopes
remain distinguishable. Other accounts are informational and opt-in; saving
that option captures the current folder set. New folders require re-enabling
the option. External models contribute catalog/registered files, never an
arbitrary directory sweep, and are not removed by this manager.

The default scan reads metadata, without opening file contents. Reparse,
offline/recall and unsupported entries are not followed. Required missing
roots, denied access, changing entries, unavailable owners, cancellation and
limits make coverage partial. An unavailable optional model owner does not
discard measurements of the remaining roots. Default bounds are 100,000 files
and 300,000 visited/queued nodes. Results are timestamped observations, not a
filesystem snapshot or a promise of future availability. OS metadata calls
can delay cooperative cancellation; no network timeout is promised here.

Optional media matching reads selected **local** message histories in pages
of 256, up to 100,000 records per evaluation. Counts must agree before and
after; missing/decryption-filtered rows or backend errors invalidate matching.
Select fewer visible unlocked chats when that bound is reached. Only compact
reference metadata and allowed display names remain in the scan result.
Sent, pending, failed, starred, locked/hidden and unmatched media stay
protected. Unknown/colliding references never become orphan-cleanup consent.

The older media-cleanup dialog uses the same shared/account lock order and
rereads file/chat/category protections. Its download suppression is persisted
before deletion too, so it cannot race the new manager's index rollback.

## Permissions, plans and recovery

Priority is explicit protection, current use, ownership, then category
eligibility. Keep-lists support files, hashed chat identifiers and categories;
shared protection applies across this installation's accounts. Pending sends,
recording, playback and transcription/AI job owners are checked separately
from native file sharing. Removing protection never selects a file.

A preview contains at most 500 eligible fixed entries, a snapshot identity,
method and one-use token. Larger selections are refused, not truncated.
Previews expire after one day. Apply rereads preferences, roots and references
under shared-then-account locks; it never rescans to add candidates. Native
Windows handles pin ancestry, final path, attributes and file identity.
Changes, active writers, reparse points or unsupported providers fail closed.
There is no path-delete, cross-volume copy or permanent-delete fallback.

The two explicit methods are same-volume recoverable holding and permanent
local removal. Holding still occupies disk space. A private atomic journal
and durable cleaned-media block precede mutation. Pending identity-matching
holdings can be reviewed after a crash. Restore never overwrites a current
file and reverses only the block originally introduced by that holding.
Purge keeps automatic downloading blocked. Broken/incompatible records are
retained. Holding pages expose continuation and partial coverage. Completed
journals shed private item paths; explicit maintenance can retire empty tokens
older than two days, after every associated preview has already expired.

`media_cleaned.json` retains its existing `{ids: [...]}` format and can read
the legacy list. Durable writes reject malformed or unknown formats. A
message's explicit Download action can confirm one reacquisition request,
without removing any automatic block. Ordinary Open/Play/Save behavior and
F5 do not bypass the index. WhatsApp may no longer have the media.

## Preferences and background work

Scheduling, media matching, broader scope, history and rules default off.
Manual scans never invoke automatic removal. Rules support type, age, size,
all/any conditions, suggestion, notification and a disabled draft state.
Non-destructive matches win over automatic matches. Only verified Node
compile-cache layout under the owned default cache can be automatic.
Scheduled evaluations require a newly completed, uncancelled scan; batches
are bounded, and permissions/rules are checked again before each operation.
Startup/interval triggers share one job slot; sleep produces no catch-up queue.
Notification repetition and one-hour/day scheduling pauses are user choices.

Targets are advisory logical-size thresholds for all/current/shared scope
and a category. They can notify or pause **new automatic** media downloads;
manual requests, sending and session operation remain available. The gate
uses cached aggregates, never a file-list traversal per message. It keeps
the last non-cancelled measurement until a new measurement or scope change.
No allocated-space display, free-disk threshold or hard quota is implemented.

Preferences are account-local; strict unreadable protection/schema checks
block file actions. Reset is explicit and does not remove held files or
media blocks. Templates omit paths/chat identifiers and disable imported
rules, scope expansion and scheduling. Optional history retains at most 100
count/size/time summaries for the chosen period; it contains no message
content, contact names or file paths. Required recovery journals are separate.

The writer enforces the same two-million-character budget as its reader
before replacing a preference/history file; oversized protection lists fail
without replacing the last readable state. Chat-lock and vault transitions
synchronously revoke scan publication authority and cached labels, then clear
open storage views. Queued results from older visibility epochs are rejected.
Purging held media requires fresh, complete matching within the currently
consented and visible conversation scope. Current keeps, locks and busy
owners are checked again inside the pinned-handle operation.

Windows path and handle fingerprints use explicit birth time, modification
time, device/inode and size. This avoids comparing path creation time with
handle change time while preserving the remaining identity checks.

## Free space and leftovers

The summary also names the free and total space of the disks that hold the
account data, the program and the temporary folder (`volumes.py`, one line per
disk, from metadata only). This is information: no free-space threshold or
quota is enforced.

The Leftovers tab reviews and removes what WinZapp itself left in the system
temporary folder. It never lists that folder itself: it asks
`stale_update_temporaries()` (update packages and extraction folders, honouring
the installer's lease and waiting days) and `stale_temporaries()` (decrypted
playback, transcription, external-open and clipboard copies, honouring the
clipboard and a day or a week of grace), the same functions the start-up sweeps
delete with. The review (`leftovers.collect`) records, for each item, its
identity (device and inode), and for a folder the exact files and folders in it
with size and time. That record is the confirmed set: the confirmation counts
exactly those items, and `leftovers.execute` removes nothing outside it.

At its turn each item is checked again: same identity, same size and time, and
the sweeps' own predicate (`is_stale_update`, `is_stale_temporary`: age, installer
lease, clipboard) still says it may go. A folder loses only the recorded files
and folders that are unchanged; a file made after the review stays, so the folder
stays (no recursive delete). Links and reparse points are never listed or
removed. The review is bounded: 20000 items, 20000 nodes per folder and 200000
nodes in all. What exceeds a bound is counted as not reviewed, never removed, and
a second round (measure again) takes the next batch. The review opens no file.

The clipboard is read on the interface thread only when a copy folder is about
to be judged. `ClipboardAnswers` reuses the answer while the system clipboard
change counter (Windows `GetClipboardSequenceNumber`) is unchanged and reads again
when it moved; where no counter exists the state is unknown and the copy is kept. No answer within five seconds means the copy is kept. Measuring and
removing run in the same one-job slot as scans, so nothing starts twice. Removal
asks first (default No) and ends with the numbers removed, skipped and not
processed; a measurement afterwards shows what is left. Stop is checked before
every file, also inside a large folder, so at most one file removal finishes
after it. Nothing here runs at start-up; the only start-up work is the existing
sweeps.

Update and log leftovers were reviewed one by one. The extraction folders and
packages in the temporary folder are covered above. `api_old` (the previous
WPPConnect directory kept for rollback, `core/api_staging.py`) and the single
`log.log.old` the updater keeps are owned by their own mechanisms and are
needed for recovery or diagnosis, so they stay protected here. There are no
rotated logs or crash dumps to offer: `log.log` is truncated at each launch.

Not implemented, on purpose: an "optimize database" action (the application
already runs a throttled VACUUM and the storage service has no handle on the
database or its write lock), a per-conversation breakdown beyond the optional
media matching, and removal of the application's own old versions or logs.

## Native interface and evidence

The dialog uses standard wx controls, checkable ListCtrl rows, six tabs,
200-row file pages, wrapping explanations and no focus grabs on updates.
Keyboard cursor and check state are distinct. Speech uses `speak_output`;
progress is opt-in and throttled. Lists use Freeze/Thaw. All eight catalogs,
unreleased changelogs and generated user guides describe the workflow.

Pure tests cover scanning, roots, policy, forms, references, jobs, services,
scheduling, transactions, recovery, aggregates, adapters and one-copy retries.
Synthetic transactions mutate only test fixtures through injected providers.
`test_storage_fileops_windows.py` exercises real pinned-handle operations only
in Windows CI. `test_storage_manager_gui.py` is behind the CI-only `wxgui`
gate. Local headless results are not live NVDA/JAWS, account/device, storage
hardware, large-DPI or native-speaker acceptance. Real disk unplugging, network
latency, power loss and older-binary downgrade acceptance remain unverified.

The design scenario inventory covers S01–S144. Its review groups are:

| Scenarios | Decision / automated evidence family |
| --- | --- |
| S01–S08, S97–S104 | Known roots, logical size, deduplication, partial coverage; scan/roots/evaluation tests. Allocated/free space is explicitly unavailable. |
| S09–S16, S65–S72 | Conservative references and keep-lists; policy/references/forms/adapter tests. Model, backup and log content stays owner-managed. |
| S17–S24, S105–S112 | Fixed plans, identity validation, single ownership and cancellation; transactions/jobs/service tests plus CI-native provider tests. |
| S25–S32 | Busy owners, shared/account locks, durable blocks and crash holdings; adapter/transactions/recovery tests. Real crash/power-loss acceptance is separate. |
| S33–S40, S89–S96 | No ownership expansion; roots/native path checks. Media relocation S92–S95 is a separate feature, not simulated by changing a folder preference. |
| S41–S48, S129–S136 | Native controls, page/selection semantics, locale validation and CI-only construction. Live assistive-technology/DPI acceptance is separate. |
| S49–S64, S73–S80 | Explicit defaults, frozen other-account scope, scoped targets, rule precedence and opt-in scheduling; forms/service/runtime/evaluation tests. |
| S81–S88, S113–S120 | One-copy reacquisition, no overwrite, malformed/future-schema refusal, restore/purge; reacquire/recovery/store/transactions tests. No new data migration is required. |
| S121–S128 | Safe labels, protections, path-free optional history and portable templates; adapter/forms/store tests. A shareable storage report is not provided by template export. |
| S137–S144 | Bounded queues/pages/plans and honest evidence limits; scan/jobs/evaluation tests. No claim exhausts every filesystem or event interleaving. |

Scenario counts describe design coverage; they are not a test count or a
claim that every scenario has been executed. Relocation, cross-installation
administration, Recycle Bin integration, free-space policies and shareable
storage reports require separate contracts. No option pretends they exist.

### Verified removal and the clipboard

On Windows a file of the confirmed set is opened first with delete access and
without sharing delete (`safe_remove.py`). The open handle proves identity
(file index, size, time, not a link), keeps anyone from renaming or replacing
the file until it is marked for deletion, and a file another program holds open
cannot be opened that way and is left alone. Elsewhere only a last look and the
plain delete are possible, so a gap of microseconds remains there. A volume
without a file index (some FAT, exFAT or network locations report 0) is never
reviewed, so nothing on it is removed. Python's `st_ino` on Windows is the complete FILE_ID_INFO id (128 bits on
ReFS); the handle's whole id is compared, and only if the system cannot give it is the
64-bit index compared, exactly and only for an inode that fits. A file that
another program also holds open with delete sharing is only delete-pending: it counts as
removed, its folder then counts as skipped.

The clipboard is asked before every file of a copy folder, through
`ClipboardAnswers`: one cheap call to the system's change counter, and a read
(marshalled to the interface thread) only when the counter moved. Without a
counter (macOS) or when the read fails the state is unknown and the copy stays.

A path longer than 260 characters is not opened by the verified removal (no extended prefix), so such a file is kept and counted as skipped.

### macOS clipboard

`NSPasteboard.generalPasteboard.changeCount` is the documented counterpart of the
Windows counter and could feed `ClipboardAnswers` through `clipboard_sequence()`. It
is not implemented: it needs the Objective-C bridge, and nothing in this change can be
run or tested on a Mac. Until it is added and tested there, macOS keeps every copy
folder (unknown state), and the start-up sweep stays the one that cleans them.

### File systems

A file is removed only when its file id, size and time still match what was
measured, so the folder must be on a file system whose ids prove identity
(`core/storage_manager/identity_support.py`, checked once per measurement with
`GetVolumePathNameW`, `GetVolumeInformationW` and `GetDriveTypeW`):

- NTFS: supported. The id is the file's own record (64 bits with a sequence
  number); this is what the tests ran on.
- ReFS: supported. The id is 128 bits and is compared whole. Not run on a real
  ReFS volume; covered by a test of the comparison.
- FAT, FAT32 and exFAT: not supported. Windows derives the id from the directory
  entry (Microsoft documents it only as not guaranteed unique or stable), and a
  rename or a new file can reuse it, so it proves nothing. The measurement lists nothing and says so.
- Network shares and mapped network drives: not supported. The id is whatever the
  server makes up. Same answer.
- Removable disks: by their file system, as above. A portable WinZapp on an exFAT
  stick has its temporary files in the system's temporary folder, not on the stick;
  if that folder is on such a drive, the measurement says it cannot be used.
- Unrecognised or failing query: not supported.

Other systems than Windows keep the inode rule and were not tried. No fallback
removes by name, path, size or time. The skipped count in the result is followed by
a sentence saying such items were kept because they changed, were in use or could
not be confirmed. The probes behind these statements are simulated (the Windows
call is replaced by its answers); only the NTFS case touched a real volume.

Limits of the check: it trusts the file system name Windows reports. A user-mode
driver (WinFsp, Dokan, some cloud mounts) can report "NTFS" on a drive whose ids it
makes up; the removal is still guarded by id, size, time and the reparse checks, and
a temporary folder on such a mount is very unlikely. A failed volume query or path
resolution shows the same "cannot confirm" message as an unsupported drive, and
removes nothing.
