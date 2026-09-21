# MedScribe API

Backend for the MedScribe web and mobile apps: a tool for doctors to plan, generate and
approve patient-education marketing content (carousels, single posts, reels, video scripts,
images) and export it to Instagram/Facebook.

Stack: FastAPI (async) + PostgreSQL (SQLAlchemy 2.0 async) + Alembic + JWT auth, containerized
with Docker. All AI/payment/social integrations run in this repo, but they run against **mock
providers** until real API keys arrive - see "Plugging in real providers" below.

## Running it

```bash
cp .env.example .env          # fill in JWT_SECRET_KEY for anything beyond local dev
docker compose build
docker compose up -d postgres
docker compose run --rm api alembic upgrade head
docker compose run --rm api python -m scripts.seed
docker compose up -d api
```

The API is on `http://localhost:8010` (mapped from container port 8000 - 8000 was already
taken by another local service on this machine; change the `ports:` mapping in
`docker-compose.yml` if that's no longer true on yours). Interactive docs: `/docs`. Health
check: `/health`.

To generate a new migration after changing models:

```bash
docker compose build api   # bake the model change into the image first
docker compose run --rm api alembic revision --autogenerate -m "message"
```

Autogenerate does not know about the `use_alter` foreign key between `content_projects` and
`weekly_plan_days` (a genuine circular reference - a project can point back at the weekly-plan
day it came from, and that day points at the project it produced). If a future migration
touches either table, check the generated file places `weekly_plan_day_id`'s FK as a separate
`op.create_foreign_key(...)` call after both tables exist, the way the initial migration does.

## Plugging in real providers

Every external integration sits behind an interface in `app/services/providers/<kind>/base.py`,
with a `MockXProvider` as the default implementation and a `registry.py` that picks one based on
an env var. Nothing outside the provider package needs to change when you add a real adapter:

| Capability | Interface | Env var | Credentials (`.env`) |
|---|---|---|---|
| Idea/strategy/caption/script text | `content_generation/base.py` | `CONTENT_PROVIDER` | `OPENAI_API_KEY` (or whichever LLM you pick) |
| Image generation | `image_generation/base.py` | `IMAGE_PROVIDER` | `STABILITY_API_KEY` (or equivalent) |
| Billing/checkout | `payment/base.py` | `PAYMENT_PROVIDER` | `RAZORPAY_KEY_ID` / `RAZORPAY_KEY_SECRET` (mockups price in INR; Stripe is the alternative) |
| Export to Instagram/Facebook | `social_publish/base.py` | `SOCIAL_PROVIDER` | `META_APP_ID` / `META_APP_SECRET` |

To wire up a real one: write `app/services/providers/<kind>/<name>_provider.py` implementing the
ABC, add one `if` branch in that package's `registry.py`, fill in the credential(s) in `.env`,
and flip the matching `*_PROVIDER` var. No endpoint or schema changes needed.

The payment provider must never receive or store a raw card number/CVC - always redirect to the
provider's own hosted checkout page.

## Data model at a glance

- **Doctor** - account/profile/clinic details, plan tier, security flags, active sessions.
- **PlanDefinition** - static FREE/PRO/PREMIUM catalog (credits, images, storage, unlocked template tiers).
- **UsageQuota** / **UsageLedgerEntry** - running totals + an append-only spend log, enforced by `app/services/usage_service.py`.
- **WeeklyPlan** / **WeeklyPlanDay** - the 7-day idea calendar; a day can be accepted or regenerated (costs credits).
- **ContentProject** / **ContentAsset** - the generation pipeline: Draft -> strategy approval (spends credits, generates all assets) -> In Review -> Approve (requires reviewed + all assets ready) -> Export.
- **Template** - the template library, gated by plan tier.
- **TrendingTopic** - read-only inspiration feed.
- **Notification** / **NotificationSettings** - per-doctor feed and channel preferences.
- **DoctorSettings** - profile/content/brand/app preference groups.

## Endpoints

All routes are under `/api/v1` and (aside from `/auth/*`) require `Authorization: Bearer <access_token>`.

- `auth`: register, login, refresh
- `users/me`: profile, security settings, active sessions
- `plans`: plan catalog, current usage, checkout
- `weekly-plan`: current week, accept/regenerate a day
- `projects`: create, list, get, approve strategy, regenerate an asset, mark reviewed, approve, export
- `templates`: library with per-doctor unlock status
- `trending`: trending topic feed
- `notifications`: feed + preferences
- `settings`: profile/content/brand/app preferences

Full request/response shapes are in `/docs` (OpenAPI), which is the contract the web and mobile
frontends should build against.

## Smoke-tested

`docker compose up`, migration, seed, and a full run through register -> login -> create project
-> approve strategy (assets generate) -> mark reviewed -> approve -> export, plus the plan-gating
(402/403) paths, were all exercised manually against this build and pass.
