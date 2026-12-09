"""Measure token usage and reported cost per real lookup for OpenCode Go models.

Runs a spread of real products across retailers, one call per item per model, and records the
real answer plus tokens/cost from the CLI's step_finish events (via runner.LAST_USAGE).
Results append to bench/go_results.json, so the run is resumable.

Usage:
    python bench/run_go_pricing.py                 # default models + items
    BENCH_TIMEOUT=180 python bench/run_go_pricing.py opencode-go/deepseek-v4.1-flash
"""
import asyncio, json, os, pathlib, sys, time

HERE = pathlib.Path(__file__).parent
OUT = HERE / "go_results.json"
sys.path.insert(0, str(HERE.parent))

from app.agent.runner import retrieve_with_browser, LAST_USAGE  # noqa: E402
from app.config import set_current_model  # noqa: E402

TIMEOUT = int(os.getenv("BENCH_TIMEOUT", "150"))

MODELS = [
    "opencode-go/deepseek-v4.1-flash",
    "opencode-go/claude-haiku-5-5",
    "opencode-go/qwen3.8-flash",
]

# spread of categories, pack sizes and loyalty behaviours
ITEMS = [
    ("asda", "Heinz Baked Beans 4 x 415g"),
    ("tesco", "Robinsons Apple & Blackcurrant 1.75L Double Concentrate No Added Sugar Squash 1.75L"),
    ("sainsburys", "Cadbury Dairy Milk Chocolate Bar 180g"),
    ("morrisons", "Warburtons Toastie White Bread 800g"),
    ("amazon", "Coca-Cola Original Taste 24 x 330ml Cans"),
]


async def main():
    models = sys.argv[1:] or MODELS
    results = json.loads(OUT.read_text()) if OUT.exists() else []
    done = {(r["model"], r["store"], r["product"]) for r in results}

    for model in models:
        print(f"\n=== {model} ===", flush=True)
        set_current_model(model)
        for store, product in ITEMS:
            if (model, store, product) in done:
                continue
            LAST_USAGE.update({"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cost": 0.0})
            started = time.monotonic()
            rec = {"model": model, "store": store, "product": product}
            try:
                ans = await retrieve_with_browser(store, product, None, model=model, timeout=TIMEOUT)
                rec.update(
                    success=ans.get("success"),
                    price=ans.get("price"),
                    url=ans.get("product_url"),
                    pricing=ans.get("pricing"),
                    offer=(ans.get("offer") or {}).get("description") if ans.get("offer") else None,
                    error=(ans.get("error") or "")[:160],
                )
            except Exception as e:
                rec.update(success=False, error=f"{type(e).__name__}: {e}"[:160])
            rec["tokens"] = dict(LAST_USAGE)
            rec["wall"] = round(time.monotonic() - started, 1)
            results.append(rec)
            OUT.write_text(json.dumps(results, indent=2))
            t = rec["tokens"]
            mark = "OK " if rec.get("success") else "MISS"
            print(f"  {store:11} {mark} £{rec.get('price')} in={t['input']} out={t['output']} "
                  f"cache={t['cache_read']} cost=${t['cost']:.6f} {rec['wall']}s "
                  f"{(rec.get('error') or '')[:40]}", flush=True)
    print(f"\nwrote {OUT}")


asyncio.run(main())
