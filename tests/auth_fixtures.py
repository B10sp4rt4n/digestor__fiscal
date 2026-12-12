"""Real active principals for HTTP tests; no login or network is involved."""
from app.models.user import User
from app.services.jwt_service import create_access_token


def auth_headers(db, role, tenant):
    User.__table__.create(db.get_bind(), checkfirst=True)
    username = "synthetic-" + tenant
    if not db.query(User).filter_by(username=username).first():
        db.add(User(username=username, tenant_id=tenant, role="superadmin",
                    hashed_password="unused-in-token-only-fixture", is_active=True))
        db.commit()
    return {"Authorization": "Bearer " + create_access_token({"sub": username, "tenant": tenant, "role": role})}
