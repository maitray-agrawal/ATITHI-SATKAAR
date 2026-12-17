from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

import boto3
import jwt
from botocore.exceptions import ClientError
from fastapi import Header, HTTPException, Request, status
from jwt import PyJWKClient

from .config import settings


@dataclass(frozen=True)
class CallerIdentity:
    """Verified caller identity derived exclusively from JWT claims."""

    owner_id: str
    is_judge_demo: bool
    auth_source: str


@lru_cache(maxsize=4)
def _get_jwk_client(jwks_url: str) -> PyJWKClient:
    return PyJWKClient(jwks_url)


def issue_signed_token(
    owner_id: str,
    *,
    is_judge_demo: bool = False,
    ttl_seconds: int = 3600,
    secret: str | None = None,
) -> str:
    """Issue a signed expiring HS256 JWT (strictly disallowed in cognito mode)."""
    if settings.auth_mode == "cognito":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="HS256 token issuance is disabled in cognito mode.",
        )
    signing_secret = secret or settings.jwt_secret
    if not signing_secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="JWT signing secret is not configured.",
        )
    now = datetime.now(timezone.utc)
    payload = {
        "sub": owner_id,
        "judge_demo": is_judge_demo,
        "synthetic_only": is_judge_demo,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
    }
    return jwt.encode(payload, signing_secret, algorithm="HS256")


def issue_judge_demo_credentials() -> dict[str, Any]:
    """Issue a synthetic-only judge demo token.

    In `cognito` mode, authenticates a real Cognito demo user via InitiateAuth and
    NEVER falls back to HS256 or any default secret.
    """
    if settings.auth_mode == "cognito":
        if not (
            settings.cognito_app_client_id
            and settings.cognito_judge_username
            and settings.cognito_judge_password
        ):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Cognito judge demo user is not configured.",
            )
        try:
            client = boto3.client("cognito-idp", region_name=settings.aws_region)
            resp = client.initiate_auth(
                ClientId=settings.cognito_app_client_id,
                AuthFlow="USER_PASSWORD_AUTH",
                AuthParameters={
                    "USERNAME": settings.cognito_judge_username,
                    "PASSWORD": settings.cognito_judge_password,
                },
            )
            auth_res = resp.get("AuthenticationResult", {})
            token = auth_res.get("IdToken") or auth_res.get("AccessToken")
            if not token:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Cognito judge demo login did not return a token.",
                )
            return {
                "token": token,
                "token_type": "Bearer",
                "expires_in": int(auth_res.get("ExpiresIn", 3600)),
                "synthetic_only": True,
                "auth_mode": "cognito",
            }
        except ClientError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Judge demo authentication is temporarily unavailable.",
            ) from exc

    token = issue_signed_token("judge-demo-synthetic", is_judge_demo=True, ttl_seconds=3600)
    return {
        "token": token,
        "token_type": "Bearer",
        "expires_in": 3600,
        "synthetic_only": True,
        "auth_mode": settings.auth_mode,
    }


def _decode_cognito_jwt(token: str) -> dict[str, Any]:
    if not settings.cognito_user_pool_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication configuration error.",
        )
    issuer = (
        f"https://cognito-idp.{settings.aws_region}.amazonaws.com/"
        f"{settings.cognito_user_pool_id}"
    )
    jwks_url = f"{issuer}/.well-known/jwks.json"
    jwk_client = _get_jwk_client(jwks_url)
    try:
        signing_key = jwk_client.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=issuer,
            options={"verify_aud": False, "require": ["sub", "exp"]},
        )
        token_use = claims.get("token_use")
        if token_use == "access":
            if (
                settings.cognito_app_client_id
                and claims.get("client_id") != settings.cognito_app_client_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid authentication token.",
                )
        elif token_use == "id":
            if (
                settings.cognito_app_client_id
                and claims.get("aud") != settings.cognito_app_client_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid authentication token.",
                )
        else:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token.",
            )
        return claims
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has expired.",
        ) from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        ) from exc


def _decode_signed_jwt(token: str) -> dict[str, Any]:
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "exp"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has expired.",
        ) from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        ) from exc
    return claims


def get_caller_identity(
    request: Request,
    authorization: str | None = Header(default=None),
) -> CallerIdentity:
    """Authenticate caller exclusively via verified JWT token and extract owner_id (sub)."""
    if settings.auth_mode == "cognito":
        aws_event = request.scope.get("aws.event") or {}
        jwt_claims = (
            aws_event.get("requestContext", {})
            .get("authorizer", {})
            .get("jwt", {})
            .get("claims")
        )
        if jwt_claims:
            sub = str(jwt_claims.get("sub") or "").strip()
            if not sub:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid authentication token.",
                )
            is_demo = sub.startswith("judge-demo") or str(
                jwt_claims.get("custom:judge_demo", "")
            ).lower() == "true"
            return CallerIdentity(
                owner_id=sub,
                is_judge_demo=is_demo,
                auth_source="cognito-apigw",
            )

        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
            )
        token = authorization.split(" ", 1)[1].strip()
        claims = _decode_cognito_jwt(token)
        sub = str(claims.get("sub") or "").strip()
        if not sub:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token.",
            )
        is_demo = sub.startswith("judge-demo") or str(
            claims.get("custom:judge_demo", "")
        ).lower() == "true"
        return CallerIdentity(
            owner_id=sub,
            is_judge_demo=is_demo,
            auth_source="cognito-jwks",
        )

    # Local/test JWT mode: strictly requires valid, non-expired Bearer token
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    token = authorization.split(" ", 1)[1].strip()
    claims = _decode_signed_jwt(token)
    sub = str(claims.get("sub") or "").strip()
    if not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        )
    is_demo = bool(claims.get("judge_demo", False)) or sub.startswith("judge-demo")
    return CallerIdentity(
        owner_id=sub,
        is_judge_demo=is_demo,
        auth_source="signed-jwt",
    )
