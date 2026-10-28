"""Vercel entry point: vercel.json routes every request here, to the same FastAPI app
uvicorn serves locally."""

from app.main import app  # noqa: F401
