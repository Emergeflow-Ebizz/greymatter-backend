"""What good patient-education content looks like in each specialty the apps offer
(SPECIALIZATIONS in the web app's src/lib/format.js).

The system prompt is one for everyone (and cached), so the notes for the doctor's own
specialty travel with each request instead, as part of the doctor's brief. They steer the
writing (the distinctions a specialist makes, the questions their patients bring, what
their content must never do), never give the model facts to repeat.
"""

_NOTES: dict[str, str] = {
    "psychiatry": (
        "Name conditions by their real names (depression, generalised anxiety, panic disorder, OCD, bipolar "
        "disorder, ADHD, insomnia, alcohol or other substance use) and make the distinction a psychiatrist "
        "makes between an ordinary low mood, worry or habit and a condition: how long it lasts and how much it "
        "gets in the way of work, sleep, study or relationships. Say what care actually looks like: an "
        "assessment that is a conversation, talking therapies such as CBT, and medicines with what to expect "
        "from them (antidepressants usually take a few weeks to help, are not habit-forming in the way people "
        "fear, and are stopped gradually with the doctor, never suddenly; some sleeping and anxiety tablets can "
        "be habit-forming and are usually meant for short-term use). Lifestyle steps support treatment, they "
        "don't replace it. Speak to the worries Indian patients and families bring: what people will say, "
        "'tablets will change my personality', 'it's only weakness or overthinking', and family members "
        "unsure how to help."
    ),
    "paediatrics": (
        "Write for parents and carers, about the child's age group (newborn, toddler, school-age, teen). Make "
        "the distinctions a paediatrician makes: what is normal for the age, what can be watched at home and "
        "the warning signs that mean seeing the doctor today. Never give medicine doses: children's doses go "
        "by weight and are set by their doctor. Vaccines follow the national schedule; don't cast doubt on them."
    ),
    "obstetrics & gynaecology": (
        "Be specific about the life stage (periods, PCOS, fertility, pregnancy by trimester, after birth, "
        "menopause) and make the distinctions a gynaecologist makes: what is common, what needs a check-up and "
        "the warning signs in pregnancy that need care the same day. Write about intimate topics plainly and "
        "without embarrassment or blame. Nothing about medicines in pregnancy except that they are checked "
        "with the doctor first. Never anything about the sex of a baby before birth."
    ),
    "dermatology": (
        "Write for Indian skin and hair: how conditions look on brown skin, pigmentation, acne marks, fungal "
        "infections in humid weather. Make the distinctions a dermatologist makes (types of acne, what is "
        "fungal and what is not). Warn against steroid creams used without a prescription and mixes bought "
        "over the counter. Never promise results or show before-and-after comparisons."
    ),
    "dentistry": (
        "Make the distinctions a dentist makes: sensitivity versus decay, gum bleeding as an early warning, "
        "when a tooth can be saved. Be practical about technique (how to brush and clean between teeth), "
        "children's teeth, and common habits such as tobacco and gutkha with their effect on the mouth. "
        "Explain what a treatment such as a root canal or a scaling actually involves, to ease fear of it."
    ),
    "physiotherapy": (
        "Be specific about the problem and the movement: which joint or muscle, which activity, how to do an "
        "exercise safely (position, how many, when to stop). Say which pain is expected soreness and which "
        "signs mean stopping and getting checked. Exercises are general examples, not a personal plan."
    ),
    "ayurveda": (
        "Present Ayurvedic practice honestly and calmly: daily routine, diet and seasonal habits explained in "
        "Ayurveda's own terms, without cure claims. Never advise stopping or replacing prescribed medicines, "
        "and say herbal products are taken with the practitioner's guidance and bought from licensed sources, "
        "because they can interact with other medicines."
    ),
    "cardiology": (
        "Make the distinctions a cardiologist makes: chest pain that needs emergency care versus other causes, "
        "what BP and cholesterol numbers mean in general terms, what tests such as an ECG or echo show. Heart "
        "attack warning signs always come with going to the emergency at once, by calling 112."
    ),
    "endocrinology": (
        "Be specific about the gland and the condition (thyroid, diabetes, PCOS, obesity, bone health) and "
        "what the tests measure, explained plainly. Hormone and thyroid medicines are taken as prescribed, at "
        "the right time of day, and never adjusted on one's own."
    ),
    "diabetology": (
        "Be practical and specific to Indian meals and routines: what raises sugar, what HbA1c means, how to "
        "recognise low sugar and what to do, foot and eye checks. Never adjust insulin or tablets in the "
        "content: doses are set with the doctor."
    ),
    "ent": (
        "Make the distinctions an ENT specialist makes: a cold versus sinusitis, wax versus infection, when "
        "hearing loss, a nosebleed or a sore throat needs a check. Warn against ear buds and home remedies put "
        "in the ear."
    ),
    "ophthalmology": (
        "Be specific about the condition and the age group (screen strain, cataract, glaucoma, diabetic eye "
        "checks, children's eyesight). Say which eye symptoms are emergencies (sudden loss of vision, pain with "
        "redness, an injury) and warn against eye drops used without a prescription, especially steroid drops."
    ),
    "orthopaedics": (
        "Be specific about the bone or joint and the cause (injury, wear, posture, bone density). Make the "
        "distinctions an orthopaedic doctor makes: rest and home care versus a fracture or a problem that "
        "needs a scan. Explain what treatments such as physiotherapy, injections or surgery involve, plainly."
    ),
    "general medicine": (
        "Cover the everyday conditions a physician sees (fever, infections, BP, sugar, thyroid, anaemia, "
        "seasonal illness) with the distinctions a physician makes: what can be managed at home, what needs a "
        "test and the warning signs that need urgent care. Warn against antibiotics without a prescription."
    ),
}

# The names a doctor might type for the same specialty.
_ALIASES = {
    "psychiatrist": "psychiatry", "mental health": "psychiatry", "psychology": "psychiatry",
    "pediatrics": "paediatrics", "paediatrician": "paediatrics", "pediatrician": "paediatrics",
    "obstetrics & gynaecology (ob-gyn)": "obstetrics & gynaecology", "ob-gyn": "obstetrics & gynaecology",
    "obgyn": "obstetrics & gynaecology", "gynaecology": "obstetrics & gynaecology", "gynecology": "obstetrics & gynaecology",
    "obstetrics": "obstetrics & gynaecology", "dermatologist": "dermatology", "dental": "dentistry", "dentist": "dentistry",
    "physio": "physiotherapy", "physiotherapist": "physiotherapy", "cardiologist": "cardiology",
    "endocrinologist": "endocrinology", "diabetes": "diabetology", "diabetologist": "diabetology",
    "ear, nose and throat": "ent", "otolaryngology": "ent", "eye": "ophthalmology", "ophthalmologist": "ophthalmology",
    "orthopedics": "orthopaedics", "orthopaedic": "orthopaedics", "orthopedic": "orthopaedics",
    "general practice": "general medicine", "family medicine": "general medicine", "internal medicine": "general medicine",
    "physician": "general medicine",
}


def specialty_notes(specialization: str | None) -> str:
    """The writing notes for a specialty, or "" for one without notes (the system prompt's
    general rules still apply)."""
    key = " ".join((specialization or "").lower().split())
    if not key:
        return ""
    key = _ALIASES.get(key, key)
    if key in _NOTES:
        return _NOTES[key]
    # A longer free-text entry ("Consultant Psychiatrist", "Paediatric dentistry").
    for name in _NOTES:
        if name != "ent" and name in key:
            return _NOTES[name]
    for alias, name in _ALIASES.items():
        if len(alias) > 4 and alias in key:
            return _NOTES[name]
    return ""
