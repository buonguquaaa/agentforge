class Stack:
    def __init__(self):
        self.items = []

    def push(self, item):
        """Put item on top."""
        self.items.append(item)

    def pop(self):
        """Remove and return the top item. Raise IndexError if the stack is empty."""
        if self.is_empty():
            raise IndexError("pop from empty stack")
        return self.items.pop()

    def peek(self):
        """Return the top item without removing it. Raise IndexError if the stack is empty."""
        if self.is_empty():
            raise IndexError("peek from empty stack")
        return self.items[-1]

    def is_empty(self) -> bool:
        """True when there are no items."""
        return len(self.items) == 0

    def __len__(self) -> int:
        """Number of items."""
        return len(self.items)
