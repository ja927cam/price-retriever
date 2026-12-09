import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, AsyncMock
import sys
sys.path.insert(0, ".")

from app.main import app

client = TestClient(app)

def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    data = r.json()
    assert "status" in data
    assert "model" in data

def test_price_invalid_store():
    r = client.post("/price", json={"store":"invalid","product":"beans"})
    assert r.status_code == 422

def test_price_missing_product():
    r = client.post("/price", json={"store":"asda","product":""})
    assert r.status_code == 422

def test_price_url_optional():
    with patch("app.api.retrieve_with_browser", new_callable=AsyncMock) as mock:
        mock.return_value = {"success": True, "price": 3.25, "currency":"GBP","availability":"in_stock","product_url":"https://groceries.asda.com/product/123","confidence":0.98,"price_source":"html","error":None}
        r = client.post("/price", json={"store":"asda","product":"Heinz Beans 4x415g"})
        assert r.status_code == 200
        assert r.json()["price"] == 3.25

def test_price_with_url():
    with patch("app.api.retrieve_with_browser", new_callable=AsyncMock) as mock:
        mock.return_value = {"success": True, "price": 2.5, "currency":"GBP","availability":"in_stock","product_url":"https://www.tesco.com/groceries/en-GB/products/123","confidence":0.9,"price_source":"json-ld","error":None}
        r = client.post("/price", json={"store":"tesco","product":"Coffee","url":"https://www.tesco.com/groceries/en-GB/products/123"})
        assert r.status_code == 200
        assert r.json()["success"] is True

def test_price_block_private_ip():
    r = client.post("/price", json={"store":"tesco","product":"Coffee","url":"http://localhost:3000/admin"})
    assert r.status_code == 400

def test_price_block_169():
    r = client.post("/price", json={"store":"tesco","product":"Coffee","url":"http://169.254.169.254/latest/meta-data/"})
    assert r.status_code == 400

def test_price_agent_failure():
    with patch("app.api.retrieve_with_browser", new_callable=AsyncMock) as mock:
        mock.return_value = {"success": False, "price": None, "currency":"GBP","availability":"unknown","product_url":None,"confidence":0.0,"price_source":None,"error":"Could not locate"}
        r = client.post("/price", json={"store":"morrisons","product":"Nonexistent Product XYZ 999g"})
        assert r.status_code == 200
        assert r.json()["success"] is False
        assert r.json()["error"] is not None

def test_price_malformed_output_handled():
    with patch("app.api.retrieve_with_browser", new_callable=AsyncMock) as mock:
        mock.return_value = {"success": False, "price": None, "currency":"GBP","availability":"unknown","product_url":None,"confidence":0.0,"price_source":None,"error":"Malformed agent output"}
        r = client.post("/price", json={"store":"amazon","product":"Test"})
        assert r.json()["success"] is False

def test_price_timeout_handled():
    with patch("app.api.retrieve_with_browser", new_callable=AsyncMock) as mock:
        mock.return_value = {"success": False, "price": None, "currency":"GBP","availability":"unknown","product_url":None,"confidence":0.0,"price_source":None,"error":"Agent timed out after 120s"}
        r = client.post("/price", json={"store":"sainsburys","product":"Milk"})
        assert "timed out" in r.json()["error"].lower()
