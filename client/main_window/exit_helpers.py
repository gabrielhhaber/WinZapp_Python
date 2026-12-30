"""The processes WinZapp started for itself, ended at exit.

Called after what the user typed and changed was written: a graphics driver can
take seconds to let a killed process go (each kill waits up to 5 s), and if
Windows ends the session in that time nothing else must be owed.
os._exit() skips atexit, so each of them needs a step here.
"""

import sys

from main_window.exit_silence import exit_step


def stop_helper_processes() -> None:
    """One that fails does not keep the next one alive."""
    exit_step("whisper.cpp server", _stop_whisper_server)
    exit_step("noise reducer", _stop_noise_reducer)
    exit_step("hardware probe", _stop_hardware_probe)
    exit_step("model processes", _stop_model_processes)
    exit_step("decrypted backups", _release_decrypted_backups)


def _stop_whisper_server() -> None:
    # Only if it was loaded this run: an import is work the exit should not do.
    # The runs that would start a server were cancelled before this.
    server = sys.modules.get("core.transcription.whisper_cpp_server")
    if server is not None:
        server.stop_for_exit()


# The three below are imported on purpose. Their stop also refuses to start
# another process, and a background job may still ask for the first one.
def _stop_noise_reducer() -> None:
    from core.cuda_components import noise_worker_host
    noise_worker_host.stop_for_exit()


def _stop_hardware_probe() -> None:
    from core.transcription import probe_worker
    probe_worker.stop_for_exit()


def _stop_model_processes() -> None:
    from core import model_process
    model_process.stop_for_exit()


def _release_decrypted_backups() -> None:
    # Phone backups the import dialog cached, decrypted, in %TEMP%: their atexit
    # hooks never run either. Only when the importer was loaded this run.
    importer = sys.modules.get("core.local_history_import.importer")
    if importer is not None:
        importer.release_decrypted_caches()
