import re
import time
import requests

API_URL = "https://sig.doorzo.com/"
DOORZO_BASE = "https://www.doorzo.com/zhTw/mall"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Referer": "https://www.doorzo.com/",
}

# Map ItemType → display name + URL key
ITEM_TYPE_MAP = {
    "ITEM_TYPE_MERCARI":    ("Mercari",       "mercari"),
    "ITEM_TYPE_YAHOO":      ("Yahoo Auctions","yahoo"),
    "ITEM_TYPE_RAKUMA":     ("Rakuma",         "rakuma"),
    "ITEM_TYPE_RAKUTEN":    ("Rakuten",        "rakuten"),
    "ITEM_TYPE_PAYPAY":     ("PayPay",         "paypay"),
    "ITEM_TYPE_SURUGAYA":   ("Surugaya",       "surugaya"),
    "ITEM_TYPE_AMAZON":     ("Amazon JP",      "amazon"),
    "ITEM_TYPE_AMIAMI":     ("AmiAmi",         "amiami"),
    "ITEM_TYPE_LASHINBANG": ("Lashinbang",     "lashinbang"),
    "ITEM_TYPE_MERCHANT":   ("Merchant",       "merchant"),
    "ITEM_TYPE_SNKRDUNK":   ("SNKRDUNK",       "snkrdunk"),
}

# Numeric Type field fallback (when ItemType string is absent)
_TYPE_NUM_MAP = {
    1:  ("Mercari",        "mercari"),
    2:  ("Rakuma",         "rakuma"),
    5:  ("PayPay",         "paypay"),
    6:  ("Rakuten",        "rakuten"),
    7:  ("Yahoo Auctions", "yahoo"),
    9:  ("Amazon JP",      "amazon"),
    10: ("Lashinbang",     "lashinbang"),
    12: ("SNKRDUNK",       "snkrdunk"),
}

# Doorzo proxy purchasing only works for C2C flea markets — exclude retail/B2C shops
_UNSUPPORTED_URL_KEYS = {"amazon", "rakuten", "lashinbang", "amiami", "surugaya", "snkrdunk", "merchant", "unknown"}

# URL-domain → (display_name, url_key) fallback
_URL_DOMAIN_MAP = {
    "snkrdunk.com":      ("SNKRDUNK",       "snkrdunk"),
    "amazon.co.jp":      ("Amazon JP",      "amazon"),
    "mercari.com":       ("Mercari",        "mercari"),
    "auctions.yahoo.co.jp": ("Yahoo Auctions", "yahoo"),
    "fril.jp":           ("Rakuma",         "rakuma"),
    "item.rakuten.co.jp":("Rakuten",        "rakuten"),
    "paypay-flea.jp":    ("PayPay",         "paypay"),
    "suruga-ya.jp":      ("Surugaya",       "surugaya"),
    "amiami.com":        ("AmiAmi",         "amiami"),
    "lashinbang.com":    ("Lashinbang",     "lashinbang"),
}

# Fallback: detect from LogoLink image filename
_LOGO_RE = re.compile(r"searchList_(\w+)")


def _resolve_source(item: dict) -> tuple[str, str]:
    """Return (display_name, url_key) for a result item."""
    it = item.get("ItemType", "")
    if it in ITEM_TYPE_MAP:
        return ITEM_TYPE_MAP[it]

    logo = item.get("LogoLink", "")
    m = _LOGO_RE.search(logo)
    if m:
        key = m.group(1)
        mapped = ITEM_TYPE_MAP.get(f"ITEM_TYPE_{key.upper()}")
        if mapped:
            return mapped

    # Infer from raw URL domain
    raw_url = item.get("Url", "")
    for domain, info in _URL_DOMAIN_MAP.items():
        if domain in raw_url:
            return info

    # Fall back to numeric Type field
    t = item.get("Type")
    if t in _TYPE_NUM_MAP:
        return _TYPE_NUM_MAP[t]

    return ("Unknown", "unknown")


def _item_price(item: dict) -> int | None:
    """Return JPY price. Prefers fixed price, falls back to bid/buy-now for auctions."""
    for field in ("JPYPrice", "BidJPYPrice", "BuyNowPrice"):
        v = item.get(field)
        if v and str(v).strip() not in ("", "0"):
            try:
                return int(v)
            except (ValueError, TypeError):
                pass
    return None


def _doorzo_url(item: dict, url_key: str) -> str:
    raw_id = item.get("Url", "") or item.get("Asin", "")
    # If already a full URL, hex-encode it (Doorzo detail URLs use hex-encoded source URLs)
    if raw_id.startswith("http"):
        raw_id = raw_id.encode().hex()
    return f"{DOORZO_BASE}/{url_key}/detail/{raw_id}"


def _condition_label(item: dict) -> str:
    prop = item.get("Property", "")
    if prop == "New":
        return "New"
    auction_info = item.get("AuctionInfo") or {}
    if auction_info or item.get("BidJPYPrice"):
        return "Auction"
    return "Used"


def _fetch_page(keyword: str, page_token: str = "") -> tuple[list[dict], str]:
    """Call the MixSearch API. Returns (raw_items, next_page_token)."""
    params: dict = {
        "n": "Sig.Front.SubSite.AppGlobal.MixSearch",
        "from": "INTERNATIONAL",
        "isNew": "15",
        "language": "en",
        "keyword": keyword,
        "filter": "",
        "classification": "",
        "condition": "",
        "seller": "",
        "onlyInStock": "1",
        "orderBy": "price_asc",
        "deviceId": "pc_doorzo_tool",
    }
    if page_token:
        params["pageToken"] = page_token

    resp = requests.get(API_URL, params=params, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    body = resp.json()

    if body.get("code") != 200:
        raise RuntimeError(f"API error {body.get('code')}: {body.get('msg', '')}")

    data = body.get("data", {})
    return data.get("items", []), data.get("nextPageToken", "")


def search_doorzo(keyword: str, min_price: int = 0, max_pages: int = 2) -> list[dict]:
    """Search Doorzo via the JSON API. Returns items sorted by price."""
    results: list[dict] = []
    page_token = ""
    prev_token = None

    for _ in range(max_pages):
        raw_items, next_token = _fetch_page(keyword, page_token)

        for item in raw_items:
            price = _item_price(item)
            if price is None or price < min_price:
                continue

            display_name, url_key = _resolve_source(item)
            if url_key in _UNSUPPORTED_URL_KEYS:
                continue

            results.append({
                "name":      item.get("Name", "Unknown"),
                "price":     price,
                "source":    display_name,
                "condition": _condition_label(item),
                "url":       _doorzo_url(item, url_key),
                "keyword":   keyword,
                "image_url": item.get("ImageUrl", ""),
            })

        # Stop when there are no more pages or token hasn't changed
        if not next_token or next_token == prev_token:
            break
        prev_token = page_token
        page_token = next_token
        time.sleep(0.5)

    return results
