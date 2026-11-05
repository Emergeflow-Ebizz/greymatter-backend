"""Location keywords for captions, so people searching Instagram for a doctor near them
("cardiologist in Pune") find the doctor's posts. Always in English, whatever the caption's
language: that is how people type their searches. The caption carries them on one line that
starts with KEYWORDS_MARK; the web studio edits that line (src/lib/caption.js)."""

import re

KEYWORDS_MARK = "📍"
MAX_SUGGESTED_KEYWORDS = 5
MAX_TOPIC_KEYWORDS = 5
MAX_KEYWORDS = 8  # on one caption; the web's MAX_KEYWORDS (src/lib/caption.js)
MAX_KEYWORD_LENGTH = 60

# What the doctor is called ("Cardiologist", not "Cardiology"). Mirrors the web's
# SPECIALIST_TITLES (src/lib/format.js).
_SPECIALIST_TITLES = {
    "cardiology": "Cardiologist",
    "general medicine": "General Physician",
    "general practice": "General Practitioner",
    "paediatrics": "Paediatrician",
    "pediatrics": "Pediatrician",
    "dermatology": "Dermatologist",
    "obstetrics & gynaecology (ob-gyn)": "Gynaecologist",
    "obstetrics & gynaecology": "Gynaecologist",
    "ob-gyn": "Gynaecologist",
    "gynaecology": "Gynaecologist",
    "orthopaedics": "Orthopaedic Surgeon",
    "orthopedics": "Orthopedic Surgeon",
    "endocrinology": "Endocrinologist",
    "diabetology": "Diabetologist",
    "psychiatry": "Psychiatrist",
    "ent": "ENT Specialist",
    "ophthalmology": "Ophthalmologist",
    "physiotherapy": "Physiotherapist",
    "dentistry": "Dentist",
    "ayurveda": "Ayurvedic Doctor",
    "homeopathy": "Homeopathic Doctor",
    "nutrition": "Nutritionist",
    "general surgery": "General Surgeon",
}

# Address parts that aren't a place people search by.
_NOT_A_PLACE = {
    "india", "andhra pradesh", "assam", "bihar", "chhattisgarh", "goa", "gujarat", "haryana", "himachal pradesh",
    "jharkhand", "karnataka", "kerala", "madhya pradesh", "maharashtra", "odisha", "punjab", "rajasthan", "tamil nadu",
    "telangana", "uttar pradesh", "uttarakhand", "west bengal", "delhi ncr",
}
_ENGLISH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,&'()/-]*$")


def specialist_title(specialization: str | None) -> str:
    value = (specialization or "").strip()
    if not value:
        return ""
    known = _SPECIALIST_TITLES.get(value.lower())
    if known:
        return known
    if value.lower().endswith("ology"):
        return value[:-5] + "ologist"
    return value


def is_english_keyword(text: str) -> bool:
    return bool(_ENGLISH.match(text.strip()))


def _places(address: str | None) -> tuple[str, str]:
    """(area, city) from a free-form clinic address: its last two parts that name a place,
    without PIN codes, house numbers or the state. Either may be empty."""
    parts = []
    for raw in (address or "").split(","):
        part = re.sub(r"\b\d{6}\b|\b\d+\b", "", raw).strip(" -.")
        if part and is_english_keyword(part) and part.lower() not in _NOT_A_PLACE and not re.search(r"\d", part):
            parts.append(part)
    if not parts:
        return "", ""
    city = parts[-1]
    area = parts[-2] if len(parts) > 1 else ""
    return area, city


def location_keywords(specialization: str | None, clinic_name: str | None, clinic_address: str | None) -> list[str]:
    """Up to MAX_SUGGESTED_KEYWORDS search phrases from the doctor's profile, in English. Empty
    without a city to name: a keyword without a place doesn't help local search."""
    area, city = _places(clinic_address)
    if not city:
        return []
    title = specialist_title(specialization) if is_english_keyword(specialist_title(specialization) or "-") else ""
    clinic = (clinic_name or "").strip()
    candidates = [
        f"{title} in {city}" if title else "",
        f"{title} in {area}" if title and area else "",
        f"{clinic} {city}" if clinic and is_english_keyword(clinic) else "",
        f"{(specialization or '').strip()} clinic in {city}" if title and is_english_keyword(specialization or "") else "",
        f"Doctor in {city}",
    ]
    out: list[str] = []
    for keyword in candidates:
        if keyword and keyword.lower() not in {k.lower() for k in out}:
            out.append(keyword)
    return out[:MAX_SUGGESTED_KEYWORDS]


def _hashtag_phrase(tag: str) -> str:
    """'#HeartHealth' -> 'Heart health'; '#bp_check' -> 'Bp check'. Empty if not English."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", tag.strip().lstrip("#")).replace("_", " ").split()
    phrase = " ".join(words).lower().capitalize()
    return phrase if phrase and is_english_keyword(phrase) and len(phrase) <= MAX_KEYWORD_LENGTH - 20 else ""


def topic_keywords(hashtags: list[str] | None, clinic_address: str | None) -> list[str]:
    """Up to MAX_TOPIC_KEYWORDS search phrases from what the caption is about (the topics the
    caption model tagged it with), tied to the clinic's city when there is one, e.g.
    'Heart health Pune'."""
    _, city = _places(clinic_address)
    out: list[str] = []
    for tag in hashtags or []:
        phrase = _hashtag_phrase(tag)
        keyword = f"{phrase} {city}" if phrase and city and city.lower() not in phrase.lower() else phrase
        if keyword and keyword.lower() not in {k.lower() for k in out}:
            out.append(keyword)
    return out[:MAX_TOPIC_KEYWORDS]


def keyword_suggestions(
    specialization: str | None, clinic_name: str | None, clinic_address: str | None, hashtags: list[str] | None = None
) -> list[str]:
    """The ready-made keywords the studio offers: the doctor's location ones, then ones from
    the caption's subject."""
    out = location_keywords(specialization, clinic_name, clinic_address)
    for keyword in topic_keywords(hashtags, clinic_address):
        if keyword.lower() not in {k.lower() for k in out}:
            out.append(keyword)
    return out


def keywords_line(keywords: list[str]) -> str:
    return f"{KEYWORDS_MARK} " + " | ".join(keywords) if keywords else ""


# The old stock disclaimer (DoctorSettings' first default) in each language it was written in.
_STOCK_DISCLAIMERS = {"educational only", "केवल शैक्षिक जानकारी के लिए", "केवळ शैक्षणिक माहितीसाठी"}


def is_stock_disclaimer(text: str) -> bool:
    return text.strip().lower() in _STOCK_DISCLAIMERS


def without_stock_disclaimer(caption: str) -> str:
    """A caption saved before the stock disclaimer was dropped, without its line."""
    if not caption:
        return caption
    lines = [line for line in caption.split("\n") if not is_stock_disclaimer(line)]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
