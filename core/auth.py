import os
from dataclasses import dataclass
from dotenv import load_dotenv
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from jwt import PyJWKClient

load_dotenv()

TENANT_ID = os.getenv("ENTRA_TENANT_ID", "")
CLIENT_ID = os.getenv("ENTRA_CLIENT_ID", "")

JWKS_URL = f"https://login.microsoftonline.com/{TENANT_ID}/discovery/v2.0/keys"
ISSUER = f"https://login.microsoftonline.com/{TENANT_ID}/v2.0"

_bearer = HTTPBearer(auto_error=True)
_jwk_client = PyJWKClient(JWKS_URL)


@dataclass
class UserContext:
    oid: str
    email: str
    roles: list[str]
    tenant_id: str


def get_current_user(
    creds: HTTPAuthorizationCredentials = Depends(_bearer),
) -> UserContext:
    token = creds.credentials
    try:
        signing_key = _jwk_client.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=CLIENT_ID,
            issuer=ISSUER,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired token: {exc}",
        ) from exc

    return UserContext(
        oid=claims.get("oid", "unknown"),
        email=claims.get("preferred_username") or claims.get("email", "unknown"),
        roles=claims.get("roles", []),
        tenant_id=claims.get("tid", TENANT_ID),
    )


def require_role(*allowed_roles: str):
    def _checker(user: UserContext = Depends(get_current_user)) -> UserContext:
        if not any(role in user.roles for role in allowed_roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires one of roles: {allowed_roles}. Found: {user.roles}",
            )
        return user

    return _checker