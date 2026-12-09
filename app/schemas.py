from pydantic import BaseModel, Field, field_validator
from typing import Optional, Literal
from app.config import SUPPORTED_STORES

class PriceRequest(BaseModel):
    store: str = Field(..., description="Retailer identifier")
    product: str = Field(..., min_length=1, description="Human-readable product description")
    url: Optional[str] = Field(None, description="Previously discovered product URL")

    @field_validator("store")
    @classmethod
    def validate_store(cls, v):
        v = v.lower().strip()
        if v not in SUPPORTED_STORES:
            raise ValueError(f"Unsupported store '{v}'. Supported: {', '.join(sorted(SUPPORTED_STORES))}")
        return v

    @field_validator("product")
    @classmethod
    def validate_product(cls, v):
        if not v or not v.strip():
            raise ValueError("Product description must not be empty")
        return v.strip()

    @field_validator("url")
    @classmethod
    def validate_url(cls, v):
        if v is None:
            return v
        v = v.strip()
        if v == "":
            return None
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("URL must start with http:// or https://")
        return v

class PricingDetail(BaseModel):
    """Detailed pricing to handle standard vs loyalty and per-unit."""
    standard_price: Optional[float] = Field(None, description="Price for 1 without loyalty/offer (single unit)")
    loyalty_price: Optional[float] = Field(None, description="Loyalty/card price for 1 if different, else null")
    loyalty_scheme: Optional[str] = Field(None, description="e.g. Clubcard, Nectar, Morrisons More, null if not loyalty")
    per_unit_price: Optional[str] = Field(None, description="Raw per-unit text like '£0.81/100g' or '£2.31/kg'")

class OfferDetail(BaseModel):
    """Minimal structured offer. Null if no offer. Raw description always preserved."""
    description: Optional[str] = Field(None, description="Raw offer text exactly as shown, e.g. '3 for 2', '3 for £5', 'Buy 1 get 1 free', 'Clubcard Price £2.00'")
    type: Optional[str] = Field(None, description="one of: none, loyalty, multibuy, bundle, bogof, bogo, freebie, discount, other")
    required_quantity: Optional[int] = Field(None, description="How many you must buy/take to trigger offer, e.g. 3 for '3 for 2'")
    paid_quantity: Optional[int] = Field(None, description="How many you pay for, e.g. 2 for '3 for 2' (pay 2, get 1 free)")
    free_quantity: Optional[int] = Field(None, description="How many free, e.g. 1 for '3 for 2'. Redundant with paid_quantity but explicit.")
    bundle_price: Optional[float] = Field(None, description="Total you pay for required_quantity when bundle_price is fixed, e.g. 5.00 for '3 for £5'")
    effective_unit_price: Optional[float] = Field(None, description="bundle_price / required_quantity if bundle, else null")
    loyalty_only: bool = Field(False, description="True if offer only available with loyalty card")
    recurring: bool = Field(False, description="True for subscription pricing (e.g. Amazon Subscribe & Save), applies per delivery")

class BuyingOption(BaseModel):
    """One way to obtain the item, with its price (item page only)."""
    method: str = Field(..., description="one_time_purchase, subscribe_and_save, amazon_fresh, other_seller, multibuy")
    price: float = Field(..., description="Price per unit paid under this method")
    unit: Optional[str] = Field(None, description="Unit price as shown, e.g. '£2.51 /100 ml'")


class PriceResponse(BaseModel):
    success: bool
    store: str
    product: str
    price: Optional[float] = None  # kept for backwards compat = pricing.standard_price
    currency: str = "GBP"
    availability: str = "unknown"
    product_url: Optional[str] = None
    confidence: float = 0.0
    price_source: Optional[str] = None
    error: Optional[str] = None
    # Machine-readable reason when success is false
    failure_type: Optional[str] = None
    # New detailed fields - minimal but sufficient for offers/loyalty
    pricing: Optional[PricingDetail] = None
    offer: Optional[OfferDetail] = None
    buying_options: list[BuyingOption] = Field(default_factory=list)

class ModelInfo(BaseModel):
    provider: str
    id: str
    name: str

class ModelsResponse(BaseModel):
    models: list[ModelInfo]

class CurrentModelResponse(BaseModel):
    provider: str
    model: str
    display_name: str
    full: str

class SetModelRequest(BaseModel):
    provider: str
    model: str

class BatchPriceRequest(BaseModel):
    product: str = Field(..., min_length=1, description="Human-readable product description, used for all stores")
    stores: list[str] = Field(..., min_length=1, description="List of retailer identifiers - subset of amazon,asda,tesco,sainsburys,morrisons. Use all 5 for cross-shop.")
    urls: Optional[dict[str, Optional[str]]] = Field(None, description="Optional mapping store -> previously discovered URL. Missing keys treated as null.")
    @field_validator("stores")
    @classmethod
    def validate_stores(cls, v):
        if not v:
            raise ValueError("stores must not be empty")
        norm = []
        for s in v:
            s = s.lower().strip()
            if s not in SUPPORTED_STORES:
                raise ValueError(f"Unsupported store '{s}'. Supported: {', '.join(sorted(SUPPORTED_STORES))}")
            if s not in norm:
                norm.append(s)
        if len(norm) > 5:
            raise ValueError("Maximum 5 stores")
        return norm
    @field_validator("product")
    @classmethod
    def validate_product_batch(cls, v):
        if not v or not v.strip():
            raise ValueError("Product description must not be empty")
        return v.strip()

class BatchPriceResponse(BaseModel):
    product: str
    results: list[PriceResponse]
    summary: Optional[dict] = None

class HealthResponse(BaseModel):
    status: str
    api: str
    opencode: str
    browser: str
    model: str

# Additional schemas for auth & stats (user requested)
class AuthKeyRequest(BaseModel):
    integration: str = Field(..., description="Integration ID, e.g. opencode-go, anthropic, openai")
    key: str = Field(..., min_length=1, description="API key")
    label: Optional[str] = None

class AuthEntry(BaseModel):
    id: str
    integrationID: str
    label: Optional[str] = None
    active: bool

class AuthListResponse(BaseModel):
    credentials: list[AuthEntry]

class AuthAddResponse(BaseModel):
    success: bool
    id: Optional[str] = None
    message: str


class WatchRequest(BaseModel):
    product: str = Field(..., min_length=1, description="Product description to watch")
    store: str = Field(..., description="Retailer identifier")
    target_price: float = Field(..., gt=0, description="Alert when the price is at or below this")
    emails: list[str] = Field(..., min_length=1, description="Where to send alerts")
    url: Optional[str] = Field(None, description="Known product URL, if any")

    @field_validator("store")
    @classmethod
    def _store(cls, v):
        v = v.lower().strip()
        if v not in SUPPORTED_STORES:
            raise ValueError(f"Unsupported store '{v}'")
        return v

    @field_validator("product")
    @classmethod
    def _product(cls, v):
        if not v.strip():
            raise ValueError("product must not be empty")
        return v.strip()

    @field_validator("emails")
    @classmethod
    def _emails(cls, v):
        cleaned = [e.strip() for e in v if e and e.strip()]
        if not cleaned:
            raise ValueError("at least one email required")
        for e in cleaned:
            if "@" not in e or e.startswith("@") or e.endswith("@"):
                raise ValueError(f"invalid email: {e}")
        return cleaned


class WatchUpdate(BaseModel):
    target_price: Optional[float] = Field(None, gt=0)
    emails: Optional[list[str]] = None
    active: Optional[bool] = None


class NotificationOut(BaseModel):
    id: int
    watch_id: int
    product: str
    store: str
    price: float
    target_price: float
    emails: list[str]
    sent_at: int
    ok: bool
    detail: Optional[str] = None


class WatchOut(BaseModel):
    id: int
    product: str
    store: str
    target_price: float
    emails: list[str]
    url: Optional[str] = None
    active: bool
    created_at: int
    last_checked_at: Optional[int] = None
    last_price: Optional[float] = None
    last_status: Optional[str] = None
    last_error: Optional[str] = None
    last_notified_price: Optional[float] = None
    last_notified_at: Optional[int] = None
