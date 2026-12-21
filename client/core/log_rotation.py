"""Keep the previous run's log as ``log.log.1`` instead of erasing it.

log.log used to be truncated on every launch, so a freeze that ended in a
restart (or an update) destroyed the very session that failed (issue #1294).
Exactly one previous run is kept, and the log export carries it.
"""
import os


def keep_previous_log(log_file: str) -> bool:
    """Move *log_file* to ``<log_file>.1``, replacing an older backup.

    Best effort: True when the previous log was kept. A missing or locked file
    only means there is nothing to keep (or it cannot be); startup goes on.
    Backups numbered .2 and up, left by an earlier RotatingFileHandler, are
    removed.
    """
    for n in range(2, 10):
        try:
            os.remove(f"{log_file}.{n}")
        except OSError:
            pass
    try:
        os.replace(log_file, f"{log_file}.1")
    except OSError:
        return False
    return True
