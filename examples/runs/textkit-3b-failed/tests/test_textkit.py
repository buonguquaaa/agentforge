import pytest
from textkit import slugify

def test_slugify_normal_cases():
    assert slugify("Xin Chào Thế Giới!") == "xin-chao-the-gioi"
    assert slugify("Hello, World!") == "hello-world"
    assert slugify("123 456") == "123-456"
    assert slugify("   Leading and trailing spaces   ") == "leading-and-trailing-spaces"
    assert slugify("NoSpecialChars") == "nospecialchars"
    assert slugify("") == ""

def test_slugify_edge_cases():
    assert slugify("A") == "a"
    assert slugify("Aa") == "aa"
    assert slugify("AaAa") == "aaaa"
    assert slugify("AaAaA") == "aaaaa"
    assert slugify("AaAaAa") == "aaaaaa"

def test_slugify_errors():
    with pytest.raises(ValueError):
        slugify("Xin Chào Thế Giới!", limit=10)
