from core import auto_transcription_mode as mode


def test_each_pair_of_switches_maps_to_its_own_entry():
    assert [mode.index_of(*pair) for pair in ((False, False), (True, False), (False, True))] == [0, 1, 2]


def test_both_on_shows_the_local_entry():
    assert mode.mode_of(True, True) == mode.MODE_LOCAL
