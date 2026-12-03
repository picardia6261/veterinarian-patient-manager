import os
import sqlite3
from contextlib import closing
from pathlib import Path

import psycopg

import server


TABLE_COLUMNS = {
    "clients": ("id", "name", "phone", "email", "address", "created_at"),
    "patients": (
        "id", "client_id", "name", "species", "breed", "sex", "birth_date",
        "notes", "created_at",
    ),
    "appointments": (
        "id", "patient_id", "scheduled_at", "reason", "status", "created_at",
    ),
    "visits": (
        "id", "patient_id", "appointment_id", "visit_date", "anamnesis",
        "diagnoses_json", "treatment", "exam_json", "created_at",
    ),
}


def migrate(source_path):
    if not server.DATABASE_URL:
        raise RuntimeError("Set DATABASE_URL to the target PostgreSQL connection string.")
    if not source_path.is_file():
        raise FileNotFoundError(f"SQLite database not found: {source_path}")

    server.initialize_database()
    with closing(sqlite3.connect(source_path)) as source, closing(
        psycopg.connect(server.DATABASE_URL)
    ) as target:
        source.row_factory = sqlite3.Row
        with target:
            for table in TABLE_COLUMNS:
                if target.execute(f"SELECT EXISTS (SELECT 1 FROM {table})").fetchone()[0]:
                    raise RuntimeError(
                        f"Target table '{table}' is not empty; migration stopped without copying data."
                    )

            counts = {}
            for table, columns in TABLE_COLUMNS.items():
                column_list = ", ".join(columns)
                placeholders = ", ".join(["%s"] * len(columns))
                rows = source.execute(
                    f"SELECT {column_list} FROM {table} ORDER BY id"
                )
                count = 0
                for row in rows:
                    target.execute(
                        f"INSERT INTO {table} ({column_list}) VALUES ({placeholders})",
                        tuple(row[column] for column in columns),
                    )
                    count += 1
                counts[table] = count

            for table, count in counts.items():
                if count:
                    target.execute(
                        f"""
                        SELECT setval(
                            pg_get_serial_sequence(%s, 'id'),
                            (SELECT MAX(id) FROM {table}),
                            TRUE
                        )
                        """,
                        (table,),
                    )

    for table, count in counts.items():
        print(f"Migrated {count} {table} row(s).")


if __name__ == "__main__":
    source_path = Path(
        os.environ.get(
            "PETEMR_DB_PATH",
            Path(__file__).resolve().parent / "data" / "petemr.sqlite3",
        )
    )
    migrate(source_path)
