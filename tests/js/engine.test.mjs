// Unit tests for site/engine.js (Smart Build logic). Run: node --test tests/js
// Each test name starts with its test-case ID; the technique is in brackets.
import { test, describe } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const SRC = fs.readFileSync(path.join(ROOT, "site/engine.js"), "utf8");

/** Fresh engine (own data + state) for every test, so tests never affect each other. */
const BB_total = x => Object.values(x).reduce((t, p) => t + (p.live ? p.p : p.p), 0);
function engine(opt = {}) {
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext(SRC, ctx, { filename: path.join(ROOT, "site/engine.js") });
  Object.assign(ctx.BB.opt, opt);
  return ctx.BB;
}
const USES = ["gaming", "creator", "office"];
const allChecksPass = (BB, x) => BB.checks(x).every(([ok]) => ok);

/** A small catalogue in the crawler's format, for stock/price tests. */
function miniCatalog(items) {
  return { updated: "2026-11-22T00:00:00+00:00", shops: ["Star Tech", "Ryans"], items };
}

describe("FR-01 build stays within budget", () => {
  test("TC-E01 [property-based] every budget 50k–600k and every use: total ≤ budget, all checks pass", () => {
    const BB = engine();
    let built = 0;
    for (const use of USES) {
      for (let b = 50000; b <= 600000; b += 10000) {
        const r = BB.build(b, use);
        if (!r.x) continue;
        built++;
        assert.ok(BB.total(r.x) <= b, `${use} ${b}: total ${BB.total(r.x)} over budget`);
        assert.ok(allChecksPass(BB, r.x), `${use} ${b}: ${JSON.stringify(BB.checks(r.x).filter(c => !c[0]))}`);
      }
    }
    assert.ok(built > 150, `only ${built} budgets produced a build`);
  });

  test("TC-E02 [BVA] budget at minimum−1 → no build; minimum → build; minimum+1 → build", () => {
    for (const use of USES) {
      const BB = engine();
      const min = BB.build(1000, use).min;
      assert.ok(Number.isFinite(min) && min > 0, `${use}: min ${min}`);
      assert.equal(BB.build(min - 1, use).x, undefined, `${use}: built below minimum`);
      assert.ok(BB.build(min, use).x, `${use}: no build at exactly the minimum ${min}`);
      assert.ok(BB.build(min + 1, use).x, `${use}: no build at minimum+1`);
    }
  });

  test("TC-E03 [EP] too-small budget returns the cheapest possible total instead of a build (FR-09)", () => {
    const r = engine().build(20000, "gaming");
    assert.equal(r.x, undefined);
    assert.ok(r.min > 20000);
  });
});

describe("FR-02 use case changes the build", () => {
  test("TC-E04 [EP] gaming favours the graphics card, office can skip it", () => {
    const BB = engine();
    const g = BB.build(150000, "gaming").x, o = BB.build(60000, "office").x;
    assert.notEqual(g.gpu.id, "none");
    assert.ok(g.gpu.p >= g.cpu.p, "gaming build should spend more on GPU than CPU");
    assert.ok(o.cpu.ig, "office build CPU must have built-in graphics when no card is chosen");
  });
  test("TC-E05 [EP] editing build picks a CPU at least as strong for productivity as the gaming build", () => {
    const BB = engine();
    const g = BB.build(200000, "gaming").x, c = BB.build(200000, "creator").x;
    assert.ok(c.cpu.c >= g.cpu.c);
  });
});

describe("FR-03 processor / graphics preferences", () => {
  test("TC-E06 [EP] a named GPU is always used", () => {
    const x = engine({ gpu: "rtx5070" }).build(200000, "gaming").x;
    assert.equal(x.gpu.id, "rtx5070");
  });
  test("TC-E07 [EP] brand filters: 'intel' CPU and 'amd' GPU", () => {
    const x = engine({ cpu: "intel", gpu: "amd" }).build(150000, "gaming").x;
    assert.equal(x.cpu.b, "intel");
    assert.equal(x.gpu.b, "amd");
  });
  test("TC-E08 [decision table] 'no graphics card' + CPU without graphics → impossible (no display)", () => {
    const r = engine({ cpu: "i5-12400f", gpu: "none" }).build(300000, "office");
    assert.equal(r.x, undefined);
    assert.ok(!Number.isFinite(r.min));
  });
  test("TC-E09 [decision table] 'no graphics card' + CPU with graphics → valid build", () => {
    const x = engine({ cpu: "i5-12400", gpu: "none" }).build(80000, "office").x;
    assert.equal(x.gpu.id, "none");
    assert.ok(x.cpu.ig);
  });
});

describe("FR-04 compatibility rules", () => {
  const BB = engine();
  const base = () => BB.build(150000, "gaming").x;

  test("TC-E10 [decision table] each broken rule is reported by checks()", () => {
    const x = base();
    const otherSocket = BB.B.find(b => b.s !== x.cpu.s);
    const wrongMem = BB.R.find(r => r.mem !== x.board.mem);
    const tinyPsu = [...BB.P].sort((a, b) => a.w - b.w)[0];
    const weakCooler = BB.Q.find(q => q.id !== "stock" && q.cap < 100) || { ...BB.Q[1], cap: 10 };
    const smallCase = BB.K.find(k => !k.atx);
    const atxBoard = BB.B.find(b => b.atx && b.s === x.cpu.s) || { ...x.board, atx: 1 };
    const cases = [
      [{ board: otherSocket }, "socket"],
      [{ ram: wrongMem }, "memory"],
      [{ gpu: BB.G.find(g => g.id === "rtx5090"), psu: tinyPsu }, "W PSU"],
      [{ cpu: { ...x.cpu, w: 250, cool: 0 }, cooler: weakCooler }, "Cooler too weak"],
      [{ board: atxBoard, case: smallCase }, "Case too small"],
      [{ gpu: BB.G.find(g => g.id === "none"), cpu: { ...x.cpu, ig: 0 } }, "no built-in graphics"],
    ];
    for (const [change, expect] of cases) {
      const failed = BB.checks({ ...x, ...change }).filter(c => !c[0]).map(c => c[1]).join(" | ");
      assert.match(failed, new RegExp(expect), `changing ${Object.keys(change)} should fail "${expect}"`);
    }
  });
  test("TC-E11 [BVA] PSU must be at least 1.4 × estimated draw", () => {
    const x = base();
    const need = BB.need(x.cpu, x.gpu) * 1.4;
    assert.equal(BB.psuOk(x.cpu, x.gpu, { w: Math.ceil(need) }), true);
    assert.equal(BB.psuOk(x.cpu, x.gpu, { w: Math.ceil(need) - 1 }), false);
  });
  test("TC-E12 [BVA] stock cooler allowed up to 125 W only", () => {
    const stock = BB.Q.find(q => q.id === "stock");
    assert.equal(BB.coolOk({ cool: 1, w: 125 }, stock), true);
    assert.equal(BB.coolOk({ cool: 1, w: 126 }, stock), false);
    assert.equal(BB.coolOk({ cool: 0, w: 65 }, stock), false);
  });
  test("TC-E13 [EP] swap menus only offer compatible parts", () => {
    const x = base();
    for (const o of BB.options("psu", x)) assert.ok(BB.psuOk(x.cpu, x.gpu, o));
    for (const o of BB.options("cooler", x)) assert.ok(BB.coolOk(x.cpu, o));
    for (const o of BB.options("ram", x)) assert.equal(o.mem, x.board.mem);
    for (const o of BB.options("cpu", x)) assert.equal(o.s, x.board.s);
  });
});

describe("FR-05 balanced motherboard class", () => {
  test("TC-E14 [property-based] board class ≥ CPU class for every generated build", () => {
    const BB = engine();
    for (const use of USES) for (let b = 50000; b <= 600000; b += 25000) {
      const x = BB.build(b, use).x;
      if (x) assert.ok(x.board.t >= x.cpu.t, `${use} ${b}: ${x.board.n} under ${x.cpu.n}`);
    }
  });
  test("TC-E15 [regression DEF-01] Ryzen 7 7800X3D never gets an A-series board", () => {
    const x = engine({ cpu: "r7-7800x3d" }).build(150000, "gaming").x;
    assert.ok(!x.board.ent && !/A6?20/.test(x.board.n), `got ${x.board.n}`);
  });
  test("TC-E16 [state transition] A520/A620 only when nothing else fits, then back when budget allows", () => {
    // find the budget band where only an A-series board fits a Ryzen 5 7600 build
    const noA = engine({ cpu: "r5-7600", avoidA: true });
    const withA = engine({ cpu: "r5-7600", avoidA: false });
    let lowA = withA.build(1000, "gaming").min;
    const x1 = noA.build(lowA, "gaming").x;           // nothing else fits → fallback to A-series
    assert.ok(x1 && x1.board.ent, "expected A-series fallback at the lowest possible budget");
    const x2 = noA.build(lowA + 40000, "gaming").x;   // more money → leaves A-series
    assert.ok(x2 && !x2.board.ent, `still A-series at ${lowA + 40000}: ${x2 && x2.board.n}`);
  });
});

describe("FR-06 RAM and SSD defaults", () => {
  test("TC-E17 [EP/BVA] Auto = 16 GB RAM and 512 GB SSD below ৳1.5 lakh", () => {
    const BB = engine();
    for (const use of USES) for (const b of [70000, 120000, 149999]) {
      const x = BB.build(b, use).x;
      assert.equal(x.ram.gb, 16, `${use} ${b}`);
      assert.equal(x.ssd.gb, 512, `${use} ${b}`);
    }
  });
  test("TC-E29 [property] ৳1.5 lakh+: extra RAM/storage never changes the gaming CPU/GPU pairing", () => {
    for (const use of ["gaming", "office"]) for (let b = 150000; b <= 600000; b += 25000) {
      const auto = engine().build(b, use).x, base = engine({ ram: 16, ssd: 512 }).build(b, use).x;
      assert.ok(auto.ram.gb >= 16 && auto.ssd.gb >= 512);
      assert.equal(auto.cpu.id, base.cpu.id, `${use} ${b}: CPU changed`);
      assert.equal(auto.gpu.id, base.gpu.id, `${use} ${b}: GPU changed`);
      assert.ok(BB_total(auto) <= b);
    }
  });
  test("TC-E30 [EP] big budgets get more memory or storage when it fits", () => {
    const g = engine().build(400000, "gaming"), c = engine().build(400000, "creator");
    assert.ok(g.x.ram.gb >= 32 && g.x.ssd.gb >= 1000 && g.more, "৳4 lakh gaming");
    assert.ok(c.x.ram.gb >= 32 && c.x.ssd.gb >= 1000 && c.more, "৳4 lakh editing");
    assert.ok(engine().build(150000, "gaming").x.ssd.gb >= 1000, "৳1.5 lakh gaming: 1 TB fits");
  });
  test("TC-E31 [decision table] editing builds trade at most 5% CPU/GPU score; a user's own RAM/SSD choice is never changed", () => {
    for (let b = 150000; b <= 600000; b += 50000) {
      const BB = engine(), auto = BB.build(b, "creator").x, base = engine({ ram: 16, ssd: 512 }).build(b, "creator").x;
      const sc = x => .5 * x.cpu.c + .4 * x.gpu.c + .1 * x.gpu.g;
      assert.ok(sc(auto) >= sc(base) * 0.95 - 1e-9, `${b}: ${sc(auto)} vs ${sc(base)}`);
    }
    const fixed = engine({ ram: 16, ssd: 0 }).build(400000, "creator").x;
    assert.equal(fixed.ram.gb, 16);
  });
  test("TC-E18 [EP] user choice 32 GB / 2 TB is respected", () => {
    const x = engine({ ram: 32, ssd: 2000 }).build(250000, "creator").x;
    assert.equal(x.ram.gb, 32);
    assert.equal(x.ssd.gb, 2000);
  });
});

describe("FR-07 live catalogue and stock filter", () => {
  const items = [
    { id: "a", s: "Star Tech", c: "gpu", n: "ZOTAC RTX 5060 SOLO", p: 39900, st: 1, u: "https://www.startech.com.bd/a", m: "rtx5060", i: "https://x/a.jpg" },
    { id: "b", s: "Ryans", c: "gpu", n: "MSI RTX 5060 Ventus", p: 38000, st: 0, u: "https://www.ryans.com/b", m: "rtx5060" },
    { id: "c", s: "Ryans", c: "gpu", n: "ASUS RTX 5070", p: null, st: 0, u: "https://www.ryans.com/c", m: "rtx5070" },
    { id: "e", s: "Star Tech", c: "cpu", n: "AMD Ryzen 7 7700", p: 31000, st: 1, u: "https://x/e", m: "r7-7700" },
  ];
  test("TC-E19 [EP] model price = cheapest IN-STOCK listing, not the cheaper out-of-stock one", () => {
    const BB = engine();
    BB.applyCatalog(miniCatalog(items));
    assert.equal(BB.LIVE.rtx5060.price, 39900);
    assert.equal(BB.LIVE.rtx5060.shop, "Star Tech");
    assert.equal(BB.LIVE.rtx5060.img, "https://x/a.jpg");
  });
  test("TC-E20 [regression DEF-04] model listed but out of stock everywhere keeps the estimate price and is unavailable", () => {
    const BB = engine();
    BB.applyCatalog(miniCatalog(items));
    const g = BB.G.find(x => x.id === "rtx5070");
    assert.equal(BB.pr(g), g.p);
    assert.equal(BB.inStock(g), false);
  });
  test("TC-E28 [regression DEF-16] catalogue with only some categories still produces a build", () => {
    const BB = engine();
    BB.applyCatalog(miniCatalog([...items, { id: "d", s: "Star Tech", c: "cpu", n: "AMD Ryzen 5 7600", p: 23000, st: 1, u: "https://x/d", m: "r5-7600" }]));
    const x = BB.build(150000, "gaming").x;
    assert.ok(x, "no build when boards/RAM/etc. are missing from the catalogue");
    assert.ok(["r5-7600", "r7-7700"].includes(x.cpu.id), `CPU ${x.cpu.id} is not one the shops list`);
  });
  test("TC-E21 [decision table] stock filter on → unlisted/out-of-stock models excluded; off → allowed", () => {
    const on = engine({ stockOnly: true, gpu: "rtx5070" });
    on.applyCatalog(miniCatalog(items));
    const xOn = on.build(250000, "gaming").x;
    assert.equal(xOn.gpu.id, "rtx5070", "a GPU the user names explicitly is still used");
    const auto = engine({ stockOnly: true });
    auto.applyCatalog(miniCatalog(items));
    assert.equal(auto.build(250000, "gaming").x.gpu.id, "rtx5060", "only the in-stock GPU should be picked automatically");
  });
  test("TC-E22 [EP] board from catalogue: A-series chipset is flagged 'entry'", () => {
    const BB = engine();
    const boards = ["A620M", "B650M", "B650", "A620M"].map((ch, i) => ({ id: "b" + i, s: "Star Tech", c: "board", n: ch + " board " + i, p: 15000 + i * 1000, st: 1, u: "https://x/b" + i, a: { sock: "AM5", ch, t: ch.startsWith("A") ? 1 : 2, mem: "DDR5", ff: "mATX", wifi: 0 } }));
    BB.applyCatalog(miniCatalog(boards));
    assert.deepEqual(Array.from(BB.B, b => b.ent), [1, 0, 0, 1]);
  });
});

describe("FR-08 swapping a part keeps the build compatible", () => {
  test("TC-E23 [state transition] DDR4 build → swap to a DDR5 board → RAM switches to DDR5", () => {
    const BB = engine({ cpu: "i5-12400f" });
    const x = BB.build(90000, "gaming").x;
    assert.equal(x.board.mem, "DDR4");
    const d5 = BB.B.find(b => b.s === "LGA1700" && b.mem === "DDR5");
    const y = { ...x, board: d5 };
    const msgs = BB.fix(y);
    assert.equal(y.ram.mem, "DDR5");
    assert.ok(msgs.some(m => /memory/.test(m)));
    assert.ok(allChecksPass(BB, y));
  });
  test("TC-E24 [state transition] swap to a much bigger GPU → PSU is raised", () => {
    const BB = engine();
    const x = BB.build(120000, "gaming").x;
    const y = { ...x, gpu: BB.G.find(g => g.id === "rtx5090") };
    BB.fix(y);
    assert.ok(BB.psuOk(y.cpu, y.gpu, y.psu));
  });
});

describe("FR-12 buy links", () => {
  test("TC-E25 [EP] affiliate template {url} and {url_encoded}; empty template = plain link", () => {
    const BB = engine();
    BB.AFF = { "Star Tech": "{url}?ref=bb", Ryans: "https://go.example/?to={url_encoded}" };
    assert.equal(BB.buy("https://s/p", "Star Tech"), "https://s/p?ref=bb");
    assert.equal(BB.buy("https://r/p?a=1", "Ryans"), "https://go.example/?to=https%3A%2F%2Fr%2Fp%3Fa%3D1");
    assert.equal(BB.buy("https://t/p", "Tech Land"), "https://t/p");
  });
});

describe("Performance tier text", () => {
  test("TC-E26 [BVA] tier boundaries at GPU score 30/46/60/75/90 (both sides of each)", () => {
    const BB = engine();
    const t = g => BB.tier({ gpu: { id: "x", g } });
    assert.equal(t(29), "1080p esports titles");
    assert.equal(t(30), "1080p high settings");
    assert.equal(t(45), "1080p high settings");
    assert.equal(t(46), "1080p ultra, 1440p medium");
    assert.equal(t(59), "1080p ultra, 1440p medium");     // added after mutation test M05 survived
    assert.equal(t(60), "1440p high to ultra");
    assert.equal(t(74), "1440p high to ultra");
    assert.equal(t(75), "1440p ultra, 4K with upscaling");
    assert.equal(t(89), "1440p ultra, 4K with upscaling");
    assert.equal(t(90), "4K ultra");
    assert.match(BB.tier({ gpu: { id: "none", g: 6 } }), /Office/);
  });
});

describe("NFR-02 performance", () => {
  test("TC-E27 [performance] one build search takes under 300 ms on average", () => {
    const BB = engine();
    const t0 = performance.now();
    const n = 20;
    for (let i = 0; i < n; i++) BB.build(60000 + i * 20000, USES[i % 3]);
    const avg = (performance.now() - t0) / n;
    assert.ok(avg < 300, `average ${avg.toFixed(1)} ms`);
  });
});

describe("Stock and real prices (from the first full crawl of 4 shops, Nov 2026)", () => {
  const items = [
    { id: "a", s: "Star Tech", c: "gpu", n: "MSI RTX 5060", p: 42000, st: 1, u: "https://x/a", i: "https://x/a.jpg", m: "rtx5060" },
    { id: "b", s: "Ryans", c: "gpu", n: "Zotac RTX 5060", p: 40500, st: 0, u: "https://x/b", m: "rtx5060" },
    { id: "c", s: "Ryans", c: "gpu", n: "ASUS RTX 5070", p: 82000, st: 0, u: "https://x/c", m: "rtx5070" },
    { id: "d", s: "Star Tech", c: "cpu", n: "AMD Ryzen 5 7600", p: 23000, st: 1, u: "https://x/d", m: "r5-7600" },
  ];
  const offer = (id, s, p, st = 1, m = "rtx5060") => ({ id, s, c: "gpu", n: `${s} RTX 5060 8GB`, p, st, u: `https://${id}`, m });
  test("TC-E32 [FR-08, DEF-25] out-of-stock listings are never used; another shop's in-stock offer is used and the others are suggested", () => {
    const BB = engine();
    BB.applyCatalog(miniCatalog([offer("a", "Tech Land", 45000, 0), offer("b", "Star Tech", 66999), offer("c", "Ryans", 75900), offer("d", "PCB Store", 69000)]));
    const L = BB.LIVE.rtx5060;
    assert.equal(L.shop, "Star Tech", "the cheaper Tech Land offer is out of stock, so Star Tech's should be used");
    assert.equal(L.price, 66999);
    assert.deepEqual(Array.from(L.alts, a => a.shop), ["PCB Store", "Ryans"], "other shops with it in stock, cheapest first");
  });
  test("TC-E33 [BVA, DEF-26] a listing under 60% of the other shops' median is a misread price and is skipped (needs 3+ offers)", () => {
    const BB = engine();
    BB.applyCatalog(miniCatalog([offer("a", "Ryans", 35000), offer("b", "Star Tech", 66999), offer("c", "Tech Land", 69999), offer("d", "PCB Store", 75900)]));
    assert.equal(BB.LIVE.rtx5060.price, 66999, "the ৳35,000 RTX 5060 (real Ryans listing) must not be used");
    assert.equal(BB.LIVE.rtx5060.skipped, 1);
    const two = engine();
    two.applyCatalog(miniCatalog([offer("a", "Ryans", 35000), offer("b", "Star Tech", 66999)]));
    assert.equal(two.LIVE.rtx5060.price, 35000, "with only 2 offers there is no reliable median, so nothing is skipped");
  });
  test("TC-E34 [FR-08, DEF-25] swap menus list only parts in stock", () => {
    const BB = engine();
    BB.applyCatalog(miniCatalog(items));
    const x = BB.build(150000, "gaming").x;
    for (const slot of ["cpu", "gpu", "board", "ram", "ssd", "psu", "case", "cooler"])
      for (const o of BB.options(slot, x)) assert.ok(BB.inStock(o) || o.id === "stock" || o.id === "none", `${slot}: ${o.n} is out of stock`);
  });
  test("TC-E35 [BVA, DEF-26] RAM / board / SSD / PSU listed at under half the price of comparable parts is skipped", () => {
    const ram = (id, p, s = "Star Tech") => ({ id, s, c: "ram", n: `${id} 16GB DDR4 3200MHz Desktop RAM`, p, st: 1, u: `https://${id}`, a: { mem: "DDR4", gb: 16, k: 1, mhz: 3200 } });
    const BB = engine();
    BB.applyCatalog(miniCatalog([...items, ram("x1", 15600), ram("x2", 15000), ram("x3", 18800), ram("adata", 4000, "Ryans")]));
    assert.ok(!BB.D.ram.find(r => r.id === "adata"), "16 GB DDR4 at ৳4,000 (real Ryans listing) must not be offered");
    assert.ok(BB.D.ram.find(r => r.id === "x1"));
  });
});

describe("Editing / 3D graphics cards", () => {
  const gpu = (id, s, m, p, b = "nvidia") => ({ id, s, c: "gpu", n: `${m} card`, p, st: 1, u: `https://${id}`, m });
  const cpus = [{ id: "c1", s: "Star Tech", c: "cpu", n: "i5-14400F", p: 17400, st: 1, u: "https://c1", m: "i5-14400f" },
                { id: "c2", s: "Star Tech", c: "cpu", n: "i7-14700", p: 37700, st: 1, u: "https://c2", m: "i7-14700" }];
  test("TC-E36 [decision table, FR-17] editing builds pick NVIDIA when one fits, else Intel Arc, AMD only as a last resort", () => {
    const nv = engine(); nv.applyCatalog(miniCatalog([...cpus, gpu("g1", "Ryans", "rx6500xt", 19700), gpu("g2", "Star Tech", "rtx3060", 45000), gpu("g3", "Ryans", "arcb580", 42000)]));
    assert.equal(nv.build(130000, "creator").x.gpu.b, "nvidia");
    const arc = engine(); arc.applyCatalog(miniCatalog([...cpus, gpu("g1", "Ryans", "rx6500xt", 19700), gpu("g3", "Ryans", "arcb580", 42000)]));
    assert.equal(arc.build(130000, "creator").x.gpu.b, "intel", "no NVIDIA in stock: Intel Arc before AMD");
    const amd = engine(); amd.applyCatalog(miniCatalog([...cpus, gpu("g1", "Ryans", "rx7600", 32000)]));
    assert.equal(amd.build(130000, "creator").x.gpu.b, "amd", "only AMD in stock: still a working build");
    const own = engine({ gpu: "rx6600" }); own.applyCatalog(miniCatalog([...cpus, gpu("g2", "Star Tech", "rtx3060", 45000), gpu("g4", "Ryans", "rx6600", 30000)]));
    assert.equal(own.build(130000, "creator").x.gpu.id, "rx6600", "a card the user picks is always kept");
  });
  test("TC-E37 [regression DEF-28] an editing build doesn't pair a strong CPU with a very weak graphics card", () => {
    const BB = engine(); BB.applyCatalog(miniCatalog([...cpus, gpu("g1", "Ryans", "rx6500xt", 19700), gpu("g2", "Star Tech", "rtx3060", 45000)]));
    const x = BB.build(110000, "creator").x;
    assert.notEqual(x.gpu.id, "rx6500xt", `${x.cpu.n} + ${x.gpu.n}: i7-14700 + RX 6500 XT was the real ৳1.1 lakh result`);
  });
  test("TC-E38 [EP] shop names: Ryans' stock code removed, a cut name ends in '…'", () => {
    const BB = engine();
    assert.equal(BB.cleanName("ASUS PRIME B760-PLUS D4 DDR4 Intel Motherboar ... 02.01.006.428"), "ASUS PRIME B760-PLUS D4 DDR4 Intel Motherboar…");
    assert.equal(BB.cleanName("AFOX B650D5-MA-V2 DDR5 AMD Motherboard 02.02.743.25"), "AFOX B650D5-MA-V2 DDR5 AMD Motherboard");
    assert.equal(BB.cleanName("Intel Core i5-14400F Processor"), "Intel Core i5-14400F Processor");
  });
});

describe("CPU coolers", () => {
  // the real ৳3 lakh build that got a ৳1,200 Intel-only cooler on an AM5 Ryzen 7 9800X3D; old crawls rated it 150 W, any socket
  const items = [
    { id: "c1", s: "Star Tech", c: "cpu", n: "AMD Ryzen 7 9800X3D", p: 46000, st: 1, u: "https://c1", m: "r7-9800x3d" },
    { id: "g1", s: "Star Tech", c: "gpu", n: "RTX 5070 Ti", p: 175000, st: 1, u: "https://g1", m: "rtx5070ti" },
    { id: "q1", s: "Ryans", c: "cooler", n: "Arctic Alpine 17 CO Black Air CPU Cooler #ACA", p: 1200, st: 1, u: "https://q1", a: { cap: 150, aio: 0 } },
    { id: "q2", s: "Ryans", c: "cooler", n: "Value Top GLACIO X200W RGB White Air CPU Cooler", p: 1650, st: 1, u: "https://q2", a: { cap: 150, aio: 0 } },
    { id: "q3", s: "Star Tech", c: "cooler", n: "Ocypus Gamma A40 BK Single Tower Air CPU Cooler", p: 2100, st: 1, u: "https://q3", a: { cap: 150, aio: 0 } },
    { id: "q4", s: "Star Tech", c: "cooler", n: "upHere UP2K6 Dual Tower Air CPU Cooler", p: 3490, st: 1, u: "https://q4", a: { cap: 220, aio: 0 } },
    { id: "q5", s: "Star Tech", c: "cooler", n: "1st Player TS1 ARGB 360mm AIO Black Liquid CPU Cooler", p: 2000, st: 1, u: "https://q5", a: { cap: 300, aio: 360 } },
  ];
  test("TC-E39 [regression DEF-30] a cooler must fit the CPU's socket and handle its heat, even from an old price list", () => {
    const BB = engine(); BB.applyCatalog(miniCatalog(items));
    const q = id => BB.Q.find(o => o.id === id);
    assert.equal(q("q1").sock, "intel"); assert.equal(q("q1").cap, 95);
    assert.equal(q("q2").cap, 95, "a ৳1,650 cooler is a budget cooler");
    assert.equal(q("q5"), undefined, "a '360 mm liquid cooler' at ৳2,000 is a misread price");
    const cpu = BB.C.find(c => c.id === "r7-9800x3d");
    assert.equal(BB.coolOk(cpu, q("q1")), false, "Intel-only cooler on AM5");
    assert.equal(BB.coolOk(cpu, q("q3")), true);
  });
  test("TC-E40 [decision table] the builder never picks a cooler that doesn't fit; ৳2.5 lakh+ builds get a dual-tower or liquid cooler", () => {
    const BB = engine({ cpu: "r7-9800x3d" }); BB.applyCatalog(miniCatalog(items));
    const mid = BB.build(150000, "gaming").x, top = BB.build(300000, "gaming").x;
    for (const x of [mid, top]) assert.ok(BB.coolOk(x.cpu, x.cooler), `${x.cpu.n} with ${x.cooler.n}`);
    assert.notEqual(mid.cooler.id, "q1");
    assert.ok(top.cooler.cap >= 220, `৳3 lakh build got ${top.cooler.n}`);
  });
});

describe("Misread prices and names in a saved price list", () => {
  test("TC-E41 [regression DEF-31/32] a ৳3,200 32GB kit is not used; Ryans '<br> Product Id:' text is removed", () => {
    const ram = (id, n, p) => ({ id, s: "Tech Land", c: "ram", n, p, st: 1, u: `https://${id}`, a: { mem: "DDR4", gb: 32, k: 2, mhz: 3200 } });
    const BB = engine();
    BB.applyCatalog(miniCatalog([
      ram("r1", "CORSAIR VENGEANCE RGB PRO SL 32GB (2x16GB) DDR4 3200MHz Desktop RAM", 3200),
      ram("r2", "Kit A 32GB (2x16GB) DDR4", 34000), ram("r3", "Kit B 32GB (2x16GB) DDR4", 36000), ram("r4", "Kit C 32GB (2x16GB) DDR4", 35500),
      { id: "c1", s: "Ryans", c: "cpu", n: "Intel Core i5 12400 Processor (OEM/Tray)<br> Product Id: 01.01.024.322", p: 17900, st: 1, u: "https://c1", m: "i5-12400" },
    ]));
    assert.equal(BB.R.find(r => r.id === "r1"), undefined);
    assert.equal(BB.CAT.find(i => i.id === "c1").n, "Intel Core i5 12400 Processor (OEM/Tray)");
  });
});

describe("Impossible prices in All Products", () => {
  test("TC-E42 [regression DEF-35] a misread price (spec number, model number) shows as not available, not at that price", () => {
    const BB = engine();
    BB.applyCatalog(miniCatalog([
      { id: "a", s: "Tech Land", c: "cpu", n: "INTEL CORE I5 13400 13TH GEN RAPTOR LAKE PROCESSOR", p: 730, st: 1, u: "https://a" },
      { id: "b", s: "Tech Land", c: "board", n: "Gigabyte X870 Aorus Elite Wifi7 DDR5 AM5 ATX Motherboard", p: 870, st: 1, u: "https://b" },
      { id: "c", s: "Tech Land", c: "gpu", n: "AFOX GeForce GT 1030 2GB GDDR5 Low Profile", p: 5000, st: 1, u: "https://c" },
    ]));
    const by = Object.fromEntries(BB.CAT.map(i => [i.id, i]));
    assert.deepEqual([by.a.p, by.a.st, by.b.p, by.b.st], [null, 0, null, 0]);
    assert.deepEqual([by.c.p, by.c.st], [5000, 1], "a real budget card keeps its price");
  });
});
