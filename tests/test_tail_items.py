import pytest
from tail_items import last_items


def test_returns_the_last_items():
    assert last_items([1, 2, 3], 2) == [2, 3]


def test_rejects_a_negative_count():
    with pytest.raises(ValueError):
        last_items([1], -1)
