Build `stack.py`, a small LIFO stack, in the workspace root.

class Stack:
- `push(item) -> None`: put item on top.
- `pop()`: remove and return the top item. Raise IndexError if the stack is empty.
- `peek()`: return the top item without removing it. Raise IndexError if the stack is empty.
- `is_empty() -> bool`: True when there are no items.
- `__len__() -> int`: number of items.

Example: s = Stack(); s.push(1); s.push(2) -> s.peek() == 2, s.pop() == 2, len(s) == 1, s.is_empty() is False.

Write pytest tests in `tests/test_stack.py` that use only the behaviour above. Standard library only.
