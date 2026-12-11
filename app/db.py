from fastapi import Request
from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.backend_auth import sub_from_bearer
from app.config import settings
from app.tenant_auth import loese_owner_sub
from app.tenant_context import current_owner_sub

engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False} if "sqlite" in settings.DATABASE_URL else {},
    echo=False,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_conn, _connection_record):
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    # Der Tagestakt (Thread) haelt beim Neu-Abstimmen die Schreibsperre, waehrend
    # er das Lager abfragt (bis LAGER_TIMEOUT_SEC) und vierzehn Tage durchrechnet.
    # Mit der Vorgabe von 5 s scheiterte ein gleichzeitiger Request mit
    # "database is locked"; 30 s laesst ihn warten.
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db(request: Request) -> Session:  # type: ignore[misc]
    authorization = request.headers.get("authorization", "")
    if authorization.startswith("Bearer "):
        owner_sub = sub_from_bearer(authorization)
    else:
        owner_sub = loese_owner_sub(request)

    db = SessionLocal()
    db.info["owner_sub"] = owner_sub
    # Auch im Request-Kontext ablegen, damit App-zu-App-Calls (LagerAdapter →
    # lager) den echten Nutzer-Sub als X-Saganta-Sub propagieren (Multiuser).
    # set() OHNE reset(): FastAPI führt den yield-Cleanup u.U. in einem anderen
    # Context aus → reset(token) würfe "created in a different Context". Der Wert
    # wird bei jedem Request neu gesetzt (vor jeder LagerAdapter-Nutzung), daher
    # kein Leak; Default bleibt None → headerless → DEFAULT_OWNER_SUB.
    current_owner_sub.set(owner_sub)
    try:
        yield db  # type: ignore[misc]
    finally:
        db.close()
