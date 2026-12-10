import unicodedata

def slugify(text: str) -> str:
    # Convert to lowercase and remove accents
    normalized_text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    
    # Replace non-alphanumeric characters with a single "-"
    slug = ''.join(char if char.isalnum() else '-' for char in normalized_text)
    
    # Strip leading and trailing "-"
    slug = slug.strip('-')
    
    return slug

def word_count(text: str) -> int:
    # Split the text into words based on whitespace
    words = text.split()
    
    # Return the number of words
    return len(words)

def truncate(text: str, limit: int, suffix: str = '...') -> str:
    # Check if the limit is less than the length of the suffix
    if limit < len(suffix):
        raise ValueError("Limit must be greater than or equal to the length of the suffix")
    
    # If the text is shorter than or equal to the limit, return it unchanged
    if len(text) <= limit:
        return text
    
    # Truncate the text to the specified limit
    truncated_text = text[:limit - len(suffix)]
    
    # Append the suffix to the truncated text
    return truncated_text + suffix
