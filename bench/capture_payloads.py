"""Capture browser payloads once so every model is benchmarked on identical input."""
import asyncio, json, pathlib, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.agent.runner_browser import fetch_via_browser

OUT = pathlib.Path(__file__).parent / "fixtures"
OUT.mkdir(exist_ok=True)

PRODUCT = "Robinsons Apple & Blackcurrant 1.75L Double Concentrate No Added Sugar Squash 1.75L"
STORES = ["morrisons"]


async def main():
    for store in STORES:
        data = await fetch_via_browser(store, PRODUCT, None)
        payload = {
            "store": store,
            "product": PRODUCT,
            "fetched": {
                "final_url": data.get("final_url"),
                "product_link": data.get("product_link"),
                "title": data.get("title"),
                "product_name": data.get("product_name"),
                "json_ld": data.get("json_ld"),
                "price_candidates": data.get("price_candidates"),
                "offer_texts": data.get("offer_texts"),
                "per_unit": data.get("per_unit"),
                "availability_hint": data.get("availability_hint"),
                "search_tiles": data.get("search_tiles"),
                "page_text": (data.get("text_snippet") or "")[:9000],
                "html": None,
            },
        }
        path = OUT / f"{store}.json"
        path.write_text(json.dumps(payload, indent=2)[:60000])
        print(f"{store:10} {path.name}  text={len(data.get('text_snippet') or '')} "
              f"tiles={len(data.get('search_tiles') or [])} link={'yes' if data.get('product_link') else 'no'}")


asyncio.run(main())
