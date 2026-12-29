"""``speak_output`` is an AccessibleSpeechOutput object, not a function.

Calling it directly raised "'AccessibleSpeechOutput' object is not callable"
(AI routes dialog, AI usage reset, usage guide notice). Speech goes through
``speak_output.output(...)``.
"""
import re
from pathlib import Path

from winzapp_tools.client_sources import client_sources
CLIENT = Path(__file__).resolve().parent.parent / "client"
DIRECT_CALL = re.compile(r"\bspeak_output\(")


def test_no_client_code_calls_speak_output_directly():
    offenders = []
    for path in client_sources():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if DIRECT_CALL.search(code) and "def speak_output(" not in code:
                offenders.append(f"{path.relative_to(CLIENT)}:{number}")
    assert offenders == []
