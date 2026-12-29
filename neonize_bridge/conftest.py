"""The bridge's tests never reach the network: catalog_graphql posts with
`requests` unless a test hands it its own `http`, and a route test that goes
through a catalog read would otherwise ask graph.whatsapp.com for real.

Nor do they read a file of the repository that would not make CI run them
(repo_reads.py)."""
import pytest

import repo_reads

repo_reads.watch()
_rule = repo_reads.Rule()


@pytest.fixture(autouse=True)
def reads_only_what_ci_watches():
    yield
    uncovered = _rule.uncovered(repo_reads.take())
    assert not uncovered, (
        f"this suite read {uncovered}, and a change there would not run it in CI: "
        "add it to SUITES['neonize'] in .github/scripts/suites_needed.py")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    import requests

    def refuse(*args, **kwargs):
        raise requests.ConnectionError("tests do not reach the network")
    monkeypatch.setattr(requests, "post", refuse)
    monkeypatch.setattr(requests, "get", refuse)
