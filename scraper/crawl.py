#!/usr/bin/env python3
"""বিন্দাজ Buildz product crawler.

Walks every category page listed in scraper/shops.json (all pages of processors,
graphics cards, motherboards, RAM, SSDs, power supplies, cases, coolers), reads
each product card (name, price, stock, link), sorts products into builder parts
with classify.py, and writes site/catalog.json:

  {"updated": "...", "shops": [...],
   "items": [{"id": "a1b2c3d4", "s": "Star Tech", "c": "gpu", "n": "ZOTAC ... RTX 5060 ...",
              "p": 39900, "st": 1, "u": "https://...", "m": "rtx5060"},              # CPU/GPU model
             {"id": "...", "c": "board", ..., "a": {"sock": "AM5", "ch": "B650M", ...}}]}  # part attributes

Usage:
  python scraper/crawl.py                      # crawl everything -> site/catalog.json
  python scraper/crawl.py --check              # page 1 of every category: how many products found
  python scraper/crawl.py --shop "Star Tech" --cat gpu --pages 2
  python scraper/crawl.py --test URL           # print the products found on one listing page
"""
import argparse
import datetime as dt
import hashlib
import json
import random
import os
import re
import sys
import time
import urllib.robotparser
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlencode, parse_qsl, urlunparse

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
from classify import classify, EST  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SHOPS = ROOT / "scraper" / "shops.json"
OUT = ROOT / "site" / "catalog.json"

UA = "BindaazBuildzPriceBot/2.1 (+https://bindaaz-buildz.smart-builder.workers.dev/about/; PC-builder price comparison)"
DELAY = (2.0, 4.0)
MAX_PAGES = 80
PRICE_MIN, PRICE_MAX = 300, 2_000_000

session = requests.Session()
session.headers.update({"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                        "Accept-Language": "en-US,en;q=0.8,bn;q=0.6", "Accept-Encoding": "gzip, deflate"})
# a page that is really a bot check ("Just a moment…", captcha) instead of the shop
CHALLENGE_RX = re.compile(r"just a moment|cf-chl|challenge-platform|checking your browser|captcha|access denied|attention required", re.I)
WHY = {"robots": "blocked by the shop's robots.txt (the crawler respects it)", 403: "HTTP 403: the shop refuses automated requests from GitHub's servers",
       429: "HTTP 429: too many requests, the shop asked us to slow down", 404: "HTTP 404: category page not found",
       "challenge": "the shop showed a bot check (captcha / 'Just a moment') instead of products",
       "failed": "no answer from the shop (timeout or connection error)", "empty": "page opened but no products were recognised",
       "partial": "the shop stopped answering part-way; the rest of this category is from the last run"}
_robots, _last, _slow = {}, {}, {}   # _slow: extra seconds between requests for a shop that asked us to slow down
STALE_MAX = 8        # runs (every 6 h) a product is kept while its category can't be read
RETRY_WAIT = 60       # seconds to rest a shop before trying its failed categories again
TRY_AGAIN = (429, "failed", "challenge", "partial", 403)   # errors worth one more try after a rest

BAD_HREF = re.compile(r"(/category/|[?&](page|sort|limit|order|filter)=|cart|compare|wishlist|login|register|account|checkout|"
                      r"javascript:|tel:|mailto:|/blog|/brand|/offer|/tag/|/search|whatsapp|facebook|youtube|#)", re.I)
PRICE_RX = re.compile(r"(?:৳|Tk\.?|BDT)\s*([\d,]{3,})|([\d,]{3,})\s*৳")
FALLBACK_RX = re.compile(r"(?:৳|Tk\.?|BDT)\s*(\d[\d,]{2,})|(?<![\w.-])(\d{1,3}(?:,\d{2,3})+)\s*৳")
NOISE_RX = re.compile(r"(Save|Regular\s*Price|Was|EMI[^৳]{0,30}|Discount)\s*:?\s*(?:৳|Tk\.?|BDT)?\s*[\d,]+\s*৳?", re.I)
OOS_RX = re.compile(r"out\s*of\s*stock|stock\s*out|up\s*coming|pre[\s-]*order|to be announced|call for price|sold out", re.I)


def now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def clean(t):
    return re.sub(r"\s+", " ", t or "").strip()


def to_int(s):
    try:
        v = int(re.sub(r"[^\d]", "", s))
    except ValueError:
        return None
    return v if PRICE_MIN <= v <= PRICE_MAX else None


def allowed(url):
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = session.get(base + "/robots.txt", timeout=15)
            rp.parse(r.text.splitlines() if r.ok else [])
        except requests.RequestException:
            rp.parse([])
        _robots[base] = rp
    return _robots[base].can_fetch(UA, url)


def fix_encoding(r):
    """Shops that don't name a charset in the HTTP header get decoded by requests as Latin-1,
    which turns "৳" into "à§³" and hides every price. Use the page's <meta charset>, else UTF-8."""
    ctype = r.headers.get("content-type", "").lower()
    if "charset=" in ctype and "iso-8859-1" not in ctype:
        return
    head = r.content[:4096].decode("ascii", "ignore").lower()
    m = re.search(r'<meta[^>]+charset=["\']?([\w-]+)', head)
    r.encoding = m.group(1) if m and m.group(1) not in ("iso-8859-1", "latin-1") else "utf-8"


def get(url):
    """Polite GET. Returns (status, html)."""
    if not allowed(url):
        return "robots", ""
    host = urlparse(url).netloc
    wait = random.uniform(*DELAY) + _slow.get(host, 0) - (time.time() - _last.get(host, 0))
    if wait > 0:
        time.sleep(wait)
    status = "failed"
    for attempt in range(4):
        _last[host] = time.time()
        try:
            r = session.get(url, timeout=30)
            if r.status_code == 200:
                fix_encoding(r)
                if len(r.text) < 60000 and CHALLENGE_RX.search(r.text[:20000]) and "৳" not in r.text and "Tk" not in r.text:
                    return "challenge", ""
                return 200, r.text
            if r.status_code in (403, 404, 410):
                return r.status_code, ""
            status = r.status_code
            if r.status_code == 429 or r.status_code >= 500:
                # "too many requests" / overloaded: wait as long as the shop asks (or longer each time), and
                # from now on go slower with this shop
                _slow[host] = min(_slow.get(host, 0) + 3, 12)
                ra = r.headers.get("Retry-After", "")
                time.sleep(min(int(ra), 180) if ra.isdigit() else 20 * (attempt + 1))
                continue
        except requests.RequestException:
            status = "failed"
        time.sleep(5 * (attempt + 1))
    return status if status == 429 else "failed", ""


OLD_RX = re.compile(r"old|regular|save|emi|was|strike|line-through|before|off|mrp|discount-amount", re.I)
LEAF_RX = re.compile(r"^(?:(?:৳|Tk\.?|BDT)\s*[\d,]{3,}(?:\.\d+)?|[\d,]{3,}(?:\.\d+)?\s*(?:৳|Tk\.?))$")


def card_price(node_or_text):
    """Current price + stock (1/0) from a product card.

    Given an element, the first small element whose whole text is a price
    ("39,900৳", "৳ 41,999", "Tk 48,300") wins, skipping struck-through, "old",
    "regular", "save" and "EMI" prices. Plain text falls back to a regex scan."""
    if isinstance(node_or_text, str):
        text, node = node_or_text, None
    else:
        node, text = node_or_text, clean(node_or_text.get_text(" "))
    price = None
    if node is not None:
        for el in [node, *node.find_all(True)]:
            t = clean(el.get_text(" "))
            if len(t) > 40 or not LEAF_RX.match(t):
                continue
            bad = False
            for anc in [el, *el.parents]:
                if anc is node.parent:
                    break
                if anc.name in ("del", "s", "strike") or OLD_RX.search(" ".join(anc.get("class", [])) + " " + (anc.get("id") or "")):
                    bad = True
                    break
            if not bad:
                price = to_int(t)
                if price:
                    break
    if price is None:
        # backup scan of the card's text: "৳ 41,999" / "Tk 48,300", or "39,900৳" only with a thousands comma, so a
        # spec number in front of an empty price ("UHD Graphics 730" + "৳") is never taken as the price
        t = NOISE_RX.sub(" ", text)
        for m in FALLBACK_RX.finditer(t):
            price = to_int(m.group(1) or m.group(2))
            if price:
                break
    if OOS_RX.search(text):
        return price, 0
    return price, 1 if price else 0


IMG_SKIP = re.compile(r"placeholder|loader|loading|blank|spinner|no[-_]?image|1x1|pixel|lazy\.(gif|png|svg)|\.svg$", re.I)


def card_img(node, base):
    """Product photo URL from a card: lazy-load attributes first, then src."""
    for img in node.find_all("img"):
        for attr in ("data-src", "data-lazy-src", "data-original", "data-lazy", "data-srcset", "srcset", "src"):
            v = (img.get(attr) or "").strip()
            if not v:
                continue
            v = v.split(",")[0].strip().split(" ")[0]
            if v.startswith("data:") or IMG_SKIP.search(v):
                continue
            return urljoin(base, v)
    return None


def page_url(base, n, paging="query"):
    if n == 1:
        return base
    p = urlparse(base)
    if paging == "path":  # WordPress / WooCommerce: /category/page/2/
        return urlunparse(p._replace(path=p.path.rstrip("/") + f"/page/{n}/"))
    q = dict(parse_qsl(p.query))
    q["page"] = str(n)
    return urlunparse(p._replace(query=urlencode(q)))


TAIL_RX = re.compile(r"\s*[-–|]?\s*(?:best\s+)?price\s+in\s+(?:bangladesh|bd)(?:\s+\d{4})?\s*$|\s+in\s+bd\s*$", re.I)
CUT_RX = re.compile(r"\s*(?:\.{2,}|…).*$")          # "Name cut here ..." (and anything a shop adds after the dots)
SKU_RX = re.compile(r"\s*<br\s*/?>.*$|\s*Product Id\s*:.*$|\s+\d{2}\.\d{2}\.\d{3}\.\d{1,3}\.?\s*$", re.I)
# Ryans' own stock code at the end ("02.02.743.25"), also as "<br> Product Id: 01.01.024.423" in their link titles


UPPER = {"rtx", "gtx", "rx", "xt", "gt", "amd", "asus", "msi", "rog", "tuf", "ddr4", "ddr5", "ssd", "nvme", "oc", "atx",
         "matx", "itx", "rgb", "argb", "psu", "hdd", "usb", "wifi", "aio", "pcie", "gddr6", "gddr7"}


def nice_case(words):
    """'asus rog astral geforce rtx 5090 32gb' -> 'ASUS ROG Astral Geforce RTX 5090 32GB' (names rebuilt from a link)."""
    return " ".join(w.upper() if w.lower() in UPPER or re.search(r"\d", w) else w.capitalize() for w in words.split())


def full_name(name, card, href=""):
    """Shops cut long names on listing cards ("MSI PRO B760M-E DDR5 Micro-ATX M..."). The full name
    is usually still in the link title or the photo's alt text; failing that, in the product URL."""
    name = TAIL_RX.sub("", SKU_RX.sub("", clean(name or "")))
    if card is not None and (CUT_RX.search(name) or len(name) < 12):
        stem = CUT_RX.sub("", name).lower()
        opts = [clean(x.get("title")) for x in card.find_all(["a", "h2", "h3", "h4", "div", "span"]) if x.get("title")]
        opts += [clean(i.get("alt")) for i in card.find_all("img") if i.get("alt")]
        opts = [TAIL_RX.sub("", SKU_RX.sub("", o)) for o in opts if o]
        best = [o for o in opts if o.lower().startswith(stem[:20]) and len(o) > len(stem)]
        if best:
            return max(best, key=len)
        if CUT_RX.search(name) and href:
            slug = urlparse(href).path.rstrip("/").rsplit("/", 1)[-1]
            words = re.sub(r"[-_]+", " ", re.sub(r"\.\w+$", "", slug)).strip()
            if words.lower().startswith(stem[:12].replace("-", " ")) and len(words) > len(stem):
                return TAIL_RX.sub("", nice_case(words))
    return CUT_RX.sub("", name)


def cards_by_selector(soup, url, sel):
    out = []
    for item in soup.select(sel["item"]):
        a = item.select_one(sel.get("name", "a[href]")) or item.find("a", href=True)
        if not a or not a.get("href"):
            continue
        href = urljoin(url, a["href"]).split("#")[0]
        name = full_name(clean(a.get_text(" ")) or a.get("title", ""), item, href)
        pel = item.select_one(sel["price"]) if sel.get("price") else None
        price, st = card_price(pel or item)
        if OOS_RX.search(item.get_text(" ")):
            st = 0
        out.append({"n": name, "p": price, "st": st, "u": href, "i": card_img(item, url)})
    return out


def cards_generic(soup, url, skip_paths):
    """Find product cards without knowing the site's HTML: every same-site link with a
    product-like name, grown outward until its box contains a price or stock text but
    no other product link."""
    host = urlparse(url).netloc
    cand = {}
    for a in soup.find_all("a", href=True):
        href = urljoin(url, a["href"]).split("#")[0]
        p = urlparse(href)
        if p.netloc != host or BAD_HREF.search(a["href"]) or p.path.rstrip("/") in skip_paths or p.path in ("", "/"):
            continue
        name = clean(a.get_text(" ")) or clean(a.get("title")) or (clean(a.img.get("alt")) if a.img else "")
        if len(name) < 12 or len(name) > 250:
            continue
        if href not in cand or len(name) > len(cand[href][0]):
            cand[href] = (name, a)
    out = []
    for href, (name, a) in cand.items():
        node, card = a, None
        for _ in range(8):
            parent = node.parent
            if parent is None or parent.name in ("body", "html"):
                break
            others = {urljoin(url, x["href"]).split("#")[0] for x in parent.find_all("a", href=True)} & cand.keys()
            if len(others) > 1:
                break
            node = parent
            # a "Save: ৳3,100" badge on the photo (Tech Land) is not the price: keep growing to the real one
            txt = NOISE_RX.sub(" ", clean(node.get_text(" ")))
            if PRICE_RX.search(txt) or OOS_RX.search(txt):
                card = node
                break
        if card is None:
            continue
        price, st = card_price(card)
        img, box = card_img(card, url), card
        for _ in range(3):  # photo may sit just outside the price box, e.g. in a sibling link
            if img or box.parent is None:
                break
            others = {urljoin(url, x["href"]).split("#")[0] for x in box.parent.find_all("a", href=True)} & cand.keys()
            if len(others) > 1:
                break
            box = box.parent
            img = card_img(box, url)
        out.append({"n": full_name(name, box, href), "p": price, "st": st, "u": href, "i": img})
    return out


def parse_listing(html, url, shop):
    soup = BeautifulSoup(html, "html.parser")
    skip = {urlparse(urljoin(shop["base"], c)).path.rstrip("/") for c in paths_of(shop)}
    cards = cards_by_selector(soup, url, shop["card"]) if shop.get("card") else []
    if not cards:
        cards = cards_generic(soup, url, skip)
    seen, out = set(), []
    for c in cards:
        if c["u"] not in seen and c["n"]:
            seen.add(c["u"])
            out.append(c)
    return out


def paths_of(shop):
    out = []
    for v in shop["categories"].values():
        out += v if isinstance(v, list) else [v]
    return out


# words that name a category in a shop's menu; used to find a category page when the configured paths fail
CAT_WORDS = {
    "cpu": r"processors?|cpu", "cooler": r"cpu coolers?|coolers?|cpu cooling", "board": r"motherboards?|mainboards?",
    "ram": r"desktop ram|ram|memory|desktop memory", "ssd": r"ssd|ssds|solid state drives?|internal ssd",
    "gpu": r"graphics cards?|gpu|vga|video cards?", "psu": r"power supply|power supplies|psu", "case": r"casing|casings|case|cases|chassis|pc case",
}


def discover(shop, cat, tried):
    """Open the shop's hub pages and return same-site links whose text is just the category name."""
    rx = re.compile(r"^(?:" + CAT_WORDS[cat] + r")$", re.I)
    host = urlparse(shop["base"]).netloc
    found = []
    for hub in shop.get("discover", []):
        status, html = get(urljoin(shop["base"], hub))
        if status != 200:
            continue
        for a in BeautifulSoup(html, "html.parser").find_all("a", href=True):
            href = urljoin(shop["base"], a["href"]).split("#")[0]
            if urlparse(href).netloc != host or href in tried or href in found:
                continue
            if rx.match(clean(a.get_text(" ")).rstrip(" »›>")):
                found.append(href)
    return found[:3]


def crawl_category(shop, cat, path, max_pages):
    """path may be one path or a list of candidates; the first that gives products wins.
    If none does, links named after the category on the shop's hub pages are tried."""
    cands = [urljoin(shop["base"], p) for p in (path if isinstance(path, list) else [path])]
    err = None
    for url in cands:
        items, err = crawl_listing(shop, url, max_pages)
        if items:
            return items, err          # err is None, or "partial" when a later page failed
    for url in discover(shop, cat, set(cands)):
        print(f"    trying {url} (found in the shop's menu)", file=sys.stderr)
        items, e = crawl_listing(shop, url, max_pages)
        if items:
            return items, e
    return [], err


def crawl_listing(shop, base, max_pages):
    items, seen = [], set()
    for n in range(1, max_pages + 1):
        url = page_url(base, n, shop.get("paging", "query"))
        status, html = get(url)
        if status != 200:
            print(f"    page {n}: {status}", file=sys.stderr)
            # a later page failing means the category is incomplete: say so, so the missing part can be kept from the last run
            return items, (status if n == 1 else "partial")
        if n == 1 and SAVE_DIR:   # keep a copy of the page, so a layout problem can be inspected later
            name = re.sub(r"[^\w]+", "_", shop["name"] + urlparse(url).path).strip("_")[:80]
            (SAVE_DIR / f"{name}.html").write_text(html, encoding="utf-8")
        cards = parse_listing(html, url, shop)
        new = [c for c in cards if c["u"] not in seen]
        if not new:
            if n == 1:
                return items, "empty"
            break
        for c in new:
            seen.add(c["u"])
            items.append(c)
    return items, None


def item_id(url):
    return hashlib.sha1(url.encode()).hexdigest()[:10]


SAVE_DIR = None   # set by --save-html
LOW_PRICE = 0.3   # a CPU/GPU listed under 30% of its usual price is not used by the builder


def finish(raw, shop, cat):
    out = []
    for c in raw:
        if c["p"] and str(c["p"]) in re.findall(r"\d{3,5}", c["n"].replace(",", "")):
            # the "price" is a number from the name (X870 → ৳870, i9-12900 → ৳12,900): a misread, not a price
            c = dict(c, p=None, st=0)
        model, attrs = classify(cat, c["n"], c["p"])
        it = {"id": item_id(c["u"]), "s": shop, "c": cat, "n": c["n"], "p": c["p"], "st": c["st"], "u": c["u"]}
        if c.get("i"):
            it["i"] = c["i"]
        if model and c["p"] and c["p"] < LOW_PRICE * EST.get(model, 0):
            # far below what this model costs: almost always a misread price (EMI, part payment, accessory).
            # Keep the listing for All Products, but don't let the builder pick it as "cheapest".
            it["low"] = 1
            model = None
        if model:
            it["m"] = model
        if attrs:
            it["a"] = attrs
        out.append(it)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="only page 1 of each category; print counts")
    ap.add_argument("--test", metavar="URL", help="print products found on one listing page")
    ap.add_argument("--shop")
    ap.add_argument("--cat")
    ap.add_argument("--pages", type=int, default=MAX_PAGES)
    ap.add_argument("--save-html", metavar="DIR", help="save page 1 of every category (to inspect a shop's layout)")
    args = ap.parse_args()
    cfg = json.loads(SHOPS.read_text(encoding="utf-8"))["shops"]
    global SAVE_DIR
    if args.save_html:
        SAVE_DIR = Path(args.save_html)
        SAVE_DIR.mkdir(parents=True, exist_ok=True)

    if args.test:
        host = urlparse(args.test).netloc
        shop = next((s for s in cfg if urlparse(s["base"]).netloc == host), {"name": host, "base": args.test, "categories": {}})
        status, html = get(args.test)
        if status != 200:
            print("HTTP", status)
            return 1
        cards = parse_listing(html, args.test, shop)
        for c in cards:
            print(f"{c['p'] or '-':>8}  {'in ' if c['st'] else 'OUT'}  {c['n'][:80]}  {'[photo]' if c.get('i') else '[no photo]'}")
        print(f"\n{len(cards)} products")
        return 0

    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"items": []}
    keep = {}
    for it in old.get("items", []):
        keep.setdefault((it["s"], it["c"]), []).append(it)

    pages = 1 if args.check else args.pages
    results, todo = {}, [(shop, cat, path) for shop in cfg if not args.shop or shop["name"] == args.shop
                         for cat, path in shop["categories"].items() if not args.cat or cat == args.cat]
    for shop, cat, path in todo:
        print(f"{shop['name']} / {cat}: {path if isinstance(path, str) else ' | '.join(path)}")
        raw, err = crawl_category(shop, cat, path, pages)
        results[(shop["name"], cat)] = (finish(raw, shop["name"], cat), err)
        print(f"    {len(raw)} products" + (f"  ERROR {err}" if err else ""))

    # second chance: a shop that refused or stopped answering gets a rest, then its failed categories are tried again
    again = [t for t in todo if results[(t[0]["name"], t[1])][1] in TRY_AGAIN]
    if again and not args.check:
        print(f"\nRetrying {len(again)} categories after a {RETRY_WAIT}s rest: " + ", ".join(f"{s['name']}/{c}" for s, c, _ in again))
        time.sleep(RETRY_WAIT)
        for shop, cat, path in again:
            raw, err = crawl_category(shop, cat, path, pages)
            got = finish(raw, shop["name"], cat)
            if len(got) >= len(results[(shop["name"], cat)][0]):
                results[(shop["name"], cat)] = (got, err)
            print(f"    {shop['name']} / {cat}: {len(raw)} products" + (f"  ERROR {err}" if err else ""))

    items, report = [], []
    for shop, cat, _ in todo:
        got, err = results[(shop["name"], cat)]
        used = sum(1 for g in got if "m" in g or "a" in g)
        report.append((shop["name"], cat, len(got), used, err))
        old_here = keep.get((shop["name"], cat), [])
        if old_here and (not got or err == "partial"):
            # nothing (or only part) came back: keep last run's products that weren't seen this time, marked stale
            have = {g["id"] for g in got}
            # "stale" counts the runs since the product was last seen; after STALE_MAX runs (2 days) it's dropped
            extra = [dict(i, stale=i.get("stale", 0) + 1) for i in old_here if i["id"] not in have and i.get("stale", 0) < STALE_MAX]
            print(f"    {shop['name']} / {cat}: keeping {len(extra)} products from the last run (marked stale)")
            got = got + extra
        items.extend(got)

    if args.check:
        summary(report)
        print("\nCheck only, nothing written.")
        return 0
    if args.shop or args.cat:  # partial run: merge with the untouched rest
        done = {(r[0], r[1]) for r in report}
        items += [i for i in old.get("items", []) if (i["s"], i["c"]) not in done]

    # a shop may list one product in two categories (same page = same id): keep the first
    seen, unique = set(), []
    for i in items:
        if i["id"] not in seen:
            seen.add(i["id"])
            unique.append(i)
    if len(unique) < len(items):
        print(f"{len(items) - len(unique)} duplicate listings removed")
    items = unique
    counts = {s["name"]: sum(1 for i in items if i["s"] == s["name"]) for s in cfg}
    shops = [n for n, c in counts.items() if c]          # shops that have prices
    OUT.write_text(json.dumps({"updated": now(), "shops": shops, "shopsAll": list(counts), "shopCounts": counts, "items": items},
                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"\n{len(items)} products from {len(shops)} shops -> {OUT}")
    summary(report)
    return 0


def summary(report):
    """Per-shop table in the log, and on the GitHub Actions run page (Summary tab)."""
    lines = ["| Shop | Products | Usable by the builder | Categories with problems |", "|---|---:|---:|---|"]
    print("\nSHOP SUMMARY")
    for shop in dict.fromkeys(r[0] for r in report):
        rows = [r for r in report if r[0] == shop]
        got, used = sum(r[2] for r in rows), sum(r[3] for r in rows)
        bad = [f"{r[1]}: {WHY.get(r[4], r[4] or WHY['empty'])}" for r in rows if r[4] or r[2] == 0]
        print(f"  {shop:20} {got:6} products  {used:6} usable" + ("" if not bad else "   PROBLEMS: " + "; ".join(bad)))
        lines.append(f"| {shop} | {got} | {used} | {'<br>'.join(bad) or 'none'} |")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("## Shop check\n\n" + "\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
