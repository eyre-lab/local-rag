"""Generate only owned synthetic manuals' annotations for offline tests."""
import json
import pytest
from evaluation.build_dataset import DATASET_PATH, build_dataset

@pytest.fixture(scope="session", autouse=True)
def synthetic_annotations():
    created = not DATASET_PATH.exists()
    if created:
        DATASET_PATH.parent.mkdir(parents=True, exist_ok=True)
        DATASET_PATH.write_text(json.dumps(build_dataset(), ensure_ascii=False, indent=2), encoding="utf-8")
    yield
    if created:
        DATASET_PATH.unlink(missing_ok=True)
