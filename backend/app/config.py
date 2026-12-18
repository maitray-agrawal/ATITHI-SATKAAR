from __future__ import annotations

import os
import secrets
from dataclasses import dataclass


def _resolve_jwt_secret() -> str:
    auth_mode = os.getenv("AUTH_MODE", "jwt")
    env_secret = os.getenv("JWT_SECRET", "").strip()
    if auth_mode == "cognito":
        return ""
    return env_secret or secrets.token_urlsafe(32)


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables."""

    app_name: str = "ATITHI-SATKAAR (अतिथि-सत्कार)"
    resource_slug: str = "atithi-satkaar"
    solver_budget_seconds: float = float(os.getenv("SOLVER_BUDGET_SECONDS", "20.0"))
    storage_backend: str = os.getenv("STORAGE_BACKEND", "local")  # "local" | "dynamodb"
    local_state_path: str = os.getenv(
        "LOCAL_STATE_PATH",
        os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "state.json"),
    )
    dynamodb_table_name: str = os.getenv("DYNAMODB_TABLE_NAME", "atithi-satkaar-state")
    dynamodb_endpoint_url: str | None = os.getenv("DYNAMODB_ENDPOINT_URL") or None
    aws_region: str = os.getenv("AWS_REGION", "ap-south-1")
    auth_mode: str = os.getenv("AUTH_MODE", "jwt")  # "jwt" | "cognito"
    jwt_secret: str = _resolve_jwt_secret()
    cognito_user_pool_id: str = os.getenv("COGNITO_USER_POOL_ID", "")
    cognito_app_client_id: str = os.getenv("COGNITO_APP_CLIENT_ID", "")
    cognito_judge_username: str = os.getenv("COGNITO_JUDGE_USERNAME", "")
    cognito_judge_password: str = os.getenv("COGNITO_JUDGE_PASSWORD", "")
    max_request_bytes: int = int(os.getenv("MAX_REQUEST_BYTES", str(256 * 1024)))
    cors_allow_origins: tuple[str, ...] = tuple(
        origin.strip()
        for origin in os.getenv(
            "CORS_ALLOW_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173",
        ).split(",")
        if origin.strip()
        and origin.strip() != "*"
        and origin.strip().startswith(("https://", "http://"))
    )


settings = Settings()
