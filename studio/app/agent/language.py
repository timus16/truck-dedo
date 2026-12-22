"""Fast, zero-dependency language detection and currency formatting."""

import re

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")
_TELUGU_RE = re.compile(r"[\u0C00-\u0C7F]")

# High-signal Hinglish (Romanized Hindi) markers
_HINGLISH_WORDS = {
    "kya",
    "hai",
    "hain",
    "nahi",
    "bhi",
    "aur",
    "bhejo",
    "bhejiye",
    "chahiye",
    "kitna",
    "kitne",
    "kitni",
    "paisa",
    "paise",
    "rupaye",
    "gaadi",
    "gadi",
    "batao",
    "bataye",
    "bataiye",
    "aapka",
    "aapki",
    "mera",
    "meri",
    "mujhe",
    "hamara",
    "namaste",
    "ji",
    "bhai",
    "yaar",
    "wala",
    "wali",
    "milega",
    "mil",
    "karo",
    "karna",
    "karde",
    "dikhao",
    "dekhna",
    "khareedna",
    "bechna",
    "sasta",
    "daam",
    "keemat",
    "kahan",
    "kidhar",
    "kab",
    "thik",
    "theek",
    "accha",
    "acha",
    "haan",
    "ha",
}

_MARATHI_WORDS = {"ahe", "nahi", "kasa", "pahije", "dakhva", "kimmat", "kuthe", "mala", "tumhi"}
_SPANISH_WORDS = {"hola", "precio", "camion", "camión", "quiero", "donde", "dónde", "fotos", "gracias", "cuanto"}


def detect_language(text: str, fallback: str = "en") -> str:
    """Detect user message language: en, hi, hi-en (Hinglish), mr, ta, te, es."""
    sample = (text or "").strip()
    if not sample:
        return fallback
    if _TAMIL_RE.search(sample):
        return "ta"
    if _TELUGU_RE.search(sample):
        return "te"
    if _DEVANAGARI_RE.search(sample):
        return "hi"

    tokens = re.findall(r"[a-zA-Z\u00C0-\u024F]+", sample.lower())
    if not tokens:
        return fallback
    token_set = set(tokens)
    if len(token_set & _MARATHI_WORDS) >= 2:
        return "mr"
    if len(token_set & _SPANISH_WORDS) >= 2:
        return "es"
    hinglish_hits = len(token_set & _HINGLISH_WORDS)
    if hinglish_hits >= 2 or (hinglish_hits >= 1 and len(tokens) <= 4):
        return "hi-en"
    return "en"


def format_price(amount: float | None, currency: str = "INR") -> str:
    """Format a price with INR lakh/comma readability or USD."""
    if amount is None:
        return "Price on request"
    val = float(amount)
    code = (currency or "INR").upper()
    if code == "INR":
        if val >= 100_000:
            lakhs = val / 100_000
            return f"₹{lakhs:.2f} Lakh"
        return f"₹{val:,.0f}"
    if code == "USD":
        return f"${val:,.0f}"
    return f"{code} {val:,.0f}"
