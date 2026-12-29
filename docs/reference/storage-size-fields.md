# Storage manager size fields: decimal MB and GB over stored bytes

Decision record. Plain text on purpose.

## Why the inputs were binary

The preferences keep whole bytes: `warning_bytes` and `target_bytes`
(`client/core/storage_manager/policy.py`, ints, read with a 10**15 cap) and
`Rule.minimum` (int bytes). The fields were only a view: Options divided by
1024**3 and showed GiB, then multiplied back with `int(value * 1024**3)`; the
rule editor and the file filter used 1024**2 (MiB). The labels said GiB and MiB
because that is what the code divided by. When the displayed sizes moved to
decimal MB and GB (`core/size_format.py`), these inputs were left behind: 1 GiB
typed in a field read "1.07 GB" in the list.

There never was a migration: the settings hold bytes, so a user who typed 2 GiB
has 2147483648 stored. The file filter's minimum is never stored.

## Options considered

(a) Keep the stored keys and bytes; convert only at the field. Chosen.
(b) A new bytes key with a one-time migration. Rejected: the stored values are
already bytes, so there is nothing to migrate; a second key would only add a
state that can disagree with the first.

Renaming the stored GiB number to GB was never an option: 1 GiB would silently
become 1 GB (7 percent less).

## How (a) works

`client/core/storage_manager/size_fields.py`:

- `field_text(bytes, gigabytes)`: the bytes divided by 1000000 or 1000000000,
  rounded to a kilobyte (3 places for MB, 6 for GB), trailing zeros removed.
  Something under half a kilobyte shows its exact digits, never "0".
- `parse_bytes(text, gigabytes)`: exact Decimal arithmetic; empty, negative,
  not a number, not finite or above 10**15 bytes raise ValueError, as before.
  "," and "." both write the decimals, in every language. 1.5 GB is 1500000000.
  A number that would become 0 bytes, which means "no limit", is refused too.
- `typed_number(text, separator)`: what `parse_bytes` and the days, minutes and
  history fields (`number()`) read the text with. Thousands are refused: "2.000"
  where the decimals take a comma ("2,000" where they take a point) would be read
  as 2, and a target of 2 MB pauses the downloads.
- `read_field(text, shown, stored, gigabytes)`: when the text is the one first
  shown, the stored bytes come back untouched; otherwise the text is parsed.

So 2 GiB shows "2.147484" GB (or "2147.483648" MB trimmed to "2147.484" MB) and
saves back 2147483648 whatever the rounding; only an edited field changes it.
The auto-actions read the same bytes as before, so their thresholds do not move.

Labels carry `{unit}` ("MB" or "GB", from `unit_name`): keys
`storage_warning_size`, `storage_target_size`, `storage_rule_minimum_size`,
`storage_filter_minimum_size` in all ten catalogs; the old GiB/MiB keys are
gone.

## Unit toggle

The unit is read when a panel loads its values (`StorageOptionsPanel.load`, the
rule editor, the manager's filter). The manager is modal, so Settings cannot be
opened while it is open; if the unit ever changed under an open panel, a field
is still read back in the unit it was shown in (the panel remembers it), so a
typed number is never misread. The labels refresh at the next load.
The unit of the sizes in the manager's rows changes only when the manager is
reopened, not while it is open.

## The unit is the one asked for, with two exceptions

`format_size` writes a size under 0.1 GB in MB even with the option on: nearly
every message file is below that, and "<0.01 GB" for all of them says nothing
in a window that deletes files. With the option off a size from 100 GB on is
written in GB: a disk read "512110 MB". The typed fields have no exception:
their label names the one unit they are read in.

## Media cleanup

The window opened from the same page (`ui/dialogs/media_cleanup_dialog.py`) uses
`size_text` and `parse_bytes`, so a file has one size in both windows. A minimum
that is not a number searches nothing: it used to count as 0, every file.

## Other formatters (not unified)

`media_max_mb` ("Download media up to", same page) stays a number of 1024**2
bytes: the setting stores the number, not bytes, so a new base would change the
limit everybody has by 5 percent without a word.

The size of a document in a message (`ui/conversation_panel/formatting.py`,
`main_window/chat_list.py`, `notification_manager._notif_filesize`) divides by
1024 and goes from B to GB; it describes one file and is never compared here.

`call_neteq_component_text.size_text`, `cuda_components/text.size_text`,
`noise_model_text.size_text`, `profile_backup.size_text` and
`local_history_import/ui_helpers.format_size_*` are model download sizes,
restore points and import backups, outside the Storage manager and its GB
option. They divide by 1024 and have their own tests and strings. They are the
same kind of number only loosely; changing them is a separate, wider decision
(the download sizes are announced by the publishers in their own units).
