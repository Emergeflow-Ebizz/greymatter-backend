"""Writing notes per specialty: found for the names doctors type, and sent with their brief."""

import pytest

from app.services.providers.common import doctor_brief
from app.services.providers.content_generation.anthropic_provider import _SYSTEM_PROMPT, _specific_topic_rule
from app.services.specialty_guidance import specialty_notes


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("Psychiatry", "CBT"),
        ("Consultant Psychiatrist", "CBT"),
        ("  psychiatry ", "CBT"),
        ("Obstetrics & Gynaecology (OB-GYN)", "trimester"),
        ("Paediatrics", "by weight"),
        ("Pediatrics", "by weight"),
        ("Paediatric dentistry", "root canal"),
        ("ENT", "sinusitis"),
        ("Dentistry", "root canal"),
        ("General practice", "antibiotics"),
    ],
)
def test_notes_are_found_for_the_names_doctors_type(typed, expected):
    assert expected in specialty_notes(typed)


@pytest.mark.parametrize("typed", [None, "", "Veterinary", "Sports"])
def test_no_notes_for_an_unknown_or_missing_specialty(typed):
    assert specialty_notes(typed) == ""


def test_the_brief_and_topic_lists_carry_the_specialty_notes():
    assert "Writing for this specialty:" in doctor_brief("Psychiatry") and "CBT" in doctor_brief("Psychiatry")
    assert "Writing for this specialty" not in doctor_brief("Veterinary")
    assert "CBT" in _specific_topic_rule("Psychiatry")


def test_the_shared_system_prompt_asks_for_substance_and_safe_messaging():
    for rule in ("Clinical substance", "Never end on a bare \"consult your doctor\"", "Tele-MANAS on 14416",
                 "person-first", "never invent figures"):
        assert rule in _SYSTEM_PROMPT
    # One prompt for every specialty, so it stays cached for everyone.
    assert "CBT" not in _SYSTEM_PROMPT
