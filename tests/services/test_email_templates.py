"""Grey Matter's code emails: branded, personal, safe, and readable as plain text too."""

from app.services.email_templates import LOGO_CID, sign_in_email, verification_email


def test_the_sign_up_email_is_branded_and_personal():
    email = verification_email("Dr. Kavya Rao", "482917", 10)
    assert email.subject == "Your Grey Matter verification code: 482917"
    assert "Welcome to Grey Matter" in email.html and "Hi Dr. Kavya Rao," in email.html
    assert ">482917<" in email.html and "Expires in 10 minutes" in email.html
    assert f'src="cid:{LOGO_CID}"' in email.html and email.images[0].cid == LOGO_CID
    assert email.images[0].data[:4] == bytes([0x89]) + b"PNG"
    assert "MedScribe" not in email.html + email.text
    # The plain version says the same thing.
    assert email.text.startswith("Hi Dr. Kavya Rao,") and "482917" in email.text and "10 minutes" in email.text


def test_the_sign_in_email_says_which_device_asked():
    email = sign_in_email("Dr. Kavya Rao", "305716", 10, device="Chrome on Windows")
    assert email.subject == "Your Grey Matter sign-in code: 305716"
    assert "Finish signing in to Grey Matter" in email.html and "Chrome on Windows" in email.html
    assert "Requested from: Chrome on Windows." in email.text
    assert "Device" not in sign_in_email("Dr. Rao", "305716", 10).html  # no device, no row


def test_names_are_escaped_and_a_missing_name_still_greets():
    email = verification_email('<script>alert("x")</script>', "111222", 10)
    assert "<script>" not in email.html and "&lt;script&gt;" in email.html
    assert "Hi," in verification_email("there", "111222", 10).html
