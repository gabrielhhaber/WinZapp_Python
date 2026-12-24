"""Opening a link never makes the window wait for Windows."""

import threading

from core import open_link as module


def test_the_caller_does_not_wait_for_the_system(monkeypatch):
    gate, opened = threading.Event(), []

    def slow(url):
        gate.wait(5)
        opened.append((url, threading.current_thread() is threading.main_thread()))

    monkeypatch.setattr(module.os, "startfile", slow, raising=False)
    thread = module.open_link("https://example.com")
    assert opened == []         # it returned with the system still busy
    gate.set()
    thread.join(5)
    assert opened == [("https://example.com", False)]


def test_a_refused_address_goes_to_the_browser(monkeypatch):
    def refuse(url):
        raise OSError("no program")

    monkeypatch.setattr(module.os, "startfile", refuse, raising=False)
    asked = []
    module.open_link("https://example.com", fallback=asked.append).join(5)
    assert asked == ["https://example.com"]


def test_a_program_that_never_answers_does_not_keep_winzapp_open(monkeypatch):
    monkeypatch.setattr(module.os, "startfile", lambda url: None, raising=False)
    thread = module.open_link("https://example.com")
    assert thread.daemon
    thread.join(5)
