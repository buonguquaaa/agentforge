import re
import unicodedata

def slugify(text: str) -> str:
    """Lowercase, strip accents, replace non-alphanumeric with '-', and strip leading/trailing '-'."""
    normalized = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    slug = re.sub(r'[^a-zA-Z0-9]+', '-', normalized)
    return slug.strip('-')

def word_count(text: str) -> int:
    """Count whitespace-separated words, return 0 for empty string."""
    return len(text.split()) if text else 0

def truncate(text: str, limit: int, suffix: str = "...") -> str:
    """Truncate text to limit length, adding suffix if necessary."""
    if limit < len(suffix):
        raise ValueError("Limit must be greater than or equal to the length of the suffix.")
    if len(text) <= limit:
        return text
    truncated = text[:limit - len(suffix)]
    return truncated + suffix
