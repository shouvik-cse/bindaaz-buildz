"""Data quality gate for the REAL crawled catalogue (site/catalog.json).
Runs after every crawl, before the new prices are saved, and again in the Cloudflare build.
If the shops change their pages and the crawl comes back broken, these tests fail and the
last good catalogue stays live. Skipped when no catalogue exists yet."""
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

CAT = Path(__file__).resolve().parents[2] / "site" / "catalog.json"
pytestmark = pytest.mark.skipif(not CAT.exists(), reason="no crawled catalogue yet")
PARTS = ["cpu", "gpu", "board", "ram", "ssd", "psu", "case", "cooler"]
RANGE = {"cpu": (3000, 600000), "gpu": (5000, 3000000), "board": (5000, 400000), "ram": (1500, 800000),
         "ssd": (1500, 800000), "psu": (2000, 200000), "case": (2000, 300000), "cooler": (800, 150000)}
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scraper"))
from classify import EST  # noqa: E402  typical price per CPU / graphics card model


def limits(i):
    """Plausible price range: for a known CPU/GPU model 30% to 10x its usual price, else the category range."""
    if i.get("m") in EST:
        return 0.3 * EST[i["m"]], 10 * EST[i["m"]]
    return RANGE[i["c"]]


@pytest.fixture(scope="module")
def cat():
    return json.loads(CAT.read_text(encoding="utf-8"))


def test_Q01_schema(cat):
    """TC-Q01 every product has the fields the site needs, with sane types."""
    for i in cat["items"]:
        assert {"id", "s", "c", "n", "p", "st", "u"} <= i.keys(), i
        assert i["c"] in PARTS and i["u"].startswith("http") and i["st"] in (0, 1)


def test_Q02_unique_ids(cat):
    """TC-Q02 no duplicated products."""
    dup = [k for k, v in Counter(i["id"] for i in cat["items"]).items() if v > 1]
    assert not dup, dup[:5]


def test_Q03_in_stock_items_have_plausible_prices(cat):
    """TC-Q03 [BVA] no usable in-stock part is priced suspiciously LOW (the builder would pick it as cheapest).
    Unusually HIGH prices are harmless (the builder takes the cheapest listing), e.g. an RTX 5090 Lightning Z at
    ৳16.95 lakh; they only fail the check when more than 1% of a category is out of range, which means the
    price reader is broken."""
    usable = [i for i in cat["items"] if i["st"] and (i.get("m") or i.get("a"))]
    low = [(i["c"], i["n"][:50], i["p"]) for i in usable if not i["p"] or i["p"] < limits(i)[0]]
    assert not low, low[:10]
    for c in PARTS:
        inc = [i for i in usable if i["c"] == c]
        high = [(i["n"][:50], i["p"]) for i in inc if i["p"] > limits(i)[1]]
        assert len(high) <= max(3, len(inc) // 100), (c, len(high), high[:10])


def test_Q04_enough_products(cat):
    """TC-Q04 the crawl returned a realistic amount of data (not a half-broken crawl)."""
    assert len(cat["items"]) >= 200, len(cat["items"])


def test_Q05_builder_has_parts_in_every_category(cat):
    """TC-Q05 Smart Build has at least 3 usable in-stock products in each of the 8 categories."""
    usable = Counter(i["c"] for i in cat["items"] if i["st"] and i["p"] and (i.get("m") or i.get("a")))
    thin = {c: usable[c] for c in PARTS if usable[c] < 3}
    assert not thin, thin


def test_Q06_every_shop_present(cat):
    """TC-Q06 no shop silently disappeared from the crawl."""
    counts = Counter(i["s"] for i in cat["items"])
    assert all(counts[s] >= 20 for s in cat["shops"]), counts
