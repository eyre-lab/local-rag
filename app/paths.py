"""Resolve runtime workspace separately from an installed Python package."""
import os
from pathlib import Path


def workspace_root():
    if os.environ.get('RAG_HOME'):
        return Path(os.environ['RAG_HOME']).expanduser().resolve()
    source = Path(__file__).resolve().parents[1]
    if (source/'config.json').is_file():
        return source
    return Path.cwd().resolve()


PROJECT_ROOT = workspace_root()
