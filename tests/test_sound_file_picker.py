from ui.dialogs.sound_file_picker import start_dir


def test_start_dir_is_folder_of_existing_file(tmp_path):
    f = tmp_path / "ping.ogg"
    f.write_bytes(b"x")
    assert start_dir(str(f)) == str(tmp_path)


def test_start_dir_empty_when_missing_or_blank(tmp_path):
    assert start_dir(str(tmp_path / "nope.ogg")) == ""
    assert start_dir("  ") == ""
    assert start_dir(None) == ""


def test_browse_label_drops_alt_letter():
    from ui.dialogs.sound_file_picker import browse_label

    class I18n:
        def t(self, key):
            return "C&hoose sound file..."

    assert browse_label(I18n()) == "Choose sound file..."
