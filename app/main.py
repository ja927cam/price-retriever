from fastapi import FastAPI
from fastapi.responses import JSONResponse
import asyncio
from app.api import router
from app.ui import router as ui_router
from app import store, scheduler
from app.browser.chromium import get_manager

app = FastAPI(title="Price Retriever", version="1.0.0", description="Containerised AI Price Retrieval Service using OpenCode + Playwright")

app.include_router(router)
app.include_router(ui_router)

@app.on_event("startup")
async def startup():
    # One piece of state: the watchlist/cache database on the mounted volume.
    store.init()
    scheduler.start()

@app.on_event("shutdown")
async def shutdown():
    try:
        await scheduler.stop()
    except Exception:
        pass
    try:
        await get_manager().close()
    except:
        pass
