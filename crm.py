"""Thin, defensive client for the CRM sandbox API."""
import time
import requests

import config as C


class CRMError(Exception):
    pass


def extract_items(data):
    """The API may return a bare list or a wrapper object; handle both."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("items", "accounts", "data", "results", "records", "contacts"):
            if isinstance(data.get(k), list):
                return data[k]
    return []


def unwrap(data):
    """Single-object responses may be wrapped as {"account": {...}}."""
    if isinstance(data, dict):
        for k in ("account", "data", "item"):
            if isinstance(data.get(k), dict):
                return data[k]
    return data


def account_id(acc):
    for k in C.FIELD_ALIASES["id"]:
        if isinstance(acc, dict) and acc.get(k) not in (None, ""):
            return str(acc[k])
    return None


class CRM:
    def __init__(self, token=None, api_base=None, read_only=False):
        self.api_base = (api_base or C.API_BASE).rstrip("/")
        self.read_only = read_only
        self.s = requests.Session()
        self.s.headers.update({
            "Authorization": f"Bearer {token or C.TOKEN}",
            "Accept": "application/json",
            "User-Agent": "bellhaven-crm-sync/1.0",
        })

    def _req(self, method, path, **kw):
        if method != "GET" and self.read_only:
            raise CRMError(f"Refusing {method} {path}: client is read-only (pipeline never writes)")
        url = self.api_base + path
        last = None
        for attempt in range(4):
            try:
                r = self.s.request(method, url, timeout=30, **kw)
            except requests.RequestException as e:
                last = e
                time.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                last = f"{r.status_code} {r.text[:200]}"
                time.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code >= 400:
                raise CRMError(f"{method} {path} -> {r.status_code}: {r.text[:500]}")
            return r.json() if r.content else {}
        raise CRMError(f"{method} {path} failed after retries: {last}")

    # ---- reads ----
    def me(self):
        return self._req("GET", "/me")

    def list_accounts(self, **filters):
        out, seen, page = [], set(), 1
        while page < 500:
            params = {"page": page, "page_size": C.PAGE_SIZE, **filters}
            data = self._req("GET", "/accounts", params=params)
            items = extract_items(data)
            new = [a for a in items if account_id(a) not in seen]
            if not new:
                break  # empty page, or server ignored the page param
            for a in new:
                seen.add(account_id(a))
            out.extend(new)
            total = data.get("total") if isinstance(data, dict) else None
            if (isinstance(total, int) and len(out) >= total) or len(items) < C.PAGE_SIZE:
                break
            page += 1
        return out

    def get_account(self, acc_id):
        return unwrap(self._req("GET", f"/accounts/{acc_id}"))

    def list_contacts(self, acc_id):
        return extract_items(self._req("GET", "/contacts", params={"account_id": acc_id, "page_size": 50}))

    # ---- writes (only ever called from apply.py after a human approves) ----
    def update_account(self, acc_id, fields):
        return unwrap(self._req("PATCH", f"/accounts/{acc_id}", json=fields))

    def create_account(self, fields):
        return unwrap(self._req("POST", "/accounts", json=fields))
