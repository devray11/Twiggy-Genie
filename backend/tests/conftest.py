import os

import pytest


os.environ.setdefault("DB_PATH", ":memory:")


@pytest.fixture(autouse=True)
def isolate_openrouter_key():
    os.environ.pop("OPENROUTER_API_KEY", None)
    os.environ["GENIE_LLM_ENABLED"] = "false"
    yield
    os.environ.pop("OPENROUTER_API_KEY", None)
    os.environ["GENIE_LLM_ENABLED"] = "false"
