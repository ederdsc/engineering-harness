class InsufficientStock(ValueError):
    pass


def remaining(available: int, quantity: int) -> int:
    if quantity < 1:
        raise ValueError("Quantity must be positive")
    if quantity > available:
        raise InsufficientStock("Insufficient stock")
    return available - quantity
