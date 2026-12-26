import subprocess
import sys
from contextlib import closing
from pathlib import Path

from spending_dashboard import store

ROOT = Path(__file__).parents[1]


def test_demo_data_is_filed_and_never_overwritten(tmp_path):
    command = [sys.executable, ROOT / "scripts" / "demo_data.py", tmp_path]
    subprocess.run(command, check=True, capture_output=True)

    categories = store.load_categories(ROOT / "categories.toml")
    with closing(store.connect(tmp_path / "banking.sqlite")) as conn:
        ops = store.load_operations(conn, categories)
        assert store.unknown_card_labels(conn) == {}  # nothing would be sent to the model
    assert [op for op in ops if op.category == store.UNFILED and not op.internal] == []
    assert subprocess.run(command, check=False, capture_output=True).returncode != 0
