"""Reordering a list the user arranges by hand."""


def moved(items, index: int, step: int) -> tuple[list, int]:
    """*items* with the entry at *index* moved by *step* (-1 up, +1 down), and
    its new index. Unchanged at either end."""
    target = index + step
    if not 0 <= index < len(items) or not 0 <= target < len(items):
        return list(items), index
    result = list(items)
    result[index], result[target] = result[target], result[index]
    return result, target
