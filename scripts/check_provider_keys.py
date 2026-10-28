"""Ad-hoc connectivity check for the real provider API keys sitting in .env.

Not part of the app - it just proves each key authenticates and gets a real response
back (Anthropic is called with ANTHROPIC_MODEL, the model the app will use), using only
the standard library so it runs without installing the app dependencies. Once a key
passes, scripts/smoke_generation.py runs the app's own provider pipeline with it.

Usage: python scripts/check_provider_keys.py
"""

import json
import urllib.error
import urllib.request
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def load_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip()
    return env


def mask(secret: str) -> str:
    return f"{secret[:8]}…{secret[-4:]}" if len(secret) > 14 else "***"


def request(method: str, url: str, headers: dict[str, str], body: dict | None = None) -> tuple[int, str]:
    data = json.dumps(body).encode() if body is not None else None
    # Replicate's Cloudflare rejects urllib's default "Python-urllib" agent (error 1010).
    headers = {"User-Agent": "medscribe-key-check/1.0", **headers}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()
    except urllib.error.URLError as exc:
        return 0, str(exc.reason)


def check_anthropic(key: str, model: str) -> None:
    print(f"\nAnthropic ({mask(key)}) - model {model}")
    status, body = request(
        "POST",
        "https://api.anthropic.com/v1/messages",
        {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        {
            "model": model,
            # Room for a thinking block before the reply on models that think by default.
            "max_tokens": 1024,
            "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
        },
    )
    if status == 200:
        try:
            blocks = json.loads(body)["content"]
            text = next((b["text"] for b in blocks if b.get("type") == "text"), None)
            print(f"  OK (200) - model replied: {text!r}")
        except (KeyError, json.JSONDecodeError):
            print(f"  OK (200) but response shape unexpected: {body[:300]}")
    else:
        print(f"  FAILED ({status}): {body[:300]}")


def check_replicate(token: str) -> None:
    print(f"\nReplicate ({mask(token)})")
    status, body = request("GET", "https://api.replicate.com/v1/account", {"Authorization": f"Bearer {token}"})
    if status == 200:
        try:
            account = json.loads(body)
            print(f"  OK (200) - authenticated as: {account.get('username')} ({account.get('type')})")
        except json.JSONDecodeError:
            print(f"  OK (200) but response shape unexpected: {body[:300]}")
    else:
        print(f"  FAILED ({status}): {body[:300]}")


def check_sarvam(key: str) -> None:
    print(f"\nSarvam ({mask(key)})")
    status, body = request(
        "POST",
        "https://api.sarvam.ai/translate",
        {"api-subscription-key": key, "content-type": "application/json"},
        {"input": "Check your blood pressure.", "source_language_code": "en-IN", "target_language_code": "hi-IN",
         "model": "sarvam-translate:v1", "mode": "formal", "numerals_format": "international"},
    )
    if status == 200:
        try:
            print(f"  OK (200) - translated: {json.loads(body)['translated_text']!r}")
        except (json.JSONDecodeError, KeyError):
            print(f"  OK (200) but response shape unexpected: {body[:300]}")
    else:
        print(f"  FAILED ({status}): {body[:300]}")


def check_gnews(key: str) -> None:
    print(f"\nGNews ({mask(key)})")
    status, body = request("GET", f"https://gnews.io/api/v4/top-headlines?category=health&lang=en&max=1&apikey={key}", {})
    if status == 200:
        try:
            print(f"  OK (200) - {json.loads(body).get('totalArticles', 0)} health articles available")
        except json.JSONDecodeError:
            print(f"  OK (200) but response shape unexpected: {body[:300]}")
    else:
        print(f"  FAILED ({status}): {body[:300]}")


def main() -> None:
    env = load_env(ENV_PATH)
    # Checks the model the app will actually call (ANTHROPIC_MODEL), not a stand-in.
    anthropic_model = env.get("ANTHROPIC_MODEL") or "claude-sonnet-5-5"
    checks = {
        "ANTHROPIC_API_KEY": lambda key: check_anthropic(key, anthropic_model),
        "REPLICATE_API_TOKEN": check_replicate,
        "SARVAM_API_KEY": check_sarvam,
        "GNEWS_API_KEY": check_gnews,
    }
    ran_any = False
    for var, check in checks.items():
        value = env.get(var, "")
        if value:
            ran_any = True
            check(value)
        else:
            print(f"\n{var}: not set, skipping")
    if not ran_any:
        print("No real provider keys found in .env")


if __name__ == "__main__":
    main()
