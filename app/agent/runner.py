import asyncio
import json
import subprocess
import tempfile
import os
import re
from pathlib import Path
from typing import Optional

from app.config import get_current_model, OPENCODE_TIMEOUT, MAX_AGENT_ITERATIONS
from app.retailers import get_retailer

INSTRUCTIONS_PATH = Path(__file__).parent / "instructions.md"

def build_prompt(store: str, product: str, url: Optional[str]) -> str:
    retailer = get_retailer(store)
    hints = retailer["hints"] if retailer else ""
    instructions = INSTRUCTIONS_PATH.read_text() if INSTRUCTIONS_PATH.exists() else ""
    prompt = f"""{instructions}

---

## CURRENT TASK
Retailer: {store} ({retailer['name'] if retailer else store})
Product: {product}
URL: {url if url else "None - you must search the retailer"}

{hints}

Additional guidance:
- You have browser tools available via MCP if configured, otherwise use webfetch/search capabilities.
- If browser tools are not available, use webfetch to retrieve retailer pages directly.
- Return ONLY the JSON object described above, no extra commentary.
- Bounded iterations: {MAX_AGENT_ITERATIONS}
"""
    return prompt

def extract_json(text: str) -> Optional[dict]:
    """Extract JSON object from opencode output"""
    if not text:
        return None
    # Try direct parse
    try:
        return json.loads(text)
    except:
        pass
    # Try to find JSON block
    # Look for ```json ... ``` or { ... }
    import re
    # Find code blocks
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except:
            pass
    # Find last JSON object with success field
    # crude: find all {..} and try
    candidates = re.findall(r"\{[\s\S]*?\"success\"[\s\S]*?\}", text)
    for cand in reversed(candidates):
        # Try to balance braces - find larger context
        try:
            # Attempt to parse cand, may need to extend
            return json.loads(cand)
        except:
            continue
    # Try to find any JSON object
    try:
        # Find first { to last }
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(text[start:end+1])
    except:
        pass
    return None

def _parse_offer(data: dict) -> Optional[dict]:
    if not data or not isinstance(data, dict):
        return None
    # Normalize - if agent returned null/no offer
    if data.get("present") is False or data.get("type") == "none" and not data.get("description"):
        return None
    desc = data.get("description")
    typ = (data.get("type") or "other").lower().strip()
    if typ not in ("none","loyalty","multibuy","bundle","bogof","bogo","freebie","discount","other"):
        typ = "other"
    if typ == "none" and not desc:
        return None
    # if no meaningful offer fields, treat as none
    if not desc and not data.get("required_quantity") and not data.get("bundle_price"):
        if typ in ("none","other") and not data.get("loyalty_only"):
            return None
    def _f(v):
        if v is None: return None
        try: return float(v)
        except: return None
    def _i(v):
        if v is None: return None
        try: return int(v)
        except: return None
    req = _i(data.get("required_quantity"))
    paid = _i(data.get("paid_quantity"))
    free = _i(data.get("free_quantity"))
    # infer free if missing but paid+required known
    if free is None and req is not None and paid is not None:
        free = req - paid
    bundle = _f(data.get("bundle_price"))
    eff = _f(data.get("effective_unit_price"))
    if eff is None and bundle is not None and req:
        try: eff = round(bundle / req, 4)
        except: eff = None
    loyalty_only = bool(data.get("loyalty_only", False))
    # loyalty type automatically implies loyalty_only
    if typ == "loyalty":
        loyalty_only = True
    return {
        "description": desc,
        "type": typ,
        "required_quantity": req,
        "paid_quantity": paid,
        "free_quantity": free,
        "bundle_price": bundle,
        "effective_unit_price": eff,
        "loyalty_only": loyalty_only,
    }

def _parse_pricing(data: dict, price_fallback: Optional[float]) -> Optional[dict]:
    if not data or not isinstance(data, dict):
        # synthesize from fallback
        if price_fallback is None:
            return None
        return {"standard_price": price_fallback, "loyalty_price": None, "loyalty_scheme": None, "per_unit_price": None}
    def _f(v):
        if v is None: return None
        try: return float(v)
        except: return None
    std = _f(data.get("standard_price"))
    loy = _f(data.get("loyalty_price"))
    # fallback std to price
    if std is None and price_fallback is not None:
        std = price_fallback
    scheme = data.get("loyalty_scheme")
    if scheme: scheme = str(scheme).strip() or None
    # infer scheme from known values if loyalty price present but scheme missing
    if loy is not None and not scheme:
        scheme = "loyalty"
    per = data.get("per_unit_price")
    if per: per = str(per).strip() or None
    # if all null, return None
    if std is None and loy is None and not per:
        return None
    return {"standard_price": std, "loyalty_price": loy, "loyalty_scheme": scheme, "per_unit_price": per}

def validate_result(data: dict) -> dict:
    """Validate and normalize agent result"""
    if not isinstance(data, dict):
        raise ValueError("Result is not a dict")
    # Required fields
    success = bool(data.get("success", False))
    price = data.get("price")
    if price is not None:
        try:
            price = float(price)
        except:
            price = None
            success = False
    currency = data.get("currency") or "GBP"
    availability = data.get("availability") or "unknown"
    if availability not in ("in_stock", "out_of_stock", "unknown"):
        availability = "unknown"
    product_url = data.get("product_url")
    confidence = data.get("confidence", 0.0)
    try:
        confidence = float(confidence)
        confidence = max(0.0, min(1.0, confidence))
    except:
        confidence = 0.0
    price_source = data.get("price_source")
    error = data.get("error")
    pricing = _parse_pricing(data.get("pricing"), price if success else None)
    offer_raw = data.get("offer")
    offer = _parse_offer(offer_raw) if isinstance(offer_raw, dict) else None
    # if success but no pricing, synthesize
    if success and not pricing and price is not None:
        pricing = {"standard_price": price, "loyalty_price": None, "loyalty_scheme": None, "per_unit_price": None}
    # normalize price to pricing standard for compat
    if pricing and pricing.get("standard_price") is not None:
        price = pricing["standard_price"]

    return {
        "success": success,
        "price": price if success else None,
        "currency": currency,
        "availability": availability,
        "product_url": product_url,
        "confidence": confidence if success else 0.0,
        "price_source": price_source if success else None,
        "error": error if not success else None,
        "pricing": pricing if success else None,
        "offer": offer if success else None,
    }

async def run_opencode(task_prompt: str, model: Optional[str] = None, timeout: int = OPENCODE_TIMEOUT) -> dict:
    """Invoke opencode non-interactively and return parsed result"""
    selected_model = model or get_current_model()
    # opencode run expects prompt as positional arg, not -p
    cmd = ["opencode", "run", "--model", selected_model, "--format", "json", task_prompt]
    # Alternative: if --format json not supported, fallback to default
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": f"Agent timed out after {timeout}s"}

        out = stdout.decode(errors="ignore")
        err = stderr.decode(errors="ignore")

        if proc.returncode != 0 and not out:
            return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": f"Agent failed (exit {proc.returncode}): {err[:500]}"}

        # Try to parse JSON output
        # When --format json, output is JSONL with {"type":"text", "part":{"text":"..."}}
        # Extract all text parts
        combined_text = ""
        for line in out.splitlines():
            line=line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and obj.get("type") == "text":
                    combined_text += obj.get("part", {}).get("text","") + "\n"
                elif isinstance(obj, dict) and "success" in obj:
                    # direct JSON object
                    return validate_result(obj)
            except:
                continue
        # If we have combined text, try to extract JSON from it
        if combined_text.strip():
            data = extract_json(combined_text)
            if data and "success" in data:
                try:
                    return validate_result(data)
                except Exception as e:
                    return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": f"Malformed agent output: {e}"}
            # No JSON in text -> treat as failure with raw
            return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": f"Could not parse agent JSON. Raw: {combined_text[:800]}"}

        # Fallback: try to extract from raw out
        data = extract_json(out)
        if data and "success" in data:
            try:
                return validate_result(data)
            except Exception as e:
                return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": f"Malformed agent output: {e}"}

        if out.strip():
            return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": f"Could not parse agent JSON. Raw: {out[:800]}"}

        return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": err[:800] or "Empty agent output"}

    except FileNotFoundError:
        return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": "opencode CLI not found"}
    except Exception as e:
        return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": str(e)[:800]}

MINIMAL_PARSE_PROMPT = """You are a human-like product page reader. You are given the rendered content of ONE retailer page that has already been fetched for you (URL, title, readable page text, and any structured data). Do not browse. Read it like a person would and report what you actually see.

Your job: decide whether this page shows the product the user asked for, and if so report its real price and offer.

How to judge a match:
- Compare brand, product name, variant/flavour and pack size or volume against the requested product.
- If the page is a single product page, confirm it is the requested item. If it is a different item (different flavour, different size, a bundle), say so with success=false.
- If the page is a listing/search page, scan the visible results and pick the ONE listing that best matches the requested product, including its pack size. Multipacks are fine if the requested product is a multipack; ignore listings that are a different size/count than requested. Report the price of the listing you picked and use its URL.
- Be precise about size: 1L and 1.75L are different products. "Pack of 4" of the right item is different from a single pack unless that is what was asked for.
- Never invent a price, offer or URL. If the page does not contain the requested item, return success=false with a short reason.
- If the product simply does not exist (no such variant, discontinued, not stocked), say so plainly in error (e.g. "No such product on this retailer"). Never substitute a similar item, a different size or a different flavour to avoid returning false.

Return ONLY this JSON (no markdown):
{"success": true|false, "price": number|null, "currency":"GBP", "availability":"in_stock"|"out_of_stock"|"unknown", "product_url": string|null, "confidence": 0.0-1.0, "price_source":"html"|"json-ld"|"text"|"search-tile", "error": string|null, "pricing": {"standard_price": number|null, "loyalty_price": number|null, "loyalty_scheme": string|null, "per_unit_price": string|null}, "offer": {"description": string|null, "type": string|null, "required_quantity": number|null, "paid_quantity": number|null, "free_quantity": number|null, "bundle_price": number|null, "effective_unit_price": number|null, "loyalty_only": true|false}|null}

Pricing fields:
- pricing.standard_price: the normal price for one unit, what a shopper without any card pays.
- pricing.loyalty_price + pricing.loyalty_scheme: card-only price (Clubcard / Nectar / Morrisons More) if shown, else null. Never present a loyalty price as the standard price.
- pricing.per_unit_price: the unit price text exactly as shown, e.g. "£1.57/litre".
- price should equal pricing.standard_price.

Offer: capture the offer text exactly as shown plus its structure. "Any 2 for £3" -> required_quantity 2, bundle_price 3.00, effective_unit_price 1.50. "3 for 2" -> required 3, paid 2, free 1. "Buy 1 get 1 free" -> required 2, paid 1, free 1. If a loyalty price is the only promotion, offer.type = "loyalty" and loyalty_only = true. If there is no offer, offer = null.

Ignore delivery charges, minimum spend banners, and recommendations; report only the product's own price. Report the product page URL you actually used, not a search URL.
"""

async def retrieve_with_browser(store: str, product: str, url: Optional[str] = None, model: Optional[str] = None, timeout: int = OPENCODE_TIMEOUT) -> dict:
    """High-level: browser fetch (Playwright handles Cloudflare) + minimal opencode parse (few tokens)."""
    # 1. Fetch via browser (handles ASDA 403)
    browser_data = None
    try:
        from app.agent.runner_browser import fetch_via_browser
        browser_data = await fetch_via_browser(store, product, url)
    except Exception as e:
        browser_data = {"error": str(e)[:500]}

    # Detect Akamai/WAF block where browser IP is flagged but opencode's network may succeed (Tesco/Sainsburys)
    text_for_block = (browser_data.get("text_snippet") or "") + " " + (browser_data.get("title") or "")
    is_blocked = False
    if browser_data and ("Access Denied" in text_for_block or "Reference #18" in text_for_block or browser_data.get("is_blocked")):
        is_blocked = True
    if browser_data and store in ("tesco","sainsburys") and is_blocked:
        prompt = build_prompt(store, product, url) + "\n\nBrowser fetch was Akamai-blocked on this IP (Access Denied). Retry via your own webfetch (your IP may not be blocked). Keep tokens minimal."
        return await run_opencode(prompt, model=model, timeout=timeout)
    if browser_data and store == "morrisons" and "/categories" in (browser_data.get("final_url") or ""):
        prompt = build_prompt(store, product, url) + "\n\nBrowser fetch redirected to generic categories (bot detection). Retry via your own webfetch."
        return await run_opencode(prompt, model=model, timeout=timeout)
    if browser_data and store == "amazon" and "1-48 of" in (browser_data.get("product_name") or "") and not browser_data.get("search_tiles") and not browser_data.get("product_link"):
        prompt = build_prompt(store, product, url) + "\n\nBrowser stayed on search results (no product navigation). Try your own search via webfetch."
        return await run_opencode(prompt, model=model, timeout=timeout)

    if browser_data and browser_data.get("error") and "productName" not in browser_data:
        # Browser failed completely - fallback to old heavy prompt
        prompt = build_prompt(store, product, url) + "\n\nBrowser fetch failed: " + str(browser_data.get("error"))[:500] + "\nTry webfetch fallback but do NOT bypass bot protection."
        return await run_opencode(prompt, model=model, timeout=timeout)

    # 2. Build minimal prompt with fetched data (truncated to keep tokens low)
    # Keep tokens minimal: we send JSON dumps truncated
    data_for_model = {
        "store": store,
        "requested_product": product,
        "requested_url": url,
        "fetched": {
            "final_url": browser_data.get("final_url"),
            "product_link": browser_data.get("product_link"),
            "title": browser_data.get("title"),
            "product_name": browser_data.get("product_name"),
            "json_ld": browser_data.get("json_ld"),
            "price_candidates": browser_data.get("price_candidates"),
            "offer_texts": browser_data.get("offer_texts"),
            "per_unit": browser_data.get("per_unit"),
            "availability_hint": browser_data.get("availability_hint"),
            "search_tiles": browser_data.get("search_tiles"),
            # readable page text is the main evidence; html only if there is no text
            "page_text": (browser_data.get("text_snippet") or "")[:9000],
            "html": (browser_data.get("html_snippet") or "")[:3000] if not (browser_data.get("text_snippet") or "").strip() else None,
        }
    }
    # Compact JSON for model
    import json as _json
    fetched_json = _json.dumps(data_for_model, indent=2)[:22000]
    minimal_prompt = MINIMAL_PARSE_PROMPT + "\n\nFetched data:\n" + fetched_json

    result = await run_opencode(minimal_prompt, model=model, timeout=timeout)
    # Prefer real product link over search URL
    product_link = browser_data.get("product_link")
    # If opencode returned a search URL (contains /search) but we have a product link, replace
    if result.get("product_url") and "/search" in result.get("product_url") and product_link and "/product/" in product_link:
        result["product_url"] = product_link
    # If success but product_url missing or is search, use product_link
    if result.get("success") and (not result.get("product_url") or "/search" in result.get("product_url")) and product_link:
        result["product_url"] = product_link
        # Boost confidence if we now have a real product link and price was found
        if result.get("confidence", 0) < 0.8 and product_link:
            result["confidence"] = max(result.get("confidence", 0), 0.85)
    # Fallback to final_url if still missing and final_url is a product page (not search/categories)
    if result.get("success") and not result.get("product_url") and browser_data.get("final_url"):
        fu = browser_data.get("final_url")
        if "/product/" in fu or "/dp/" in fu:
            result["product_url"] = fu
    # Keep product_url for debugging even on failure if we have a product link
    if not result.get("success") and not result.get("product_url") and product_link:
        result["product_url"] = product_link
    return result

# Sync wrapper for testing
def run_opencode_sync(task_prompt: str, model: Optional[str] = None) -> dict:
    return asyncio.run(run_opencode(task_prompt, model))
