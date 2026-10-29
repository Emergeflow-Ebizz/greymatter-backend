import logging
import os

import anthropic
import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.exceptions import PlanUpgradeRequiredError, QuotaExceededError, WebOnlyFeatureError
from app.services.providers.content_generation.anthropic_provider import AnthropicGenerationError
from app.services.providers.image_generation.base import ImageGenerationError
from app.services.providers.news.base import NewsProviderError
from app.services.providers.storage.local_provider import DEFAULT_ROOT as LOCAL_STORAGE_ROOT
from app.services.providers.translation.base import TranslationError
from app.services.two_factor import TwoFactorError

logger = logging.getLogger("app")

app = FastAPI(title=settings.app_name)

_UNEXPECTED = "Something went wrong on our side, so that didn't finish. Nothing was saved or charged. Please try again."


async def _catch_everything(request: Request, call_next):
    # Any error no handler below knows about. Added before CORS, so it sits inside it: the
    # answer carries CORS headers and the browser shows this message, instead of a bare 500
    # it can't read ("Can't reach the server"). The request's transaction was never
    # committed, so nothing it did is kept.
    try:
        return await call_next(request)
    except Exception:
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(status_code=500, content={"detail": _UNEXPECTED, "code": "server_error"})


app.add_middleware(BaseHTTPMiddleware, dispatch=_catch_everything)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if settings.storage_provider == "local":
    # Serves whatever LocalStorageProvider writes (photos, logos, generated images) back
    # out over HTTP - not used when STORAGE_PROVIDER=s3. If the directory can't be
    # created (a read-only file system), the API still starts and uploads fail until
    # STORAGE_PROVIDER=s3.
    try:
        os.makedirs(LOCAL_STORAGE_ROOT, exist_ok=True)
    except OSError:
        logger.warning("Can't create %s (read-only file system?); set STORAGE_PROVIDER=s3 for uploads", LOCAL_STORAGE_ROOT)
    else:
        app.mount("/static", StaticFiles(directory=LOCAL_STORAGE_ROOT), name="static")


@app.exception_handler(QuotaExceededError)
async def quota_exceeded_handler(request: Request, exc: QuotaExceededError) -> JSONResponse:
    return JSONResponse(status_code=402, content={"detail": exc.message})


@app.exception_handler(PlanUpgradeRequiredError)
async def plan_upgrade_handler(request: Request, exc: PlanUpgradeRequiredError) -> JSONResponse:
    return JSONResponse(status_code=403, content={"detail": exc.message, "required_tier": exc.required_tier})


@app.exception_handler(TwoFactorError)
async def two_factor_handler(request: Request, exc: TwoFactorError) -> JSONResponse:
    content: dict = {"detail": exc.message, "code": exc.code}
    headers = None
    if exc.retry_after is not None:
        content["retry_after"] = exc.retry_after
        headers = {"Retry-After": str(exc.retry_after)}
    return JSONResponse(status_code=exc.status_code, content=content, headers=headers)


@app.exception_handler(WebOnlyFeatureError)
async def web_only_handler(request: Request, exc: WebOnlyFeatureError) -> JSONResponse:
    # `detail` stays a plain string: both clients already show `detail` verbatim in their
    # error alerts, so the mobile app displays the "use the web" message with no changes.
    return JSONResponse(
        status_code=403, content={"detail": exc.message, "code": "web_only", "web_url": exc.web_url}
    )


@app.exception_handler(TranslationError)
@app.exception_handler(NewsProviderError)
async def upstream_provider_handler(request: Request, exc: Exception) -> JSONResponse:
    # A real provider (Sarvam, Claude web search) failed. Nothing was committed, so no
    # credits were spent; the message never contains a key.
    return JSONResponse(status_code=502, content={"detail": str(exc)})


@app.exception_handler(ImageGenerationError)
async def image_generation_handler(request: Request, exc: ImageGenerationError) -> JSONResponse:
    logger.warning("Image generation failed on %s: %s", request.url.path, exc)
    return JSONResponse(status_code=502, content={"detail": str(exc), "code": "image_service"})


@app.exception_handler(AnthropicGenerationError)
@app.exception_handler(anthropic.APIError)
async def content_generation_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Content generation failed on %s: %s: %s", request.url.path, type(exc).__name__, exc)
    busy = isinstance(exc, (anthropic.APITimeoutError, anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError))
    detail = (
        "The writing service is busy right now, so the content couldn't be written. Nothing was saved or charged. "
        "Please try again in a minute."
        if busy else
        "The writing service couldn't finish the content this time. Nothing was saved or charged. Please try again."
    )
    if isinstance(exc, anthropic.AuthenticationError):
        detail = "The writing service rejected the app's API key. Nothing was saved or charged. Check ANTHROPIC_API_KEY."
    return JSONResponse(status_code=502, content={"detail": detail, "code": "writing_service"})


@app.exception_handler(httpx.HTTPError)
async def upstream_http_handler(request: Request, exc: httpx.HTTPError) -> JSONResponse:
    logger.warning("An outside service failed on %s: %s: %s", request.url.path, type(exc).__name__, exc)
    return JSONResponse(status_code=502, content={
        "detail": "An outside service didn't answer, so that didn't finish. Nothing was saved or charged. Please try again.",
        "code": "upstream",
    })


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(api_router, prefix=settings.api_v1_prefix)
