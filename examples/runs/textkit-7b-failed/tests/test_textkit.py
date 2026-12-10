import pytest
from textkit import slugify, word_count, truncate

def test_slugify_normal_cases():
    assert slugify("Xin Chào Thế Giới!") == "xin-chao-the-gioi"
    assert slugify("Hello, World!") == "hello-world"
    assert slugify("Python 3.8") == "python-38"

def test_slugify_edge_cases():
    assert slugify("") == ""
    assert slugify("   ") == ""
    assert slugify("12345") == "12345"

def test_word_count_normal_cases():
    assert word_count("") == 0
    assert word_count("Hello, World!") == 2
    assert word_count("Python 3.8") == 2

def test_word_count_edge_cases():
    assert word_count("   ") == 0
    assert word_count("a") == 1

def test_truncate_normal_cases():
    assert truncate("Hello, World!", 12) == "Hello, World!"
    assert truncate("Hello, World!", 10) == "Hello, W..."
    assert truncate("Hello, World!", 5) == "Hel..."

def test_truncate_edge_cases():
    assert truncate("", 5) == ""
    assert truncate("   ", 5) == ""

def test_truncate_errors():
    with pytest.raises(ValueError):
        truncate("Hello, World!", limit=2)
