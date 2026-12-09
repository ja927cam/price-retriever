INFO = {
    "id": "tesco",
    "name": "Tesco",
    "domains": ["tesco.com"],
    "search_url": "https://www.tesco.com/groceries/en-GB/search?query={query}",
    "hints": """
Tesco specifics:
- Domain: tesco.com
- Search: https://www.tesco.com/groceries/en-GB/search?query=URL_ENCODED_QUERY
- Price: check .value, p.price, [data-auto="price-value"], JSON-LD
- Clubcard Price vs regular price - distinguish. Regular price is main, Clubcard is loyalty.
- Availability: "OutOfStock" in structured data or "Out of stock" text
""",
}
