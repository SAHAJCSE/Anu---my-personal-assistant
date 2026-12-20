import pytest

from skydive.config import Settings
from skydive.context import Context
from skydive.memory import Memory
from skydive.permissions import Gate


@pytest.fixture
def ctx(tmp_path):
    allowed = tmp_path / "work"
    allowed.mkdir()
    s = Settings(allowed_dirs=[allowed.resolve()], data_dir=tmp_path / "data")
    answers = {"reply": "y"}
    gate = Gate(ask=lambda desc, always: answers["reply"])
    c = Context(memory=Memory(":memory:"), gate=gate, settings=s)
    c.answers, c.allowed = answers, allowed.resolve()
    return c
