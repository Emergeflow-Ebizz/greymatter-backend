"""Runs the app's real generation pipeline once against real provider keys, so you can see
actual output before flipping CONTENT_PROVIDER / IMAGE_PROVIDER / NEWS_PROVIDER in .env.

It calls exactly what POST /projects/{id}/strategy/approve calls (one content-model call
for the whole package, then one image-generation batch), through the app's own provider
registries - but never touches the database, storage, or any doctor data.

Every real call spends money: one Claude request per run, plus 9 images with
--images replicate, plus a news fetch (Claude web search or GNews) and one Claude request
with --weekly-plan, plus a few Sarvam requests with --translation sarvam and a non-English
--language.

Usage (from the repo root, with the app's dependencies installed):
    python scripts/smoke_generation.py --topic "Blood pressure basics"
    python scripts/smoke_generation.py --topic "Reading your ECG" --image path/to/scan.png --images replicate
    python scripts/smoke_generation.py --weekly-plan --news claude --specialization Cardiology
    python scripts/smoke_generation.py --language Hindi --translation sarvam
    python scripts/smoke_generation.py --content mock          # dry run, no keys needed
"""

import argparse
import asyncio
import json
import mimetypes
import os
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_MEDIA_TYPES = {"image/png", "image/jpeg", "image/webp"}


def _parse_args() -> argparse.Namespace:
    from app.models.enums import Language

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--content", choices=["anthropic", "mock"], default="anthropic")
    parser.add_argument("--images", choices=["mock", "replicate"], default="mock")
    parser.add_argument("--news", choices=["mock", "claude", "gnews"], default="mock")
    parser.add_argument("--translation", choices=["content", "sarvam"], default="content")
    parser.add_argument("--topic", default="Blood pressure basics")
    parser.add_argument("--content-type", default="Carousel")
    parser.add_argument("--audience", default="Patients (general)")
    parser.add_argument("--tone", default="Educational")
    parser.add_argument("--language", default="English", choices=[language.value for language in Language])
    parser.add_argument("--image", action="append", default=[], help="Reference image (png/jpeg/webp); repeatable")
    parser.add_argument("--weekly-plan", action="store_true", help="Also build a 7-day plan from news articles")
    parser.add_argument("--specialization", default="Cardiology")
    return parser.parse_args()


async def _run(args: argparse.Namespace) -> None:
    # Imported after the provider env vars are set, since settings are read on import.
    from app.core.config import settings
    from app.services.content_package_pipeline import generate_project_content
    from app.services.providers.common import ReferenceImage
    from app.services.providers.content_generation.registry import get_content_generation_provider
    from app.services.providers.image_generation.registry import get_image_generation_provider
    from app.services.providers.news.registry import get_news_provider

    content_provider = get_content_generation_provider()
    image_provider = get_image_generation_provider()
    model = settings.anthropic_model if args.content == "anthropic" else "mock"
    print(f"content={args.content} ({model})  images={args.images}  news={args.news}  translation={args.translation}",
          file=sys.stderr)

    references = []
    for path in args.image:
        media_type = mimetypes.guess_type(path)[0]
        if media_type not in _MEDIA_TYPES:
            sys.exit(f"{path}: only PNG, JPEG or WEBP reference images are supported")
        references.append(ReferenceImage(media_type=media_type, data=Path(path).read_bytes()))

    report: dict = {}
    if args.weekly_plan:
        articles = await get_news_provider().fetch_health_topics(args.specialization, count=10)
        plan = await content_provider.generate_weekly_plan(articles, args.specialization, day_count=7)
        report["news"] = [asdict(a) for a in articles]
        report["weekly_plan"] = [
            {"day_index": a.day_index, "label": a.label, "source": articles[a.source_index].title} for a in plan
        ]

    report["strategy"] = await content_provider.generate_strategy(args.topic, args.content_type, args.audience, args.tone)
    assets = await generate_project_content(
        content_provider, image_provider, args.topic, args.content_type, args.audience, args.tone, args.language,
        reference_images=references,
    )
    report["assets"] = {key.value: content for key, content in assets.items()}
    print(json.dumps(report, indent=2, ensure_ascii=False, default=lambda o: asdict(o)))


def main() -> None:
    args = _parse_args()
    os.environ["CONTENT_PROVIDER"] = args.content
    os.environ["IMAGE_PROVIDER"] = args.images
    os.environ["NEWS_PROVIDER"] = args.news
    os.environ["TRANSLATION_PROVIDER"] = args.translation
    os.environ["STORAGE_PROVIDER"] = "local"
    try:
        asyncio.run(_run(args))
    except ValueError as exc:  # a registry refusing to start without its key
        sys.exit(f"Not configured: {exc}")


if __name__ == "__main__":
    main()
