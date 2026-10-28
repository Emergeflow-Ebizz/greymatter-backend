"""Works out which client app a request comes from: the web app, or the mobile app.

Neither client sends an explicit platform today, so this falls back to signals each one
already sends: the web app logs in with device_label "Web browser" from a real browser
(User-Agent "Mozilla/..."), while the React Native app's fetch identifies as CFNetwork
(iOS) or okhttp (Android). Clients can opt into being explicit with `client_platform`
on login/register or an `X-Client-Platform` header, which always wins.
"""

from typing import Literal

ClientPlatform = Literal["web", "ios", "android", "unknown"]

KNOWN_PLATFORMS: tuple[str, ...] = ("web", "ios", "android")
WEB_DEVICE_LABEL = "Web browser"


def detect_client_platform(
    explicit: str | None = None,
    header: str | None = None,
    device_label: str | None = None,
    user_agent: str | None = None,
) -> ClientPlatform:
    for value in (explicit, header):
        if value and value.strip().lower() in KNOWN_PLATFORMS:
            return value.strip().lower()  # type: ignore[return-value]

    if device_label == WEB_DEVICE_LABEL:
        return "web"

    agent = (user_agent or "").lower()
    if "okhttp" in agent or ("android" in agent and "mozilla" not in agent):
        return "android"
    if "cfnetwork" in agent or ("darwin" in agent and "mozilla" not in agent):
        return "ios"
    if agent.startswith("mozilla/"):
        return "web"
    return "unknown"
