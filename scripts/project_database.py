"""A small PostgreSQL database that belongs to this project only.

It uses the PostgreSQL program already on this computer, but keeps its data in
data/live/postgres and its own port (5433). Other databases are not touched.

    python scripts/project_database.py start
    python scripts/project_database.py stop

The address and a random password are written to backend/.env. To use another PostgreSQL
server, put its DATABASE_URL there yourself. Then this script does nothing.
"""
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "data" / "live" / "postgres"
ENV_FILE = ROOT / "backend" / ".env"
PORT, USER, NAMES = 5433, "biogas", ("biogas", "biogas_test")


def program(name: str) -> str:
    found = shutil.which(name)
    if not found:
        places = Path("C:/Program Files/PostgreSQL").glob(f"*/bin/{name}.exe")
        found = max(places, key=lambda p: float(p.parts[-3]), default=None)
    if not found:
        sys.exit("PostgreSQL is not installed. Install it, or put a DATABASE_URL in backend/.env")
    return str(found)


def saved_url() -> str | None:
    if not ENV_FILE.exists():
        return None
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("DATABASE_URL="):
            return line.partition("=")[2].strip()
    return None


def is_ours(url: str | None) -> bool:
    return url is None or (urlsplit(url).hostname, urlsplit(url).port) == ("127.0.0.1", PORT)


def quiet(*command, **more) -> int:
    # The server keeps the handles it was started with, so it must not get a pipe.
    return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, **more).returncode


def running() -> bool:
    return FOLDER.exists() and quiet(program("pg_ctl"), "status", "-D", str(FOLDER)) == 0


def create():
    password = secrets.token_urlsafe(24)
    FOLDER.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        secret = Path(folder) / "password"
        secret.write_text(password, encoding="ascii")
        done = subprocess.run(
            [program("initdb"), "-D", str(FOLDER), "-U", USER, f"--pwfile={secret}",
             "--auth=scram-sha-256", "--encoding=UTF8", "--locale=C"],
            capture_output=True, text=True,
        )
    if done.returncode:
        sys.exit(f"Could not create the project database:\n{done.stderr}")
    with open(FOLDER / "postgresql.conf", "a", encoding="utf-8") as conf:
        conf.write(f"\nport = {PORT}\nlisten_addresses = '127.0.0.1'\nmax_connections = 20\n")
    ENV_FILE.write_text(
        "# Made by scripts/project_database.py. Do not share this file.\n"
        f"DATABASE_URL=postgres://{USER}:{password}@127.0.0.1:{PORT}/{NAMES[0]}\n"
        f"TEST_DATABASE_URL=postgres://{USER}:{password}@127.0.0.1:{PORT}/{NAMES[1]}\n",
        encoding="utf-8",
    )


def start() -> bool:
    """Start the project database. Returns True if this call started it."""
    url = saved_url()
    if not is_ours(url):
        print("backend/.env names another database, using that one")
        return False
    if running():
        return False
    new = not FOLDER.exists()
    if new:
        create()
    elif url is None:
        sys.exit(f"backend/.env is missing but {FOLDER} exists. Delete that folder to start again.")
    log = FOLDER.parent / "postgres.log"
    if quiet(program("pg_ctl"), "start", "-w", "-D", str(FOLDER), "-l", str(log)):
        sys.exit(f"The project database did not start. See {log}")
    if new:
        env = {**os.environ, "PGPASSWORD": urlsplit(saved_url()).password}
        for name in NAMES:
            quiet(program("createdb"), "-h", "127.0.0.1", "-p", str(PORT), "-U", USER, name, env=env)
    return True


def stop():
    if running():
        quiet(program("pg_ctl"), "stop", "-w", "-m", "fast", "-D", str(FOLDER))


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) == 2 else ""
    if action == "start":
        print("started" if start() else "already running or not needed")
    elif action == "stop":
        stop()
        print("stopped")
    else:
        sys.exit(__doc__)
