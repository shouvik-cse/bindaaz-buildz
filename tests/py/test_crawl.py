"""FR-10: crawler (scraper/crawl.py) – price/stock/photo extraction, pagination, robustness.
Unit tests on single cards, then an integration test of the whole crawl against sample pages."""
import json
import sys
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

import crawl
import shops as fixture_shops

ROOT = Path(__file__).resolve().parents[2]


def card(html):
    return BeautifulSoup(html, "html.parser").div


@pytest.mark.parametrize("html,price,stock", [
    ('<div><span class="price-new">39,900৳</span> <span class="price-old">43,850৳</span></div>', 39900, 1),   # Star Tech new + old
    ('<div><span>৳ 41,999</span><del>৳ 45,500</del><div>EMI Start From* ৳ 1,234</div></div>', 41999, 1),  # Tech Land
    ('<div><p>Tk 48,300</p></div>', 48300, 1),                                                            # Ryans
    ('<div><span class="mark">Save: 3,950৳</span><span>36,000৳</span></div>', 36000, 1),                  # save badge first
    ('<div><h3>AMD Ryzen 5 7600</h3><span>৳ 23,500</span></div>', 23500, 1),                              # regression DEF-02
    ('<div><span>Out Of Stock</span></div>', None, 0),
    ('<div><span>39,900৳</span><b>Out of stock</b></div>', 39900, 0),
    ('<div>Price To be announced</div>', None, 0),
    ('<div><span>৳ 120</span></div>', None, 0),                                                           # below sane minimum
])
def test_card_price(html, price, stock):
    """TC-K01 [EP + error guessing] current price wins over old / save / EMI / name digits."""
    assert crawl.card_price(card(html)) == (price, stock)


@pytest.mark.parametrize("html,expect", [
    ('<div><img src="/x/placeholder.png" data-src="/img/real.webp"></div>', "https://s.com/img/real.webp"),
    ('<div><img src="data:image/gif;base64,AAA" data-lazy-src="https://cdn.s.com/a.jpg"></div>', "https://cdn.s.com/a.jpg"),
    ('<div><img srcset="/a-300.jpg 300w, /a-600.jpg 600w"></div>', "https://s.com/a-300.jpg"),
    ('<div><img src="/loading.gif"></div>', None),
    ('<div>no image</div>', None),
])
def test_card_img(html, expect):
    """TC-K02 [EP] product photo: lazy-load attributes first, placeholders skipped."""
    assert crawl.card_img(card(html), "https://s.com/cat") == expect


@pytest.mark.parametrize("base,n,expect", [
    ("https://s.com/c", 1, "https://s.com/c"),
    ("https://s.com/c", 3, "https://s.com/c?page=3"),
    ("https://s.com/c?sort=p", 2, "https://s.com/c?sort=p&page=2"),
])
def test_page_url(base, n, expect):
    """TC-K03 [BVA] first page has no ?page, later pages keep other query values."""
    assert crawl.page_url(base, n) == expect


def test_generic_parser_ryans_photo_outside_price_box():
    """TC-K04 [regression DEF-06] photo in a sibling link outside the price box is still found."""
    html = fixture_shops.ryans_page([("MSI GeForce RTX 5060 8GB", 44000, True)])
    shop = {"name": "Ryans", "base": "https://www.ryans.com", "categories": {"gpu": "/category/x"}}
    [c] = crawl.parse_listing(html, "https://www.ryans.com/category/x", shop)
    assert c["p"] == 44000 and c["st"] == 1 and c["i"].endswith(".jpg")


def test_selector_parser_falls_back_to_generic():
    """TC-K05 [error guessing] wrong CSS selectors in shops.json → generic finder still works."""
    html = fixture_shops.techland_page([("Deepcool AK400 CPU Air Cooler", 2800, True)])
    shop = {"name": "T", "base": "https://www.techlandbd.com", "card": {"item": ".does-not-exist"}, "categories": {}}
    [c] = crawl.parse_listing(html, "https://www.techlandbd.com/pc-components/cpu-cooler", shop)
    assert c["p"] == 2800


def test_crawl_stops_on_repeated_last_page(monkeypatch):
    """TC-K06 [boundary] a shop that repeats its last page for ?page=99 doesn't loop forever."""
    pages = {1: [("A product one name", 5000, True)], 2: [("B product two name", 6000, True)]}
    def fake_get(url):
        n = int(url.split("page=")[1]) if "page=" in url else 1
        return 200, fixture_shops.ryans_page(pages.get(n, pages[2]))
    monkeypatch.setattr(crawl, "get", fake_get)
    shop = {"name": "Ryans", "base": "https://www.ryans.com", "categories": {"gpu": "/category/x"}}
    items, err = crawl.crawl_category(shop, "gpu", "/category/x", 80)
    assert len(items) == 2 and err is None


def test_crawl_reports_missing_category(monkeypatch):
    """TC-K07 [EP] a category page that doesn't exist is reported (404), not silently empty."""
    monkeypatch.setattr(crawl, "get", lambda url: (404, ""))
    shop = {"name": "T", "base": "https://www.techlandbd.com", "categories": {"ssd": "/wrong"}}
    items, err = crawl.crawl_category(shop, "ssd", "/wrong", 80)
    assert items == [] and err == 404


def test_robots_txt_is_respected(monkeypatch):
    """TC-K08 [NFR compliance] pages disallowed by robots.txt are never requested."""
    monkeypatch.setattr(crawl, "allowed", lambda url: False)
    assert crawl.get("https://www.startech.com.bd/component/ram") == ("robots", "")


# ---------------- integration: the whole crawl against the three sample shops ----------------

def test_integration_all_shops_all_categories(sample_catalog, shops_cfg):
    """TC-K09 [integration] every shop × category produces products with correct fields."""
    items = sample_catalog["items"]
    seen = {(i["s"], i["c"]) for i in items}
    for s in shops_cfg:
        for c in s["categories"]:
            assert (s["name"], c) in seen, f"no products for {s['name']} / {c}"
    for i in items:
        assert i["n"] and i["u"].startswith("https://") and len(i["id"]) == 10
        assert i["st"] in (0, 1)
        if i["st"]:
            assert isinstance(i["p"], int) and 300 <= i["p"] <= 2_000_000


def test_integration_prices_match_source(sample_catalog):
    """TC-K10 [integration] parsed price = the price on the page, for each layout."""
    prods = fixture_shops.products()
    from urllib.parse import urlparse
    host_of = {s["name"]: urlparse(s["base"]).netloc for s in json.loads((ROOT / "scraper/shops.json").read_text())["shops"]}
    expected = {}
    for cat, rows in prods.items():
        for n, p, s in rows:
            if s:
                for host, style in fixture_shops.SHOPS.items():
                    expected[(host, n)] = int(p * fixture_shops.PRICE_FACTOR[style] * fixture_shops.HOST_FACTOR.get(host, 1))
    checked = 0
    for i in sample_catalog["items"]:
        key = (host_of[i["s"]], i["n"])
        if i["st"] and key in expected:
            assert i["p"] == expected[key], f"{i['s']} {i['n']}: {i['p']} != {expected[key]}"
            checked += 1
    assert checked > 480  # every in-stock product of all 4 shops (130 each)


def test_integration_classification_rate(sample_catalog):
    """TC-K11 [integration] ≥95% of real parts are understood; every accessory is rejected."""
    items = sample_catalog["items"]
    acc = [i for i in items if "Accessory" in i["n"]]
    parts = [i for i in items if "Accessory" not in i["n"]]
    understood = sum(1 for i in parts if i.get("m") or i.get("a"))
    assert all(not i.get("m") and not i.get("a") for i in acc)
    assert understood / len(parts) >= 0.95, f"{understood}/{len(parts)}"


def test_integration_photos_found(sample_catalog):
    """TC-K12 [integration] every product card with a photo yields a photo URL."""
    items = sample_catalog["items"]
    assert sum(1 for i in items if i.get("i")) / len(items) >= 0.99


def test_integration_discovers_renamed_category_pages(sample_catalog):
    """TC-K13 [error guessing] when a shop's configured category paths 404, the crawler finds the
    category through the link with that name on the shop's menu page (PCB Store sample)."""
    got = {i["c"] for i in sample_catalog["items"] if i["s"] == "PCB Store"}
    assert got == {"cpu", "cooler", "board", "ram", "ssd", "gpu", "psu", "case"}
    urls = [i["u"] for i in sample_catalog["items"] if i["s"] == "PCB Store"]
    assert all(u.startswith("https://pcbstore.com.bd/") for u in urls)


def test_path_paging_and_woocommerce_cards():
    """TC-K14 [EP] WordPress shops page with /page/2/; WooCommerce cards give price, 'Sold out' and photo."""
    assert crawl.page_url("https://shop.example.com.bd/product-category/x/", 2, "path") == "https://shop.example.com.bd/product-category/x/page/2/"
    assert crawl.page_url("https://shop.example.com.bd/product-category/x/", 1, "path") == "https://shop.example.com.bd/product-category/x/"
    html = fixture_shops.woo_page([("MSI MAG B650 Tomahawk WiFi Motherboard", 31500, True), ("ASRock B450M Pro4 Motherboard", 9800, False)])
    shop = {"name": "WP", "base": "https://shop.example.com.bd", "categories": {}}
    a, b = crawl.parse_listing(html, "https://shop.example.com.bd/product-category/desktop-components/motherboard/", shop)
    assert (a["p"], a["st"]) == (31500, 1) and a["i"].endswith(".jpg")
    assert b["st"] == 0


def test_opencart_cards_ignore_old_and_tax_price():
    """TC-K15 [EP] OpenCart cards (PCB Store): current price, not old price or 'Ex Tax' line; 'call for price' = out of stock."""
    html = fixture_shops.opencart_page([("Gigabyte GeForce RTX 5060 Eagle OC 8GB Graphics Card", 41800, True), ("PNY RTX 2060 12GB", 0, False)])
    shop = {"name": "C", "base": "https://pcbstore.com.bd", "categories": {}}
    a, b = crawl.parse_listing(html, "https://pcbstore.com.bd/pc-components/graphics-card", shop)
    assert (a["p"], a["st"]) == (41800, 1)
    assert b["st"] == 0


def test_bot_check_page_is_reported_not_parsed(monkeypatch):
    """TC-K16 [error guessing] a 'Just a moment…' / captcha page is reported as a bot check, with the reason in plain words."""
    class R:
        status_code, text = 200, "<html><title>Just a moment...</title><div id='cf-chl-widget'></div></html>"
        headers, content, encoding = {"content-type": "text/html; charset=utf-8"}, b"", "utf-8"
    monkeypatch.setattr(crawl, "allowed", lambda u: True)
    monkeypatch.setattr(crawl.session, "get", lambda url, timeout: R())
    monkeypatch.setattr(crawl, "DELAY", (0, 0))
    assert crawl.get("https://www.startech.com.bd/component/processor") == ("challenge", "")
    assert "bot check" in crawl.WHY["challenge"] and "403" in crawl.WHY[403]


def test_summary_explains_each_failing_shop(tmp_path, monkeypatch, capsys):
    """TC-K17 [usability] the end-of-crawl summary names every shop and the reason for each failing category,
    and writes the same table to the GitHub Actions Summary page."""
    out = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(out))
    crawl.summary([("Star Tech", "cpu", 0, 0, 403), ("Star Tech", "gpu", 0, 0, "robots"), ("Ryans", "cpu", 120, 110, None)])
    log = capsys.readouterr().out
    assert "Star Tech" in log and "refuses automated requests" in log and "robots.txt" in log
    table = out.read_text()
    assert "| Ryans | 120 | 110 | none |" in table and "| Star Tech | 0 | 0 |" in table


def test_page_without_charset_is_read_as_utf8():
    """TC-K18 [error guessing, DEF-19] a shop that sends no charset in its HTTP header must not lose the ৳ sign
    (requests would decode the page as Latin-1: '৳' -> 'à§³', so no price is found)."""
    import requests
    html = '<html><head><meta charset="utf-8"></head><body><div class="p-item"><a href="/x">AMD Ryzen 5 7600 Processor</a><span>21,500৳</span></div></body></html>'
    r = requests.models.Response()
    r._content, r.status_code, r.headers["content-type"] = html.encode("utf-8"), 200, "text/html"
    r.encoding = "ISO-8859-1"
    assert "৳" not in r.text
    crawl.fix_encoding(r)
    assert "21,500৳" in r.text
    r2 = requests.models.Response()
    r2._content, r2.headers["content-type"] = "<p>Tk 9,800 ৳</p>".encode("utf-8"), "text/html"
    r2.encoding = "ISO-8859-1"
    crawl.fix_encoding(r2)
    assert "৳" in r2.text


@pytest.mark.parametrize("shown, alt, want", [
    ("MSI PRO B760M-E DDR5 Micro-ATX M...", "MSI PRO B760M-E DDR5 Micro-ATX Motherboard Price In Bangladesh", "MSI PRO B760M-E DDR5 Micro-ATX Motherboard"),
    ("PowerColor Fighter AMD Radeon RX…", "PowerColor Fighter AMD Radeon RX 6500 XT 4GB GDDR6 Graphics Card Price In Bangladesh",
     "PowerColor Fighter AMD Radeon RX 6500 XT 4GB GDDR6 Graphics Card"),
    ("Asus TUF Gaming 850W 80 Plus Gold Power Supply Price in BD", "", "Asus TUF Gaming 850W 80 Plus Gold Power Supply"),
    ("Intel Core i5 14400 Processor", "something else", "Intel Core i5 14400 Processor"),
])
def test_cut_names_are_completed(shown, alt, want):
    """TC-K19 [EP] cut-off card names ("...", "…") are completed from the photo's alt text; shop suffixes like
    'Price In Bangladesh' are removed, so the classifier sees the real model name."""
    from bs4 import BeautifulSoup
    card = BeautifulSoup(f'<div><a href="/p"><img src="/i.jpg" alt="{alt}"></a><a href="/p">{shown}</a></div>', "html.parser").div
    assert crawl.full_name(shown, card, "https://pcbstore.com.bd/p") == want


def test_integration_cut_names_are_complete_and_classified(sample_catalog):
    """TC-K20 [integration] every product of the sample shop that cuts names has its full name (none end in '...')
    and as many are usable by the builder as at the shops that show full names."""
    sm = [i for i in sample_catalog["items"] if i["s"] == "PCB Store"]
    pc = [i for i in sample_catalog["items"] if i["s"] == "Tech Land"]
    assert sm and not any(i["n"].endswith("...") or "Price In Bangladesh" in i["n"] for i in sm)
    usable = lambda xs: sum(1 for i in xs if "m" in i or "a" in i)
    assert usable(sm) == usable(pc)


def test_catalogue_lists_every_configured_shop(sample_catalog):
    """TC-K21 [FR-08] the catalogue names all 4 configured shops with a product count each, so the site can list
    every shop even if one had a bad day."""
    want = [s["name"] for s in json.loads((ROOT / "scraper/shops.json").read_text())["shops"]]
    assert want == ["Star Tech", "Ryans", "Tech Land", "PCB Store"]
    assert sample_catalog["shopsAll"] == want
    assert all(sample_catalog["shopCounts"][s] > 100 for s in want)


def test_duplicate_listings_are_kept_once(tmp_path, monkeypatch):
    """TC-K22 [regression DEF-23] a product a shop lists in two categories (same URL) is saved once, so the
    catalogue check (no duplicate ids) passes. Found in the first full crawl of all 4 shops."""
    page = '<div class="p-item"><a class="p-item-name" href="https://www.techlandbd.com/x">Samsung 990 PRO 1TB NVMe SSD</a><span class="p-item-price">14,500৳</span></div>'
    shop = {"name": "Tech Land", "base": "https://www.techlandbd.com",
            "categories": {"ssd": "/pc-components/ssd", "cooler": "/pc-components/cpu-cooler"}}
    monkeypatch.setattr(crawl, "get", lambda url: (200, page) if "page=" not in url else (200, ""))
    monkeypatch.setattr(crawl, "SHOPS", tmp_path / "shops.json")
    (tmp_path / "shops.json").write_text(json.dumps({"shops": [shop]}))
    monkeypatch.setattr(crawl, "OUT", tmp_path / "catalog.json")
    monkeypatch.setattr(sys, "argv", ["crawl.py"])
    assert crawl.main() == 0
    items = json.loads((tmp_path / "catalog.json").read_text())["items"]
    assert len(items) == 1 and len({i["id"] for i in items}) == 1


@pytest.mark.parametrize("price, usable", [(41_000, False), (126_000, True), (1_695_000, True)])
def test_suspiciously_cheap_model_listing_is_not_used(price, usable):
    """TC-K23 [BVA, DEF-24] a CPU/GPU listed under 30% of its usual price (RTX 5090 ≈ ৳4.2 lakh) is almost always a
    misread price; it stays listed but the builder doesn't use it. Expensive listings (৳16.95 lakh) stay usable:
    the builder takes the cheapest one anyway."""
    raw = [{"n": "MSI GeForce RTX 5090 32G LIGHTNING Z 32GB GDDR7 Graphics Card", "p": price, "st": 1,
            "u": f"https://www.startech.com.bd/x{price}"}]
    it = crawl.finish(raw, "Star Tech", "gpu")[0]
    assert ("m" in it) == usable and ("low" in it) == (not usable)


@pytest.mark.parametrize("shown, alt, href, want", [
    ("MSI PRO X870E-S EVO WIFI DDR5 AM5 ATX Motherb ... 02.02.033.", "MSI PRO X870E-S EVO WIFI DDR5 AM5 ATX Motherboard",
     "https://www.ryans.com/msi-pro-x870e", "MSI PRO X870E-S EVO WIFI DDR5 AM5 ATX Motherboard"),
    ("AFOX B650D5-MA-V2 DDR5 AMD Motherboard 02.02.743.25", "", "https://www.ryans.com/x", "AFOX B650D5-MA-V2 DDR5 AMD Motherboard"),
    ("ASUS ROG Astral GeForce RTX 5090 32G...D5S30 7.68TB 2.5 Inch SATAIII Enterp", "",
     "https://www.ryans.com/asus-rog-astral-geforce-rtx-5090-32gb-gddr7-graphics-card", "ASUS ROG Astral Geforce RTX 5090 32GB GDDR7 Graphics Card"),
])
def test_ryans_codes_and_cut_names(shown, alt, href, want):
    """TC-K24 [regression DEF-27] Ryans cuts names and appends its stock code ("Motherb ... 02.02.033."); the code is removed
    and the name completed from the photo's alt text or, failing that, from the product link. Real names from the Nov 2026 crawl."""
    from bs4 import BeautifulSoup
    card = BeautifulSoup(f'<div><img alt="{alt}"><a href="{href}">{shown}</a></div>', "html.parser").div
    assert crawl.full_name(shown, card, href) == want


# Tech Land's real card (saved by "Check shops", 30 Nov 2026): a "Save" badge sits on the photo, the price is below the name
TECHLAND_SAVE_CARDS = """<div class="grid">""" + "".join(f"""
<div class="v2-card-lift products-list__item"><div class="text-center h-full flex flex-col">
 <a href="https://www.techlandbd.com/{slug}"><div class="v2-img-wrap"><span class="bg-red-600">Save: ৳{save}</span>
  <img src="https://www.techlandbd.com/cache/images/{slug}.webp"></div></a>
 <div class="badge">Chattogram Branch Sales Start Dec 2</div>
 <a href="https://www.techlandbd.com/{slug}" class="block"><h2 class="v2-card-title">{name}</h2></a>
 <div class="mt-auto"><div class="flex"><div class="text-red-600 font-bold">৳{now}</div>
  <div class="text-gray-500 line-through">৳{was}</div></div><button>Buy Now</button></div>
</div></div>""" for slug, name, save, now, was in [
    ("intel-core-i3-12100t", "Intel Core i3 12100T 12th Gen Alder Lake LGA 1700 Processor", "3,100", "13,400", "16,500"),
    ("amd-ryzen-5-pro-5650ge", "AMD Ryzen 5 PRO 5650GE 4.4GHz Processor with Radeon Graphics", "2,001", "15,999", "18,000"),
]) + "</div>"


def test_techland_save_badge_is_not_the_card():
    """TC-K25 [regression DEF-29] Tech Land: 98% of products had no price because the "Save: ৳3,100" photo badge was
    taken as the whole product box. The sale price under the name is read, not the badge or the crossed-out price."""
    shop = {"name": "Tech Land", "base": "https://www.techlandbd.com", "categories": {}}
    cards = crawl.parse_listing(TECHLAND_SAVE_CARDS, "https://www.techlandbd.com/pc-components/processor", shop)
    got = {c["n"]: (c["p"], c["st"]) for c in cards}
    assert got == {"Intel Core i3 12100T 12th Gen Alder Lake LGA 1700 Processor": (13400, 1),
                   "AMD Ryzen 5 PRO 5650GE 4.4GHz Processor with Radeon Graphics": (15999, 1)}
    assert all(c["i"] for c in cards), "photo still found"


@pytest.mark.parametrize("raw", [
    "Intel 12th Gen Alder Lake Core i5 12400 Processor (OEM/Tray)<br> Product Id: 01.01.024.322",
    "Intel 12th Gen Alder Lake Core i5 12400 Processor (OEM/Tray)<br/>Product Id: 01.01.024.322",
    "Intel 12th Gen Alder Lake Core i5 12400 Processor (OEM/Tray) Product Id: 01.01.024.322",
])
def test_ryans_product_id_text_removed(raw):
    """TC-K26 [regression DEF-32] Ryans link titles carry "<br> Product Id: …" (715 names on the live site)."""
    card = BeautifulSoup(f'<div><a href="/x" title="{raw}">Intel 12th Gen Alder Lake Core i5 12400 Processor ...</a></div>', "html.parser")
    assert crawl.full_name("Intel 12th Gen Alder Lake Core i5 12400 Processor ...", card) == \
        "Intel 12th Gen Alder Lake Core i5 12400 Processor (OEM/Tray)"
    assert crawl.full_name(raw, None) == "Intel 12th Gen Alder Lake Core i5 12400 Processor (OEM/Tray)"


# --- regression DEF-33: in the 30 Nov crawl Tech Land answered for cpu and cooler, then refused every later category,
#     so 6 of its 8 categories were last run's data; a refusal on a later page silently cut a category short
class _Resp:
    def __init__(self, code, text="", headers=None):
        self.status_code, self.text, self.headers, self.encoding = code, text, headers or {}, "utf-8"
        self.content, self.apparent_encoding = text.encode(), "utf-8"


def _page(names):
    return "".join(f'<div class="p-item"><a class="p-item-name" href="https://www.techlandbd.com/{n}">{n} product name</a>'
                   f'<span class="p-item-price">5,000৳</span></div>' for n in names)


def test_too_many_requests_waits_and_retries(monkeypatch):
    """TC-K27 [regression DEF-33] HTTP 429 → wait as long as the shop asks (Retry-After), retry, and go slower after."""
    answers = [_Resp(429, headers={"Retry-After": "7"}), _Resp(200, _page(["a"]))]
    slept = []
    monkeypatch.setattr(crawl, "allowed", lambda u: True)
    monkeypatch.setattr(crawl.session, "get", lambda u, timeout: answers.pop(0))
    monkeypatch.setattr(crawl.time, "sleep", slept.append)
    monkeypatch.setattr(crawl, "_slow", {})
    status, html = crawl.get("https://www.techlandbd.com/pc-components/motherboard")
    assert status == 200 and "a product name" in html
    assert 7 in slept and crawl._slow["www.techlandbd.com"] > 0


def test_category_cut_short_is_reported_and_completed_from_last_run(tmp_path, monkeypatch):
    """TC-K28 [regression DEF-33] page 2 refused → error 'partial'; products from page 2 of the last run are kept
    (marked stale) instead of disappearing; a category that fails again after the rest is retried once."""
    shop = {"name": "Tech Land", "base": "https://www.techlandbd.com", "categories": {"board": "/pc-components/motherboard"}}
    old = [{"id": crawl.item_id(f"https://www.techlandbd.com/{n}"), "s": "Tech Land", "c": "board", "n": f"{n} product name",
            "p": 5000, "st": 1, "u": f"https://www.techlandbd.com/{n}"} for n in ("a", "b", "c")]
    calls = []
    def fake_get(url):
        calls.append(url)
        return (200, _page(["a"])) if "page=" not in url else (429, "")
    monkeypatch.setattr(crawl, "get", fake_get)
    monkeypatch.setattr(crawl.time, "sleep", lambda s: None)
    monkeypatch.setattr(crawl, "SHOPS", tmp_path / "shops.json")
    (tmp_path / "shops.json").write_text(json.dumps({"shops": [shop]}))
    monkeypatch.setattr(crawl, "OUT", tmp_path / "catalog.json")
    (tmp_path / "catalog.json").write_text(json.dumps({"items": old}))
    monkeypatch.setattr(sys, "argv", ["crawl.py"])
    assert crawl.main() == 0
    items = {i["n"][0]: i for i in json.loads((tmp_path / "catalog.json").read_text())["items"]}
    assert set(items) == {"a", "b", "c"}
    assert "stale" not in items["a"] and items["b"]["stale"] == 1
    assert sum("page=2" in u for u in calls) == 2, "retried once after a rest"


def test_products_kept_from_old_runs_expire(tmp_path, monkeypatch):
    """TC-K29 [boundary] a product kept for STALE_MAX runs is dropped, so the site never shows days-old prices."""
    shop = {"name": "Tech Land", "base": "https://www.techlandbd.com", "categories": {"ram": "/pc-components/ram"}}
    old = [{"id": "x1", "s": "Tech Land", "c": "ram", "n": "old kit", "p": 9000, "st": 1, "u": "https://www.techlandbd.com/x1", "stale": crawl.STALE_MAX - 1},
           {"id": "x2", "s": "Tech Land", "c": "ram", "n": "older kit", "p": 9000, "st": 1, "u": "https://www.techlandbd.com/x2", "stale": crawl.STALE_MAX}]
    monkeypatch.setattr(crawl, "get", lambda url: (429, ""))
    monkeypatch.setattr(crawl.time, "sleep", lambda s: None)
    monkeypatch.setattr(crawl, "SHOPS", tmp_path / "shops.json")
    (tmp_path / "shops.json").write_text(json.dumps({"shops": [shop]}))
    monkeypatch.setattr(crawl, "OUT", tmp_path / "catalog.json")
    (tmp_path / "catalog.json").write_text(json.dumps({"items": old}))
    monkeypatch.setattr(sys, "argv", ["crawl.py"])
    crawl.main()
    left = json.loads((tmp_path / "catalog.json").read_text())["items"]
    assert [i["id"] for i in left] == ["x1"] and left[0]["stale"] == crawl.STALE_MAX


@pytest.mark.parametrize("name, read, kept", [
    ("Gigabyte X870 Aorus Elite Wifi7 DDR5 AM5 ATX Motherboard", 870, False),
    ("INTEL CORE I9-12900 16 CORES 24 THREADS 12TH GEN ALDER LAKE", 12900, False),
    ("Gigabyte X870 Aorus Elite Wifi7 DDR5 AM5 ATX Motherboard", 42500, True),
])
def test_number_from_the_name_is_not_a_price(name, read, kept):
    """TC-K30 [regression DEF-34] old Tech Land data had model numbers as prices (X870 → ৳870, B760 → ৳760)."""
    [it] = crawl.finish([{"n": name, "p": read, "st": 1, "u": "https://www.techlandbd.com/x"}], "Tech Land", "board")
    assert (it["p"] == read and it["st"] == 1) if kept else (it["p"] is None and it["st"] == 0)


def test_spec_number_before_an_empty_price_is_not_the_price():
    """TC-K31 [regression DEF-35] Tech Land card with an empty price ("৳" only) after the spec list: the i5-13400 was
    saved at ৳730 ("UHD Graphics 730"), the i7-12700K at ৳770. Now: no price, not in stock."""
    card = ('<div class="v2-card-lift"><a href="https://www.techlandbd.com/i5-13400"><h2>INTEL CORE I5 13400 13TH GEN RAPTOR LAKE PROCESSOR</h2></a>'
            '<ul><li>Socket/Cores: LGA 1700 | 10C / 16T</li><li>Integrated GPU: UHD Graphics 730</li></ul>'
            '<div class="mt-auto"><div class="text-red-600 font-bold">৳</div><button>Buy Now</button></div></div>')
    assert crawl.card_price(BeautifulSoup(card, "html.parser").div) == (None, 0)
    assert crawl.card_price("Integrated GPU: UHD Graphics 730 ৳") == (None, 0)
    assert crawl.card_price("Graphics 730 ৳ 23,500") == (23500, 1)
    assert crawl.card_price("Intel Core i5 39,900৳") == (39900, 1)
