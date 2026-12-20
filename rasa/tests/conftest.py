import sys
from pathlib import Path

RASA_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = RASA_DIR.parent

for path in (str(RASA_DIR), str(REPO_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)