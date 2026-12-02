"""Container entrypoint for the IKAWAL web app.

Seeds the SQLite database from the bundled dataset once (the container root
filesystem is read-only, so the database lives under /tmp) and then serves the
Flask app with gunicorn on port 8000.
"""
import os
import subprocess
import sys
from pathlib import Path

DB = os.environ.get("IKAWAL_DB", "/tmp/ikawal.db")

if not Path(DB).exists():
    print(f"Seeding {DB} from the bundled dataset...", flush=True)
    subprocess.run([sys.executable, "-m", "app.main", "import"], check=False)

os.execvp("gunicorn", [
    "gunicorn",
    "--bind", "0.0.0.0:8000",
    "--workers", os.environ.get("WEB_CONCURRENCY", "2"),
    "--timeout", "210",
    "--access-logfile", "-",
    "--error-logfile", "-",
    "app.main:app",
])
