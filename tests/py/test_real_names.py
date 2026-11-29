"""TC-R real product names copied from Star Tech's listings (November 2026), so the classifier is checked
against how shops really write names, not only against our own sample pages."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scraper"))
import classify  # noqa: E402

MODELS = [  # (category, name as listed, expected model id)
    ("cpu", "AMD Ryzen 5 5500 Processor", "r5-5500"),
    ("cpu", "AMD Ryzen 5 5600X Processor", "r5-5600x"),
    ("cpu", "AMD Ryzen 5 7500F Processor", "r5-7500f"),
    ("cpu", "AMD Ryzen 5 8400F Processor", "r5-8400f"),
    ("cpu", "Intel Core i3-12100 12th Gen Alder Lake Processor", "i3-12100"),
    ("cpu", "AMD Ryzen 7 5700X Processor", "r7-5700x"),
    ("gpu", "ZOTAC GAMING GeForce RTX 3050 Twin Edge OC 6GB GDDR6 Graphics Card", "rtx3050"),
    ("gpu", "ZOTAC GAMING GeForce RTX 5060 AMP Core 8GB GDDR7 Graphics Card", "rtx5060"),
    ("gpu", "MSI GeForce RTX 5070 12G VENTUS 2X OC White GDDR7 Graphics Card", "rtx5070"),
    ("gpu", "ZOTAC GAMING GeForce RTX 5070 Ti SOLID SFF 16GB GDDR7 Graphics Card", "rtx5070ti"),
    ("gpu", "ZOTAC GAMING GeForce RTX 5090 SOLID 32GB GDDR7 Graphics Card", "rtx5090"),
    ("gpu", "OCPC Radeon RX 6600 LE 8GB XE GDDR6 Graphics Card", "rx6600"),
    ("gpu", "PowerColor Fighter AMD Radeon RX 6500 XT 4GB GDDR6 Graphics Card", "rx6500xt"),
    ("gpu", "ASUS ProArt GeForce RTX 4060 OC Edition 8GB GDDR6 Graphics Card", "rtx4060"),
]


@pytest.mark.parametrize("cat, name, want", MODELS)
def test_real_model_names(cat, name, want):
    """TC-R01 [EP] real listing names map to the right CPU / graphics card model."""
    assert classify.classify(cat, name, 20000)[0] == want


PARTS = [  # (category, name, price, expected attributes, subset)
    ("board", "MSI A520M-A Pro AMD AM4 Micro-ATX Motherboard", 7500, {"sock": "AM4", "ch": "A520M", "ff": "mATX"}),
    ("board", "ASUS PRIME H610M-F D4 R2.0 DDR4 LGA1700 mATX Motherboard", 10300, {"sock": "LGA1700", "mem": "DDR4"}),
    ("board", "GIGABYTE B760M D3HP DDR5 Micro ATX Motherboard", 17500, {"sock": "LGA1700", "ch": "B760M", "mem": "DDR5"}),
    ("board", "Gigabyte B860M D3HP LGA1851 Micro ATX Motherboard", 20100, {"sock": "LGA1851", "ch": "B860M"}),
    ("board", "GIGABYTE B650M AORUS ELITE DDR5 AMD AM5 Micro-ATX Motherboard", 25000, {"sock": "AM5", "ch": "B650M"}),
    ("board", "MSI MPG B650 CARBON WIFI DDR5 AMD AM5 ATX Motherboard", 40000, {"sock": "AM5", "ff": "ATX", "wifi": 1}),
    ("ram", "Netac Shadow III 8GB DDR4 3200MHz Desktop RAM", 6800, {"mem": "DDR4", "gb": 8}),
    ("ram", "Team T-FORCE DELTA RGB 8GB DDR5 5600MHz Desktop RAM", 9000, {"mem": "DDR5", "gb": 8, "mhz": 5600}),
    ("psu", "MSI MAG A650BN 650W 80 Plus Bronze Power Supply", 6499, {"w": 650, "r": "Bronze"}),
    ("psu", "Ocypus IOTA P850S 850W 80+ Gold Full Modular ATX Power Supply", 9400, {"w": 850, "r": "Gold"}),
    ("case", "ASUS TUF Gaming GT301 Mid-tower ATX Casing", 7700, {"atx": 1}),
    ("case", "PC Power Air X Mesh WH mATX Mid Tower Gaming Casing", 3500, {"atx": 0}),        # DEF-20
    ("case", "ASUS Prime AP201 White MicroATX Small Tower Mesh Case", 7000, {"atx": 0}),
]


@pytest.mark.parametrize("cat, name, price, want", PARTS)
def test_real_part_names(cat, name, price, want):
    """TC-R02 [EP] boards, RAM, power supplies and cases get the right socket, memory, wattage and size.
    A Micro-ATX case is still Micro-ATX when its name also says 'Mid Tower' (DEF-20)."""
    got = classify.classify(cat, name, price)[1]
    assert got and {k: got[k] for k in want} == want


@pytest.mark.parametrize("name", ["Corsair WS 16GB DDR5 5600MHZ CL40 ECC RDIMM Desktop RAM",
                                  "Samsung 32GB DDR4 3200MHz Registered Server RAM"])
def test_server_memory_is_not_desktop_ram(name):
    """TC-R03 [error guessing, DEF-21] ECC / registered server memory, listed under desktop RAM, must not be
    suggested: it doesn't work in normal desktop motherboards."""
    assert classify.classify("ram", name, 15000) == (None, None)


def test_very_cheap_power_supplies_are_never_suggested():
    """TC-R04 [BVA] power supplies under ৳2,000 (e.g. Value-Top GRID 400 at ৳1,900) are skipped on purpose:
    unbranded units that cheap are a common cause of dead PCs. At ৳2,000 they are considered."""
    name = "Value-Top GRID 400 Real 400W Power Supply"
    assert classify.classify("psu", name, 1999) == (None, None)
    assert classify.classify("psu", name, 2000)[1]["w"] == 400
