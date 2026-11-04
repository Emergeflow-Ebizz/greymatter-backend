import enum


class PlanTier(str, enum.Enum):
    FREE = "FREE"
    PRO = "PRO"
    PREMIUM = "PREMIUM"


class Language(str, enum.Enum):
    ENGLISH = "English"
    HINDI = "Hindi"
    MARATHI = "Marathi"


class ContentType(str, enum.Enum):
    CAROUSEL = "Carousel"
    SINGLE_POST = "Single Post"
    REEL_CONTENT = "Reel content"
    VIDEO_SCRIPT = "Video script"
    IMAGES = "Images"
    ALL = "All"
    """Every asset type at once; a single type generates only its own assets."""


class ProjectStatus(str, enum.Enum):
    DRAFT = "Draft"
    GENERATING = "Generating"
    IN_REVIEW = "In Review"
    AWAITING_APPROVAL = "Awaiting Approval"
    """Sent to the doctor by email for approval (app/api/v1/endpoints/approvals.py)."""
    APPROVED = "Approved"
    EXPORTED = "Exported"


class AssetKey(str, enum.Enum):
    CAROUSEL = "carousel"
    IMAGES = "images"
    REEL = "reel"
    SCRIPT = "script"
    CAPTION = "caption"
    POST = "post"


class AssetStatus(str, enum.Enum):
    GENERATING = "generating"
    READY = "ready"


class DayStatus(str, enum.Enum):
    SUGGESTED = "Suggested"
    ACCEPTED = "Accepted"


class ExportDestination(str, enum.Enum):
    INSTAGRAM = "instagram"
    FACEBOOK = "facebook"
    DEVICE = "device"


class SpendAction(str, enum.Enum):
    IDEA_SUGGESTION = "idea_suggestion"
    STRATEGY_APPROVAL = "strategy_approval"
    ASSET_REGENERATION = "asset_regeneration"
    CONTENT_APPROVAL = "content_approval"
    TRANSLATION = "translation"
    """A Content Studio language version (now written natively; the stored name is kept)."""
