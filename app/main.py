from fastapi import FastAPI
from fastapi.responses import JSONResponse
import asyncio
from app.api import router
from app.browser.chromium import get_manager

app = FastAPI(title="Price Retriever", version="1.0.0", description="Containerised AI Price Retrieval Service using OpenCode + Playwright")

app.include_router(router)

@app.on_event("startup")
async def startup():
    # Pre-launch browser lazily; health will check
    pass

@app.on_event("shutdown")
async def shutdown():
    try:
        await get_manager().close()
    except:
        pass
