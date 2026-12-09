import sys
sys.path.insert(0, ".")
from app.schemas import PriceRequest
from app.retailers import is_allowed_url
from app.agent.runner import extract_json, validate_result
import pytest

def test_valid_request():
    r = PriceRequest(store="asda", product="Heinz Beans")
    assert r.store == "asda"

def test_invalid_store():
    with pytest.raises(Exception):
        PriceRequest(store="invalid", product="Beans")

def test_empty_product():
    with pytest.raises(Exception):
        PriceRequest(store="tesco", product="  ")

def test_url_validation():
    r = PriceRequest(store="tesco", product="a", url="https://www.tesco.com/groceries/en-GB/products/123")
    assert r.url is not None
    with pytest.raises(Exception):
        PriceRequest(store="tesco", product="a", url="ftp://example.com")

def test_is_allowed_url_retailer():
    assert is_allowed_url("https://www.tesco.com/groceries/en-GB/products/123") is True
    assert is_allowed_url("https://groceries.asda.com/product/123") is True
    assert is_allowed_url("https://www.amazon.co.uk/s?k=beans") is True

def test_block_private():
    assert is_allowed_url("http://localhost:3000") is False
    assert is_allowed_url("http://127.0.0.1/admin") is False
    assert is_allowed_url("http://169.254.169.254/latest/meta-data/") is False
    assert is_allowed_url("http://10.0.0.1/internal") is False
    assert is_allowed_url("http://192.168.1.1/") is False

def test_extract_json_direct():
    data = extract_json('{"success": true, "price": 1.23}')
    assert data["success"] is True

def test_extract_json_codeblock():
    data = extract_json('```json\n{"success": false, "price": null}\n```')
    assert data["success"] is False

def test_extract_json_embedded():
    data = extract_json('Some text before {"success": true, "price": 2.5, "currency":"GBP"} some after')
    assert data["price"] == 2.5

def test_validate_result_success():
    r = validate_result({"success": True, "price": "3.25", "currency":"GBP","availability":"in_stock","product_url":"https://example.com","confidence":0.98,"price_source":"html"})
    assert r["price"] == 3.25
    assert r["success"] is True

def test_validate_result_failure():
    r = validate_result({"success": False, "error":"not found"})
    assert r["success"] is False
    assert r["price"] is None

def test_browser_helpers_import():
    from app.browser.chromium import get_manager
    assert get_manager() is not None
