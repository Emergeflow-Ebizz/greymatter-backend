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
| Asset storage | `storage/base.py` | `STORAGE_PROVIDER` | `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_REGION` / `AWS_S3_BUCKET` / `AWS_S3_URL` |
| Health-news discovery | `news/base.py` | `NEWS_PROVIDER` | `ANTHROPIC_API_KEY` (`claude`) or `GNEWS_API_KEY` (`gnews`) |

To wire up a real one: write `app/services/providers/<kind>/<name>_provider.py` implementing the
ABC, add one `if` branch in that package's `registry.py`, fill in the credential(s) in `.env`,
and flip the matching `*_PROVIDER` var. No endpoint or schema changes needed.

The payment provider must never receive or store a raw card number/CVC - always redirect to the
provider's own hosted checkout page.

Three real adapters exist and are ready to use, but stay off by default (`mock`/`local` until you
flip the env var): `AnthropicContentProvider` (`CONTENT_PROVIDER=anthropic`), `ReplicateFluxImageProvider`
(`IMAGE_PROVIDER=replicate` - downloads FLUX's temporary output and re-uploads it through the
storage provider so the URL stored on the asset is permanent), `ClaudeNewsProvider`
(`NEWS_PROVIDER=claude` - Claude's server-side web search on the same Anthropic key; an article
is kept only if its URL was in the search results the API returned), and `GNewsProvider`
(`NEWS_PROVIDER=gnews`).

Content in Hindi or Marathi is written by the content provider in that language from the start:
ideas, hooks, the strategy, every asset and Content Studio language versions alike. Nothing is
machine-translated. The stock caption disclaimer has a fixed Hindi and Marathi wording; one the
doctor wrote is used as written.

For local runs, `scripts\run_local.ps1 -RealProviders` switches the real providers on with the
keys in `.env` while keeping the local database and storage.

### Activating the real providers

1. Fill in `ANTHROPIC_API_KEY` (and `REPLICATE_API_TOKEN` if you want real images) in `.env`, and pick `ANTHROPIC_MODEL` - any current model works, e.g.
   `claude-sonnet-5-5` or `claude-opus-5-5`. The adapter asks for its tool with
   `tool_choice: auto` rather than forcing it, because forced tool use returns a 400 on current
   models.
2. `python scripts/check_provider_keys.py` - proves each key authenticates (one tiny call each).
3. `python scripts/smoke_generation.py --topic "Blood pressure basics"` - runs the exact
   strategy-approval pipeline (one Claude call for the whole package) with real keys and prints
   every asset. Add `--image scan.png` to send reference images, `--images replicate` for real
   FLUX images, `--weekly-plan --news claude` for the weekly plan, `--language Hindi`
   for Hindi copy. No database is touched; each run spends real
   API credit.
4. Flip `CONTENT_PROVIDER=anthropic`, `IMAGE_PROVIDER=replicate` and `NEWS_PROVIDER=claude` and
   restart.

Claude sees the doctor's reference images (uploaded on Create) as image blocks in the content
package call, and uses them only to steer the image specs' visual direction.

### The content workflow

`Discover -> 10 topics -> 7-day plan -> doctor accepts -> create content -> Claude -> FLUX -> S3 ->
review -> approve -> export`, exactly two text-model calls per cycle:

1. **`GET /weekly-plan`** (first call of the week) - `news/registry.get_news_provider()` fetches 10
   real articles for the doctor's specialization, then **one** `generate_weekly_plan()` call has
   Claude pick and order 7 of them (never inventing a topic - `WeeklyPlanDay` stores each day's
   source article title/description/url/name/published-at for provenance).
2. **`POST /projects/{id}/strategy/approve`** - **one** `generate_content_package()` call returns
   every asset's text (caption, script, carousel copy) plus every image spec the project needs;
   one parallel `generate_images_from_specs()` batch (via `app/services/content_package_pipeline.py`)
   covers all of them in a single image-generation pass. Per-asset regeneration afterward
   intentionally stays call-by-call (regenerating one asset shouldn't regenerate the other five).

Storage is the one provider category with a real (not just mock) default: `STORAGE_PROVIDER=local`
writes to `./data/storage` on disk, which is fine for dev but isn't durable. Flip to
`STORAGE_PROVIDER=s3` once the AWS S3 credentials below are filled in - `S3StorageProvider` is
already implemented against `boto3`, nothing left to write.

### Features the web app no longer offers

They are switched off in `app/core/config.py` (and `.env`), not removed, so projects made with
them keep loading, regenerating and exporting. `app/core/features.py` holds the checks.

| Switch | Default | What it stops |
|---|---|---|
| `DISABLED_CONTENT_TYPES` | `["Video script", "Images", "Single Post"]` | New projects, ideas, drafts, the default format and templates of these types |
| `ALL_CONTENT_TYPE_ENABLED` | `false` | "All" as a new project's choice (the web picks types together instead) |
| `REGENERATE_ALL_ENABLED` | `false` | `POST /projects/{id}/regenerate` (answers 410) |
| `SINGLE_EXPORT_DESTINATION` | `true` | Exporting to more than one destination in one request |

Export also follows the web project page: Instagram and Facebook get only the pictures
(carousel, post, images) and the caption without hashtags; a reel or video script is only ever
saved to the device, and content with no pictures can't be posted.

## AWS setup

Two independent pieces, each switched on purely by filling in `.env` - no code changes needed
either way.

**S3 (asset storage).** Fill in `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION`,
`AWS_S3_BUCKET`, and set `STORAGE_PROVIDER=s3`. `AWS_S3_URL` is optional - set it to a CloudFront
(or other CDN) domain if assets should be served from there instead of the bucket's own
`https://<bucket>.s3.amazonaws.com` URL. In production, prefer an IAM role over static keys and
just leave `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` blank - `S3StorageProvider` falls back to
boto3's default credential chain when they're unset.

**RDS (PostgreSQL), IAM authentication only - there is no `RDS_PASSWORD` field.** `DATABASE_URL`
is what SQLAlchemy actually connects with, and it resolves in this order:
1. If `DATABASE_URL` is set directly, that's used as-is (full override - add query params,
   point at a replica, whatever's needed). It never contains a password when IAM auth is active.
2. Otherwise, if `RDS_HOST`, `RDS_DATABASE`, and `RDS_USERNAME` are all set, the URL is built from
   them automatically (`RDS_PORT` defaults to `5432` if left blank) - always against the
   **write** endpoint, and with no password segment.
3. Otherwise, it falls back to local Docker Postgres (unaffected by any of this - see below).

With `RDS_IAM_AUTH=true` (the default) and the resolved `DATABASE_URL` actually pointing at
`RDS_HOST`, `app/core/db.py` wires two things onto the SQLAlchemy engine:
- a `do_connect` event listener (`app/core/rds_iam.py`) that calls
  `boto3.client("rds").generate_db_auth_token(...)` and injects the result as the connection
  password - fresh, on every new physical connection the pool opens, since tokens expire after
  15 minutes and are never cached or stored.
- a TLS context on `connect_args["ssl"]`, since AWS requires TLS for IAM database auth.

The IAM-authenticated database user (`RDS_USERNAME`) needs the `rds_iam` role granted in Postgres
(`GRANT rds_iam TO <user>;`) and the caller's AWS identity needs `rds-db:connect` IAM permission
on that DB resource - this backend only generates and presents the token, it doesn't grant the
underlying AWS/DB permissions.

`RDS_READ_HOST` and `RDS_CLUSTER_IDENTIFIER` are stored on `Settings` but not read anywhere yet -
they're reserved for read/write splitting later. Running via `docker compose up` is unaffected
either way: `docker-compose.yml` pins the `api` service's `DATABASE_URL` to the local `postgres`
container regardless of what's in `.env`, so local dev always uses local Postgres, and
`should_use_rds_iam_auth()` explicitly checks the *resolved* `DATABASE_URL` (not just whether
`RDS_HOST` is set) so the IAM/TLS wiring correctly stays off in that case. The RDS resolution
matters when running the app outside that compose file (e.g. deployed to AWS), where whatever
sets the process environment controls which endpoint gets used.

## Data model at a glance

- **Doctor** - account/profile/clinic details, plan tier, security flags, active sessions.
- **PlanDefinition** - static FREE/PRO/PREMIUM catalog (credits, images, storage, unlocked template tiers).
- **UsageQuota** / **UsageLedgerEntry** - running totals + an append-only spend log, enforced by `app/services/usage_service.py`.
- **WeeklyPlan** / **WeeklyPlanDay** - the 7-day idea calendar; a day can be accepted or regenerated (costs credits).
- **ContentProject** / **ContentAsset** - the generation pipeline: Draft -> strategy approval (spends credits, generates all assets) -> In Review -> Approve (requires reviewed + all assets ready; optionally via Awaiting Approval, the doctor's email approval) -> Export.
- **ProjectReferenceImage** - images attached on Create; the bytes live in storage, and they're sent to Claude when assets are generated.
- **Template** - the template library, gated by plan tier.
- **TrendingTopic** - read-only inspiration feed.
- **Notification** / **NotificationSettings** - per-doctor feed and channel preferences.
- **ApprovalRequest** / **ApprovalItem** - one approval email and the doctor's decision on each project in it.
- **DoctorSettings** - profile/content/brand/app preference groups.

## Endpoints

All routes are under `/api/v1` and (aside from register, login and refresh) require `Authorization: Bearer <access_token>`.
Access tokens carry their session id, so revoking a session or logging out rejects that device's
access token immediately, not just its next refresh.

- `auth`: register, login, refresh, logout (revokes the caller's own session)
- `users/me`: profile, security settings, active sessions
- `plans`: plan catalog, current usage, checkout
- `weekly-plan`: current week, accept/regenerate a day, move a day to another weekday (swaps the two)
- `projects`: create, list, get, add/remove reference images (up to 5, before strategy approval), approve strategy, regenerate an asset, mark reviewed, approve, export
- `templates`: library with per-doctor unlock status
- `trending`: trending topic feed
- `notifications`: feed, unread count, mark one or all read, preferences
- `approvals`: send one or more In Review projects to the doctor in one email (`POST /approvals`);
  the link opens a **public** review page (`GET`/`POST /approvals/review/{token}`, no sign-in: the
  token is the key, and only its SHA-256 is stored) where each project is approved (same credits as
  in-app approval) or sent back with a comment. Projects wait as `Awaiting Approval`; any edit, a
  newer email, or approving in the app ("Skip, I'm the doctor") withdraws the ask. Links expire
  after 14 days (410).
- `settings`: profile/content/brand/app preferences
- `studio`: the **web-only** Content Studio. `GET /studio/access` works from any client and says
  whether to open it (`available`) or what to tell the doctor (`message`); every other studio
  route answers a mobile caller with `403 {"detail": "...sign in to MedScribe on the web at
  <WEB_APP_URL>...", "code": "web_only", "web_url": ...}`. The platform is recorded on the session
  at login (`client_platform` in the body, an `X-Client-Platform` header, or inferred: the web
  app's `device_label: "Web browser"` / a browser User-Agent vs. React Native's okhttp/CFNetwork).

Full request/response shapes are in `/docs` (OpenAPI), which is the contract the web and mobile
frontends should build against.

## Running tests

```bash
pip install -r requirements-dev.txt
docker compose up -d postgres
DATABASE_URL=postgresql+asyncpg://medscribe:medscribe@localhost:5432/medscribe RDS_IAM_AUTH=false \
  STORAGE_PROVIDER=local CONTENT_PROVIDER=mock IMAGE_PROVIDER=mock NEWS_PROVIDER=mock \
  pytest tests/ --deselect tests/core/test_database_config.py
pytest tests/core/test_database_config.py   # without those overrides - it asserts on defaults
```

The API tests use a separate `medscribe_test` database on a **local** Postgres (created on first
run). `tests/conftest.py` refuses to start against any other host, so a `.env` pointing at RDS can
never have tests create or wipe a database there - override `DATABASE_URL` as above. No test hits
a real network: AWS, storage and the Anthropic SDK are mocked (the provider tests run the real
SDK against a mock HTTP transport), and generation uses the mock providers.

## Smoke-tested

`docker compose up`, migration, seed, and a full run through register -> login -> create project
-> approve strategy (assets generate) -> mark reviewed -> approve -> export, plus the plan-gating
(402/403) paths, were all exercised manually against this build and pass.
