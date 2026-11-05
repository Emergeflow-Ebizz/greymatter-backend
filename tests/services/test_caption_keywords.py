from app.services.caption_keywords import (
    is_english_keyword,
    keyword_suggestions,
    keywords_line,
    location_keywords,
    specialist_title,
    topic_keywords,
    without_stock_disclaimer,
)


def test_keywords_name_the_specialist_and_the_place_in_english():
    keywords = location_keywords("Cardiology", "Heart Care Clinic", "Shop 4, FC Road, Shivajinagar, Pune 411005, Maharashtra")
    assert keywords == [
        "Cardiologist in Pune", "Cardiologist in Shivajinagar", "Heart Care Clinic Pune", "Cardiology clinic in Pune", "Doctor in Pune",
    ]


def test_no_city_no_keywords():
    assert location_keywords("Cardiology", "Heart Care Clinic", None) == []
    assert location_keywords("Cardiology", None, "411005, Maharashtra, India") == []


def test_names_not_in_english_are_left_out():
    assert location_keywords("Dermatology", "त्वचा क्लिनिक", "Nashik") == ["Dermatologist in Nashik", "Dermatology clinic in Nashik", "Doctor in Nashik"]
    assert not is_english_keyword("पुणे डॉक्टर")
    assert is_english_keyword("Skin clinic in Pune")


def test_titles_and_the_line():
    assert specialist_title("Neurology") == "Neurologist"
    assert specialist_title("ENT") == "ENT Specialist"
    assert keywords_line(["Cardiologist in Pune", "Doctor in Pune"]) == "📍 Cardiologist in Pune | Doctor in Pune"
    assert keywords_line([]) == ""


def test_topic_keywords_come_from_the_captions_subject_and_city():
    tags = ["#HeartHealth", "#bp_check", "हृदय", "#HeartHealth"]
    assert topic_keywords(tags, "FC Road, Pune 411005") == ["Heart health Pune", "Bp check Pune"]
    assert topic_keywords(tags, None) == ["Heart health", "Bp check"]
    assert topic_keywords(["#PuneHealth"], "Pune") == ["Pune health"]  # the city isn't named twice


def test_suggestions_offer_location_then_topic_keywords():
    suggestions = keyword_suggestions("Cardiology", "Heart Care Clinic", "Shivajinagar, Pune", ["#HeartHealth"])
    assert suggestions[0] == "Cardiologist in Pune" and suggestions[-1] == "Heart health Pune"


def test_the_old_stock_disclaimer_line_is_dropped():
    assert without_stock_disclaimer("Words.\n\n📍 Doctor in Pune\n\nEducational only") == "Words.\n\n📍 Doctor in Pune"
    assert without_stock_disclaimer("Words.\nकेवळ शैक्षणिक माहितीसाठी") == "Words."
    assert without_stock_disclaimer("Educational only. Not advice.") == "Educational only. Not advice."
