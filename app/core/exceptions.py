class QuotaExceededError(Exception):
    """Raised when a doctor has exhausted credits or images for the billing period."""

    def __init__(self, message: str):
        self.message = message


class PlanUpgradeRequiredError(Exception):
    """Raised when an action needs a higher plan tier than the doctor currently has (upsell)."""

    def __init__(self, message: str, required_tier: str):
        self.message = message
        self.required_tier = required_tier
