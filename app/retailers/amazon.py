INFO = {
    "id": "amazon",
    "name": "Amazon UK",
    "domains": ["amazon.co.uk", "amazon.com"],
    "search_url": "https://www.amazon.co.uk/s?k={query}",
    "hints": """
Amazon UK specifics:
- Domain: amazon.co.uk
- Search via https://www.amazon.co.uk/s?k=URL_ENCODED_QUERY
- Price often in: span.a-price > span.a-offscreen, #corePriceDisplay_desktop_feature_div, span.a-price-whole
- Check JSON-LD Offer price
- Multiple sellers: prefer "Sold by Amazon" or "Dispatched from Amazon" but extract whatever is shown clearly.
- Prime vs non-Prime pricing - note which.
- Availability: "In stock", "Only X left", "Currently unavailable"
- Delivery charges separate - do NOT include in product price.
""",
}
