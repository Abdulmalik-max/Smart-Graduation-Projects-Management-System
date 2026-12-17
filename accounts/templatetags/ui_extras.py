from django import template

register = template.Library()


@register.filter(name="initials")
def initials(value):
    """
    Extract up to 2 clean initials from a user's full name or email.
    Supports both English and Arabic names gracefully.
    """
    if not value:
        return "?"
    text = str(value).strip()
    if not text:
        return "?"

    if "@" in text and " " not in text:
        local = text.split("@", 1)[0]
        parts = [p for p in local.replace(".", " ").replace("_", " ").replace("-", " ").split() if p]
    else:
        parts = [p for p in text.split() if p]

    if not parts:
        return text[0].upper()
    if len(parts) == 1:
        return parts[0][:2].upper() if parts[0].isascii() else parts[0][0]
    return f"{parts[0][0]}{parts[-1][0]}".upper()
