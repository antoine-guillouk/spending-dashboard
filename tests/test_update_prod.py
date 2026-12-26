import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "update_prod.sh"


def test_update_backs_up_the_database_and_moves_to_the_latest_tag(tmp_path):
    origin, prod = tmp_path / "origin", tmp_path / "prod"

    def git(folder, *args):
        identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "tag.gpgSign=false"]
        command = ["git", "-C", folder, *identity, "-c", "commit.gpgSign=false", *args]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()

    (origin / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, origin / "scripts")
    (origin / ".gitignore").write_text("data/\n")
    git(origin, "init", "-q")
    git(origin, "add", "-A")
    git(origin, "commit", "-qm", "one")
    git(origin, "tag", "v0.9.0")
    subprocess.run(["git", "clone", "-q", origin, prod], check=True)
    update = [prod / "scripts" / "update_prod.sh"]
    assert subprocess.run(update, check=False, capture_output=True).returncode != 0  # on a branch

    git(prod, "checkout", "-q", "--detach")
    git(origin, "commit", "-qm", "two", "--allow-empty")
    git(origin, "tag", "v0.10.0")
    (prod / "data").mkdir()
    with closing(sqlite3.connect(prod / "data" / "banking.sqlite")) as conn, conn:
        conn.execute("CREATE TABLE t AS SELECT 1 AS x")
    subprocess.run(update, check=True, capture_output=True)

    assert git(prod, "describe", "--tags") == "v0.10.0"
    [backup] = (prod / "data" / "backups").iterdir()
    with closing(sqlite3.connect(backup)) as conn:
        assert conn.execute("SELECT x FROM t").fetchone() == (1,)
