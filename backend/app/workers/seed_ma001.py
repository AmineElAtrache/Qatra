"""Load demo farmer and advisor accounts. The MA-001 example stays on the web demo page.

This script does not create a plot. A plot drawn in the app is the one that
gets weather and satellite. If an older seed stored MA-001 on the demo farmer,
that row is removed so it is not calculated with the real plots.
"""

import json

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.domain.models import Farmer, Message, Plot, Recommendation
from app.services.explain import last_stored_state_path


def _ensure_user(
    db,
    *,
    email: str,
    password: str,
    full_name: str,
    role: str,
) -> Farmer:
    user = db.query(Farmer).filter(Farmer.email == email).first()
    if user:
        if user.role != role:
            user.role = role
            db.commit()
            db.refresh(user)
        return user
    user = Farmer(
        email=email,
        password_hash=hash_password(password),
        full_name=full_name,
        role=role,
        notify_opt_in=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def main() -> None:
    db = SessionLocal()
    try:
        farmer = _ensure_user(
            db,
            email="farmer@example.com",
            password="demo-demo",
            full_name="Demo Farmer",
            role="farmer",
        )
        advisor = _ensure_user(
            db,
            email="advisor@example.com",
            password="demo-demo",
            full_name="Demo Advisor",
            role="advisor",
        )

        plot = db.query(Plot).filter(Plot.public_id == "MA-001").first()
        if plot is not None and plot.owner_id == farmer.id:
            db.query(Recommendation).filter(Recommendation.plot_id == plot.id).delete()
            db.query(Message).filter(Message.plot_id == plot.id).delete()
            db.delete(plot)
            db.commit()
            _clear_demo_snapshot()
            print("Removed stored example plot MA-001 from the demo farmer.")
        elif plot is not None:
            print("MA-001 belongs to another farmer; left untouched.")

        print("Roles ready:")
        print(f"  farmer  {farmer.email} / demo-demo  (role={farmer.role})")
        print(f"  advisor {advisor.email} / demo-demo  (role={advisor.role})")
        print("No default plot. Draw one in the app to get a live result.")
        print("MA-001 remains an example on the web /demo page only.")
    finally:
        db.close()


def _clear_demo_snapshot() -> None:
    """Drop the offline Ask snapshot when it still holds the example plot."""
    path = last_stored_state_path()
    if not path.exists():
        return
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if isinstance(state, dict) and state.get("plot_id") == "MA-001":
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
