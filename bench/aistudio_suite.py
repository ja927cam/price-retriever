"""Broader validation of a model on the reader task: accuracy, latency, tokens, and
behaviour under concurrency against a per-minute rate limit.

Usage:
    python bench/aistudio_suite.py google/gemini-3.5-flash-lite
"""
import asyncio, json, pathlib, sys, time

HERE = pathlib.Path(__file__).parent
OUT = HERE / "suite_results.json"
sys.path.insert(0, str(HERE.parent))

from app.agent.runner import retrieve_with_browser, LAST_USAGE  # noqa: E402

MODEL = sys.argv[1] if len(sys.argv) > 1 else "google/gemini-3.5-flash-lite"
CONCURRENCY = 3

ITEMS = [
    ("asda", "Heinz Baked Beans 4 x 415g"),
    ("tesco", "Robinsons Apple & Blackcurrant 1.75L Double Concentrate No Added Sugar Squash 1.75L"),
    ("sainsburys", "Cadbury Dairy Milk Chocolate Bar 180g"),
    ("morrisons", "Warburtons Toastie White Bread 800g"),
    ("amazon", "Coca-Cola Original Taste 24 x 330ml Cans"),
    ("asda", "Semi Skimmed Milk 2 Litres"),
    ("tesco", "Free Range Eggs 6 Pack"),
    ("sainsburys", "Bananas Loose"),
    ("morrisons", "British Chicken Breast Fillets 1kg"),
    ("amazon", "Persil Non Bio Washing Liquid 100 Washes"),
    ("tesco", "Hovis Soft White Medium Bread 800g"),
    ("asda", "Fairy Liquid Original 900ml"),
]


def snapshot():
    return dict(LAST_USAGE)


async def one(store, product):
    LAST_USAGE.update({"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cost": 0.0})
    started = time.monotonic()
    try:
        r = await retrieve_with_browser(store, product, None, model=MODEL)
    except Exception as e:
        return {"store": store, "product": product, "success": False,
                "failure_type": "exception", "error": str(e)[:160],
                "tokens": snapshot(), "wall": round(time.monotonic() - started, 1)}
    return {
        "store": store, "product": product,
        "success": r.get("success"), "price": r.get("price"),
        "failure_type": r.get("failure_type"), "error": (r.get("error") or "")[:120],
        "pricing": r.get("pricing"), "url": r.get("product_url"),
        "tokens": snapshot(), "wall": round(time.monotonic() - started, 1),
    }


async def main():
    results = {"model": MODEL, "sequential": [], "concurrent": {}}
    print(f"== sequential: {len(ITEMS)} items, model {MODEL}", flush=True)
    for store, product in ITEMS:
        rec = await one(store, product)
        results["sequential"].append(rec)
        OUT.write_text(json.dumps(results, indent=2))
        mark = "OK " if rec["success"] else "MISS"
        print(f"  {store:11} {mark} £{rec.get('price')} {rec['wall']}s {rec.get('failure_type') or ''}", flush=True)

    ok = [r for r in results["sequential"] if r["success"]]
    print(f"  -> {len(ok)}/{len(ITEMS)} answered", flush=True)

    # concurrency burst: one product, five stores at once (what /prices does)
    print(f"\n== concurrent: 5 stores at once, semaphore {CONCURRENCY}", flush=True)
    product = "Heinz Baked Beans 4 x 415g"
    stores = ["amazon", "asda", "tesco", "sainsburys", "morrisons"]
    sem = asyncio.Semaphore(CONCURRENCY)

    async def guarded(store):
        async with sem:
            return await one(store, product)

    started = time.monotonic()
    burst = await asyncio.gather(*(guarded(s) for s in stores))
    wall = round(time.monotonic() - started, 1)
    results["concurrent"] = {"wall": wall, "items": burst}
    OUT.write_text(json.dumps(results, indent=2))
    for rec in burst:
        print(f"  {rec['store']:11} {'OK ' if rec['success'] else 'MISS'} £{rec.get('price')} "
              f"{rec['wall']}s {rec.get('failure_type') or ''}", flush=True)
    print(f"  -> burst wall {wall}s, {sum(1 for r in burst if r['success'])}/5 answered", flush=True)
    print(f"\nwrote {OUT}")


asyncio.run(main())
