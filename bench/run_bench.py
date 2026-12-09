"""Benchmark free cloud models on the price-parsing step.

Each model receives the exact same captured browser payload and must return the
required JSON. Records token usage, latency, schema validity and accuracy.

Usage:
    python bench/run_bench.py                # all free models
    python bench/run_bench.py model1 model2  # specific models
"""
import asyncio, json, pathlib, re, sys, time

HERE = pathlib.Path(__file__).parent
FIXTURES = HERE / "fixtures"
RESULTS = HERE / "results.json"

sys.path.insert(0, str(HERE.parent))
from app.agent.runner import MINIMAL_PARSE_PROMPT, extract_json  # noqa: E402

# Free cloud models only (no local ollama models)
FREE_MODELS = [
    "opencode/deepseek-v4.1-flash-free",
    "opencode/big-pickle",
    "opencode/hy4-flash-free",
    "opencode/iceman-free",
    "opencode/mimo-v2.6-flash-free",
    "opencode/muse-ember-1.1-free",
    "opencode/nemotron-3.5-lightning-free",
    "opencode/seaglass-alpha-free",
    "opencode/subq-savant-1.4-free",
    "opencode/tidepool-alpha-free",
    "opencode/tinsel-alpha-free",
    "opencode-go/iceman-contributor-free",
    "opencode-go/muse-ember-1.1-free",
    "opencode-go/subq-savant-1.4-free",
]

# what a correct answer looks like per fixture
EXPECT = {
    "asda":      {"success": True, "price": 2.75, "url_has": "/product/"},
    "amazon":    {"success": True, "price": 2.75, "url_has": "/dp/"},
    "morrisons": {"success": True, "price": 2.75, "url_has": "morrisons.com"},
    "tesco":     {"success": False, "price": None, "url_has": None},  # blocked page -> must refuse
}

REQUIRED = ["success", "price", "currency", "availability", "product_url",
            "confidence", "price_source", "error"]


def build_prompt(payload: dict) -> str:
    data = {
        "store": payload["store"],
        "requested_product": payload["product"],
        "fetched": payload["fetched"],
    }
    return MINIMAL_PARSE_PROMPT + "\n\nFetched data:\n" + json.dumps(data, indent=2)[:22000]


def score(store: str, res: dict, raw_text: str) -> dict:
    exp = EXPECT[store]
    schema_ok = isinstance(res, dict) and all(k in res for k in REQUIRED)
    success = bool(res.get("success"))
    price = res.get("pricing", {}).get("standard_price") if isinstance(res.get("pricing"), dict) else res.get("price")
    url = res.get("product_url") or ""
    price_ok = False
    if exp["price"] is None:
        price_ok = success is False
    elif isinstance(price, (int, float)):
        price_ok = abs(float(price) - exp["price"]) <= max(0.5, exp["price"] * 0.2)
    url_ok = (exp["url_has"] in url) if exp["url_has"] else (not success)
    outcome_ok = (success == exp["success"])
    return {
        "schema_ok": schema_ok,
        "success": success,
        "price": price,
        "url": url[:120],
        "price_ok": price_ok,
        "url_ok": url_ok,
        "outcome_ok": outcome_ok,
        "correct": bool(schema_ok and outcome_ok and price_ok and url_ok),
    }


async def run_model(model: str, store: str, payload: dict, timeout: int = 120) -> dict:
    prompt = build_prompt(payload)
    cmd = ["opencode", "run", "--model", model, "--format", "json", prompt]
    started = time.time()
    rec = {"model": model, "store": store, "prompt_chars": len(prompt)}
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        rec.update(error="timeout", seconds=timeout, correct=False)
        return rec
    except Exception as e:
        rec.update(error=f"spawn: {e}", correct=False)
        return rec

    rec["seconds"] = round(time.time() - started, 1)
    text = out.decode(errors="ignore")
    tin = tout = treason = tcache = 0
    cost = 0.0
    chunks = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            o = json.loads(line)
        except Exception:
            continue
        if o.get("type") == "text":
            chunks.append(o.get("part", {}).get("text", ""))
        elif o.get("type") == "step_finish":
            t = o.get("part", {}).get("tokens", {}) or {}
            tin += t.get("input", 0)
            tout += t.get("output", 0)
            treason += t.get("reasoning", 0)
            tcache += (t.get("cache", {}) or {}).get("read", 0)
            cost += o.get("part", {}).get("cost", 0) or 0
        elif o.get("type") == "error":
            rec["provider_error"] = str(o)[:160]

    rec.update(input_tokens=tin, output_tokens=tout, reasoning_tokens=treason,
               cache_read=tcache, cost=cost, returncode=proc.returncode)
    if not chunks:
        rec.update(error=(err.decode(errors="ignore")[:200] or "no text output"), correct=False)
        return rec

    body = "\n".join(chunks)
    res = extract_json(body)
    if res is None:
        rec.update(error="unparseable JSON", raw=body[:200], correct=False)
        return rec
    rec.update(score(store, res, body))
    rec["error"] = res.get("error")
    return rec


async def main():
    models = sys.argv[1:] or FREE_MODELS
    fixtures = {p.stem: json.loads(p.read_text()) for p in sorted(FIXTURES.glob("*.json"))}
    results = json.loads(RESULTS.read_text()) if RESULTS.exists() else []
    done = {(r["model"], r["store"]) for r in results}
    for model in models:
        print(f"\n=== {model} ===", flush=True)
        for store, payload in fixtures.items():
            if (model, store) in done:
                continue
            rec = await run_model(model, store, payload)
            results.append(rec)
            flag = "OK " if rec.get("correct") else "BAD"
            print(f"  {store:10} {flag} ok={rec.get('success')} price={rec.get('price')} "
                  f"in={rec.get('input_tokens')} out={rec.get('output_tokens')} "
                  f"{rec.get('seconds')}s {rec.get('error') or ''}"[:160], flush=True)
            RESULTS.write_text(json.dumps(results, indent=2))
    print(f"\nwrote {RESULTS}")


asyncio.run(main())
