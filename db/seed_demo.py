"""Create a demo company with sample records and two sign-ins.

Run after ``alembic upgrade head``. The records reuse the ids from ``db/seed.py``,
so the dashboard starts with the same customers and jobs the AI agents see.
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from sqlalchemy.orm import Session  # noqa: E402

from core.security import hash_password  # noqa: E402
from db.models import (  # noqa: E402
    Customer,
    Engineer,
    Invoice,
    Job,
    Tenant,
    Ticket,
    User,
)
from db.seed import seed_database  # noqa: E402

TENANT_ID = "demo"
PASSWORD = "demo-password"  # noqa: S105 - local demo only


def _date(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def seed_demo(session: Session) -> bool:
    """Add the demo company. Returns ``False`` when it already exists."""

    if session.get(Tenant, TENANT_ID) is not None:
        return False

    source = sqlite3.connect(":memory:")
    seed_database(source)
    source.row_factory = sqlite3.Row

    def rows(table: str) -> list[sqlite3.Row]:
        return source.execute(f"SELECT * FROM {table}").fetchall()

    skills: dict[str, list[str]] = {}
    for row in rows("engineer_skills"):
        skills.setdefault(row["engineer_id"], []).append(row["skill"])

    session.add(Tenant(id=TENANT_ID, name="Demo Company", slug="demo"))
    session.flush()
    for row in rows("customers"):
        session.add(
            Customer(
                id=row["id"],
                tenant_id=TENANT_ID,
                name=row["name"],
                email=row["email"],
                phone=row["phone"],
            )
        )
    for row in rows("engineers"):
        session.add(
            Engineer(
                id=row["id"],
                tenant_id=TENANT_ID,
                name=row["name"],
                email=row["email"],
                skills=skills.get(row["id"], []),
            )
        )
    session.flush()
    for row in rows("jobs"):
        session.add(
            Job(
                id=row["id"],
                tenant_id=TENANT_ID,
                customer_id=row["customer_id"],
                title=row["title"],
                description=row["description"],
                status=row["status"],
                priority=row["priority"],
                assigned_engineer_id=row["assigned_engineer_id"],
                scheduled_at=_date(row["scheduled_at"]),
            )
        )
    session.flush()
    for row in rows("invoices"):
        session.add(
            Invoice(
                id=row["id"],
                tenant_id=TENANT_ID,
                customer_id=row["customer_id"],
                job_id=row["job_id"],
                amount=Decimal(str(row["amount"])),
                status=row["status"],
                due_date=_date(row["due_date"]),
            )
        )
    for row in rows("tickets"):
        session.add(
            Ticket(
                id=row["id"],
                tenant_id=TENANT_ID,
                customer_id=row["customer_id"],
                intent=row["intent"],
                status=row["status"],
                priority=row["priority"],
            )
        )
    source.close()

    password_hash = hash_password(PASSWORD)
    session.add(
        User(
            tenant_id=TENANT_ID,
            email="admin@example.com",
            password_hash=password_hash,
            role="TENANT_ADMIN",
        )
    )
    session.add(
        User(
            tenant_id=TENANT_ID,
            customer_id="customer-1",
            email="ada@example.com",
            password_hash=password_hash,
            role="CUSTOMER",
        )
    )
    session.commit()
    return True


def main() -> None:
    """Seed the database the application is configured to use."""

    from db.session import _SessionLocal

    with _SessionLocal() as session:
        created = seed_demo(session)
    if not created:
        print("The demo company already exists.")
        return
    print(f"Created the demo company. Sign in with the password '{PASSWORD}':")
    print("  admin@example.com  staff dashboard")
    print("  ada@example.com    customer chat")


if __name__ == "__main__":
    main()
