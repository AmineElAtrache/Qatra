from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator

from app.api.v1 import api_router
from app.core.config import settings
from app.services.prithvi_client import manage_prithvi_client


@asynccontextmanager
async def lifespan(application: FastAPI):
    async with manage_prithvi_client(application, settings):
        yield

if settings.production and (len(settings.jwt_secret) < 32 or settings.satellite_demo_fallback):
    raise RuntimeError("Production requires a strong JWT_SECRET and live satellite data")
app = FastAPI(title="Qatra API", version=settings.engine_version, lifespan=lifespan,
              openapi_url=None if settings.production else "/openapi.json")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "X-Qatra-Overlay-Bounds", "X-Qatra-Overlay-Observed-At",
        "X-Qatra-Raster-Bounds", "X-Qatra-Observed-At", "X-Qatra-Raster-CRS",
    ],
)
app.include_router(api_router)
Instrumentator().instrument(app).expose(app, include_in_schema=False)


@app.get("/")
def root() -> dict[str, str]:
    return {"name": "Qatra", "docs": "/docs", "health": "/api/v1/health"}
