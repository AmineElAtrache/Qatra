import time
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy.exc import IntegrityError
from app.core.config import settings
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import create_access_token, hash_password, verify_password
from app.domain.models import Farmer

router = APIRouter()

# Simple in-memory rate limit for public auth routes (Backend seat).
_AUTH_HITS: dict[str, list[float]] = defaultdict(list)
_AUTH_WINDOW_S = 60.0
_AUTH_MAX = 20


def _rate_limit(request: Request) -> None:
    ip = request.client.host if request.client else "unknown"
    now = time.time()
    hits = [t for t in _AUTH_HITS[ip] if now - t < _AUTH_WINDOW_S]
    if len(hits) >= _AUTH_MAX:
        raise HTTPException(status_code=429, detail="Too many auth attempts")
    hits.append(now)
    _AUTH_HITS[ip] = hits


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10)
    full_name: str = Field(default="", max_length=120)
    role: str = "farmer"

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str) -> str:
        if not value.strip() or len(value.encode()) > 72:
            raise ValueError("Password must be nonblank and at most 72 UTF-8 bytes")
        return value


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str


@router.post("/register", response_model=TokenOut)
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)) -> TokenOut:
    _rate_limit(request)
    if settings.production and body.email.casefold() in {"farmer@example.com", "advisor@example.com"}:
        raise HTTPException(status_code=400, detail="Email already registered")
    if db.query(Farmer).filter(Farmer.email == body.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    if body.role not in {"farmer", "advisor"}:
        raise HTTPException(status_code=400, detail="Invalid role")
    farmer = Farmer(
        email=body.email,
        password_hash=hash_password(body.password),
        full_name=body.full_name,
        role=body.role,
    )
    db.add(farmer)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email already registered") from None
    db.refresh(farmer)
    token = create_access_token(str(farmer.id), {"role": farmer.role, "email": farmer.email})
    return TokenOut(access_token=token, role=farmer.role)


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)) -> TokenOut:
    _rate_limit(request)
    farmer = db.query(Farmer).filter(Farmer.email == body.email).first()
    demo = settings.production and body.email.casefold() in {"farmer@example.com", "advisor@example.com"}
    if demo or not farmer or len(body.password.encode()) > 72 or not verify_password(body.password, farmer.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bad credentials")
    token = create_access_token(str(farmer.id), {"role": farmer.role, "email": farmer.email})
    return TokenOut(access_token=token, role=farmer.role)
