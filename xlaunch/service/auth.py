"""业务系统 Bearer JWT 和管理台登录会话。"""

from datetime import UTC, datetime, timedelta
from hmac import compare_digest, digest
from typing import Annotated

import jwt
from fastapi import Cookie, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import TypeAdapter, ValidationError
from sqlmodel import Session

from xlaunch.schema.database import System
from xlaunch.schema.harness import SystemId
from xlaunch.service.database import DatabaseDep
from xlaunch.setting import AdminConfig, load_admin_config

ALGORITHM = "HS256"
ADMIN_AUDIENCE = "xlaunch-admin"
ADMIN_COOKIE = "xlaunch_admin"
ADMIN_COOKIE_PATH = "/api/admin"
ADMIN_SESSION = timedelta(hours=8)
system_id_adapter = TypeAdapter(SystemId)
bearer = HTTPBearer(auto_error=False)
AdminConfigDep = Annotated[AdminConfig, Depends(load_admin_config)]


def authenticate_system(
    authorization: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    engine: DatabaseDep,
) -> str:
    unauthorized = HTTPException(
        status_code=401,
        detail="Invalid or missing system JWT.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if authorization is None:
        raise unauthorized
    token = authorization.credentials
    try:
        claims = jwt.decode(token, options={"verify_signature": False})
        system_id = system_id_adapter.validate_python(claims.get("iss"))
        with Session(engine) as session:
            system = session.get(System, system_id)
            if system is None:
                raise unauthorized
            secret = system.jwt_secret
        jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            issuer=system_id,
            options={"require": ["iss", "exp"]},
        )
    except (jwt.InvalidTokenError, ValidationError, TypeError, OverflowError) as exc:
        raise unauthorized from exc
    return system_id


SystemDep = Annotated[str, Depends(authenticate_system)]


def admin_key(config: AdminConfig) -> bytes:
    # 修改密码时也让此前签发的 Cookie 失效。
    return digest(
        config.jwt_secret.get_secret_value().encode(),
        config.password.get_secret_value().encode(),
        "sha256",
    )


def login_admin(
    request: Request,
    response: Response,
    config: AdminConfig,
    username: str,
    password: str,
) -> None:
    username_matches = compare_digest(username.encode(), config.username.encode())
    password_matches = compare_digest(
        password.encode(), config.password.get_secret_value().encode()
    )
    if not (username_matches and password_matches):
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    token = jwt.encode(
        {
            "sub": config.username,
            "aud": ADMIN_AUDIENCE,
            "exp": datetime.now(UTC) + ADMIN_SESSION,
        },
        admin_key(config),
        algorithm=ALGORITHM,
    )
    response.set_cookie(
        ADMIN_COOKIE,
        token,
        max_age=int(ADMIN_SESSION.total_seconds()),
        path=ADMIN_COOKIE_PATH,
        secure=request.url.scheme == "https",
        httponly=True,
        samesite="strict",
    )


def authenticate_admin(
    config: AdminConfigDep,
    token: Annotated[str | None, Cookie(alias=ADMIN_COOKIE)] = None,
) -> None:
    if token is not None:
        try:
            jwt.decode(
                token,
                admin_key(config),
                algorithms=[ALGORITHM],
                audience=ADMIN_AUDIENCE,
                subject=config.username,
                options={"require": ["sub", "aud", "exp"]},
            )
            return
        except jwt.InvalidTokenError:
            pass
    raise HTTPException(status_code=401, detail="Admin login required.")
