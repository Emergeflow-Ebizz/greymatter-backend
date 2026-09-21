from typing import Any

from app.services.providers.content_generation.base import ContentGenerationProvider

_SAMPLE_TOPICS = [
    ("Which heart tests you actually need", "Preventive screening"),
    ("Cholesterol report, explained line by line", "Preventive screening"),
    ("Reading your lipid profile", "Preventive screening"),
    ("Screening after forty: a short checklist", "Preventive screening"),
    ("Family history is not a verdict", "Preventive screening"),
    ("Feeling fine is not the same as normal blood pressure", "Hypertension"),
    ("Three habits that move a blood pressure reading", "Hypertension"),
]


class MockContentGenerationProvider(ContentGenerationProvider):
    async def generate_ideas(self, specialization: str, count: int) -> list[dict[str, str]]:
        return [
            {"topic": topic, "label": genre}
            for topic, genre in (_SAMPLE_TOPICS * ((count // len(_SAMPLE_TOPICS)) + 1))[:count]
        ]

    async def generate_strategy(self, topic: str, content_type: str, audience: str, tone: str) -> str:
        return (
            f"A {tone.lower()} {content_type.lower()} explaining '{topic}' for {audience}, "
            "leading with a relatable hook, one clear takeaway, and a citation footer."
        )

    async def generate_caption(self, topic: str, language: str) -> dict[str, Any]:
        return {
            "caption": f"{topic}. Here's what patients should know. ({language})",
            "hashtags": ["#PatientEducation", "#HealthAwareness", "#AskYourDoctor"],
        }

    async def generate_video_script(self, topic: str, tone: str) -> dict[str, Any]:
        return {
            "beats": [
                {"t": "0-3s", "label": "Hook", "text": f"Here's something about {topic} most patients miss."},
                {"t": "3-10s", "label": "Problem", "text": "It builds up quietly, before any symptom shows."},
                {"t": "10-20s", "label": "Payoff", "text": "Three simple habits change the outcome."},
                {"t": "20-27s", "label": "Proof", "text": "Regular checks tell you more than how you feel."},
                {"t": "27-30s", "label": "CTA", "text": "Save this and check in with your doctor this week."},
            ]
        }

    async def generate_carousel_slides(self, topic: str, content_type: str) -> list[dict[str, str]]:
        return [
            {"heading": topic, "body": "An educational overview for patients."},
            {"heading": "Why it matters", "body": "Early awareness changes outcomes."},
            {"heading": "What to do", "body": "Talk to your doctor about a simple next step."},
            {"heading": "Sources", "body": "Reviewed clinical guidance. Educational only."},
        ]
