import asyncio
import json
import subprocess
import tempfile
import os
import re
from pathlib import Path
from typing import Optional

from app.config import (get_current_model, OPENCODE_TIMEOUT, MAX_AGENT_ITERATIONS,
                        FALLBACK_MODELS, RATE_LIMIT_RPM, RATE_LIMIT_RPD)
from app.limiter import FreeTierLimiter

# Usage of the most recent agent invocation, for cost telemetry and benchmarks.
LAST_USAGE: dict = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cost": 0.0}

# One shared budget in the API process; every model invocation (including fallbacks) takes a unit.
BUDGET = FreeTierLimiter(RATE_LIMIT_RPM, RATE_LIMIT_RPD)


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
    if typ not in ("none","loyalty","multibuy","bundle","bogof","bogo","freebie","discount",
                   "subscribe_save","other"):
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
    recurring = bool(data.get("recurring", False))
    if typ == "subscribe_save":
        recurring = True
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
        "recurring": recurring,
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
    """Validate and normalize a model result (supports both status/fail_type and success)."""
    if not isinstance(data, dict):
        raise ValueError("Result is not a dict")
    if "success" in data:
        success = bool(data.get("success"))
    else:
        success = (str(data.get("status", "")).lower() == "ok")
    fail_type = (data.get("fail_type") or None)
    note = (data.get("note") or None)
    price = data.get("price")
    if price is not None:
        try:
            price = float(price)
        except:
            price = None
            success = False
    # "ok" without a price is not a success: the product may be present but unpriced
    if success and price is None:
        success = False
        fail_type = fail_type or "price_not_found"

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
    # Newer contract returns every promotion; older/simpler replies return one.
    offers = []
    raw_list = data.get("offers")
    if isinstance(raw_list, list):
        offers = [o for o in (_parse_offer(x) for x in raw_list[:3] if isinstance(x, dict)) if o]
    single = data.get("offer")
    if isinstance(single, dict):
        parsed = _parse_offer(single)
        if parsed and not offers:
            offers = [parsed]

    def _rank(o: dict) -> tuple:
        # a promotion that states a price beats one that only describes a discount
        return (o.get("bundle_price") is not None, o.get("required_quantity") or 0)

    offer = max(offers, key=_rank) if offers else None
    # if success but no pricing, synthesize
    if success and not pricing and price is not None:
        pricing = {"standard_price": price, "loyalty_price": None, "loyalty_scheme": None, "per_unit_price": None}
    # normalize price to pricing standard for compat
    if pricing and pricing.get("standard_price") is not None:
        price = pricing["standard_price"]

    raw_options = data.get("buying_options")
    buying_options = []
    if isinstance(raw_options, list):
        for o in raw_options[:6]:
            if not isinstance(o, dict):
                continue
            try:
                opt_price = float(o.get("price"))
            except (TypeError, ValueError):
                continue
            method = str(o.get("method") or "other").strip().lower().replace(" ", "_")
            buying_options.append({"method": method, "price": opt_price,
                                   "unit": (str(o["unit"]) if o.get("unit") else None)})

    if not success and not error:
        error = FAIL_MESSAGES.get(fail_type or "agent_error", "Could not retrieve a price.")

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
        "failure_type": None if success else (fail_type or "agent_error"),
        "note": note,
        "buying_options": buying_options if success else [],
    }

async def run_opencode(task_prompt: str, model: Optional[str] = None, timeout: int = OPENCODE_TIMEOUT) -> dict:
    """Invoke opencode non-interactively and return parsed result"""
    selected_model = model or get_current_model()

    blocked = await BUDGET.acquire()
    if blocked:
        return {"success": False, "price": None, "currency": "GBP", "availability": "unknown",
                "product_url": None, "confidence": 0.0, "price_source": None,
                "error": f"Rate limit guard: {blocked}", "failure_type": "rate_limited"}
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
        usage = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cost": 0.0}
        provider_error = ""
        for line in out.splitlines():
            line=line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and obj.get("type") == "text":
                    combined_text += obj.get("part", {}).get("text","") + "\n"
                elif isinstance(obj, dict) and obj.get("type") in ("error", "retry"):
                    err = obj.get("error") or {}
                    status = err.get("status")
                    etype = str(err.get("type") or "")
                    if status == 429 or "free-limit" in etype or "rate" in etype:
                        provider_error = "rate_limited"
                    elif not provider_error:
                        provider_error = f"provider error {status or etype}"[:120]
                elif isinstance(obj, dict) and obj.get("type") == "step_finish":
                    part = obj.get("part", {}) or {}
                    tok = part.get("tokens", {}) or {}
                    usage["input"] += tok.get("input", 0)
                    usage["output"] += tok.get("output", 0)
                    usage["reasoning"] += tok.get("reasoning", 0)
                    usage["cache_read"] += (tok.get("cache") or {}).get("read", 0)
                    usage["cost"] += part.get("cost", 0) or 0
                elif isinstance(obj, dict) and "success" in obj:
                    # direct JSON object
                    return validate_result(obj)
            except:
                continue
        LAST_USAGE.update(usage)

        # If we have combined text, try to extract JSON from it
        if combined_text.strip():
            data = extract_json(combined_text)
            if data and ("success" in data or "status" in data):
                try:
                    return validate_result(data)
                except Exception as e:
                    return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": f"Malformed agent output: {e}"}
            # No JSON in text -> treat as failure with raw
            return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": f"Could not parse agent JSON. Raw: {combined_text[:800]}"}

        # Fallback: try to extract from raw out
        data = extract_json(out)
        if data and ("success" in data or "status" in data):
            try:
                return validate_result(data)
            except Exception as e:
                return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": f"Malformed agent output: {e}"}

        if out.strip():
            return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": f"Could not parse agent JSON. Raw: {out[:800]}"}

        fail_type = "rate_limited" if provider_error == "rate_limited" else "agent_error"
        return {"success": False, "price": None, "currency": "GBP", "availability": "unknown",
                "product_url": None, "confidence": 0.0, "price_source": None,
                "error": err[:400] or provider_error or "Empty agent output",
                "failure_type": fail_type}

    except FileNotFoundError:
        return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": "opencode CLI not found"}
    except Exception as e:
        return {"success": False, "price": None, "currency": "GBP", "availability": "unknown", "product_url": None, "confidence": 0.0, "price_source": None, "error": str(e)[:800]}

PAGE_READER_PROMPT = """You read ONE captured retailer web page and report what it shows. Output a single JSON object and nothing else.

Rules:
- Use ONLY the DATA below. Do not fetch anything yourself, do not search, do not use tools, and do not use outside knowledge of shops or prices.
- requested_equivalence, when present, tells you the total quantity asked for. Treat a listing
  named "N pack", "N x SIZE" or the same total weight as the same product; a wrapper like
  "(Pack of 2)" or "(Pack of 12)" around it is a different, larger bundle - do not accept it.
- Match the requested product on brand, variant/flavour and pack size. 1L and 1.75L are different products; "Pack of 4" of an item is not the same as a single pack. If the page lists several results, pick the one that matches.
- Report only that product's price. Ignore delivery charges, minimum spend banners, recommendations and ads.
- If the page cannot answer, do not guess: return status "fail" with the fail_type that fits and a short note.

OUTPUT (JSON only, no prose, no markdown):
{"status":"ok","fail_type":null,"price":number|null,"currency":"GBP","availability":"in_stock"|"out_of_stock"|"unknown","product_url":string|null,"confidence":0.0-1.0,"price_source":"json-ld"|"html"|"text"|"tile","buying_options":[{"method":string,"price":number,"unit":string|null}],"pricing":{"standard_price":number|null,"loyalty_price":number|null,"loyalty_scheme":string|null,"per_unit_price":string|null},"offers":[{"description":string,"type":"loyalty"|"multibuy"|"bundle"|"bogof"|"discount"|"subscribe_save"|"other","required_quantity":number|null,"paid_quantity":number|null,"free_quantity":number|null,"bundle_price":number|null,"effective_unit_price":number|null,"loyalty_only":true|false,"recurring":true|false}],"note":string|null}

fail_type is one of:
- "product_not_found" - the product is not on this page / not stocked
- "size_mismatch" - only a different pack size or variant is shown
- "page_blocked" - the page is a block, captcha or access-denied page
- "page_not_product" - the page is a homepage, category or search page with no usable product
- "price_not_found" - the product is present but no price is visible
- "ambiguous" - more than one plausible match, cannot pick safely

Pricing: standard_price is what any shopper pays for one unit. loyalty_price plus loyalty_scheme (Clubcard, Nectar, Morrisons More) only if the page shows a card price; never report a loyalty price as the standard price. per_unit_price is the unit price text as shown. price equals pricing.standard_price.

Offer: description verbatim. "Any 2 for £3" -> required_quantity 2, bundle_price 3.00. "3 for 2" -> required 3, paid 2, free 1. "Buy 1 get 1 free" -> required 2, paid 1, free 1.

Subscription pricing (Amazon "Subscribe & Save") IS an offer: type "subscribe_save", recurring true, the subscription price in bundle_price, while pricing.standard_price stays the one-off price. Pages often show it as "Subscribe & Save £3.14 (£2.51/100 ml)".

List EVERY promotion you can see in "offers" (0 to 3), most price-relevant first: a subscription price, a bundle or multibuy price, a card price, then text-only coupons. Do not drop the subscription price because a voucher is also shown. If there is no promotion, return an empty list. "3 for 2" -> required 3, paid 2, free 1. "Buy 1 get 1 free" -> required 2, paid 1, free 1. Loyalty-only price -> type "loyalty", loyalty_only true. No offer -> null.

Buying options: list every way the item page offers to buy it, each with its price, in "buying_options": "one_time_purchase", "subscribe_and_save" (Amazon Subscribe & Save, recurring), "amazon_fresh", "other_seller", "multibuy". Use the prices exactly as shown on the item page. price/pricing.standard_price is the one-time purchase price.

If a buying option is cheaper than the one-time price, also describe it in "offer": for Subscribe & Save use type "subscribe_save", recurring true, bundle_price equals the subscription price. For a bundle or multibuy use bundle_price and required_quantity. If there is only the one-time price, "offer" is null.

DATA:
"""

FAIL_MESSAGES = {
    "product_not_found": "Product not stocked at this retailer.",
    "size_mismatch": "Only a different pack size or variant was found.",
    "page_blocked": "Retailer blocked automated access to this page.",
    "page_not_product": "Page did not show a usable product listing.",
    "price_not_found": "Product found but no price was visible.",
    "ambiguous": "Several possible matches; could not choose safely.",
    "page_unreachable": "Could not load the page.",
    "agent_error": "Page reader failed to return a usable result.",
    "rate_limited": "Model provider rate limit or quota reached; retry later.",
}


def shorten_query(product: str) -> str:
    """Brand + variant + size, dropping filler words, for a second search attempt."""
    words = [w for w in product.replace(",", " ").split() if w.lower() not in
             {"double", "concentrate", "no", "added", "sugar", "the", "and", "&"}]
    sizes = [w for w in product.split() if any(ch.isdigit() for ch in w)]
    head = words[:3]
    if sizes and sizes[-1] not in head:
        head.append(sizes[-1])
    return " ".join(head) if head else product


def _fail(fail_type: str, note: str = "", **extra) -> dict:
    msg = FAIL_MESSAGES.get(fail_type, FAIL_MESSAGES["agent_error"])
    if note:
        msg = f"{msg} {note}".strip()
    out = {
        "success": False,
        "price": None,
        "currency": "GBP",
        "availability": "unknown",
        "product_url": None,
        "confidence": 0.0,
        "price_source": None,
        "error": msg[:500],
        "failure_type": fail_type,
        "pricing": None,
        "offer": None,
    }
    out.update(extra)
    return out


def _normalise_reader_output(data: dict, browser_data: dict) -> dict:
    """Turn the page reader's {status,fail_type,...} into the service's result shape."""
    if not isinstance(data, dict):
        return _fail("agent_error", "Non-object output.")

    status = (data.get("status") or ("ok" if data.get("success") else "fail")).lower()
    if status != "ok":
        return _fail(
            (data.get("fail_type") or "agent_error").lower(),
            (data.get("note") or data.get("error") or "")[:200],
        )

    # status == ok: run the normal validator, then prefer our own product link
    merged = dict(data)
    merged["success"] = True
    result = validate_result(merged)
    if not result["success"]:
        return _fail("price_not_found", (data.get("note") or "")[:200])

    product_link = browser_data.get("product_link")
    got_url = result.get("product_url") or ""
    if product_link and (not got_url or "/search" in got_url or "/s?k=" in got_url):
        result["product_url"] = product_link
    if not result.get("product_url"):
        final = browser_data.get("final_url") or ""
        if "/product/" in final or "/dp/" in final or "/products/" in final:
            result["product_url"] = final
    result["failure_type"] = None

    return result



def size_equivalence(product: str) -> str | None:
    """Express "4 x 415g" as a total, so a page labelled "4 pack" or "1.66 kg" is recognisable."""
    m = re.search(r"(\d+)\s*(?:x|×)\s*(\d+(?:\.\d+)?)\s*(g|kg|ml|l)\b", product, re.I)
    if not m:
        return None
    count, size, unit = int(m.group(1)), float(m.group(2)), m.group(3).lower()
    total = count * size
    total_str = f"{total:g} {unit}"
    if unit == "g":
        total_str += f" = {total / 1000:.2f} kg"
    if unit == "ml":
        total_str += f" = {total / 1000:.2f} L"
    return f"{count} x {size:g} {unit} = {total_str} in total. A listing named '{count} pack', '{count} x {size:g} {unit}' or '{total_str.split(' = ')[1] if ' = ' in total_str else total_str}' is the SAME product."



def pick_amazon_listing(product: str, tiles: list) -> dict | None:
    """Choose the listing matching the requested brand, size and pack count.

    Deterministic on purpose: this only decides WHICH page to open. The price and the ways to
    buy are read from that item page by the model.
    """
    if not tiles:
        return None
    key = product.lower()
    brand = key.split()[0]
    size_m = re.search(r"(\d+(?:\.\d+)?)\s*(g|kg|ml|l)\b", key)
    size = size_m.group(0).replace(" ", "") if size_m else None
    count_m = re.search(r"(\d+)\s*(?:x|×)\s*\d", key)
    count = int(count_m.group(1)) if count_m else None

    best, best_score = None, -99
    for tile in tiles:
        title = (tile.get("title") or "").lower()
        if brand and brand not in title:
            continue
        score = 0
        if size and size in title.replace(" ", ""):
            score += 5
        inner = re.search(r"(\d+)\s*(?:x|×)\s*\d", title)
        pack_of = re.search(r"pack of\s*(\d+)", title)
        effective = (int(inner.group(1)) * int(pack_of.group(1))) if (inner and pack_of) else (int(inner.group(1)) if inner else None)
        if count:
            if effective == count:
                score += 6
            elif effective:
                score -= 9
        elif pack_of:
            score -= 8
        if score > best_score:
            best, best_score = tile, score
    return best if best_score > 0 else None


def cache_key(url: str, store: str = "") -> str:
    """Stable identity for a product page.

    Search-result URLs carry rotating ref/query noise, so an Amazon page is keyed by its ASIN.
    Everything else falls back to the canonical product URL.
    """
    url = url or ""
    m = re.search(r"/dp/([A-Z0-9]{10})", url) or re.search(r"/gp/product/([A-Z0-9]{10})", url)
    if m:
        return f"amazon:{m.group(1)}"
    return url.split("?")[0].rstrip("/")


def page_fingerprint(browser_data: dict) -> str:
    """Identity of a page based only on the facts we would report.

    Built from the product title, the headline price and the purchase methods. Deliberately
    ignores the raw candidate list and body text, which vary between loads (carousels, "1k+
    bought", delivery dates, duplicate DOM nodes) even when the offer is unchanged.
    """
    import hashlib
    headline = ""
    for c in (browser_data.get("price_candidates") or []):
        m = re.search(r"£\s*([0-9]+\.[0-9]{2})", str(c.get("text") or ""))
        if m:
            headline = m.group(1)
            break
    options = sorted(f"{o.get('method')}:{o.get('price')}" for o in (browser_data.get("buying_options") or []))
    title = str(browser_data.get("title") or "")[:120]
    blob = "|".join([title, headline, ",".join(options)])
    return hashlib.sha256(blob.encode("utf-8", "ignore")).hexdigest()


def _page_payload(store: str, product: str, browser_data: dict) -> str:
    page_text = browser_data.get("text_snippet") or ""
    return json.dumps({
        "store": store,
        "requested_product": product,
        "requested_equivalence": size_equivalence(product),
        "page": {
            "url": browser_data.get("product_link") or browser_data.get("final_url"),
            "title": (browser_data.get("title") or "")[:200],
            "product_name": browser_data.get("product_name"),
            "text": page_text[:6000],
            "html": None if len(page_text) > 200 else (browser_data.get("html_snippet") or "")[:2500],
            "json_ld": browser_data.get("json_ld"),
            "prices": browser_data.get("price_candidates"),
            "offers": [
                o for o in (browser_data.get("offer_texts") or [])
                if "£" in o or any(k in o.lower() for k in
                    ("subscribe", "save", "for £", "clubcard", "nectar", "more", "voucher", "free"))
            ][:5],
            "unit_price": browser_data.get("per_unit"),
            "price_contexts": browser_data.get("price_contexts"),
            "buying_options_seen": browser_data.get("buying_options"),
            "availability_hint": browser_data.get("availability_hint"),
            "tiles": browser_data.get("search_tiles"),
        },
    }, indent=1)[:18000]


async def retrieve_with_browser(store: str, product: str, url: Optional[str] = None,
                                model: Optional[str] = None,
                                timeout: int = OPENCODE_TIMEOUT,
                                cache_get=None, cache_put=None) -> dict:
    """Fetch the page ourselves, then let the model read only that data.

    The model never browses. If the page cannot be fetched or is blocked we fail here and
    report a failure type instead of asking a model to go and look.
    """
    from app.agent.runner_browser import fetch_via_browser

    async def attempt(query: str):
        try:
            return await fetch_via_browser(store, query, url)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"[:200]}

    browser_data = await attempt(product)


    # Amazon: resolve the exact listing deterministically, then read that item page only.
    # One model call, on the page that actually states the price and the ways to buy.
    if store == "amazon" and not url and browser_data.get("search_tiles"):
        pick = pick_amazon_listing(product, browser_data["search_tiles"])
        if pick and pick.get("url"):
            try:
                detail = await fetch_via_browser(store, product, pick["url"])
                if not detail.get("error") and not detail.get("is_blocked"):
                    browser_data = detail
            except Exception:
                pass

    if not browser_data:
        return _fail("page_unreachable", "No page data returned.")

    page_text = browser_data.get("text_snippet") or ""
    title = browser_data.get("title") or ""
    blob = f"{title} {page_text}"

    if browser_data.get("error"):
        return _fail("page_unreachable", str(browser_data["error"])[:200])
    if browser_data.get("is_blocked") or "Access Denied" in blob or "Reference #18" in blob \
            or "Sorry, you have been blocked" in blob or "Just a moment" in title:
        return _fail("page_blocked")

    # Only what the reader needs. HTML is a small fallback for pages with no readable text.
    # Cache: if the page is exactly what we read last time, reuse that answer and skip the model.
    cache_url = cache_key(
        (result_url_hint := (browser_data.get("product_link") or browser_data.get("final_url") or "")),
        store,
    )
    fingerprint = page_fingerprint(browser_data)
    if cache_get and cache_url:
        try:
            hit = cache_get(cache_url)
        except Exception:
            hit = None
        if os.getenv("CACHE_DEBUG"):
            print("CACHE", cache_url, "stored", (hit or {}).get("fingerprint", "none")[:12], "computed", fingerprint[:12])
        if hit and hit.get("fingerprint") == fingerprint:
            cached = dict(hit["result"])
            cached["price_source"] = "cache"
            return cached

    payload = _page_payload(store, product, browser_data)

    result = await run_opencode(PAGE_READER_PROMPT + payload, model=model, timeout=timeout)

    # Try the configured fallback models when the active model is throttled, or when it
    # conservatively refuses a page that may still hold the answer.
    retryable_failures = {"rate_limited", "product_not_found", "size_mismatch", "price_not_found"}
    if not result.get("success") and result.get("failure_type") in retryable_failures:
        for alt in FALLBACK_MODELS:
            if alt == model:
                continue
            alt_result = await run_opencode(PAGE_READER_PROMPT + payload, model=alt, timeout=timeout)
            if alt_result.get("success"):
                result = alt_result
                break

    if not result.get("success"):
        ft = (result.get("failure_type") or "agent_error")
        retryable = {"product_not_found", "page_not_product", "size_mismatch"}
        tighter = shorten_query(product)
        if ft in retryable and not url and tighter.lower() != product.lower():
            browser_retry = await attempt(tighter)
            if browser_retry.get("error") or browser_retry.get("is_blocked"):
                return _fail(ft, (result.get("note") or result.get("error") or "")[:200])
            payload2 = json.dumps({
                "store": store, "requested_product": product,
                "page": {
                    "url": browser_retry.get("product_link") or browser_retry.get("final_url"),
                    "title": (browser_retry.get("title") or "")[:200],
                    "product_name": browser_retry.get("product_name"),
                    "text": (browser_retry.get("text_snippet") or "")[:6000],
                    "html": None if len(browser_retry.get("text_snippet") or "") > 200 else (browser_retry.get("html_snippet") or "")[:2500],
                    "json_ld": browser_retry.get("json_ld"),
                    "prices": browser_retry.get("price_candidates"),
                    "offers": browser_retry.get("offer_texts"),
                    "unit_price": browser_retry.get("per_unit"),
                    "availability_hint": browser_retry.get("availability_hint"),
                    "tiles": browser_retry.get("search_tiles"),
                },
            }, indent=1)[:18000]
            retry_result = await run_opencode(PAGE_READER_PROMPT + payload2, model=model, timeout=timeout)
            if retry_result.get("success"):
                browser_data = browser_retry
                result = retry_result
            else:
                return _fail(ft, (result.get("note") or result.get("error") or "")[:200])
        else:
            return _fail(ft, (result.get("note") or result.get("error") or "")[:200])

    product_link = browser_data.get("product_link")
    url = result.get("product_url") or ""
    if product_link and (not url or "/search" in url or "/s?k=" in url):
        result["product_url"] = product_link
    if not result.get("product_url"):
        final = browser_data.get("final_url") or ""
        if "/product/" in final or "/dp/" in final or "/products/" in final:
            result["product_url"] = final
    result["failure_type"] = None

    # Options come from the item page itself. Re-read it here so this does not depend on which
    # page the answer came from (listing, retry, or item page).
    if result.get("success") and store == "amazon":
        chosen = result.get("product_url") or ""
        if "/dp/" in chosen:
            try:
                fresh = await fetch_via_browser(store, product, chosen)
                if not fresh.get("error"):
                    browser_data = fresh
            except Exception:
                pass

    merged = {o.get("method"): o for o in (result.get("buying_options") or [])}
    for o in (browser_data.get("buying_options") or []):
        method = o.get("method")
        if method and method not in merged:
            merged[method] = {"method": method, "price": o.get("price"), "unit": o.get("unit")}
    if result.get("success") and merged:
        # Sanity: a purchase method for this item cannot be wildly different from its price.
        # Guards against a selector matching an unrelated block (e.g. a £49 "Fresh" tile).
        base = (merged.get("one_time_purchase") or {}).get("price") or result.get("price")
        if base:
            merged = {m: o for m, o in merged.items()
                      if m == "one_time_purchase" or
                      (isinstance(o.get("price"), (int, float)) and
                       0.3 * base <= o["price"] <= 3.0 * base)}
        result["buying_options"] = list(merged.values())

    if cache_put and result.get("success"):
        try:
            fp = fingerprint          # the fingerprint of the page this answer came from
            keys = {cache_url} if cache_url else set()
            extra = cache_key(result.get("product_url") or "", store)
            if extra:
                keys.add(extra)
            for k in keys:                    # write under both identities so the next read hits
                if k:
                    cache_put(k, fp, result)
        except Exception:
            pass

    # Derive the headline offer from the observed ways to buy: a cheaper subscription or
    # bundle is a real offer, and beats a text-only voucher.
    if result.get("success"):
        opts = {o.get("method"): o for o in (result.get("buying_options") or [])}
        one_time = (opts.get("one_time_purchase") or {}).get("price") or result.get("price")
        sns = (opts.get("subscribe_and_save") or {}).get("price")
        if sns and one_time and sns < one_time:
            result["offer"] = {
                "description": f"Subscribe & Save £{sns:.2f}",
                "type": "subscribe_save",
                "required_quantity": 1,
                "paid_quantity": None,
                "free_quantity": None,
                "bundle_price": float(sns),
                "effective_unit_price": float(sns),
                "loyalty_only": False,
                "recurring": True,
            }

    return result


# Sync wrapper for testing
def run_opencode_sync(task_prompt: str, model: Optional[str] = None) -> dict:
    return asyncio.run(run_opencode(task_prompt, model))
