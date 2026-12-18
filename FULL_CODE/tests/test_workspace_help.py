"""Check that the local guide distinguishes workflows using the same file formats."""

import pytest

from h3_readmission.workspace_help import answer_workspace_question


@pytest.mark.parametrize(
    ("question", "topic", "phrase"),
    [
        ("How do I upload a PDF?", "intake", "Registration & PDF"),
        ("How do I export the call list PDF?", "export", "1-Page Call List PDF"),
        ("Download the weekly CSV", "export", "Export CSV"),
        ("How do I save a call remark?", "remarks", "Save Remark & Follow-Up"),
        ("What does P3 mean?", "worklist", "still require clinician review"),
    ],
)
def test_guide_actions(monkeypatch, question, topic, phrase):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    reply = answer_workspace_question(question)
    assert reply["mode"] == "guide"
    assert reply["sources"][0]["id"] == topic
    assert phrase in reply["answer"]
