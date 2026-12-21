from core.log_rotation import keep_previous_log


def test_previous_log_becomes_dot_one_and_replaces_older_backup(tmp_path):
    log = tmp_path / "log.log"
    log.write_text("current")
    (tmp_path / "log.log.1").write_text("older")
    (tmp_path / "log.log.2").write_text("leftover")
    assert keep_previous_log(str(log)) is True
    assert not log.exists()
    assert (tmp_path / "log.log.1").read_text() == "current"
    assert not (tmp_path / "log.log.2").exists()


def test_no_previous_log_is_not_an_error(tmp_path):
    assert keep_previous_log(str(tmp_path / "log.log")) is False


def test_main_rotates_before_truncating():
    from pathlib import Path
    src = (Path(__file__).parents[1] / "client" / "main.py").read_text(encoding="utf-8")
    body = src[src.index("def setup_logging("):]
    assert body.index("keep_previous_log(") < body.index("TimedFileHandler(")
