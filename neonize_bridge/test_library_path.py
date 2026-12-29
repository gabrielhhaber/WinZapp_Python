import library_path


def _restore(environ, platform_name="linux", frozen=True):
    library_path.restore(environ, platform_name=platform_name, frozen=frozen)
    return environ


def test_the_bundle_folder_is_not_handed_to_child_processes():
    assert _restore({"LD_LIBRARY_PATH": "/app/_internal"}) == {}
    assert _restore({"LD_LIBRARY_PATH": "/app/_internal:/opt",
                     "LD_LIBRARY_PATH_ORIG": "/opt"}) == {"LD_LIBRARY_PATH": "/opt"}


def test_other_systems_and_source_runs_are_left_alone():
    environ = {"LD_LIBRARY_PATH": "/x"}
    assert _restore(dict(environ), platform_name="darwin") == environ
    assert _restore(dict(environ), frozen=False) == environ
