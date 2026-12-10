import pytest
from stack import Stack

def test_push():
    s = Stack()
    s.push(1)
    assert s.items == [1]

def test_pop():
    s = Stack()
    s.push(1)
    assert s.pop() == 1
    assert s.is_empty() is True

def test_pop_empty_stack():
    s = Stack()
    with pytest.raises(IndexError):
        s.pop()

def test_peek():
    s = Stack()
    s.push(1)
    assert s.peek() == 1
    assert s.items == [1]

def test_peek_empty_stack():
    s = Stack()
    with pytest.raises(IndexError):
        s.peek()

def test_is_empty():
    s = Stack()
    assert s.is_empty() is True
    s.push(1)
    assert s.is_empty() is False

def test_len():
    s = Stack()
    assert len(s) == 0
    s.push(1)
    assert len(s) == 1
    s.pop()
    assert len(s) == 0
