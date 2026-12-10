Build `textkit`, a tiny pure-Python text utility module.

Create `textkit.py` in the workspace root with exactly these functions:

- `slugify(text: str) -> str`: lowercase, strip accents (use unicodedata NFKD and drop combining marks),
  replace every run of non-alphanumeric characters with a single "-", and strip leading/trailing "-".
  Example: slugify("Xin Chào Thế Giới!") == "xin-chao-the-gioi"
- `word_count(text: str) -> int`: number of whitespace-separated words. word_count("") == 0
- `truncate(text: str, limit: int, suffix: str = "...") -> str`: return text unchanged if
  len(text) <= limit, otherwise cut so that the result including suffix has length <= limit.
  Raise ValueError if limit < len(suffix).

Write pytest tests in `tests/test_textkit.py` covering normal cases, edge cases and errors.
Standard library only.
