"""Small list helper."""


def last_items(items: list, count: int) -> list:
    """Return the last `count` items; a count of 0 returns an empty list."""
    if count < 0:
        raise ValueError("count must not be negative")
    return items[-count:] if count else []
