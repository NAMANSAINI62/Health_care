from typing import Optional
from fastapi import Request, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from database.connection import get_db
from database.models import User
from auth.security import decode_access_token

# Optional scheme so requests without Authorization header can authenticate via HttpOnly cookie
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


async def get_current_user(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db)
) -> User:

    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    # 1. First prioritize HttpOnly cookie 'access_token', fallback to Authorization header
    raw_token = request.cookies.get("access_token") or token
    if not raw_token:
        raise credentials_exception

    payload = decode_access_token(raw_token)
    if payload is None:
        raise credentials_exception

    # Prioritize unique user_id from JWT payload (multiple accounts can share a username)
    user_id = payload.get("id")
    username: str | None = payload.get("sub")
    if user_id is not None:
        query = select(User).where(User.id == int(user_id))
    elif username is not None:
        query = select(User).where(User.username == username)
    else:
        raise credentials_exception

    result = await db.execute(query)
    user = result.scalars().first()

    if user is None:
        raise credentials_exception

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is deactivated"
        )

    return user


async def require_qa_manager(current_user: User = Depends(get_current_user)) -> User:
    """Strict RBAC guard: allows only qa_manager or admin roles; normal users receive 403 Forbidden."""
    if getattr(current_user, "role", "user") not in ("qa_manager", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. QA Manager or Admin privileges required."
        )
    return current_user
