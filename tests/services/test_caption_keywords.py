from app.services.caption_keywords import is_english_keyword, keywords_line, location_keywords, specialist_title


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
