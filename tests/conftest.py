import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(scope="session")
def city_root(tmp_path_factory):
    import os

    import synthetic_city
    root = tmp_path_factory.mktemp("repo")
    os.environ["TREE_CANOPY_ROOT"] = str(root)
    synthetic_city.build(root)
    yield root
    os.environ.pop("TREE_CANOPY_ROOT", None)
