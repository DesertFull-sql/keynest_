"""KeyNest — учебный сервис для хранения секретов проектов.

Весь бэкенд в одном файле: синхронные функции, глобальный engine,
обычные if/for. Так проект проще читать, когда его только начали.
"""

import hashlib
import hmac
import os
import secrets
from datetime import datetime
from functools import wraps
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import declarative_base, sessionmaker
from starlette.middleware.sessions import SessionMiddleware


BASE_DIR = Path(__file__).resolve().parent

# Настройки читаем из .env рядом с main.py, чтобы не хранить их в коде.
load_dotenv(BASE_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL", "")
SECRET_KEY = os.getenv("SECRET_KEY", "")
FERNET_KEY = os.getenv("FERNET_KEY", "")

# Все три значения обязательны: без них приложение не запустится.
# Короткий SECRET_KEY и заглушка из .env.example не подходят — ключ подписи
# должен быть своим, иначе cookie сессии можно подделать.
if (
    not DATABASE_URL
    or len(SECRET_KEY) < 32
    or SECRET_KEY == "change-me-to-a-random-string"
    or not FERNET_KEY
):
    raise RuntimeError(
        "Заполните DATABASE_URL, SECRET_KEY и FERNET_KEY в .env (см. README). "
        "SECRET_KEY должен быть не короче 32 символов и не совпадать с примером. "
        'Сгенерировать ключ: python -c "import secrets; print(secrets.token_hex(32))"'
    )

# Ключ Fernet шифрует значения секретов перед записью в базу.
fernet = Fernet(FERNET_KEY.encode())


engine = create_engine(DATABASE_URL, pool_pre_ping=True)
# pool_pre_ping проверяет соединение перед запросом: если базу перезапустили,
# SQLAlchemy возьмёт новое соединение, а не упадёт с «server closed the connection».
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


class User(Base):
    """Пользователь. Пароль храним как sha256 от соли и пароля."""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(128), nullable=False)
    salt = Column(String(64), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class Secret(Base):
    """Секрет пользователя. Значение лежит в базе только в зашифрованном виде."""

    __tablename__ = "secrets"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String(120), nullable=False)
    encrypted_value = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


# Для учебного проекта таблицы создаём прямо при старте.
# TODO: перейти на миграции, когда схема начнёт меняться.
Base.metadata.create_all(engine)


app = FastAPI(title="KeyNest")

# Сессия хранится в подписанной cookie, по умолчанию same_site="lax".
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def hash_password(password, salt):
    """Считаем sha256 от соли и пароля. Просто, но для урока достаточно."""
    return hashlib.sha256((salt + password).encode()).hexdigest()


def login_required(func):
    """Пускает дальше только тех, у кого в сессии есть user_id."""

    @wraps(func)
    def wrapper(request: Request, *args, **kwargs):
        if not request.session.get("user_id"):
            return RedirectResponse("/", status_code=303)
        return func(request, *args, **kwargs)

    return wrapper


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    db = SessionLocal()
    try:
        user = None
        user_id = request.session.get("user_id")
        if user_id:
            user = db.query(User).filter(User.id == user_id).first()

        error = request.query_params.get("error")
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={"request": request, "user": user, "error": error},
        )
    finally:
        db.close()


@app.post("/register")
def register(request: Request, email: str = Form(...), password: str = Form(...)):
    email = email.strip().lower()

    # Простые проверки без библиотек: адрес должен быть похож на email,
    # пароль — не короче восьми символов.
    if not email or "@" not in email or len(email) > 254:
        return RedirectResponse("/?error=email", status_code=303)
    if len(password) < 8:
        return RedirectResponse("/?error=password", status_code=303)

    db = SessionLocal()
    try:
        # Сначала ищем такой email, чтобы не ловить исключение уникальности.
        existing = db.query(User).filter(User.email == email).first()
        if existing:
            return RedirectResponse("/?error=exists", status_code=303)

        salt = secrets.token_hex(16)
        user = User(
            email=email,
            salt=salt,
            password_hash=hash_password(password, salt),
        )
        try:
            db.add(user)
            db.commit()
        except IntegrityError:
            # Два запроса на один email успели одновременно — второй отбиваем.
            db.rollback()
            return RedirectResponse("/?error=exists", status_code=303)
        db.refresh(user)
        # Чистим старую сессию, чтобы после входа не осталось чужого состояния.
        request.session.clear()
        request.session["user_id"] = user.id
    finally:
        db.close()

    return RedirectResponse("/profile", status_code=303)


@app.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...)):
    email = email.strip().lower()

    if not email or not password:
        return RedirectResponse("/?error=login", status_code=303)

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == email).first()
        if not user:
            return RedirectResponse("/?error=login", status_code=303)

        # Хеш считаем с той же солью, что сохранена у пользователя.
        # compare_digest сравнивает строки за одинаковое время.
        expected = hash_password(password, user.salt)
        if not hmac.compare_digest(expected, user.password_hash):
            return RedirectResponse("/?error=login", status_code=303)

        request.session.clear()
        request.session["user_id"] = user.id
    finally:
        db.close()

    return RedirectResponse("/profile", status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)


@app.get("/profile", response_class=HTMLResponse)
@login_required
def profile(request: Request):
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == request.session["user_id"]).first()
        # Сессия могла остаться от удалённого пользователя — тогда чистим её.
        if not user:
            request.session.clear()
            return RedirectResponse("/", status_code=303)
        user_secrets = (
            db.query(Secret)
            .filter(Secret.user_id == user.id)
            .order_by(Secret.created_at.desc())
            .all()
        )
        error = request.query_params.get("error")
        return templates.TemplateResponse(
            request=request,
            name="profile.html",
            context={
                "request": request,
                "user": user,
                "secrets": user_secrets,
                "error": error,
            },
            # Профиль не кешируем: в таблице лежат имена и, после «Показать», значения.
            headers={"Cache-Control": "no-store"},
        )
    finally:
        db.close()


@app.post("/secrets/create")
@login_required
def create_secret(
    request: Request,
    name: str = Form(...),
    value: str = Form(...),
):
    name = name.strip()
    # Название должно быть непустым и не длиннее 120 символов (как колонка в базе),
    # значение — не больше 64 КБ.
    if not name or len(name) > 120:
        return RedirectResponse("/profile?error=name", status_code=303)
    if len(value) > 65536:
        return RedirectResponse("/profile?error=big", status_code=303)

    db = SessionLocal()
    try:
        count = (
            db.query(Secret)
            .filter(Secret.user_id == request.session["user_id"])
            .count()
        )
        # На бесплатном тарифе больше пяти секретов хранить нельзя.
        # TODO: брать лимит из тарифа пользователя, когда появятся платные.
        if count >= 5:
            return RedirectResponse("/profile?error=limit", status_code=303)

        secret = Secret(
            user_id=request.session["user_id"],
            name=name,
            encrypted_value=fernet.encrypt(value.encode()).decode(),
        )
        db.add(secret)
        db.commit()
    finally:
        db.close()

    return RedirectResponse("/profile", status_code=303)


@app.get("/secrets/{secret_id}/reveal")
@login_required
def reveal_secret(request: Request, secret_id: int):
    db = SessionLocal()
    try:
        secret = (
            db.query(Secret)
            .filter(
                Secret.id == secret_id,
                Secret.user_id == request.session["user_id"],
            )
            .first()
        )
        if not secret:
            return JSONResponse({"error": "not found"}, status_code=404)

        try:
            value = fernet.decrypt(secret.encrypted_value.encode()).decode()
        except InvalidToken:
            # Ключ сменили или строка в базе испорчена. Шифротекст наружу не отдаём.
            return JSONResponse({"error": "unreadable"}, status_code=500)
    finally:
        db.close()

    # no-store: браузер и прокси не должны кешировать расшифрованное значение.
    return JSONResponse({"value": value}, headers={"Cache-Control": "no-store"})


@app.post("/secrets/{secret_id}/delete")
@login_required
def delete_secret(request: Request, secret_id: int):
    db = SessionLocal()
    try:
        secret = (
            db.query(Secret)
            .filter(
                Secret.id == secret_id,
                Secret.user_id == request.session["user_id"],
            )
            .first()
        )
        if secret:
            db.delete(secret)
            db.commit()
    finally:
        db.close()

    return RedirectResponse("/profile", status_code=303)
