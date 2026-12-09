from .amazon import INFO as amazon_info
from .asda import INFO as asda_info
from .tesco import INFO as tesco_info
from .sainsburys import INFO as sainsburys_info
from .morrisons import INFO as morrisons_info

RETAILERS = {
    "amazon": amazon_info,
    "asda": asda_info,
    "tesco": tesco_info,
    "sainsburys": sainsburys_info,
    "morrisons": morrisons_info,
}

ALLOWED_DOMAINS = set()
for info in RETAILERS.values():
    ALLOWED_DOMAINS.update(info["domains"])

def get_retailer(store: str):
    return RETAILERS.get(store)

def is_allowed_url(url: str) -> bool:
    """Check if URL domain is allowed (retailer or legitimate navigation)."""
    if not url:
        return False
    lower = url.lower()
    # Block private/localhost/metadata
    blocked = ["localhost", "127.0.0.1", "0.0.0.0", "::1", "169.254.169.254", "metadata.google.internal"]
    for b in blocked:
        if b in lower:
            return False
    # Block private IP ranges naive check
    import re
    if re.search(r"https?://10\.\d+\.\d+\.\d+", lower): return False
    if re.search(r"https?://192\.168\.\d+\.\d+", lower): return False
    if re.search(r"https?://172\.(1[6-9]|2\d|3[01])\.\d+\.\d+", lower): return False

    # Allow known retailer domains
    for domain in ALLOWED_DOMAINS:
        if domain in lower:
            return True
    # Allow common search/redirect helpers? Be permissive for google/bing but restrict
    # For now only allow retailer domains + amazon (handles redirects)
    return False
