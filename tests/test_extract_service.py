from __future__ import annotations

import sys
from pathlib import Path

import pytest
import requests

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.services import extract_service as es


class FakeResponse:
    def __init__(self, *, content_type: str, chunks: list[bytes], status_error: Exception | None = None) -> None:
        self.headers = {"Content-Type": content_type}
        self._chunks = chunks
        self._status_error = status_error

    def raise_for_status(self) -> None:
        if self._status_error is not None:
            raise self._status_error

    def iter_content(self, chunk_size: int = 8192):  # noqa: ARG002 - mirrors requests API
        for chunk in self._chunks:
            yield chunk


def _page(**overrides):
    base = {
        "contact_email": None,
        "phone": None,
        "address": None,
        "postal_code": None,
        "maps_url": None,
        "contact_page": None,
        "linkedin_url": None,
        "notes": None,
        "og_site_name": None,
        "json_ld_name": None,
        "og_title": None,
        "page_title": None,
        "first_heading": None,
        "text": "",
        "signals": [],
        "contact_form_detected": False,
        "keyword_links": [],
        "domain": "example.com",
    }
    base.update(overrides)
    return base


def test_fetch_html_returns_html_when_under_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    body = b"<html><body>ok</body></html>"

    def fake_get(*args, **kwargs):  # noqa: ANN002, ANN003
        return FakeResponse(content_type="text/html; charset=utf-8", chunks=[body])

    monkeypatch.setattr(es.requests, "get", fake_get)

    assert es._fetch_html("https://example.com") == body.decode("utf-8")


def test_fetch_html_returns_none_when_over_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(es, "MAX_HTML_BYTES", 10)

    def fake_get(*args, **kwargs):  # noqa: ANN002, ANN003
        return FakeResponse(content_type="text/html", chunks=[b"123456", b"789012"])

    monkeypatch.setattr(es.requests, "get", fake_get)

    assert es._fetch_html("https://example.com") is None


def test_fetch_html_returns_none_for_non_html_content_type(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_get(*args, **kwargs):  # noqa: ANN002, ANN003
        return FakeResponse(content_type="application/json", chunks=[b'{"ok":true}'])

    monkeypatch.setattr(es.requests, "get", fake_get)

    assert es._fetch_html("https://example.com") is None


@pytest.mark.parametrize(
    "error",
    [
        requests.exceptions.Timeout("timed out"),
        requests.exceptions.RequestException("request failed"),
    ],
)
def test_fetch_html_returns_none_on_timeout_or_request_error(
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    def fake_get(*args, **kwargs):  # noqa: ANN002, ANN003
        raise error

    monkeypatch.setattr(es.requests, "get", fake_get)

    assert es._fetch_html("https://example.com") is None


def test_find_email_extracts_valid_email() -> None:
    html = "<html><body>Contact us at ops@realoperator.dk</body></html>"

    assert es._find_email(html) == "ops@realoperator.dk"


def test_find_email_uses_first_valid_and_ignores_placeholders() -> None:
    html = (
        "<html><body>"
        "your@email.com "
        "name@example.com "
        "first@operator.dk "
        "second@operator.dk"
        "</body></html>"
    )

    assert es._find_email(html) == "first@operator.dk"


def test_find_email_returns_none_for_placeholder_only() -> None:
    html = "<html><body>email@example.com your@email.com</body></html>"

    assert es._find_email(html) is None


def test_find_phone_extracts_international_phone() -> None:
    text = "Call us at +45 44 55 66 77"

    assert es._find_phone(text, text, "https://example.com") == "+4544556677"


def test_find_phone_normalizes_spaces_and_dashes() -> None:
    text = "Phone: +45 31-22 33 44"

    assert es._find_phone(text, text, "https://example.com") == "+4531223344"


def test_find_phone_ignores_invalid_repeated_digits() -> None:
    text = "Phone 11111111"

    assert es._find_phone(text, text, "https://example.com") is None


def test_contact_page_fallback_fetches_once_and_populates_missing_contact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    website = "https://example.com"
    contact_page = "https://example.com/reach-us"
    calls: list[str] = []

    def fake_fetch(url: str) -> str | None:
        calls.append(url)
        if url == website:
            return "<html>root</html>"
        if url == contact_page:
            return "<html>Email: support@operator.dk Tel: +45 12 34 56 78</html>"
        return None

    def fake_parse_page(html: str, base_url: str):
        if base_url == website:
            return _page(contact_page=contact_page, domain="example.com")
        return _page(domain="example.com")

    monkeypatch.setattr(es, "_fetch_html", fake_fetch)
    monkeypatch.setattr(es, "_parse_page", fake_parse_page)

    extracted = es._extract_website_data(website)

    assert extracted["contact_email"] == "support@operator.dk"
    assert extracted["phone"] == "+4512345678"
    assert calls.count(contact_page) == 1


def test_contact_page_fallback_does_not_overwrite_existing_contact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    website = "https://example.com"
    contact_page = "https://example.com/reach-us"
    calls: list[str] = []

    def fake_fetch(url: str) -> str | None:
        calls.append(url)
        if url == website:
            return "<html>root</html>"
        if url == contact_page:
            return "<html>Email: overwrite@operator.dk Tel: +45 99 88 77 66</html>"
        return None

    def fake_parse_page(html: str, base_url: str):
        if base_url == website:
            return _page(
                contact_email="already@operator.dk",
                phone="+4511112222",
                contact_page=contact_page,
                domain="example.com",
            )
        return _page(domain="example.com")

    monkeypatch.setattr(es, "_fetch_html", fake_fetch)
    monkeypatch.setattr(es, "_parse_page", fake_parse_page)

    extracted = es._extract_website_data(website)

    assert extracted["contact_email"] == "already@operator.dk"
    assert extracted["phone"] == "+4511112222"
    # The extra one-shot contact_page fetch should not happen when direct contact already exists.
    assert calls.count(contact_page) == 0
