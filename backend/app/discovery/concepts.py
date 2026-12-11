"""Curated finance concepts for offline semantic retrieval."""


GROUPS = (
    ("supplier", "vendor", "seller", "সরবরাহকারী", "বিক্রেতা"),
    ("customer", "buyer", "bill to", "গ্রাহক", "ক্রেতা"),
    ("invoice", "bill", "চালান", "ইনভয়েস"),
    ("receipt", "payment acknowledgement", "রসিদ"),
    ("tax", "vat", "goods and services tax", "gst", "ভ্যাট", "কর"),
    ("total", "grand total", "gross amount", "amount due", "সর্বমোট"),
    ("subtotal", "net amount", "before tax", "উপমোট"),
    ("credit note", "credit memo", "refund"),
    ("shipping", "freight", "delivery charge"),
)
ALIASES = {alias: group for group in GROUPS for alias in group}
LONGEST_ALIAS = max(len(alias.split()) for alias in ALIASES)


def concept_query(query: str) -> str:
    words = [word for word in query.casefold().split() if any(char.isalnum() for char in word)]
    clauses = []
    offset = 0
    while offset < len(words):
        for length in range(min(LONGEST_ALIAS, len(words) - offset), 0, -1):
            term = " ".join(words[offset:offset + length])
            if term in ALIASES or length == 1:
                break
        variants = ALIASES.get(term, (term,))
        quoted = ['"' + variant.replace('"', '""') + '"' for variant in variants]
        clauses.append("(" + " OR ".join(quoted) + ")" if len(quoted) > 1 else quoted[0])
        offset += length
    return " AND ".join(clauses)
