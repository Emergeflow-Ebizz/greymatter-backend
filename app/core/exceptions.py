class QuotaExceededError(Exception):
    """Raised when a doctor has exhausted credits or images for the billing period."""

    def __init__(self, message: str):
        self.message = message


class PlanUpgradeRequiredError(Exception):
    """Raised when an action needs a higher plan tier than the doctor currently has (upsell)."""

    def __init__(self, message: str, required_tier: str):
        self.message = message
        self.required_tier = required_tier


class WebOnlyFeatureError(Exception):
    """Raised when the mobile app calls a web-only feature (the Content Studio). `message`
    is shown to the doctor as-is, so it tells them where to go instead."""

    def __init__(self, message: str, web_url: str):
        self.message = message
        self.web_url = web_url


class ReauthRequiredError(Exception):
    """A security change that needs the current password, which was missing or wrong.
    Answered 403 {"detail": message, "code": "reauth_required"}."""

    def __init__(self, message: str = "Your current password isn't right."):
        self.message = message
