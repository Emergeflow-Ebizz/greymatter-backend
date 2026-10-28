"""Vercel entry point: Vercel's FastAPI preset serves the `app` it finds here, the same
FastAPI app uvicorn serves locally."""

from app.main import app  # noqa: F401
