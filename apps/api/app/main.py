from fastapi import FastAPI

from app.config import settings
from app.schemas import HealthResponse, MeResponse

app = FastAPI(title="Stakes API", version=settings.app_version)


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        service=settings.app_name,
        status="ok",
        version=settings.app_version,
    )


@app.get("/me", response_model=MeResponse)
def me() -> MeResponse:
    return MeResponse(
        user_id="00000000-0000-0000-0000-000000000000",
        email="local@example.com",
        profile_type="admin",
        active_platform_account_id=None,
        accessible_platform_account_ids=[],
    )

