from fastapi import FastAPI

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.modules.connectors.registry import build_documented_provider_registry


def create_app() -> FastAPI:
    configure_logging()
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="FlipHQ Marketing Data Integration Platform Control Plane",
    )

    @app.get("/health/live", tags=["health"])
    def health_live() -> dict[str, str]:
        return {"status": "ok", "env": settings.app_env}

    @app.get("/api/v1/catalog/providers", tags=["catalog"])
    def list_providers() -> dict[str, object]:
        registry = build_documented_provider_registry(settings)
        return {
            "providers": [cap.model_dump(mode="json") for cap in registry.values()],
        }

    return app


app = create_app()
