from .catalog import seed_catalog
from .db import SessionLocal


if __name__ == "__main__":
    with SessionLocal() as db:
        seed_catalog(db)
