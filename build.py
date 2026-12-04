#!/usr/bin/env python3
"""Twig Deals static site generator: data/prices.db -> dist/"""
import html, json, re, shutil, sqlite3, urllib.parse
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import urllib.request
import images, sys
sys.path.insert(0, str(Path(__file__).resolve().parent / "collector"))
from collect import size_from_flex
ET = ZoneInfo("America/New_York")
STOCK_UNKNOWN = {"sourceforsports", "sportsexcellence"}  # stock flags not trustworthy (SFS: all variants available; SE: Shopify Markets, US visitors often see sold out)

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "dist"
AFF = json.load(open(ROOT / "data/affiliates.json"))
STICK_NOTES = json.loads((ROOT / "data/stick_notes.json").read_text()) if (ROOT / "data/stick_notes.json").exists() else {}
# id, display name, home page, currency the store lists in. Order = order on the About page and footer.
STORES = [
    ("bauer", "Bauer.com", "https://www.bauer.com", "USD"),
    ("prohockeylife", "Pro Hockey Life", "https://www.prohockeylife.com", "CAD"),
    ("sourceforsports", "Source for Sports", "https://www.sourceforsports.ca", "CAD"),
    ("hockeystickman", "HockeyStickMan", "https://www.hockeystickman.com", "USD"),
    ("justhockey", "Just Hockey", "https://www.justhockeytoronto.com", "CAD"),
    ("discounthockey", "Discount Hockey", "https://discounthockey.com", "USD"),
    ("thehockeyshop", "TheHockeyShop.com", "https://www.thehockeyshop.com", "CAD"),
    ("hockeytron", "HockeyTron", "https://hockeytron.com", "USD"),
    ("sportsexcellence", "Sports Excellence", "https://sportsexcellence.com", "CAD"),
    ("icewarehouse", "Ice Warehouse", "https://www.icewarehouse.com", "USD"),
    ("hockeymonkey", "Hockey Monkey", "https://www.hockeymonkey.com", "USD"),
]
STORE_NAMES = {i: n for i, n, _, _ in STORES}
# Beehiiv subscribe page. Change only here if the subdomain is renamed.
BEEHIIV_BASE_URL = "https://twigdeals.beehiiv.com"
BEEHIIV_SUBSCRIBE_URL = BEEHIIV_BASE_URL + "/subscribe"
BEEHIIV_FORM_ID = "3323ff69-e1a2-409c-81fd-8fd7b133d5a0"
BEEHIIV_EMBED_SCRIPT = (
    f'<script async src="https://subscribe-forms.beehiiv.com/v3/loader.js" '
    f'data-beehiiv-form="{BEEHIIV_FORM_ID}"></script>'
)
SITE = "Twig Deals"; TAGLINE = "Twig Deals: hockey stick price tracker"
e = html.escape

def fx_rate():
    """USD->CAD from Bank of Canada Valet API (public, no key); cached in data/fx.json."""
    cache = ROOT / "data/fx.json"
    try:
        with urllib.request.urlopen("https://www.bankofcanada.ca/valet/observations/FXUSDCAD/json?recent=1", timeout=15) as r:
            o = json.loads(r.read())["observations"][-1]
        d = {"usdcad": float(o["FXUSDCAD"]["v"]), "date": o["d"]}; cache.write_text(json.dumps(d))
    except Exception:
        d = json.loads(cache.read_text()) if cache.exists() else {"usdcad": None, "date": None}
    return d
FX = fx_rate()
def usd(p, c): return p if c == "USD" else (p / FX["usdcad"] if FX["usdcad"] else None)

def slug(s): return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
def cslug(c): return slug((c or "").replace("+", " plus "))  # "P28+" must not share a URL with "P28"
def money(p, c): return f"${p:,.2f} {c}"

# Stylized line names, applied only at render time. Slugs and stored model strings stay as-is.
_MODEL_STYLE = (
    (re.compile(r"\bHzrdus\b", re.I), "HZRDUS"),
    (re.compile(r"\bAg5nt\b", re.I), "AG5NT"),
)

def display_model(model):
    """Catalog model with official line capitalization."""
    m = model or ""
    for pat, repl in _MODEL_STYLE:
        m = pat.sub(repl, m)
    return m

def display_name(brand, model):
    """Full display name without repeating the brand when the model already starts with it."""
    b = (brand or "").strip()
    m = display_model(model)
    if b and (m.lower() == b.lower() or m.lower().startswith(b.lower() + " ")):
        return m
    return " ".join(p for p in (b, m) if p)

def aff(store, url):
    t = AFF.get(store) or ""
    return t.replace("{url_enc}", urllib.parse.quote(url, safe="")).replace("{url}", url) if t else url
def norm_curve(c):
    if not c: return None
    c = re.sub(r"\s*\(.*\)", "", c).strip().upper().replace("1/4", "").replace("+", "+")
    return c

def confirmed_new(vs):
    """Retail variants confirmed in stock by the latest run (excludes pro stock)."""
    return [v for v in vs if v.get("available") and not v.get("pro_stock")]

def cheapest(vs, currency=None):
    vs = confirmed_new(vs)
    if currency:
        vs = [v for v in vs if v["currency"] == currency]
    return min(vs, key=lambda v: v["price"]) if vs else None

def filter_variants(vs, size=None, flex=None, curve=None, model_slug=None):
    want_curve = norm_curve(curve) if curve else None
    want_flex = str(flex) if flex is not None else None
    out = []
    for v in vs:
        if size and v.get("size") != size: continue
        if want_flex and (v.get("flex") or "").strip() != want_flex: continue
        if want_curve and v.get("curve_n") != want_curve: continue
        if model_slug and v.get("model_slug") != model_slug: continue
        out.append(v)
    return out

def stick_about(s, b, m):
    note = STICK_NOTES.get(s)
    if not note or not note.get("body"): return ""
    srcs = []
    for src in note.get("sources") or []:
        url, label = src.get("url") or "", src.get("label") or src.get("url") or ""
        if not url or "twigdeals.com" in url: continue
        srcs.append(f'<a href="{e(url)}" rel="noopener">{e(label)}</a>')
    src_p = f'<p class="sources">Sources: {", ".join(srcs)}.</p>' if srcs else ""
    return (f'<section class="prose stick-about"><h2>About the {e(display_name(b, m))}</h2>'
            f'<p>{e(note["body"])}</p>{src_p}</section>')

def offer_phrase(v):
    if not v: return None
    return (f'<a href="/sticks/{e(v["model_slug"])}/">{e(display_name(v["brand"], v["model"]))}</a> at '
            f'<b>${v["price"]:,.2f} {v["currency"]}</b> ({e(STORE_NAMES[v["store"]])})')

def offer_pair(usd_v, cad_v):
    bits = [p for p in (offer_phrase(usd_v), offer_phrase(cad_v)) if p]
    return " and ".join(bits) if bits else "no confirmed in-stock listings right now"

def curve_link(combos, curve, flex, size, label):
    key = (norm_curve(curve), str(flex), size)
    if key in combos:
        return f'<a href="/curves/{cslug(curve)}-{flex}-flex-{slug(size)}/">{e(label)}</a>'
    return e(label)

def kids_flex_guide(live, combos, upd):
    def prices(size=None, flex=None, curve=None, model_slug=None):
        vs = filter_variants(live, size=size, flex=flex, curve=curve, model_slug=model_slug)
        return offer_pair(cheapest(vs, "USD"), cheapest(vs, "CAD"))
    yth20 = curve_link(combos, "P92", 20, "Youth", "P92 20 flex Youth")
    jr30 = curve_link(combos, "P92", 30, "Junior", "P92 30 flex Junior")
    jr40 = curve_link(combos, "P29", 40, "Junior", "P29 40 flex Junior")
    jr50 = curve_link(combos, "P29", 50, "Junior", "P29 50 flex Junior")
    int55 = curve_link(combos, "P29", 55, "Intermediate", "P29 55 flex Intermediate")
    int65 = curve_link(combos, "P92", 65, "Intermediate", "P92 65 flex Intermediate")
    return f"""<article class="w page prose"><p class="kicker">Buying guide</p><h1>What flex hockey stick should my kid use?</h1>
<p class="lede">Start near half your player&rsquo;s body weight in pounds, then drop 5 to 15 flex points if they are still building shooting form or if you plan to cut the stick down. A 70-pound skater rarely gets the best shot from a 35-flex stick once three inches are sawed off the top; a 20- or 30-flex stick bends on contact and teaches proper weight transfer.</p>
<p>Flex measures the pound-force needed to bend a stick shaft one inch at stock length. Lower numbers flex more easily for lighter skaters; higher numbers stay stiffer for heavier players and slap shots.</p>
<h2>The half-body-weight rule</h2>
<p>Both Bauer and Ice Warehouse recommend half body weight as the starting point for stick flex, and Ice Warehouse notes that most players perform better 10 to 15 flex points softer than half their weight so they can load the shaft properly. For kids, leaning softer is almost always right.</p>
<p>Three adjustments matter most:</p>
<ul>
<li><b>Skill and form.</b> Beginners and younger house-league players do not yet lean heavily into their bottom hand on wrist shots. Dropping 5 to 10 points below half weight helps them feel the shaft load and lift the puck.</li>
<li><b>Cutting length.</b> Shortening a shaft makes it stiffer by roughly 3 to 5 flex points per inch removed. Factor that in before buying if you know you will trim the stick.</li>
<li><b>Position and shot type.</b> Young defensemen who take point shots or use a slightly longer stick can sit closer to full half-weight. Forwards playing a shorter stick for puck control usually do better staying softer.</li>
</ul>
<h2>Flex chart by age, size, and weight</h2>
<p>Exact stock lengths vary slightly by brand, so check individual stick listings before ordering. The ranges below reflect standard manufacturer and retailer sizing charts across youth, junior, intermediate and senior tiers.</p>
<div class="tw"><table><thead><tr><th>Size tier</th><th>Typical age</th><th>Player height</th><th>Player weight</th><th>Stock length</th><th>Standard flexes</th></tr></thead>
<tbody>
<tr><td>Youth</td><td>Up to 7</td><td>Up to 4&prime;0&Prime;</td><td>Up to 60 lbs</td><td>43&Prime;&ndash;47&Prime;</td><td>15, 20, 30</td></tr>
<tr><td>Junior</td><td>6&ndash;12</td><td>3&prime;9&Prime;&ndash;5&prime;2&Prime;</td><td>50&ndash;120 lbs</td><td>48&Prime;&ndash;54&Prime;</td><td>30, 35, 40, 50</td></tr>
<tr><td>Intermediate</td><td>11&ndash;16</td><td>4&prime;6&Prime;&ndash;5&prime;10&Prime;</td><td>90&ndash;145 lbs</td><td>55&Prime;&ndash;60&Prime;</td><td>55, 60, 63, 65, 70</td></tr>
<tr><td>Senior</td><td>14+</td><td>5&prime;5&Prime;+</td><td>120 lbs+</td><td>59&Prime;&ndash;63&Prime;</td><td>60, 65, 70, 75, 77, 80, 85, 87, 95+</td></tr>
</tbody></table></div>
<p>Two quick fit checks confirm the tier. Standing in shoes with the stick toe on the floor, the top should hit near the player&rsquo;s nose; on skates, it should land between the chin and bottom lip. When a 100-pound, 5&prime;1&Prime; player sits between junior 50 flex and intermediate 55 flex, check shaft thickness too: junior shafts are narrower for smaller hands, while intermediate shafts step up in diameter.</p>
<h2>How cutting and extensions change flex</h2>
<p>Every composite stick&rsquo;s rated flex applies only at factory length. Cutting the shaft shortens the lever arm, making the stick stiffer by roughly 3 to 5 flex points per inch removed:</p>
<ul>
<li>Cutting <b>1 inch</b> adds roughly 3&ndash;5 flex (a 40-flex junior plays near 43&ndash;45).</li>
<li>Cutting <b>2 inches</b> adds roughly 6&ndash;10 flex (a 40-flex junior plays near 46&ndash;50).</li>
<li>Cutting <b>3 inches</b> adds roughly 9&ndash;15 flex (a 50-flex junior plays near 59&ndash;65).</li>
</ul>
<p>Most Bauer, CCM and Warrior sticks print a cut-line flex guide near the butt end so you can read the new rating directly on the shaft. Adding a composite or wood end plug does the opposite: extending a stick lengthens the lever and softens effective flex by roughly 3 to 5 points per inch added, while adding a bit of weight at the top hand.</p>
<h2>Kick point basics for kids</h2>
<p>Kick point is where the shaft bends most when loaded:</p>
<ul>
<li><b>Low-kick sticks</b> (Bauer Vapor, CCM Ribcor Trigger, Warrior Covert, True HZRDUS) flex close to the blade, loading with shorter hand travel for quick wrist and snap shots. This is usually the easiest profile for kids and developing shooters to bend.</li>
<li><b>Hybrid-kick sticks</b> (CCM Jetspeed, Warrior Alpha, Bauer Pulse Fusion) adapt to hand placement for quick snapshots plus stability on fuller windups.</li>
<li><b>Mid-kick sticks</b> (Bauer Nexus, CCM Tacks) flex higher in the middle of the shaft for heavier slap shots and one-timers, generally suiting older intermediate and senior players.</li>
</ul>
<h2>Common parent mistakes</h2>
<ol>
<li><b>Buying &ldquo;room to grow&rdquo; and cutting four inches off.</b> Cutting a 54-inch, 50-flex junior stick down to 50 inches pushes its real flex past 60&mdash;too stiff for an 80-pound kid to bend. Size to current height and weight.</li>
<li><b>Picking flex by age instead of weight.</b> Two 11-year-olds on the same team can differ by 40 pounds. Use body weight and height first.</li>
<li><b>Equating stiffness with shot speed.</b> A stiffer shaft only hits harder if the skater can bend it. An overly stiff stick slows down a kid&rsquo;s wrist shot.</li>
<li><b>Overbuying flagships during a growth spurt.</b> Top-end $200&ndash;$360 junior and intermediate sticks save 25 to 50 grams, while mid-tier or prior-year clearance models deliver the right flex at half the price.</li>
</ol>
<h2>Live youth, junior and intermediate prices on Twig Deals</h2>
<p>Instead of paying full MSRP as your player moves up a flex each year, you can compare live in-stock deals by flex and curve on Twig Deals. Prices below are the lowest confirmed in-stock listings Twig Deals is tracking as of {upd:%b %-d, %Y, %-I:%M %p} ET. Confirm final currency, hand and stock on the store page before buying.</p>
<ul>
<li><b>Youth (15&ndash;20 flex).</b> {yth20} starts at {prices(size="Youth", flex=20, curve="P92")}, while older-season <a href="/sticks/warrior-covert-qr6-pro/">Warrior Covert QR6 Pro</a> youth 20-flex is {prices(size="Youth", flex=20, model_slug="warrior-covert-qr6-pro")} and <a href="/sticks/true-hzrdus-9x4/">True HZRDUS 9X4</a> youth is {prices(size="Youth", model_slug="true-hzrdus-9x4")}.</li>
<li><b>Junior (30&ndash;50 flex).</b> <a href="/sticks/true-hzrdus-9x4/">True HZRDUS 9X4</a> junior drops to {prices(size="Junior", model_slug="true-hzrdus-9x4")}. By curve, {jr30} starts at {prices(size="Junior", flex=30, curve="P92")}; {jr40} starts at {prices(size="Junior", flex=40, curve="P29")}; and {jr50} starts at {prices(size="Junior", flex=50, curve="P29")}.</li>
<li><b>Intermediate (55&ndash;65 flex).</b> <a href="/sticks/bauer-bauer-x/">Bauer X</a> intermediate starts at {prices(size="Intermediate", model_slug="bauer-bauer-x")}. In common curves, {int55} starts at {prices(size="Intermediate", flex=55, curve="P29")}, while {int65} starts at {prices(size="Intermediate", flex=65, curve="P92")}. Browse all combinations on the <a href="/curves/">curve + flex index</a>.</li>
</ul>
<h2>Sources</h2>
<p>Bauer Hockey, <a href="https://www.bauer.com/blogs/learn/the-ultimate-hockey-stick-buying-guide">The Ultimate Hockey Stick Buying Guide</a>. Ice Warehouse, <a href="https://www.icewarehouse.com/lc/sticks/how-to-select-a-hockey-stick-size-and-flex.html">How to Select a Hockey Stick Size &amp; Flex</a>. CCM and Warrior product sizing charts: <a href="https://www.icewarehouse.com/CCM_Jetspeed_FT9_Pro/descpage-JFT9P.html">Ice Warehouse, Jetspeed FT9 Pro</a> and <a href="https://warriorsupport.zendesk.com/hc/en-us/articles/41849269790355-Stick-Weights-Lengths-2024-QR6-RM3">Warrior Support, 2024 QR6 weights and lengths</a>. Fischer Hockey, <a href="https://fischerhockey.net/pages/stick-care-guide">Stick Care, Flex Cutting &amp; Taping Guide</a>. Live pricing and stock from Twig Deals, updated {upd:%b %-d, %Y, %-I:%M %p} ET.</p>
</article>"""

# Black Friday / Cyber Monday retail deals. Rebuilt by the regular collect-and-deploy run.
# Sports Excellence is left out: its stock flag is untrustworthy (shown as "check store").
# Pro stock is never included; it has its own /pro-stock/ section.
BF_MIN_PCT = 10
BF_SKIP_STORES = {"sportsexcellence"}
# Homepage banner and red nav link come down after the end of Cyber Monday 2026
# (midnight at the start of Dec 1, America/Detroit). The /black-friday/ page stays up.
# A matching client-side check hides a stale pre-cutoff build.
BF_TZ = ZoneInfo("America/Detroit")
BF_PROMO_UNTIL = datetime(2026, 12, 1, 0, 0, 0, tzinfo=BF_TZ)
# Date.UTC month is 0-based (11 = December). Midnight Detroit on Dec 1, 2026 is 05:00 UTC (EST).
BF_PROMO_JS = '<script>try{if(Date.now()>=Date.UTC(2026,11,1,5,0,0))document.documentElement.classList.add("bf-over")}catch(e){}</script>'
BF_NAV = '<a class="nav-bf" href="/black-friday/">Black Friday</a>'
BF_BANNER = '<aside class="bf-banner"><div class="w"><a href="/black-friday/"><strong>Black Friday 2026</strong> In-stock hockey stick deals, ranked by real discount. Updated twice a day through Cyber Monday. <span>See the deals →</span></a></div></aside>'

def bf_promo_active(now=None):
    """True through the end of Cyber Monday 2026 (America/Detroit)."""
    now = datetime.now(BF_TZ) if now is None else now
    if now.tzinfo is None:
        now = now.replace(tzinfo=BF_TZ)
    return now.astimezone(BF_TZ) < BF_PROMO_UNTIL

def bf_promo_parts(now=None):
    """Nav link, homepage banner, and head script while the promo is on; empty strings after."""
    if not bf_promo_active(now):
        return "", "", ""
    return BF_NAV, BF_BANNER, BF_PROMO_JS

def bf_reference(price, compare_at, tracked_prices):
    """Reference price for a Black Friday % off: the higher of the store's list
    (compare-at) price and the highest price we have actually tracked.
    Returns (ref, basis) or (None, None) when there is no real discount."""
    highs = [p for p in tracked_prices if p is not None]
    all_high = max(highs) if highs else None
    ref = max(filter(None, [compare_at, all_high]), default=None)
    if not ref or price is None or ref <= price:
        return None, None
    if compare_at and compare_at >= (all_high or 0) and compare_at > price:
        basis = "vs. list price"
    else:
        basis = "vs. tracked high"
    return ref, basis

def bf_pct(price, ref):
    if not ref or price is None or ref <= price:
        return 0
    return int(round(100 * (ref - price) / ref))

def bf_prior_price(history, before_ts):
    """Most recent price observed strictly before before_ts. history is oldest-first dicts with ts/price."""
    prior = [x for x in history if x["ts"] < before_ts]
    return prior[-1]["price"] if prior else None

def bf_best(rows, pct_key, limit=16, size=None, region=None, drop_key=None):
    """Best in-stock cut per model, 10%+ only. Optional size and Canada/US region filter."""
    groups = defaultdict(list)
    for v in rows:
        if v.get(pct_key, 0) < BF_MIN_PCT:
            continue
        if size is not None and v.get("size") != size:
            continue
        if region is not None and REG[v["currency"]] != region:
            continue
        groups[v["model_slug"]].append(v)
    def sort_key(v):
        drop = v.get(drop_key) if drop_key else 0
        return (-v[pct_key], -(drop or 0), v["price"])
    best = [max(vl, key=lambda v: (v[pct_key], v.get(drop_key) or 0, -v["price"])) for vl in groups.values()]
    return sorted(best, key=sort_key)[:limit]

CSS = open(ROOT / "static/site.css").read()
import hashlib
CSS_V = hashlib.md5((open(ROOT/"static/fonts/fonts.css").read()+CSS).encode()).hexdigest()[:10]

REG = {"CAD": "ca", "USD": "us"}  # store region from listing currency
REG_EMPTY = {"ca": "No Canadian stores carry this right now.", "us": "No US stores carry this right now."}
def rsw(all_html, ca_html, us_html):
    """Region-switchable block. 'All' is the real, crawlable content; Canada/US versions sit in inert <template>s
    that region.js swaps in client-side."""
    return (f'<div class="rsw"><div data-v="all">{all_html}</div><template data-v="ca">{ca_html}</template>'
            f'<template data-v="us">{us_html}</template></div>')
RTOGGLE = """<div class="rgn" role="radiogroup" aria-label="Show stores in"><button type="button" role="radio" data-set="all" aria-checked="true">All</button><button type="button" role="radio" data-set="ca" aria-checked="false">Canada</button><button type="button" role="radio" data-set="us" aria-checked="false">US</button></div>"""
RHEAD = """<script>try{var r=localStorage.getItem("twig-region");if(r==="ca"||r==="us")document.documentElement.setAttribute("data-region",r)}catch(e){}</script><script defer src="/region.js?v=1"></script>"""
REGION_JS = r"""(function(){
var K="twig-region",H=document.documentElement;
function cur(){return H.getAttribute("data-region")||"all"}
function apply(r){
 if(r==="all")H.removeAttribute("data-region");else H.setAttribute("data-region",r);
 try{r==="all"?localStorage.removeItem(K):localStorage.setItem(K,r)}catch(e){}
 document.querySelectorAll(".rgn button").forEach(function(b){b.setAttribute("aria-checked",b.getAttribute("data-set")===r?"true":"false")});
 document.querySelectorAll(".rsw").forEach(function(w){
  var a=w.querySelector(':scope>[data-v="all"]'),live=w.querySelector(":scope>.rlive");
  if(live)live.remove();
  if(r==="all"){a.hidden=false;return}
  var t=w.querySelector(':scope>template[data-v="'+r+'"]');if(!t)return;
  var d=document.createElement("div");d.className="rlive";d.appendChild(t.content.cloneNode(true));a.hidden=true;w.appendChild(d);
 });
}
document.addEventListener("click",function(e){var b=e.target.closest&&e.target.closest(".rgn button");if(b)apply(b.getAttribute("data-set"))});
apply(cur());
})();
"""
LOGO = """<span class="logo-lock"><img class="wm" src="/wordmark.svg" alt="Twig Deals" width="74" height="46"></span>"""

def ld(obj):
    """schema.org JSON-LD <script>; '</' escaped so data can never close the tag."""
    return '<script type="application/ld+json">' + json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + "</script>"

def newtab(html):
    """Outbound links (absolute http(s) not on twigdeals.com) open in a new tab; existing rel values kept."""
    def fix(m):
        tag = m.group(0)
        href = re.search(r'href="([^"]*)"', tag)
        if not href or not re.match(r"https?://", href.group(1)) or re.match(r"https?://(www\.)?twigdeals\.com(/|$)", href.group(1)):
            return tag
        if "target=" not in tag: tag = tag[:2] + ' target="_blank"' + tag[2:]
        r = re.search(r'rel="([^"]*)"', tag)
        if r:
            if "noopener" not in r.group(1).split(): tag = tag.replace(r.group(0), f'rel="{r.group(1)} noopener"', 1)
        else: tag = tag[:2] + ' rel="noopener"' + tag[2:]
        return tag
    return re.sub(r"<a\s[^>]*>", fix, html)

DS_EMBED_JS = """
<script>
document.addEventListener("DOMContentLoaded",function(){
  document.querySelectorAll(".ds-embed").forEach(function(el){
    function ready(){return !!el.querySelector("iframe,form")}
    function hide(){var f=el.querySelector(".ds-fallback");if(f)f.hidden=true}
    function show(){if(!ready()){var f=el.querySelector(".ds-fallback");if(f)f.hidden=false}}
    if(ready()){hide();return}
    var obs=new MutationObserver(function(){if(ready()){hide();obs.disconnect()}});
    obs.observe(el,{childList:true,subtree:true});
    setTimeout(function(){obs.disconnect();show()},4000);
  });
});
</script>"""

def page(title, body, desc="", head="", newsletter=True):
    # No hand-written Cloudflare Web Analytics <script> here on purpose: Cloudflare auto-injects
    # the beacon (zone twigdeals.com, site tag a73d3fc2...). A manual copy loads first, claims
    # window.__cfBeacon without a "version", and makes the beacon POST to
    # cloudflareinsights.com/cdn-cgi/rum, which 404s, so no visits get recorded.
    nav_bf, _, promo_js = bf_promo_parts()
    nl = NEWSLETTER if newsletter else ""
    return newtab(f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title><meta name="description" content="{e(desc or TAGLINE)}"><meta name="theme-color" content="#0E0F11"><link rel="icon" href="/favicon.ico" sizes="any"><link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png"><link rel="apple-touch-icon" href="/apple-touch-icon.png"><meta property="og:type" content="website"><meta property="og:site_name" content="Twig Deals"><meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(desc or TAGLINE)}"><meta property="og:image" content="https://twigdeals.com/og.png"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630"><meta name="twitter:card" content="summary_large_image"><meta name="twitter:image" content="https://twigdeals.com/og.png">
<link rel="preload" href="/fonts/BarlowCondensed-800.woff2" as="font" type="font/woff2" crossorigin>{promo_js}{RHEAD}<link rel="stylesheet" href="/style.css?v={CSS_V}">{head}</head><body>
<header class="top"><div class="w bar"><a class="logo" href="/">{LOGO}</a>{RTOGGLE}<nav><a href="/sticks/">Sticks</a><a href="/curves/">Curve + flex</a><a href="/pro-stock/">Pro stock</a>{nav_bf}<a href="/guides/when-do-hockey-sticks-go-on-sale/">Sale calendar</a><a href="/about/">About</a><a class="nav-cta" href="#newsletter">Weekly drops</a></nav></div></header>
<main><p class="w rnote">Canadian stores list prices in CAD and ship to the US; on their sites US visitors may see different prices or stock.</p>{body}{nl}</main><footer><div class="w foot"><div>{LOGO}<p>Hockey stick price tracker. Prices are pulled from retailer sites twice a day and can change; confirm on the store page before you buy. Some links earn us a commission at no cost to you. CAD and USD are shown as listed, not converted.</p><p>Stores tracked: {e(", ".join(n for _, n, _, _ in STORES))}. Pro stock page (listed separately): Pro Stock Hockey, Pro Stock North America, North Prostock, plus pro stock from HockeyStickMan, Ice Warehouse, TheHockeyShop.com, Just Hockey and Hockey Monkey.</p></div><div class="flinks"><a href="/sticks/">All sticks</a><a href="/curves/">Curve + flex</a><a href="/pro-stock/">Pro stock</a><a href="/black-friday/">Black Friday deals</a><a href="/guides/when-do-hockey-sticks-go-on-sale/">When sticks go on sale</a><a href="/guides/kids-stick-flex/">What flex for kids</a><a href="/about/">About + stores</a></div></div></footer>""" + DS_EMBED_JS + "</body></html>")

def ds_form():
    # Official Beehiiv slim embed (free plan). Fallback link is hidden until the
    # script fails to mount a form, and is always available in a <noscript> block.
    link = f'<a href="{BEEHIIV_SUBSCRIBE_URL}" target="_blank" rel="noopener">Get the Drop Sheet</a>'
    return (
        f'<div class="ds-embed">{BEEHIIV_EMBED_SCRIPT}'
        f'<p class="ds-fallback" hidden>{link}</p>'
        f'<noscript><p class="ds-fallback">{link}</p></noscript>'
        f'<p class="ds-fine">Free. Unsubscribe anytime.</p></div>'
    )

def ds_box(anchor=False):
    nid = ' id="newsletter"' if anchor else ""
    return (
        f'<aside class="ds-box"{nid} aria-label="Get the Drop Sheet"><div class="ds-box-in">'
        f'<div><p class="ds-kicker">Get the Drop Sheet</p>'
        f'<p class="ds-copy">The best stick price drops from 11 US and Canadian stores, every Thursday.</p></div>'
        f'{ds_form()}</div></aside>'
    )

NEWSLETTER = f"""<section class="nl" id="newsletter"><div class="w nl-in"><div><p class="kicker">Every Thursday</p><h2>The drop sheet.</h2><p>One email. The biggest real price cuts on senior and intermediate twigs, sorted by curve and flex. No fluff.</p></div>
<div class="nl-cta">{ds_form()}</div></div></section>"""

def spark(vals, w=96, h=24):
    if len(vals) < 2: return '<span class="spark-na">1st check</span>'
    lo, hi = min(vals), max(vals); hi = hi if hi > lo else lo + 1
    pts = " ".join(f"{w*i/(len(vals)-1):.1f},{h-2-(h-4)*(v-lo)/(hi-lo):.1f}" for i, v in enumerate(vals))
    return f'<svg class="spark" viewBox="0 0 {w} {h}" width="{w}" height="{h}"><polyline points="{pts}" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>'

def write(path, content):
    canon = "https://twigdeals.com" + ("/" if path in ("", "/") else "/" + path.strip("/") + "/")
    content = content.replace("</title>", f'</title><link rel="canonical" href="{canon}">', 1)
    p = OUT / path.strip("/") / "index.html" if not path.endswith(".css") else OUT / path
    p.parent.mkdir(parents=True, exist_ok=True); p.write_text(content)

def chart(series):
    """series: {currency: [(date, minprice), ...]} -> inline SVG"""
    pts = [p for s in series.values() for p in s]
    if not pts: return ""
    W, H, P = 640, 220, 40
    dates = sorted({d for d, _ in pts})
    if len(dates) < 2:
        return f'<div class="chart-empty"><b>History starts {dates[0]} (UTC).</b> We log every price twice a day; the line draws itself from here.</div>'
    lo = min(p for _, p in pts); hi = max(p for _, p in pts)
    if hi == lo: hi, lo = hi + 10, max(0, lo - 10)
    x = lambda d: P + (W - 2 * P) * (dates.index(d) / max(1, len(dates) - 1)) if len(dates) > 1 else W / 2
    y = lambda v: H - P - (H - 2 * P) * (v - lo) / (hi - lo)
    colors = {"USD": "#0E0F11", "CAD": "#E2231A"}; out = []
    for cur, s in series.items():
        s = sorted(s); c = colors.get(cur, "#333")
        out.append(f'<polyline fill="none" stroke="{c}" stroke-width="2.5" points="{" ".join(f"{x(d):.1f},{y(v):.1f}" for d, v in s)}"/>')
        out += [f'<circle cx="{x(d):.1f}" cy="{y(v):.1f}" r="3.5" fill="{c}"><title>{d}: ${v:.2f} {cur}</title></circle>' for d, v in s]
    legend = " ".join(f'<tspan fill="{colors.get(c,"#333")}">■ {c} lowest</tspan>' for c in series)
    return f'''<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Price history"><text x="{P}" y="20" font-size="12">{legend}</text>
<text x="4" y="{y(hi)+4:.0f}" font-size="11" fill="#64748b">${hi:.0f}</text><text x="4" y="{y(lo)+4:.0f}" font-size="11" fill="#64748b">${lo:.0f}</text>
<line x1="{P}" y1="{H-P}" x2="{W-P}" y2="{H-P}" stroke="#cbd5e1"/><text x="{P}" y="{H-12}" font-size="11" fill="#64748b">{dates[0]}</text>
<text x="{W-P}" y="{H-12}" font-size="11" fill="#64748b" text-anchor="end">{dates[-1]}</text>{"".join(out)}</svg>
<p class="meta">{len(dates)} day(s) of history so far. The chart fills in as the collector runs twice daily.</p>'''

# ---------- Pro stock. Separate from retail: never in deals, history, lowest-ever, curve pages or the retail store count.
# Sources: dedicated sellers (prostock table) + pro stock rows the retail collectors already find (variants.pro_stock=1).
PS_SELLERS = {"prostockhockey": ("Pro Stock Hockey", "USD", "https://www.prostockhockey.com/player-sticks/"),
              "psna": ("Pro Stock North America", "CAD", "https://prostocknorthamerica.com/collections/prostock-sticks"),
              "northprostock": ("North Prostock", "CAD", "https://northprostock.com")}
PS_FROM_RETAIL = ("hockeystickman", "icewarehouse", "thehockeyshop", "justhockey", "hockeymonkey")
PS_SKIP = re.compile(r"refurb|blackout|\bused\b", re.I)   # HSM refurbished / house-brand sticks are not pro stock
COND_ORDER = ["New", "Team Issue", "Pro Return", "Like New", "Used"]

def ps_player(store, title):
    pats = {"hockeystickman": r"^(.+?) Pro Stock\s*-", "icewarehouse": r"Pro Stock (.+?)(?: Hockey)? Stick$",
            "thehockeyshop": r"Pro Stock .*? - (.+)$"}  # Just Hockey titles put the name in varying places; left blank
    m = re.search(pats.get(store, r"$^"), title or "")
    return m.group(1).strip().title() if m else None

def load_prostock(db, live):
    rows = []
    try:
        for r in db.execute("SELECT * FROM prostock WHERE listed=1 AND detail_ts IS NOT NULL AND coalesce(instock,1)=1"):
            r = dict(r); st = r.get("store") or "prostockhockey"
            r.update(store=st, store_name=PS_SELLERS[st][0], currency=r["currency"] or PS_SELLERS[st][1],
                     condition=r.get("condition") or ("Used" if r["wear_note"] else "New"), link=r["url"], sponsored=False)
            rows.append(r)
    except sqlite3.OperationalError: pass
    for v in live:
        if not v["pro_stock"] or v["store"] not in PS_FROM_RETAIL or v["available"] == 0: continue
        if PS_SKIP.search(v["product_title"] or ""): continue
        rows.append(dict(store=v["store"], store_name=STORE_NAMES[v["store"]], currency=v["currency"], title=v["product_title"],
            brand=v["brand"], model=v["model"], model_slug=v["model_slug"], dressed_as=None, player=ps_player(v["store"], v["product_title"]),
            team=None, hand=v["hand"], flex=v["flex"], curve=v["curve"], retail_curve=None, lie=None, length=None, age_group=v["size"],
            price=v["price"], stock=None, condition="Pro Return" if re.search(r"pro return", v["product_title"] or "", re.I) else "New",
            wear_note=0, link=aff(v["store"], v["url"]), sponsored=bool(AFF.get(v["store"]))))
    for r in rows:
        if r["hand"]: r["hand"] = {"L": "Left", "R": "Right"}.get(r["hand"][:1].upper(), r["hand"])
        r["flex"] = (re.match(r"\d{2,3}", str(r["flex"] or "")) or [None])[0]
        r["size"] = r.get("age_group") or size_from_flex(r["flex"])
        base = r.get("retail_curve") or r.get("curve") or ""
        r["rcurve"] = (re.sub(r"(?i)^custom\s*|\s*\(.*", "", base.split("/")[0]).strip().upper() or None)
        r["r"] = REG[r["currency"]]; r["usd"] = usd(r["price"], r["currency"]) or r["price"]
    rows.sort(key=lambda r: r["usd"])
    return rows

def ps_link(s, by_model):
    vl = by_model.get(s, [])
    if not vl: return ""
    n = {rg: sum(1 for x in vl if x["r"] == rg) for rg in ("ca", "us")}
    return (f'<p class="pslink"><a href="/pro-stock/?model={s}">Pro stock options (<span class="ro-all">{len(vl)}</span><span class="ro-ca">{n["ca"]}</span><span class="ro-us">{n["us"]}</span>) →</a> '
            '<span>Player-spec team sticks from pro stock sellers, matched on the real model. Listed separately from the prices below.</span></p>')

PS_JS = r"""(function(){
var f=document.getElementById("psf");if(!f)return;var H=document.documentElement,L=[].slice.call(document.querySelectorAll("#psl>li.pscard")),C=document.getElementById("psn");
var K=["hand","size","curve","model","flex","cond","store"],q=new URLSearchParams(location.search);K.forEach(function(k){if(q.get(k)&&f[k])f[k].value=q.get(k)});
function go(){var v={};K.forEach(function(k){v[k]=f[k].value});var rg=H.getAttribute("data-region")||"all",n=0;
 L.forEach(function(li){var d=li.dataset,fl=+d.flex||0,ok=(rg==="all"||d.r===rg)&&(!v.hand||d.hand===v.hand)&&(!v.size||d.size===v.size)&&(!v.curve||d.curve===v.curve)&&(!v.model||d.model===v.model)&&(!v.cond||d.cond===v.cond)&&(!v.store||d.store===v.store)&&
  (!v.flex||(v.flex==="lt75"?fl&&fl<75:v.flex==="75-85"?fl>=75&&fl<=85:v.flex==="87-95"?fl>=87&&fl<=95:fl>=100));li.hidden=!ok;if(ok)n++});
 C.textContent=n;}
f.addEventListener("change",go);f.addEventListener("reset",function(){setTimeout(go,0)});
document.addEventListener("click",function(e){if(e.target.closest&&e.target.closest(".rgn button"))setTimeout(go,0)});go();})();"""

def ps_li(x, names):
    who = " · ".join(filter(None, [x.get("player"), x.get("team")]))
    spec = " · ".join(filter(None, [x["hand"] and x["hand"][0] + "H", x["flex"] and x["flex"] + " flex",
               x.get("curve") and ("curve " + x["curve"]), x.get("retail_curve") and ("≈ " + x["retail_curve"]),
               x.get("lie") and ("lie " + x["lie"]), x.get("length"), x["size"]]))
    mdl = f'<a href="/sticks/{x["model_slug"]}/">{e(x["model"])}</a>' if x["model_slug"] in names else f'<b>{e(x["model"] or x["title"])}</b>'
    dr = f'<span class="dr">dressed as {e(x["dressed_as"])}</span>' if x.get("dressed_as") else ""
    stock = f'<span class="ok">{x["stock"]} in stock</span>' if x.get("stock") else '<span class="ok">In stock</span>'
    cc = slug(x["condition"])
    wear = '<span class="wear">Listing notes possible tape/cosmetic wear</span>' if x.get("wear_note") else ""
    rel = "sponsored nofollow" if x["sponsored"] else "nofollow"
    return (f'<li class="pscard" data-r="{x["r"]}" data-store="{x["store"]}" data-cond="{e(x["condition"])}" data-hand="{e(x["hand"] or "")}" data-flex="{e(x["flex"] or "")}" '
            f'data-curve="{e(x["rcurve"] or "")}" data-size="{e(x["size"] or "")}" data-model="{e(x["model_slug"] or "")}">'
            f'<span class="psbadges"><span class="psbadge">Pro stock</span><span class="cond cond-{cc}">{e(x["condition"])}</span></span>'
            f'<div class="d-name"><span class="brand">{e(x["brand"] or "")} · {e(x["store_name"])}</span>{mdl}{dr}<span class="who">{e(who)}</span><span class="spec">{e(spec)}</span>{wear}</div>'
            f'<div class="d-price"><b>{x["price"]:,.2f}</b><small>{x["currency"]}</small>{stock}</div>'
            f'<a class="go" rel="{rel}" href="{e(x["link"])}" aria-label="View at {e(x["store_name"])}">View →</a></li>')

def prostock_page(PS, models):
    names = {s: display_name(b, m) for s, b, m in models}
    opts = lambda vals: "".join(f'<option value="{e(v)}">{e(l)}</option>' for v, l in vals)
    cnt = lambda key: defaultdict(int, {k: sum(1 for x in PS if x[key] == k) for k in {x[key] for x in PS}})
    curves = sorted(k for k, n in cnt("rcurve").items() if k and n >= 3)
    msl = sorted({x["model_slug"] for x in PS if x["model_slug"] in names}, key=lambda k: names[k])
    sizes = [z for z in ("Senior", "Intermediate", "Junior", "Youth") if any(x["size"] == z for x in PS)]
    stores = sorted({(x["store"], x["store_name"], x["currency"]) for x in PS}, key=lambda t: t[1])
    conds = [c for c in COND_ORDER if any(x["condition"] == c for x in PS)]
    empty = '<li class="empty">No pro stock sticks right now.</li>'
    by_store = ", ".join(f"{n} ({sum(1 for x in PS if x['store']==s)}, {c})" for s, n, c in stores)
    body = (f'<div class="w page"><p class="kicker">Pro stock · separate from retail</p><h1>Pro stock player sticks</h1>'
            '<p class="lede">Sticks built to NHL, AHL, junior and NCAA players\' custom specs, sold by pro stock sellers in the US and Canada. '
            'Curves are often custom, so we show the closest retail curve where the store gives one. Condition is shown as each store grades it, from New to Used. '
            'Prices are in the store\'s currency and never count toward retail deals or lowest-ever prices.</p>'
            f'<p class="meta">Sellers: {e(by_store)}.</p>'
            f'<form id="psf" class="psf"><label>Hand<select name="hand"><option value="">Any</option>{opts([("Left","Left"),("Right","Right")])}</select></label>'
            f'<label>Flex<select name="flex"><option value="">Any</option>{opts([("lt75","Under 75"),("75-85","75–85"),("87-95","87–95"),("100+","100+")])}</select></label>'
            f'<label>Curve<select name="curve"><option value="">Any</option>{opts((c, c) for c in curves)}</select></label>'
            f'<label>Size<select name="size"><option value="">Any</option>{opts((z, z) for z in sizes)}</select></label>'
            f'<label>Condition<select name="cond"><option value="">All</option>{opts((c, c) for c in conds)}</select></label>'
            f'<label>Store<select name="store"><option value="">All</option>{opts((s, f"{n} ({c})") for s, n, c in stores)}</select></label>'
            f'<label>Model<select name="model"><option value="">Any</option>{opts((k, names[k]) for k in msl)}</select></label>'
            f'<button type="reset">Clear</button><p class="meta"><b id="psn">{len(PS)}</b> sticks in stock, cheapest first (CAD compared at the Bank of Canada rate).</p></form>'
            f'<ol class="deals pslist" id="psl">{"".join(ps_li(x, names) for x in PS) or empty}</ol></div><script src="/prostock.js?v=2" defer></script>')
    (OUT / "prostock.js").write_text(PS_JS)
    write("/pro-stock/", page(f"Pro stock hockey sticks by hand, flex, curve and condition | {SITE}", body,
          "Pro stock NHL and team-issue player sticks from US and Canadian pro stock sellers, with curve, flex, hand, condition and stock, kept separate from retail prices."))

def write_black_friday(live, last_ts, upd, hist):
    """Retail Black Friday / Cyber Monday deals page at /black-friday/."""
    rows = [v for v in live
            if v["available"] and v["last_seen"] == last_ts
            and not v["pro_stock"] and v["store"] not in BF_SKIP_STORES]

    def card_bf(v, pct_key="bf_pct", ref_key="bf_ref", basis_key="bf_basis", basis_override=None):
        spec = " · ".join(filter(None, [v["size"] and v["size"][:3].upper() + ".", v["curve"],
                                       (v["flex"] and v["flex"] + " flex"), v["hand"] and v["hand"][0] + "H"]))
        ref = v.get(ref_key)
        was = f'<s>{ref:,.2f}</s>' if ref and ref > v["price"] else ""
        basis = basis_override or v.get(basis_key) or ""
        basis_h = f'<span class="bf-basis">{e(basis)}</span>' if basis else ""
        pct = v.get(pct_key) or 0
        badge = f'<span class="drop">−{pct}%</span>' if pct else '<span class="drop zero">—</span>'
        return f"""<li class="deal" data-r="{REG[v['currency']]}">{badge}<div class="d-name"><span class="brand">{e(v["brand"])}</span><a href="/sticks/{v["model_slug"]}/">{e(display_model(v["model"]))}</a><span class="spec">{e(spec)}</span></div>
<div class="d-store">{e(STORE_NAMES[v["store"]])}</div><div class="d-spark">{spark([x["price"] for x in hist[v["id"]]])}</div>
<div class="d-price"><b>{v["price"]:,.2f}</b><small>{v["currency"]}</small>{was}{basis_h}</div><a class="go" rel="sponsored nofollow" href="{e(aff(v["store"], v["url"]))}" aria-label="View at {e(STORE_NAMES[v["store"]])}">View →</a></li>"""

    def ol(vs, empty, **card_kw):
        return f'<ol class="deals">{"".join(card_bf(v, **card_kw) for v in vs) or f"<li class=empty>{empty}</li>"}</ol>'

    def section(sid, title, blurb, picked_all, picked_ca, picked_us, empty, empty_ca, empty_us, **card_kw):
        return (f'<section class="w block" id="{e(sid)}"><div class="sec-head"><h2>{e(title)}</h2><p>{blurb}</p></div>'
                f'{rsw(ol(picked_all, empty, **card_kw), ol(picked_ca, empty_ca, **card_kw), ol(picked_us, empty_us, **card_kw))}</section>')

    def pick(key, drop, limit=16, size=None, region=None):
        return bf_best(rows, key, limit=limit, size=size, region=region, drop_key=drop)

    size_sections = []
    for sid, size, title in (("senior", "Senior", "Top senior deals"),
                             ("intermediate", "Intermediate", "Top intermediate deals"),
                             ("junior", "Junior", "Top junior deals"),
                             ("youth", "Youth", "Top youth deals")):
        all_ = pick("bf_pct", "bf_drop", size=size)
        if not all_ and size == "Youth":
            continue
        size_sections.append(section(
            sid, title,
            "Best in-stock cut per model. % off is versus the store's list price or the highest price Twig Deals has tracked for that stick.",
            all_, pick("bf_pct", "bf_drop", size=size, region="ca"), pick("bf_pct", "bf_drop", size=size, region="us"),
            f"No in-stock {size.lower()} deals of {BF_MIN_PCT}%+ right now.",
            f"No Canadian stores have a {BF_MIN_PCT}%+ {size.lower()} deal right now.",
            f"No US stores have a {BF_MIN_PCT}%+ {size.lower()} deal right now."))

    card24 = dict(pct_key="pct_24h", ref_key="prior_24h", basis_override="vs. prior day")
    card7 = dict(pct_key="pct_7d", ref_key="prior_7d", basis_override="vs. 7 days ago")
    sec_24 = section(
        "last-24-hours", "Dropped in the last 24 hours",
        "Sticks whose price is lower than the last price we recorded more than 24 hours ago. % is versus that earlier price, not the all-time high. This list is often short between checks; it fills in when stores actually cut a price.",
        pick("pct_24h", "drop_24h"), pick("pct_24h", "drop_24h", region="ca"), pick("pct_24h", "drop_24h", region="us"),
        "No new 10%+ drops since the last check a day ago.",
        "No new 10%+ drops at Canadian stores since the last check a day ago.",
        "No new 10%+ drops at US stores since the last check a day ago.",
        **card24)
    sec_7 = section(
        "last-7-days", "Dropped in the last 7 days",
        "Sticks whose price is lower than the last price we recorded more than 7 days ago. % is versus that earlier price. Stores without a price that old are left out of this section.",
        pick("pct_7d", "drop_7d"), pick("pct_7d", "drop_7d", region="ca"), pick("pct_7d", "drop_7d", region="us"),
        "No 10%+ drops against a price from 7 days ago.",
        "No 10%+ drops at Canadian stores against a price from 7 days ago.",
        "No 10%+ drops at US stores against a price from 7 days ago.",
        **card7)

    jumplinks = [("senior", "Senior"), ("intermediate", "Intermediate"), ("junior", "Junior")]
    if any('id="youth"' in s for s in size_sections):
        jumplinks.append(("youth", "Youth"))
    jumplinks += [("last-24-hours", "Last 24 hours"), ("last-7-days", "Last 7 days")]
    chips = "".join(f'<a href="#{sid}">{e(lab)}</a>' for sid, lab in jumplinks)
    n_deals = len({v["model_slug"] for v in rows if v.get("bf_pct", 0) >= BF_MIN_PCT})
    body = f"""<section class="hero"><div class="w"><p class="kicker">Last updated {upd:%b %-d, %Y} · {upd:%-I:%M %p} ET</p>
<h1>Black Friday<br>hockey stick<br>deals <em>2026</em></h1>
<p class="lede">In-stock retail sticks, ranked by real discount: the current price versus the store's list price or the highest price Twig Deals has tracked. Deals update twice a day through Black Friday and Cyber Monday (November 27 and November 30, 2026). Prices can change, so confirm on the store's own site before you buy.</p>
<p class="meta bf-note">{n_deals} models have a {BF_MIN_PCT}%+ in-stock cut right now. Pro stock is listed separately on the <a href="/pro-stock/">pro stock page</a>. Sports Excellence is left out because we can't reliably tell what's in stock there. Price history starts in mid-October 2026, so &ldquo;highest tracked&rdquo; is the high since then, not a full-year regular price. Use the All / Canada / US toggle to filter stores.</p>
<div class="chips">{chips}</div></div></section>
<div class="w">{ds_box()}</div>
{''.join(size_sections)}{sec_24}{sec_7}"""

    listed = bf_best(rows, "bf_pct", limit=24, drop_key="bf_drop")
    elements = []
    for i, v in enumerate(listed, 1):
        elements.append({
            "@type": "ListItem", "position": i,
            "item": {
                "@type": "Product",
                "name": display_name(v["brand"], v["model"]),
                "url": f"https://twigdeals.com/sticks/{v['model_slug']}/",
                "offers": {
                    "@type": "Offer",
                    "price": f"{v['price']:.2f}",
                    "priceCurrency": v["currency"],
                    "url": aff(v["store"], v["url"]),
                    "availability": "https://schema.org/InStock",
                    "seller": {"@type": "Organization", "name": STORE_NAMES[v["store"]]},
                },
            },
        })
    bf_ld = ld({"@context": "https://schema.org", "@graph": [
        {"@type": "WebPage", "@id": "https://twigdeals.com/black-friday/#webpage",
         "url": "https://twigdeals.com/black-friday/",
         "name": "Black Friday Hockey Stick Deals 2026",
         "description": "In-stock hockey stick deals for Black Friday and Cyber Monday 2026, ranked by real discount at US and Canadian stores.",
         "isPartOf": {"@id": "https://twigdeals.com/#website"},
         "dateModified": last_ts},
        {"@type": "ItemList", "@id": "https://twigdeals.com/black-friday/#deals",
         "name": "Black Friday hockey stick deals 2026",
         "itemListOrder": "https://schema.org/ItemListOrderDescending",
         "numberOfItems": len(elements), "itemListElement": elements},
    ]})
    title = f"Black Friday Hockey Stick Deals 2026 | {SITE}"
    desc = "In-stock hockey stick deals for Black Friday and Cyber Monday 2026, ranked by real discount at US and Canadian stores. Prices update twice a day. Confirm on the store's site before you buy."
    write("/black-friday/", page(title, body, desc, bf_ld))


def main():
    if OUT.exists(): shutil.rmtree(OUT)
    OUT.mkdir()
    (OUT / "style.css").write_text(open(ROOT/"static/fonts/fonts.css").read() + CSS); shutil.copytree(ROOT/"static/fonts", OUT/"fonts", dirs_exist_ok=True); shutil.copy(ROOT/"static/og.png", OUT/"og.png"); [shutil.copy(ROOT/"static"/f, OUT/f) for f in ("favicon.ico","favicon-32.png","apple-touch-icon.png","icon-512.png","wordmark.svg","wordmark-email.png")]
    db = sqlite3.connect(ROOT / "data/prices.db"); db.row_factory = sqlite3.Row
    last_ts = db.execute("SELECT max(last_seen) FROM variants").fetchone()[0]
    vs = {r["id"]: dict(r) for r in db.execute("SELECT * FROM variants")}
    # A store whose latest run failed (503, robots.txt unreachable) keeps the variants from its last complete run
    # for up to 2 days instead of vanishing from the site.
    stale = (datetime.strptime(last_ts, "%Y-%m-%dT%H:%M:%SZ") - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    last_ok = {r[0]: r[1] for r in db.execute("SELECT store, max(ts) FROM runs WHERE status='ok' GROUP BY store")}
    hist = defaultdict(list)
    for r in db.execute("SELECT * FROM prices ORDER BY ts"): hist[r["variant_id"]].append(dict(r))
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for vid, v in vs.items():
        h = hist[vid]; cur = h[-1]
        v["size"] = v["size"] or size_from_flex(v["flex"])  # same flex fallback as the collector
        v.update(price=cur["price"], compare_at=cur["compare_at"], available=(None if v["store"] in STOCK_UNKNOWN else cur["available"]), current=v["last_seen"] == last_ts or (last_ok.get(v["store"], "") >= stale and v["last_seen"] >= last_ok[v["store"]]),
                 lowest=min(x["price"] for x in h), curve_n=norm_curve(v["curve"]))
        wk = [x["price"] for x in h if x["ts"] >= week_ago and x["ts"] != cur["ts"]]
        v["week_high"] = max(wk) if wk else None
        ref = max(filter(None, [v["week_high"], v["compare_at"]]), default=None)
        v["drop"] = (ref - v["price"]) if ref and ref > v["price"] else 0
        v["drop_pct"] = round(100 * v["drop"] / ref) if v["drop"] else 0
        v["drop_basis"] = "vs. 7-day high" if v["week_high"] and v["week_high"] > v["price"] else "vs. store's list price"
        ref_bf, basis_bf = bf_reference(v["price"], v["compare_at"], [x["price"] for x in h])
        v["bf_ref"], v["bf_basis"] = ref_bf, basis_bf
        v["bf_drop"] = (ref_bf - v["price"]) if ref_bf else 0
        v["bf_pct"] = bf_pct(v["price"], ref_bf)
        prior24 = bf_prior_price(h, day_ago)
        v["prior_24h"] = prior24
        v["drop_24h"] = (prior24 - v["price"]) if prior24 and prior24 > v["price"] else 0
        v["pct_24h"] = bf_pct(v["price"], prior24) if v["drop_24h"] else 0
        prior7 = bf_prior_price(h, week_ago)
        v["prior_7d"] = prior7
        v["drop_7d"] = (prior7 - v["price"]) if prior7 and prior7 > v["price"] else 0
        v["pct_7d"] = bf_pct(v["price"], prior7) if v["drop_7d"] else 0
    live_all = [v for v in vs.values() if v["current"]]
    live = [v for v in live_all if not v["pro_stock"]]  # pro stock lives on /pro-stock/ only
    models = defaultdict(list)
    for v in live_all: models[(v["model_slug"], v["brand"], v["model"])].append(v)
    PS = load_prostock(db, live_all)
    MODEL_NAMES = {k[0]: display_name(k[1], k[2]) for k in models}
    ps_by_model = defaultdict(list)
    for x in PS:
        if x["model_slug"]: ps_by_model[x["model_slug"]].append(x)
    PHOTOS = images.pick(db, sorted({k[0] for k in models}))
    if (ROOT / "static/img").exists(): shutil.copytree(ROOT / "static/img", OUT / "img", dirs_exist_ok=True)

    def card(v, extra=""):
        spec = " · ".join(filter(None,[v["size"] and v["size"][:3].upper()+".",v["curve"],(v["flex"] and v["flex"]+" flex"),v["hand"] and v["hand"][0]+"H"]))
        was = f'<s>{v["compare_at"]:,.2f}</s>' if v["compare_at"] and v["compare_at"]>v["price"] else ""
        badge = f'<span class="drop">−{v["drop_pct"]}%</span>' if v["drop_pct"] else '<span class="drop zero">—</span>'
        return f"""<li class="deal" data-r="{REG[v['currency']]}">{badge}<div class="d-name"><span class="brand">{e(v["brand"])}</span><a href="/sticks/{v["model_slug"]}/">{e(display_model(v["model"]))}</a><span class="spec">{e(spec)}</span></div>
<div class="d-store">{e(STORE_NAMES[v["store"]])}</div><div class="d-spark">{spark([x["price"] for x in hist[v["id"]]])}</div>
<div class="d-price"><b>{v["price"]:,.2f}</b><small>{v["currency"]}</small>{was}</div><a class="go" rel="sponsored nofollow" href="{e(aff(v["store"],v["url"]))}" aria-label="View at {e(STORE_NAMES[v["store"]])}">View →</a></li>"""

    # Curve + flex landing pages
    combos = defaultdict(list)
    for v in live_all:
        if v["curve_n"] and v["flex"] and v["size"] and re.fullmatch(r"\d{2,3}", v["flex"].strip()):
            combos[(v["curve_n"], v["flex"].strip(), v["size"])].append(v)
    combos = {k: vl for k, vl in combos.items() if len(vl) >= 4}
    POPULAR = sorted(((f"/curves/{cslug(c)}-{f}-flex-{slug(sz)}/", f"{c} · {f} · {sz[:3].upper()}") for (c,f,sz),vl in combos.items() if sz=="Senior"), key=lambda t: -len(combos[next(k for k in combos if f"/curves/{cslug(k[0])}-{k[1]}-flex-{slug(k[2])}/"==t[0])]))
    # Homepage: best in-stock drop per model, new (non-pro-stock) sticks only
    # Same size rule as stick pages: senior variants when the model has any, else all sizes.
    cands = defaultdict(list)
    for v in live:
        # Deals only from rows confirmed in stock by the latest run; rows carried over from an earlier run are excluded.
        if v["available"] and v["last_seen"] == last_ts and v["drop_pct"] >= 10 and not v["pro_stock"]: cands[v["model_slug"]].append(v)
    def top_for(rg=None):
        b = {}
        for k, vl in cands.items():
            vl = [v for v in vl if rg is None or REG[v["currency"]] == rg]
            if vl: b[k] = max([v for v in vl if v["size"] == "Senior"] or vl, key=lambda v: v["drop_pct"])
        return sorted(b.values(), key=lambda v: -v["drop_pct"])[:24]
    top = top_for()
    def deals_ol(vs, empty): return f'<ol class="deals">{"".join(card(v) for v in vs) or f"<li class=empty>{empty}</li>"}</ol>'
    n_instock = sum(1 for v in live if v["available"])
    n_reg = {rg: sum(1 for v in live if v["available"] and REG[v["currency"]] == rg) for rg in ("ca", "us")}
    upd = datetime.strptime(last_ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone(ET)
    elite_low = sorted([v for v in live if v["available"] and not v["pro_stock"] and v["size"]=="Senior"], key=lambda v: v["price"])
    _, banner, _ = bf_promo_parts()
    banner = (banner + "\n") if banner else ""
    body = f"""{banner}<section class="hero"><div class="w"><p class="kicker">Updated {upd:%b %-d, %Y} · {upd:%-I:%M %p} ET</p>
<h1>Stop paying<br>full price for<br>a <em>twig.</em></h1>
<p class="lede">We check every stick at {len(STORE_NAMES)} stores twice a day, curve by curve and flex by flex, and show you what actually dropped.</p>
<dl class="figs"><div><dt>Models tracked</dt><dd>{len(models)}</dd></div><div><dt>Variants</dt><dd>{len(live):,}</dd></div><div><dt>In stock now</dt><dd><span class="ro-all">{n_instock:,}</span><span class="ro-ca">{n_reg["ca"]:,}</span><span class="ro-us">{n_reg["us"]:,}</span></dd></div><div><dt>Stores</dt><dd>{len(STORES)}</dd></div></dl></div></section>
<section class="w block"><div class="sec-head"><h2>This week's biggest drops</h2><p>Best in-stock cut per model, new sticks only. % is vs. the 7-day high or the store's own list price.</p></div>
{rsw(deals_ol(top, "No drops of 10%+ right now."), deals_ol(top_for("ca"), "No Canadian stores have a 10%+ drop right now."), deals_ol(top_for("us"), "No US stores have a 10%+ drop right now."))}</section>
<section class="w block split"><div><div class="sec-head"><h2>Shop your spec</h2><p>Pick the curve and flex you already play.</p></div><div class="chips">{"".join(f'<a href="{p}">{e(t)}</a>' for p,t in POPULAR[:18])}</div></div>
<div><div class="sec-head"><h2>Every model</h2></div><ul class="index">{"".join(f'<li><a href="/sticks/{s}/"><span>{e(b)}</span> {e(display_model(m))}</a></li>' for s,b,m in sorted(models, key=lambda k:(k[1],k[2])))}</ul></div></section>"""
    home_ld = ld({"@context": "https://schema.org", "@graph": [
        {"@type": "WebSite", "@id": "https://twigdeals.com/#website", "name": SITE, "url": "https://twigdeals.com/", "description": "Hockey stick price tracker: current and lowest-ever prices by curve, flex and hand at " + str(len(STORES)) + " stores.", "publisher": {"@id": "https://twigdeals.com/#org"}, "inLanguage": "en"},
        {"@type": "Organization", "@id": "https://twigdeals.com/#org", "name": SITE, "url": "https://twigdeals.com/", "logo": "https://twigdeals.com/icon-512.png", "sameAs": [BEEHIIV_BASE_URL]}]})
    write("/", page(f"{SITE}: hockey stick price tracker", body, "Track hockey stick prices and the best drops this week across Bauer, CCM, Warrior, True and Sherwood.", home_ld))
    write_black_friday(live, last_ts, upd, hist)
    # Machine-readable current top deals (same list as the homepage)
    # Real 404 page (Cloudflare Pages serves dist/404.html with status 404 for unknown paths). noindex, no canonical.
    (OUT / "region.js").write_text(REGION_JS)
    (OUT / "404.html").write_text(page(f"Page not found | {SITE}", '<div class="w page"><p class="kicker">404</p><h1>Page not found</h1><p class="lede">That page doesn&rsquo;t exist or has moved. Try <a href="/">this week&rsquo;s biggest drops</a>, <a href="/sticks/">every stick we track</a> or <a href="/curves/">curve + flex</a>.</p></div>', "Page not found.", '<meta name="robots" content="noindex">'))
    (OUT / "deals.json").write_text(json.dumps({"site": SITE, "url": "https://twigdeals.com/", "updated": last_ts,
        "note": "Best in-stock price cut per model, new sticks only, 10%+ off. Prices in the store's listed currency. reference_price is the 7-day high or the store's list price (see drop_basis). Confirm on the store page before buying.",
        "deals": [{"brand": v["brand"], "model": v["model"], "stick_page": f"https://twigdeals.com/sticks/{v['model_slug']}/", "store": STORE_NAMES[v["store"]],
                   "size": v["size"], "curve": v["curve"], "flex": v["flex"], "hand": v["hand"], "price": v["price"], "currency": v["currency"],
                   "list_price": v["compare_at"] if v["compare_at"] and v["compare_at"] > v["price"] else None,
                   "reference_price": round(v["price"] + v["drop"], 2), "percent_off": v["drop_pct"], "drop_basis": v["drop_basis"],
                   "store_url": v["url"]} for v in top]}, indent=1))

    # Stick index + pages
    def froms(vl, c): return min((v["price"] for v in vl if v["available"] and v["currency"]==c and not v["pro_stock"]), default=None)
    def regs(vl): return " ".join(sorted({REG[v["currency"]] for v in vl}))
    idx_rows = "".join(f'''<tr data-has="{regs(vl)}"><td class="brand-c">{e(b)}</td><td><a href="/sticks/{s}/">{e(display_model(m))}</a></td><td class="num">{len(vl)}</td><td class="num"><span class="ro-all">{sum(1 for v in vl if v["available"])}</span><span class="ro-ca">{sum(1 for v in vl if v["available"] and v["currency"]=="CAD")}</span><span class="ro-us">{sum(1 for v in vl if v["available"] and v["currency"]=="USD")}</span></td>
<td class="num">{" / ".join(f'<span data-r="{REG[c]}">{p:,.2f} {c}</span>' for c,p in sorted({c: froms(vl, c) for c in ("USD","CAD")}.items()) if p) or "—"}</td></tr>'''
        for (s, b, m), vl in sorted(models.items(), key=lambda kv: (kv[0][1], kv[0][2])))
    write("/sticks/", page(f"All tracked hockey sticks | {SITE}", f'''<div class="w page"><p class="kicker">The index</p><h1>Every stick we track</h1><p class="lede">{len(models)} current models from Bauer, CCM, Warrior, True and Sherwood.</p>
<div class="tw"><table><thead><tr><th>Brand</th><th>Model</th><th class="num">Variants</th><th class="num">In stock</th><th class="num">From (new)</th></tr></thead><tbody>{idx_rows}</tbody></table></div></div>'''))
    for (s, b, m), vl in models.items():
        series = defaultdict(lambda: defaultdict(lambda: 1e9))
        for v in vl:
            if v["pro_stock"]: continue
            for x in hist[v["id"]]:
                d = x["ts"][:10]; series[v["currency"]][d] = min(series[v["currency"]][d], x["price"])
        series = {c: list(dd.items()) for c, dd in series.items()}
        low = {}
        for v in vl:
            if not v["pro_stock"]:
                c = v["currency"]; low[c] = min(low.get(c, 1e9), v["lowest"])
        SO={"Senior":0,"Intermediate":1,"Junior":2,"Youth":3}
        rows = sorted([v for v in vl if not v["pro_stock"]], key=lambda v: ({1: 0, None: 1, 0: 2}[v["available"]], v["pro_stock"], SO.get(v["size"],4), v["price"]))
        tr = "".join(f'''<tr data-r="{REG[v['currency']]}" class="{'oos' if v['available'] == 0 else ''}"><td>{e(STORE_NAMES[v["store"]])}{' <span class="tag">Pro stock / used</span>' if v["pro_stock"] else ''}</td><td>{e(v["size"] or "")}</td><td class="mono">{e(v["curve"] or "")}</td><td class="num">{e(v["flex"] or "")}</td><td>{e(v["hand"] or "")}</td>
<td class="num"><b>{v["price"]:,.2f}</b> <small>{v["currency"]}</small>{f' <s>{v["compare_at"]:,.2f}</s>' if v["compare_at"] and v["compare_at"]>v["price"] else ""}</td><td class="num">{v["lowest"]:,.2f}</td><td>{'<span class="ok">In stock</span>' if v["available"] else ('<span class="unk">Check store</span>' if v["available"] is None else "Out")}</td>
<td><a class="go" rel="sponsored nofollow" href="{e(aff(v["store"],v["url"]))}">View →</a></td></tr>''' for v in rows)
        for rg in ("ca", "us"):
            if not any(REG[v["currency"]] == rg for v in vl): tr += f'<tr class="rempty" data-only="{rg}"><td colspan="9">{REG_EMPTY[rg]}</td></tr>'
        stores = sorted({STORE_NAMES[v["store"]] for v in vl if not v["pro_stock"]})
        def figs_for(vl):
          new = [v for v in vl if not v["pro_stock"]]
          inst = [v for v in new if v["available"]]
          buyable = [v for v in new if v["available"] is not False and v["available"] != 0]
          sen = [v for v in buyable if v["size"] == "Senior"] or buyable
          szl = "senior" if any(v["size"] == "Senior" for v in buyable) else "any size"
          def best(vs, key):
              vs = [v for v in vs if usd(v[key], v["currency"]) is not None]
              return min(vs, key=lambda v: usd(v[key], v["currency"])) if vs else None
          bn = best(sen, "price"); be = best([v for v in new if v["size"] == "Senior"] or new, "lowest")
          def fig(label, v, key):
              if not v: return f"<div><dt>{label}</dt><dd>—</dd></div>"
              u = usd(v[key], v["currency"]); orig = f"{v[key]:,.2f} CAD at {e(STORE_NAMES[v['store']])}" if v["currency"] == "CAD" else f"at {e(STORE_NAMES[v['store']])}"
              return f"<div><dt>{label}</dt><dd>${u:,.2f}<small> USD</small></dd><p class='fig-sub'>{orig}</p></div>"
          maxdrop = max((v["drop_pct"] for v in buyable), default=0)
          figs = fig(f"Lowest now · {szl}", bn, "price") + fig("Lowest ever · " + ("senior" if any(v["size"]=="Senior" for v in new) else "any size"), be, "lowest")
          figs += f"<div><dt>Biggest cut</dt><dd class='red'>{('−'+str(maxdrop)+'%') if maxdrop else '—'}</dd></div><div><dt>Confirmed in stock</dt><dd>{len(inst)}<small>/{len(vl)}</small></dd></div>"
          return f'<dl class="figs">{figs}</dl>' if vl else f'<p class="empty">{"No stores carry this right now."}</p>'
        fxnote = f"CAD prices converted at the Bank of Canada rate of {FX['usdcad']:.4f} ({FX['date']})." if FX["usdcad"] else ""
        ph = PHOTOS.get(s)
        photo = (f'<figure class="photo"><img src="{ph["file"]}" alt="{e(display_name(b, m))} hockey stick" width="{ph["w"]}" height="{ph["h"]}" loading="lazy" decoding="async">'
                 f'<figcaption>Product photo: {e(STORE_NAMES[ph["store"]])}</figcaption></figure>') if ph else ""
        body = f'''<div class="w page"><p class="crumb"><a href="/sticks/">Sticks</a> / {e(b)}</p><div class="{'phead has-photo' if ph else 'phead'}"><div><p class="kicker">{e(b)}</p><h1>{e(display_model(m))}</h1>
<p class="lede">Tracking {sum(1 for v in vl if not v["pro_stock"])} retail variants at {", ".join(stores) or "no retail store right now"}. New sticks and pro stock are kept separate, and lowest-ever counts new sticks only. {fxnote}</p>{ps_link(s, ps_by_model)}</div>{photo}</div>
{rsw(figs_for(vl), figs_for([v for v in vl if v["currency"]=="CAD"]).replace("No stores", "No Canadian stores"), figs_for([v for v in vl if v["currency"]=="USD"]).replace("No stores", "No US stores"))}<h2 class="h2">Price history</h2>{chart(series)}<h2 class="h2">Every variant: senior first, cheapest in stock first</h2>
<div class="tw"><table><thead><tr><th>Store</th><th>Size</th><th>Curve</th><th class="num">Flex</th><th>Hand</th><th class="num">Price</th><th class="num">Low</th><th>Stock</th><th></th></tr></thead><tbody>{tr}</tbody></table></div>
{stick_about(s, b, m)}{ds_box(anchor=True)}</div>'''
        note = STICK_NOTES.get(s) or {}
        desc = note.get("description") or f"Current and lowest-ever prices for the {display_name(b, m)} hockey stick by curve, flex and hand."
        title = note.get("title") or f"{display_name(b, m)} price tracker: lowest price by curve & flex | {SITE}"
        new = [v for v in vl if not v["pro_stock"]]
        # One Offer per store: its cheapest new (non-pro-stock) variant. Currency as the store lists it.
        per = {}
        for v in new:
            k = v["store"]
            if k not in per or ({1: 0, None: 1, 0: 2}[v["available"]], v["price"]) < ({1: 0, None: 1, 0: 2}[per[k]["available"]], per[k]["price"]): per[k] = v
        offers = []
        for v in sorted(per.values(), key=lambda v: STORE_NAMES[v["store"]]):
            o = {"@type": "Offer", "price": f'{v["price"]:.2f}', "priceCurrency": v["currency"], "url": v["url"], "seller": {"@type": "Organization", "name": STORE_NAMES[v["store"]]}, "itemCondition": "https://schema.org/NewCondition"}
            if v["available"] is not None: o["availability"] = "https://schema.org/" + ("InStock" if v["available"] else "OutOfStock")
            offers.append(o)
        prod = {"@context": "https://schema.org", "@type": "Product", "name": f"{display_name(b, m)} hockey stick", "brand": {"@type": "Brand", "name": b}, "url": f"https://twigdeals.com/sticks/{s}/", "description": note.get("body") or desc}
        if ph: prod["image"] = "https://twigdeals.com" + ph["file"]
        curs = {o["priceCurrency"] for o in offers}
        if len(curs) == 1 and offers:
            ps = [float(o["price"]) for o in offers]
            prod["offers"] = {"@type": "AggregateOffer", "priceCurrency": curs.pop(), "lowPrice": f"{min(ps):.2f}", "highPrice": f"{max(ps):.2f}", "offerCount": len(offers), "offers": offers}
        elif offers: prod["offers"] = offers
        write(f"/sticks/{s}/", page(title, body, desc, ld(prod), newsletter=False))

    links = []
    for (c, f, sz), vl in sorted(combos.items()):
        path = f"/curves/{cslug(c)}-{f}-flex-{slug(sz)}/"; links.append((path, f"{c} {f} flex {sz}"))
        inst = sorted([v for v in vl if v["available"] and not v["pro_stock"]], key=lambda v: v["price"])
        psx = [x for x in PS if x["flex"] == f and x["size"] == sz and (x["rcurve"] == c or norm_curve(x.get("curve")) == c)]
        ps_sec = (f'<section class="pssec"><h2 class="h2">Pro stock <span class="psbadge">Separate from retail</span></h2><p class="sub">{len(psx)} pro stock sticks in this spec from pro stock sellers. '
                  f'Player-spec team sticks, graded by each store; prices in the store\'s currency, cheapest first. <a href="/pro-stock/">All pro stock →</a></p>'
                  f'<ol class="deals pslist">{"".join(ps_li(x, MODEL_NAMES) for x in psx[:40])}</ol></section>') if psx else ""
        body = f'''<div class="w page"><p class="crumb"><a href="/curves/">Curve + flex</a></p><h1>{e(c)} {e(f)} flex {e(sz.lower())} hockey sticks: best prices</h1>
<p class="sub">{len(inst)} in-stock retail options across {len({v["model_slug"] for v in inst})} models, cheapest first. Prices in original currency.</p>{rsw(deals_ol(inst[:30], "No retail stock in this spec right now."), deals_ol([v for v in inst if v["currency"]=="CAD"][:30], REG_EMPTY["ca"]), deals_ol([v for v in inst if v["currency"]=="USD"][:30], REG_EMPTY["us"]))}{ps_sec}</div>'''
        write(path, page(f"{c} {f} flex {sz} hockey stick deals | {SITE}", body))
    write("/curves/", page(f"Hockey stick deals by curve and flex | {SITE}", "<div class='w page'><p class='kicker'>Shop your spec</p><h1>Curve + flex</h1><p class='lede'>Every curve, flex and size combo with at least four live listings.</p><div class='chips'>" + "".join(f'<a href="{p}">{e(t)}</a>' for p, t in links) + "</div></div>"))

    prostock_page(PS, models)

    # Guide (real sources only)
    guide = """<article class="w page prose"><p class="kicker">Buying guide</p><h1>When do hockey sticks go on sale?</h1><p class="sub">Short answer: when the next generation launches and stores clear the old one, usually in late spring and summer, plus holiday sales. Here is what players and shops report.</p>
<h2>1. When new models launch (often May–July)</h2><p>Top-end sticks are refreshed roughly once a year and other tiers about every two years. The outgoing model goes on clearance around the launch. Players report prior-generation models getting marked down "typically in June/July", and that curve and flex choices shrink as the summer goes on.
Sources: <a href="https://www.reddit.com/r/hockeyplayers/comments/go9o7g/what_time_of_the_year_is_it_cheaper_to_order_new/">r/hockeyplayers: cheaper time of year</a>, <a href="https://www.reddit.com/r/hockeyplayers/comments/1n5uqiv/best_spot_to_buy_new_sticks/">r/hockeyplayers: best spot to buy new sticks</a>.</p>
<h2>2. Store year-end and summer clearance</h2><p>Some shops run year-end sales in summer. One player says Perani's in Michigan "typically [has] year-end sales in July every year". In Canada, Sport Chek has paired clearance with an extra 25% off. Players also warn that brands stagger releases and stores are getting better at running down stock, so there's no single sale date.
Source: <a href="https://www.reddit.com/r/hockeyplayers/comments/1kuauq1/best_time_of_year_to_buy_gear_on_sale/">r/hockeyplayers: best time of year to buy gear on sale</a>.</p>
<h2>3. Holiday and end-of-season sales</h2><p>Players point to holiday and end-of-season sales as the other good windows, and say last year's clearance is often cheaper than the current model ever gets. For this year's prices, see <a href="/black-friday/">Black Friday hockey stick deals 2026</a>.
Sources: <a href="https://www.reddit.com/r/hockeyplayers/comments/szj2o9/best_time_to_buy_new_hockey_gear/">r/hockeyplayers: best time to buy new gear</a>, <a href="https://www.reddit.com/r/hockeyplayers/comments/18pdf4g/really_how_much_should_a_stick_cost/">r/hockeyplayers: how much should a stick cost</a>.</p>
<h2>4. Buy last year's flagship or pro stock</h2><p>Many players aim for $150–$250 by buying the previous flagship on clearance or pro stock sticks instead of paying $350–$400+ for the newest model (same threads as above).</p>
<h2>How to use Twig Deals</h2><p>Open your stick's page to see current prices by curve, flex and hand at every tracked store, along with the lowest price we've seen. Or browse <a href="/curves/">by curve and flex</a>, or this year's <a href="/black-friday/">Black Friday deals</a>. For kids&rsquo; sizing, see <a href="/guides/kids-stick-flex/">what flex hockey stick your kid should use</a>. Sign up below for the weekly deals email.</p></article>"""
    write("/guides/when-do-hockey-sticks-go-on-sale/", page(f"When do hockey sticks go on sale? | {SITE}", guide, "When hockey sticks go on sale: new-model launches, summer clearance and holiday sales, with sources."))
    write("/guides/kids-stick-flex/", page(
        "What Flex Hockey Stick Should My Kid Use? Size & Flex Chart | " + SITE,
        kids_flex_guide(live, combos, upd),
        "How to pick the right hockey stick flex for kids: half-body-weight rule, youth-to-senior flex chart, cutting math, kick point basics, and live Twig Deals prices."))
    # About: what we track and how. TwigDealsBot's user agent points here.
    srows = "".join(f'<li><a href="{e(u)}" rel="noopener"><span>{c}</span> {e(n)}</a></li>' for i, n, u, c in STORES)
    about = f"""<article class="w page prose"><p class="kicker">About</p><h1>How Twig Deals works</h1>
<p class="lede">Twig Deals tracks player hockey stick prices at {len(STORES)} stores, curve by curve and flex by flex, and keeps the history so you can see what actually dropped.</p>
<h2>Stores we track</h2><p>Prices are shown in the currency each store lists. On stick pages, the headline lowest-price figures convert CAD to USD at the Bank of Canada rate so stores can be compared.</p>
<ul class="index">{srows}</ul>
<h2>What we collect</h2><p>Senior, intermediate, junior and youth player sticks from the models in our index. Goalie sticks, blades, shafts, tape and accessories are left out. Pro stock sticks are listed only on the Pro stock page and never count toward the lowest-ever price.</p><h2>Pro stock section</h2><p>The <a href="/pro-stock/">Pro stock page</a> lists player-spec team sticks from three pro stock sellers, <a href="https://www.prostockhockey.com/player-sticks/" rel="noopener">Pro Stock Hockey</a> (US, USD), <a href="https://prostocknorthamerica.com/" rel="noopener">Pro Stock North America</a> and <a href="https://northprostock.com/" rel="noopener">North Prostock</a> (Canada, CAD), plus the pro stock sticks our retail stores carry. Each stick shows the store&rsquo;s condition grade. It is kept apart from the retail stores above and never counts toward deals, price history or lowest-ever prices.</p>
<h2>How we collect</h2><p>Twice a day, our collector reads each store's public product feed. It identifies itself as TwigDealsBot, checks the store's robots.txt first, and waits between requests. A store that asks us not to read its feed is skipped.</p>
<h2>Links</h2><p>Store links go straight to the product page. Some links may earn us a commission at no cost to you; that never changes the order or the prices we show. Prices change quickly, so confirm on the store page before you buy.</p></article>"""
    write("/about/", page(f"About Twig Deals and the stores we track | {SITE}", about, f"How Twig Deals tracks hockey stick prices at {len(STORES)} stores: {', '.join(n for _, n, _, _ in STORES)}."))
    AI_BOTS = ["GPTBot", "OAI-SearchBot", "ChatGPT-User", "PerplexityBot", "Perplexity-User", "ClaudeBot", "Claude-User", "Claude-SearchBot", "Google-Extended", "Applebot-Extended", "Applebot"]
    (OUT / "robots.txt").write_text("# AI search and assistant crawlers are welcome. Machine-readable summary: https://twigdeals.com/llms.txt\n"
        + "".join(f"User-agent: {u}\nAllow: /\n\n" for u in AI_BOTS) + "User-agent: *\nAllow: /\n\nSitemap: https://twigdeals.com/sitemap.xml\n")
    (OUT / "llms.txt").write_text(f"""# Twig Deals

> Twig Deals (twigdeals.com) is an independent hockey stick price tracker. It checks player stick prices at {len(STORES)} online stores twice a day, curve by curve and flex by flex, keeps the price history, and shows the biggest real price drops. Twig Deals is not affiliated with any stick brand or retailer, including Twig Hockey Company.

Currently tracking {len(models)} stick models and {len(live):,} live variants (size, curve, flex, hand) from Bauer, CCM, Warrior, True and Sherwood. Last updated {upd:%b %-d, %Y %-I:%M %p} ET.

## How prices are measured

- Updated twice daily, at about 6:15 AM and 6:15 PM Eastern Time, by reading each store's public product feed (crawler: TwigDealsBot, respects robots.txt).
- Prices are shown in the currency each store lists (CAD or USD), not converted. Stick-page headline figures convert CAD to USD at the Bank of Canada daily rate for comparison only.
- "% off" is measured against the higher of the stick's 7-day high price or the store's own list (compare-at) price.
- "Lowest ever" is the lowest price seen since tracking began on Oct 18, 2026, new sticks only. Pro stock / used sticks are tagged separately and never count toward lowest-ever.
- Prices change quickly; always confirm on the store page before buying. Some store links earn a commission; this never changes ordering or prices.

## Stores tracked

""" + "".join(f"- [{n}]({u}): lists in {c}\n" for _, n, u, c in STORES) + f"""
## Key pages

- [Home: this week's biggest drops](https://twigdeals.com/)
- [Black Friday hockey stick deals 2026](https://twigdeals.com/black-friday/): in-stock retail sticks ranked by real discount (current price vs. the store's list price or the highest price tracked)
- [All tracked sticks](https://twigdeals.com/sticks/): one page per model with every variant, current price, lowest-ever price and stock at each store
- [Deals by curve and flex](https://twigdeals.com/curves/)
- [When do hockey sticks go on sale?](https://twigdeals.com/guides/when-do-hockey-sticks-go-on-sale/)
- [What flex hockey stick should my kid use?](https://twigdeals.com/guides/kids-stick-flex/)
- [About and methodology](https://twigdeals.com/about/)
- [Sitemap](https://twigdeals.com/sitemap.xml)

## Data

- [Current top deals (JSON)](https://twigdeals.com/deals.json): best in-stock cut per model with stick, store, price, currency, list price, % off, URL and update timestamp
- Stick pages include schema.org Product JSON-LD with one Offer per store.

## Optional

- [Weekly "drop sheet" newsletter](https://twigdeals.beehiiv.com/subscribe): free email every Thursday with the biggest price cuts
""")
    urls = [str(p.parent.relative_to(OUT)) for p in OUT.rglob("index.html")]
    (OUT / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' +
        "".join(f"<url><loc>https://twigdeals.com/{'' if u=='.' else u+'/'}</loc></url>" for u in urls) + "</urlset>")
    print(f"built {len(urls)} pages: {len(models)} models, {len(combos)} curve pages, {len(live)} live variants")

if __name__ == "__main__":
    main()
