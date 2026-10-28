import pytest

from app.core.client_platform import detect_client_platform

_CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"
_IOS_SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile Safari/604.1"


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        # Explicit signals always win, in this order.
        ({"explicit": "android", "header": "web", "user_agent": _CHROME}, "android"),
        ({"header": "iOS", "user_agent": _CHROME}, "ios"),
        # What the web app sends today.
        ({"device_label": "Web browser", "user_agent": _CHROME}, "web"),
        ({"user_agent": _CHROME}, "web"),
        # A phone browser is still the web app, not the native app.
        ({"user_agent": _IOS_SAFARI}, "web"),
        # What the React Native app's fetch sends today.
        ({"user_agent": "okhttp/4.12.0"}, "android"),
        ({"user_agent": "MedScribe/1 CFNetwork/1568.100.1 Darwin/24.0.0"}, "ios"),
        # Junk explicit values are ignored rather than trusted.
        ({"explicit": "desktop", "user_agent": "okhttp/4.12.0"}, "android"),
        ({}, "unknown"),
        ({"user_agent": "python-httpx/0.28.1"}, "unknown"),
    ],
)
def test_detect_client_platform(kwargs: dict, expected: str):
    assert detect_client_platform(**kwargs) == expected
