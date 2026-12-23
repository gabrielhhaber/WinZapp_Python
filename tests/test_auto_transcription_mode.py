from core import auto_transcription_mode as mode


def test_the_pair_of_switches_maps_to_one_entry_and_back():
    for local, online in ((False, False), (True, False), (False, True)):
        assert mode.switches_of(mode.index_of(local, online)) == (local, online)


def test_both_on_shows_the_local_entry():
    assert mode.mode_of(True, True) == mode.MODE_LOCAL
