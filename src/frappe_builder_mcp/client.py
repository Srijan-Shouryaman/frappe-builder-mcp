"""Async Frappe REST API client for Frappe Builder."""

from __future__ import annotations

import json
from typing import Any, Self
from urllib.parse import quote

import httpx

from .config import Settings
from .errors import ConflictError, FrappeAPIError, NotFoundError


def _extract_frappe_error(response: httpx.Response) -> tuple[str, str | None]:
    """Parse Frappe's JSON error payload into `(human_message, exc_type)`."""
    exc_type: str | None = None
    try:
        body = response.json()
    except ValueError:
        text = response.text.strip()
        return (text[:400] or f"HTTP {response.status_code}"), None

    if isinstance(body, dict):
        exc_type = body.get("exc_type")
        if raw_msgs := body.get("_server_messages"):
            try:
                msgs = json.loads(raw_msgs) if isinstance(raw_msgs, str) else raw_msgs
                if isinstance(msgs, list) and msgs:
                    first = json.loads(msgs[0]) if isinstance(msgs[0], str) else msgs[0]
                    if isinstance(first, dict) and first.get("message"):
                        return str(first["message"]), exc_type
            except (ValueError, TypeError):
                pass
        if body.get("message") and isinstance(body["message"], str):
            return body["message"], exc_type
        if body.get("exception"):
            return str(body["exception"]), exc_type
    return f"Frappe API error (HTTP {response.status_code})", exc_type


class FrappeClient:
    """Thin async REST wrapper over a Frappe + Builder site."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        headers: dict[str, str] = {"Accept": "application/json"}
        if auth := settings.auth_header:
            headers["Authorization"] = auth
        if settings.frappe_site_host:
            headers["Host"] = settings.frappe_site_host

        self._http = httpx.AsyncClient(
            base_url=settings.frappe_url,
            headers=headers,
            timeout=settings.request_timeout_s,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    def _raise_for_response(self, response: httpx.Response) -> None:
        if 200 <= response.status_code < 300:
            return
        message, exc_type = _extract_frappe_error(response)
        if response.status_code == 404 or exc_type == "DoesNotExistError":
            raise NotFoundError(message, details={"status_code": response.status_code})
        if response.status_code == 409 or exc_type == "TimestampMismatchError":
            raise ConflictError(
                f"Frappe rejected a stale document update: {message}",
                details={"status_code": response.status_code, "exc_type": exc_type},
            )
        if response.status_code in (401, 403):
            raise FrappeAPIError(
                f"Authentication/permission error ({response.status_code}): {message}. "
                "Verify FRAPPE_API_KEY and FRAPPE_API_SECRET in .env.",
                status_code=response.status_code,
                exc_type=exc_type,
            )
        raise FrappeAPIError(message, status_code=response.status_code, exc_type=exc_type)

    async def list_docs(
        self,
        doctype: str,
        *,
        fields: list[str] | None = None,
        filters: dict[str, Any] | list[Any] | None = None,
        order_by: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit_page_length": limit}
        if fields is not None:
            params["fields"] = json.dumps(fields)
        if filters is not None:
            params["filters"] = json.dumps(filters)
        if order_by:
            params["order_by"] = order_by
        resp = await self._http.get(f"/api/resource/{quote(doctype, safe='')}", params=params)
        self._raise_for_response(resp)
        return list(resp.json().get("data") or [])

    async def get_doc(self, doctype: str, name: str) -> dict[str, Any]:
        path = f"/api/resource/{quote(doctype, safe='')}/{quote(name, safe='')}"
        resp = await self._http.get(path)
        self._raise_for_response(resp)
        return dict(resp.json().get("data") or {})

    async def create_doc(self, doctype: str, data: dict[str, Any]) -> dict[str, Any]:
        path = f"/api/resource/{quote(doctype, safe='')}"
        resp = await self._http.post(path, json=data)
        self._raise_for_response(resp)
        return dict(resp.json().get("data") or {})

    async def update_doc(
        self, doctype: str, name: str, data: dict[str, Any]
    ) -> dict[str, Any]:
        path = f"/api/resource/{quote(doctype, safe='')}/{quote(name, safe='')}"
        resp = await self._http.put(path, json=data)
        self._raise_for_response(resp)
        return dict(resp.json().get("data") or {})

    async def delete_doc(self, doctype: str, name: str) -> None:
        path = f"/api/resource/{quote(doctype, safe='')}/{quote(name, safe='')}"
        resp = await self._http.delete(path)
        self._raise_for_response(resp)

    async def run_doc_method(
        self,
        doctype: str,
        name: str,
        method: str,
        args: dict[str, Any] | None = None,
    ) -> Any:
        """Invoke a `@frappe.whitelist()` method on a specific Frappe document."""
        payload: dict[str, Any] = {
            "dt": doctype,
            "dn": name,
            "method": method,
        }
        if args:
            payload["args"] = json.dumps(args)
        resp = await self._http.post("/api/method/run_doc_method", json=payload)
        self._raise_for_response(resp)
        body = resp.json()
        return body.get("message")

    async def call_method(
        self,
        method_path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        http_method: str = "POST",
    ) -> Any:
        """Invoke a standalone `@frappe.whitelist()` Python function."""
        url = f"/api/method/{method_path}"
        if http_method.upper() == "GET":
            resp = await self._http.get(url, params=params)
        else:
            resp = await self._http.post(url, params=params, json=json_body)
        self._raise_for_response(resp)
        content_type = resp.headers.get("content-type", "")
        if "application/json" in content_type:
            return resp.json().get("message")
        return resp.text
