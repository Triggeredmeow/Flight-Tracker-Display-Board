#!/usr/bin/env python3
"""
Flight Tracker - LED-matrix style display of planes around you.

Run:   python flight_tracker.py --lat 51.45 --lon -0.97 --radius 40
Open:  http://localhost:8080

Includes a draggable 3D globe showing nearby planes and the selected flight's route.
No pip installs needed (standard library only). Planes: adsb.lol, routes: adsbdb.com (both free, no key).
"""
import argparse, json, math, os, re, socket, threading, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

API = "https://api.adsb.lol"
UA = {"User-Agent": "flight-tracker-hobby/1.0", "Content-Type": "application/json"}

# ICAO 3-letter callsign prefix -> airline name. Add your own!
AIRLINES = {
    "AAL": "American", "BAW": "British Airways", "EZY": "easyJet", "RYR": "Ryanair",
    "VIR": "Virgin Atlantic", "UAE": "Emirates", "ETD": "Etihad", "QTR": "Qatar Airways",
    "DLH": "Lufthansa", "AFR": "Air France", "KLM": "KLM", "UAL": "United", "DAL": "Delta",
    "SWA": "Southwest", "JBU": "JetBlue", "ACA": "Air Canada", "THY": "Turkish Airlines",
    "SIA": "Singapore Airlines", "QFA": "Qantas", "WZZ": "Wizz Air", "TOM": "TUI",
    "EIN": "Aer Lingus", "IBE": "Iberia", "SAS": "SAS", "FIN": "Finnair", "SWR": "Swiss",
    "AIC": "Air India", "FDB": "flydubai", "ABY": "Air Arabia", "GFA": "Gulf Air",
    "OMA": "Oman Air", "SVA": "Saudia", "BBC": "Biman Bangladesh", "UBG": "US-Bangla",
    "PIA": "PIA", "CPA": "Cathay Pacific", "ANA": "ANA", "JAL": "Japan Airlines",
    "KAL": "Korean Air", "ETH": "Ethiopian", "MSR": "EgyptAir", "SKW": "SkyWest",
    "FDX": "FedEx", "UPS": "UPS", "CLX": "Cargolux", "TAP": "TAP Portugal",
    "LOT": "LOT Polish", "VLG": "Vueling", "NSZ": "Norwegian", "JET": "Jet2",
}

# Aircraft registration prefix -> ISO country code (for the flag). Add more if one shows no flag.
REG_PREFIX = {
    "A6": "ae", "A7": "qa", "A9C": "bh", "A4O": "om", "9K": "kw", "9V": "sg", "9M": "my", "9N": "np",
    "9H": "mt", "9A": "hr", "9G": "gh", "5Y": "ke", "5N": "ng", "5A": "ly", "5B": "cy", "5H": "tz",
    "4X": "il", "4R": "lk", "4K": "az", "4L": "ge", "4O": "me", "3B": "mu", "7T": "dz", "S2": "bd",
    "S5": "si", "S7": "sc", "SU": "eg", "ST": "sd", "SX": "gr", "SP": "pl", "SE": "se", "OY": "dk",
    "OH": "fi", "OK": "cz", "OM": "sk", "OO": "be", "OE": "at", "OD": "lb", "LN": "no", "LX": "lu",
    "LZ": "bg", "LY": "lt", "YL": "lv", "ES": "ee", "YR": "ro", "YU": "rs", "T9": "ba", "ZA": "al",
    "Z3": "mk", "TC": "tr", "TF": "is", "TS": "tn", "HA": "hu", "HB": "ch", "HL": "kr", "HZ": "sa",
    "HS": "th", "HP": "pa", "HK": "co", "HC": "ec", "HI": "do", "JA": "jp", "JY": "jo", "EI": "ie",
    "EJ": "ie", "EC": "es", "EP": "ir", "EK": "am", "EW": "by", "ER": "md", "ET": "et", "CS": "pt",
    "CN": "ma", "CC": "cl", "CP": "bo", "CU": "cu", "CX": "uy", "CF": "ca", "CG": "ca", "CI": "ca",
    "DQ": "fj", "RA": "ru", "RF": "ru", "RP": "ph", "PH": "nl", "PK": "id", "PR": "br", "PT": "br",
    "PP": "br", "PS": "br", "PU": "br", "UR": "ua", "UK": "uz", "UP": "kz", "UN": "kz", "VT": "in",
    "VH": "au", "VN": "vn", "XA": "mx", "XB": "mx", "XC": "mx", "XU": "kh", "XY": "mm", "YI": "iq",
    "YV": "ve", "YS": "sv", "TI": "cr", "TG": "gt", "ZK": "nz", "ZS": "za", "ZT": "za", "ZU": "za",
    "ZP": "py", "LV": "ar", "LQ": "ar", "LU": "ar", "OB": "pe", "BH": "hk", "BK": "hk", "BL": "hk",
}


def reg_country(reg):
    r = (reg or "").upper().replace("-", "")
    if len(r) < 2:
        return ""
    if r[0] == "N" and r[1].isdigit():
        return "us"
    if r[0] == "B" and r[1].isdigit():
        return "cn"
    for n in (3, 2):
        if r[:n] in REG_PREFIX:
            return REG_PREFIX[r[:n]]
    if r[0] in "GDFIM" and r[1].isalpha():
        return {"G": "gb", "D": "de", "F": "fr", "I": "it", "M": "gb"}[r[0]]
    return ""


img_cache, img_fail = {}, {}


def fetch_img(kind, key):
    """Logos and flags are fetched here (not in the browser) so the page can read their pixels."""
    ck = (kind, key)
    if ck in img_cache:
        return img_cache[ck]
    if time.time() - img_fail.get(ck, 0) < 300:
        return None
    if kind == "logo":
        url = f"https://raw.githubusercontent.com/sexym0nk3y/airline-logos/master/logos/{key}.png"
    else:
        url = f"https://raw.githubusercontent.com/lipis/flag-icons/main/flags/4x3/{key}.svg"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA["User-Agent"]})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = r.read()
        if kind == "flag":  # give the SVG a fixed size so canvas can scale it
            data = data.replace(b"<svg ", b'<svg width="640" height="480" ', 1)
        img_cache[ck] = data
        return data
    except Exception:
        img_fail[ck] = time.time()
        return None


LAND_URL = "https://raw.githubusercontent.com/johan/world.geo.json/master/countries.geo.json"
land_cache = {"data": None, "fail": 0}


def fetch_land():
    """Country outlines for the globe, fetched once, slimmed down to [[ring, ring...], ...] and cached."""
    if land_cache["data"]:
        return land_cache["data"]
    if time.time() - land_cache["fail"] < 300:
        return None
    try:
        req = urllib.request.Request(LAND_URL, headers={"User-Agent": UA["User-Agent"]})
        with urllib.request.urlopen(req, timeout=15) as r:
            gj = json.load(r)
        polys = []
        for ft in gj.get("features", []):
            g = ft.get("geometry") or {}
            parts = [g["coordinates"]] if g.get("type") == "Polygon" else g.get("coordinates", []) if g.get("type") == "MultiPolygon" else []
            for poly in parts:
                polys.append([[[round(x, 2), round(y, 2)] for x, y in ring] for ring in poly])
        land_cache["data"] = json.dumps({"polys": polys}, separators=(",", ":")).encode()
        return land_cache["data"]
    except Exception:
        land_cache["fail"] = time.time()
        return None


route_cache = {}  # callsign -> (timestamp, route dict or None, ttl seconds)


def http_json(url, data=None, timeout=8):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def haversine_nm(lat1, lon1, lat2, lon2):
    R = 3440.065  # earth radius in nautical miles
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def bearing(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def fetch_route(callsign):
    """adsbdb.com (free, no key): callsign -> origin/destination. None if the callsign is unknown."""
    url = f"https://api.adsbdb.com/v0/callsign/{urllib.parse.quote(callsign)}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA["User-Agent"]})
        with urllib.request.urlopen(req, timeout=6) as r:
            fr = json.load(r)["response"]["flightroute"]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    o, d = fr["origin"], fr["destination"]
    code = lambda a: a.get("iata_code") or a.get("icao_code") or "?"
    return {"route": f"{code(o)}-{code(d)}", "from_name": o.get("name", ""), "to_name": d.get("name", ""),
            "o": (o["latitude"], o["longitude"]), "d": (d["latitude"], d["longitude"]),
            "airline": (fr.get("airline") or {}).get("name", "")}


def lookup_routes(planes):
    """Attach route + flight progress to planes. Lookups are cached (15 min; 1 min after a network error)."""
    now = time.time()

    def stale(cs):
        t, _, ttl = route_cache.get(cs, (0, None, 0))
        return now - t > ttl

    todo = [cs for cs in dict.fromkeys(p["callsign"] for p in planes if p["callsign"]) if stale(cs)]

    def work(cs):
        try:
            route_cache[cs] = (time.time(), fetch_route(cs), 900)
        except Exception:
            route_cache[cs] = (time.time(), None, 60)

    if todo:
        with ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(work, todo))

    for p in planes:
        r = route_cache.get(p["callsign"], (0, None, 0))[1]
        if not r or r["o"] == r["d"]:
            continue
        done = haversine_nm(r["o"][0], r["o"][1], p["lat"], p["lon"])
        togo = haversine_nm(p["lat"], p["lon"], r["d"][0], r["d"][1])
        # callsigns get reused for the return leg: if the plane is mid-flight and clearly heading
        # away from this destination, the route is probably for the other direction
        if p["heading"] is not None and not p["ground"] and done > 40 and togo > 40:
            diff = abs((bearing(p["lat"], p["lon"], r["d"][0], r["d"][1]) - p["heading"] + 180) % 360 - 180)
            if diff > 100:
                continue
        p["route"], p["from_name"], p["to_name"] = r["route"], r["from_name"], r["to_name"]
        p["o"], p["d"] = list(r["o"]), list(r["d"])  # lat/lon pairs, used to draw the arc on the globe
        if not p["airline"]:
            p["airline"] = r["airline"]
        if done + togo > 0:
            p["progress"] = max(0, min(100, round(100 * done / (done + togo))))
            p["togo_nm"] = round(togo)


def get_flights(lat, lon, radius, airline=""):
    data = http_json(f"{API}/v2/point/{lat}/{lon}/{radius}")
    out = []
    for a in data.get("ac", []):
        if a.get("lat") is None or a.get("lon") is None:
            continue
        cs = (a.get("flight") or "").strip()
        code = cs[:3].upper() if len(cs) > 3 and cs[:3].isalpha() else ""
        alt = a.get("alt_baro")
        out.append({
            "callsign": cs, "code": code, "airline": AIRLINES.get(code, ""),
            "type": a.get("t") or "", "reg": a.get("r") or "", "cc": reg_country(a.get("r")),
            "alt": 0 if alt == "ground" else alt, "ground": alt == "ground",
            "speed": a.get("gs"), "heading": a.get("track"),
            "lat": a["lat"], "lon": a["lon"],
            "dist": round(haversine_nm(lat, lon, a["lat"], a["lon"]), 1),
            "bearing": round(bearing(lat, lon, a["lat"], a["lon"])),
            "route": "", "from_name": "", "to_name": "", "progress": None, "togo_nm": None,
            "o": None, "d": None,
        })
    out.sort(key=lambda p: p["dist"])
    out = out[:100]
    # routes for the nearest few overall, plus the nearest few of the airline being tracked
    want = out[:8] + ([p for p in out if p["code"] == airline][:5] if airline else [])
    lookup_routes([p for p in want if p["callsign"]])
    return out


# ---------- hosting protection: share upstream lookups between visitors, and rate-limit each visitor ----------
flight_cache = {}  # (lat, lon, radius, airline) -> (timestamp, planes)
rate_hits, rate_lock = {}, threading.Lock()


def get_flights_cached(lat, lon, radius, airline=""):
    """Visitors looking at the same area within a few seconds share one upstream request."""
    key = (round(lat, 2), round(lon, 2), round(radius), airline)
    now = time.time()
    hit = flight_cache.get(key)
    if hit and now - hit[0] < 5:
        return hit[1]
    data = get_flights(*key)
    flight_cache[key] = (now, data)
    if len(flight_cache) > 500:
        for k in sorted(flight_cache, key=lambda k: flight_cache[k][0])[:250]:
            flight_cache.pop(k, None)
    return data


def rate_ok(ip, limit=90, window=60):
    """At most `limit` flight requests per `window` seconds per visitor (the page polls every 6s = 10/min)."""
    now = time.time()
    with rate_lock:
        hits = [t for t in rate_hits.get(ip, []) if now - t < window]
        ok = len(hits) < limit
        if ok:
            hits.append(now)
        rate_hits[ip] = hits
        if len(rate_hits) > 5000:
            for k in [k for k, v in rate_hits.items() if not v or now - v[-1] > window]:
                rate_hits.pop(k, None)
    return ok


PAGE = r"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Flights">
<meta name="theme-color" content="#0b0d10">
<title>Flight Tracker</title>
<style>
  :root { --bg:#0b0d10; --panel:#14181d; --text:#e8eef5; --dim:#7d8896; --accent:#4aa8ff; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--text); font-family:system-ui,sans-serif; }
  header { display:flex; gap:8px; flex-wrap:wrap; align-items:center; padding:12px 16px; background:var(--panel); }
  header input, header select { background:#0b0d10; color:var(--text); border:1px solid #2a323c; border-radius:6px; padding:6px; }
  header input { width:80px; }
  header button { background:var(--accent); border:0; border-radius:6px; padding:7px 12px; font-weight:600; cursor:pointer; }
  #status { color:var(--dim); font-size:13px; margin-left:auto; }
  main { max-width:900px; margin:0 auto; padding:16px; display:grid; gap:16px; }
  #led { width:100%; aspect-ratio:2/1; display:block; background:#050607; border:10px solid #23272d;
         border-radius:6px; box-shadow:0 8px 30px rgba(0,0,0,.6); }
  .row { display:grid; grid-template-columns:1fr 260px; gap:16px; }
  @media (max-width:700px){ .row{grid-template-columns:1fr;} }
  table { width:100%; border-collapse:collapse; font-size:14px; }
  th,td { text-align:left; padding:6px 8px; border-bottom:1px solid #222a33; }
  th { color:var(--dim); font-weight:500; }
  tbody tr { cursor:pointer; } tbody tr:hover { background:#161d26; }
  tr.sel { background:#1b2430 !important; }
  #radar { width:100%; background:var(--panel); border-radius:10px; aspect-ratio:1; }
  .hint { color:var(--dim); font-size:12px; }
  body.kiosk { overflow:hidden; cursor:none; -webkit-user-select:none; user-select:none; }
  body.kiosk header, body.kiosk .hint, body.kiosk .row { display:none; }
  body.kiosk main { max-width:none; height:100vh; height:100dvh; padding:max(10px,env(safe-area-inset-top)) max(10px,env(safe-area-inset-right))
                    max(10px,env(safe-area-inset-bottom)) max(10px,env(safe-area-inset-left)); gap:12px;
                    grid-template-columns:1fr 1fr; align-content:center; align-items:center; }
  @media (orientation:portrait) { body.kiosk main { grid-template-columns:1fr; } }
  body.kiosk #led { border-width:6px; }
  #kexit { display:none; position:fixed; top:max(8px,env(safe-area-inset-top)); right:max(8px,env(safe-area-inset-right)); z-index:9;
           width:38px; height:38px; border-radius:50%; border:1px solid #2a323c; background:rgba(20,24,29,.7);
           color:#e8eef5; font-size:18px; opacity:.25; cursor:pointer; }
  body.kiosk #kexit { display:block; }
  #gwrap { position:relative; }
  #globe { width:100%; aspect-ratio:900/560; display:block; background:#07090c; border-radius:10px;
           cursor:grab; touch-action:none; }
  #globe:active { cursor:grabbing; }
  .gbtn { position:absolute; right:10px; top:10px; display:flex; flex-direction:column; gap:6px; }
  .gbtn button { width:32px; height:32px; background:rgba(20,24,29,.85); color:var(--text); font-size:18px;
                 border:1px solid #2a323c; border-radius:6px; cursor:pointer; line-height:1; }
  .gbtn button:hover { background:#1b2430; }
</style></head>
<body>
<header>
  <label>Track <select id="air"></select></label>
  <label>Lat <input id="lat"></label><label>Lon <input id="lon"></label>
  <label>Radius nm <input id="rad" style="width:60px"></label>
  <button id="go">Update</button><button id="me">Use my location</button><button id="kiosk">Display mode</button>
  <span id="status">loading…</span>
</header>
<button id="kexit" title="Exit display mode">&times;</button>
<main>
  <canvas id="led" width="1024" height="512"></canvas>
  <div class="hint">Pick an airline above to track it, or click any row to lock onto that flight. Nearest plane is shown by default.</div>
  <div class="row">
    <table><thead><tr><th>Flight</th><th>Airline</th><th>Type</th><th>Route</th><th>Alt ft</th><th>Dist nm</th></tr></thead>
    <tbody id="list"></tbody></table>
    <canvas id="radar" width="500" height="500"></canvas>
  </div>
  <div id="gwrap">
    <canvas id="globe" width="900" height="560"></canvas>
    <div class="gbtn"><button id="gin" title="Zoom in">+</button><button id="gout" title="Zoom out">&minus;</button>
      <button id="gfit" title="Fit selected flight / reset view">&#8982;</button></div>
  </div>
  <div class="hint">Globe: drag to rotate, scroll or +/&minus; to zoom, &#8982; refits the selected flight's route. Green = flown, dashed amber = still to go.</div>
</main>
<script>
const $ = id => document.getElementById(id);
const AIRLINES = __AIRLINES__;
const cfg = { lat: __LAT__, lon: __LON__, rad: __RAD__, air: "" };
Object.assign(cfg, JSON.parse(localStorage.getItem("ft") || "{}"));
let flights = [], lock = null;

// ---------- airline picker ----------
const sel = $("air");
const AIR_NAMES = { ...AIRLINES };   // starts with my built-in list, then learns every airline it sees
sel.onchange = () => { cfg.air = sel.value; lock = null; G.manual = false; save(); refresh(); };
function labelAirlines() {
  for (const p of flights) {
    if (p.code && (!AIR_NAMES[p.code] || (AIR_NAMES[p.code] === p.code && p.airline))) AIR_NAMES[p.code] = p.airline || p.code;
  }
  if (cfg.air && !AIR_NAMES[cfg.air]) AIR_NAMES[cfg.air] = cfg.air;
  const codes = Object.keys(AIR_NAMES).sort((a, b) => AIR_NAMES[a].localeCompare(AIR_NAMES[b]));
  const key = codes.map(c => c + AIR_NAMES[c]).join("|");
  if (sel.dataset.key !== key) {   // rebuild only when a new airline appears
    sel.innerHTML = `<option value="">Nearest plane (any)</option>` +
      codes.map(c => `<option value="${c}">${AIR_NAMES[c]}</option>`).join("");
    sel.value = cfg.air; sel.dataset.key = key;
  }
  const present = new Set(flights.map(p => p.code));
  for (const o of sel.options) if (o.value) o.textContent = (present.has(o.value) ? "• " : "") + AIR_NAMES[o.value];
}
labelAirlines();

function sync() { $("lat").value = cfg.lat; $("lon").value = cfg.lon; $("rad").value = cfg.rad; }
function save() { localStorage.setItem("ft", JSON.stringify(cfg)); }
sync();
$("go").onclick = () => { G.manual = false; cfg.lat = +$("lat").value; cfg.lon = +$("lon").value; cfg.rad = +$("rad").value; save(); refresh(); };
$("me").onclick = () => navigator.geolocation.getCurrentPosition(p => {
  G.manual = false; cfg.lat = +p.coords.latitude.toFixed(4); cfg.lon = +p.coords.longitude.toFixed(4); sync(); save(); refresh();
}, () => alert("Couldn't get your location"));

// ---------- 5x7 pixel font (rows are 5-bit hex) ----------
const FONT = {};
`A 0E 11 11 1F 11 11 11
B 1E 11 11 1E 11 11 1E
C 0E 11 10 10 10 11 0E
D 1E 11 11 11 11 11 1E
E 1F 10 10 1E 10 10 1F
F 1F 10 10 1E 10 10 10
G 0E 11 10 17 11 11 0F
H 11 11 11 1F 11 11 11
I 0E 04 04 04 04 04 0E
J 07 02 02 02 02 12 0C
K 11 12 14 18 14 12 11
L 10 10 10 10 10 10 1F
M 11 1B 15 15 11 11 11
N 11 19 15 13 11 11 11
O 0E 11 11 11 11 11 0E
P 1E 11 11 1E 10 10 10
Q 0E 11 11 11 15 12 0D
R 1E 11 11 1E 14 12 11
S 0F 10 10 0E 01 01 1E
T 1F 04 04 04 04 04 04
U 11 11 11 11 11 11 0E
V 11 11 11 11 11 0A 04
W 11 11 11 15 15 1B 11
X 11 11 0A 04 0A 11 11
Y 11 11 0A 04 04 04 04
Z 1F 01 02 04 08 10 1F
0 0E 11 13 15 19 11 0E
1 04 0C 04 04 04 04 0E
2 0E 11 01 02 04 08 1F
3 1F 02 04 02 01 11 0E
4 02 06 0A 12 1F 02 02
5 1F 10 1E 01 01 11 0E
6 06 08 10 1E 11 11 0E
7 1F 01 02 04 08 08 08
8 0E 11 11 0E 11 11 0E
9 0E 11 11 0F 01 02 0C
- 00 00 00 1F 00 00 00
. 00 00 00 00 00 0C 0C
/ 01 01 02 04 08 10 10
% 19 19 02 04 08 13 13`.split("\n").forEach(l => {
  const t = l.trim().split(/\s+/); FONT[t[0]] = t.slice(1).map(h => parseInt(h, 16));
});

// ---------- LED panel: 128 x 64 dots ----------
const W = 128, H = 64;
let grid;
const px = (x, y, c) => { if (x >= 0 && x < W && y >= 0 && y < H) grid[y * W + x] = c; };
function text(s, x, y, c, max = 99) {
  s = String(s ?? "").toUpperCase().slice(0, max);
  for (const ch of s) {
    const g = FONT[ch];
    if (g) for (let r = 0; r < 7; r++) for (let k = 0; k < 5; k++) if ((g[r] >> (4 - k)) & 1) px(x + k, y + r, c);
    x += 6;
  }
}
const rect = (x, y, w, h, c) => { for (let j = 0; j < h; j++) for (let i = 0; i < w; i++) px(x + i, y + j, c); };
const LOGO = { AAL:"#b61f2d", BAW:"#1d4e9e", EZY:"#ff6a00", RYR:"#1c4bb5", VIR:"#d0101a", UAE:"#d71921",
  ETD:"#b8892c", QTR:"#7a1448", UAL:"#1e5bc6", DAL:"#c8102e", THY:"#c70a0c", BBC:"#0a8a5a", UBG:"#1a7f3c" };
const short = n => String(n || "").replace(/\(.*?\)/g, "").replace(/international/ig, "Intl")
  .replace(/airport|airfield/ig, "").replace(/\s+/g, " ").trim();

// load an image once (null if it fails, so we can fall back)
const imgCache = {};
function loadImg(url) {
  return imgCache[url] ||= new Promise(res => {
    const i = new Image(); i.onload = () => res(i); i.onerror = () => res(null); i.src = url;
  });
}
// bounding box of the visible (non-transparent, non-white) part of a logo, so padding doesn't waste dots
const trimCache = new WeakMap();
function trimBox(img) {
  if (trimCache.has(img)) return trimCache.get(img);
  let iw = img.naturalWidth || img.width, ih = img.naturalHeight || img.height;
  const k = Math.min(1, 160 / Math.max(iw, ih)), aw = Math.max(1, Math.round(iw * k)), ah = Math.max(1, Math.round(ih * k));
  const ac = document.createElement("canvas"); ac.width = aw; ac.height = ah;
  const ax = ac.getContext("2d", { willReadFrequently: true }); ax.drawImage(img, 0, 0, aw, ah);
  const a = ax.getImageData(0, 0, aw, ah).data;
  let x0 = aw, y0 = ah, x1 = -1, y1 = -1;
  for (let i = 0; i < aw * ah; i++) {
    const r = a[i*4], g = a[i*4+1], b = a[i*4+2], al = a[i*4+3];
    if (al > 40 && !(r > 240 && g > 240 && b > 240)) {
      const X = i % aw, Y = (i / aw) | 0;
      if (X < x0) x0 = X; if (X > x1) x1 = X; if (Y < y0) y0 = Y; if (Y > y1) y1 = Y;
    }
  }
  const box = (x1 >= x0 && y1 >= y0)
    ? { sx: x0 / k, sy: y0 / k, iw: (x1 - x0 + 1) / k, ih: (y1 - y0 + 1) / k }
    : { sx: 0, sy: 0, iw, ih };
  trimCache.set(img, box);
  return box;
}
// shrink an image to w x h and return the lit dots (logos get dark parts lifted so they show on black)
function sample(img, w, h, contain) {
  const oc = document.createElement("canvas"); oc.width = w; oc.height = h;
  const x = oc.getContext("2d", { willReadFrequently: true });
  x.imageSmoothingQuality = "high";
  let sx = 0, sy = 0, iw = img.naturalWidth || img.width, ih = img.naturalHeight || img.height;
  if (contain) ({ sx, sy, iw, ih } = trimBox(img));
  const s = contain ? Math.min(w / iw, h / ih) : 0;
  const dw = contain ? iw * s : w, dh = contain ? ih * s : h;
  x.drawImage(img, sx, sy, iw, ih, (w - dw) / 2, (h - dh) / 2, dw, dh);
  const d = x.getImageData(0, 0, w, h).data, out = [];
  for (let i = 0; i < w * h; i++) {
    let r = d[i*4], g = d[i*4+1], b = d[i*4+2];
    if (d[i*4+3] < 110) continue;
    if (contain) {
      const l = 0.3 * r + 0.59 * g + 0.11 * b;
      if (l < 90) { const k = (90 - l) / 90; r += (170 - r) * k; g += (175 - g) * k; b += (190 - b) * k; }
    }
    out.push({ x: i % w, y: Math.floor(i / w), c: `rgb(${r | 0},${g | 0},${b | 0})` });
  }
  return out;
}

function drawPlane(p, note, imgs = {}) {
  grid = new Array(W * H).fill(null);
  const WHITE = "#f2f6ff", SOFT = "#c9d3e6", AMBER = "#ffc94a", GREEN = "#2fd27a";
  if (note) { note.forEach((l, i) => text(l, 4, 14 + i * 12, i ? SOFT : WHITE)); return; }
  // real airline logo. Square-ish logos sit top-left with the text beside them; wide wordmarks
  // (easyJet, US-Bangla...) get a bigger strip across the top with the route next to it.
  const box = imgs.logo ? trimBox(imgs.logo) : null;
  const wide = !!box && box.iw / box.ih >= 2.2;
  let logo = !imgs.logo ? null : wide ? sample(imgs.logo, 60, 15, true) : sample(imgs.logo, 26, 26, true);
  if (logo) {  // only keep logos that stay readable as dots: tall enough, and bold rather than fine detail
    const xs = logo.map(d => d.x), ys = logo.map(d => d.y);
    const bw = Math.max(...xs) - Math.min(...xs) + 1, bh = Math.max(...ys) - Math.min(...ys) + 1;
    if (!logo.length || (wide ? logo.length / (bw * bh) < 0.45 : bh < 9)) logo = null;
  }
  let tx = 30, ty = 19;  // where the "type flag callsign" line starts
  if (wide && logo) {
    logo.forEach(d => px(1 + d.x, 1 + d.y, d.c));
    text(p.route || "ROUTE N/A", 66, 5, SOFT, 9);
    tx = 2; ty = 18;
  } else {
    if (logo) logo.forEach(d => px(1 + d.x, d.y, d.c));
    else { rect(1, 2, 24, 22, LOGO[p.code] || "#3a7bd5"); text(p.code || "---", 4, 9, "#ffffff", 3); }
    text(p.airline || p.callsign || "UNKNOWN", 30, 1, WHITE, 16);
    text(p.route || "ROUTE N/A", 30, 10, SOFT, 16);
  }
  const type = (p.type || "----").slice(0, 4);
  text(type, tx, ty, SOFT, 4);
  let cx = tx + type.length * 6 + 6;
  if (imgs.flag) { sample(imgs.flag, 10, 7, false).forEach(d => px(cx - 5 + d.x, ty + d.y, d.c)); cx += 9; }
  text(p.callsign, cx, ty, SOFT, Math.floor((W - cx) / 6));
  // airports
  text(short(p.from_name), 2, 29, WHITE, 21);
  text(short(p.to_name), 2, 38, WHITE, 21);
  // status line
  const alt = p.ground ? "GROUND" : p.alt == null ? "" :
    p.alt >= 10000 ? "FL" + String(Math.round(p.alt / 100)).padStart(3, "0") : p.alt + "FT";
  const left = `${alt} ${p.speed ? Math.round(p.speed) + "KT" : ""}`.trim();
  const right = p.progress != null ? p.progress + "%" : (p.route ? "" : "NO ROUTE");
  const rightX = W - 2 - right.length * 6 + 1;
  // left text is clipped so it can never run into the right-hand label
  text(left, 2, 47, AMBER, Math.floor((rightX - 2 - 4) / 6));
  text(right, rightX, 47, AMBER, 8);
  // progress bar with plane marker
  rect(2, 57, 124, 4, "#2a3038");
  if (p.progress != null) {
    const fx = Math.round(2 + 124 * p.progress / 100);
    rect(2, 57, fx - 2, 4, GREEN);
    rect(Math.max(2, fx - 1), 55, 3, 8, "#ffffff");
  }
}

function paint() {
  const c = $("led"), g = c.getContext("2d"), cell = c.width / W;
  g.fillStyle = "#050607"; g.fillRect(0, 0, c.width, c.height);
  for (let i = 0; i < W * H; i++) {
    const col = grid[i], x = (i % W + 0.5) * cell, y = (Math.floor(i / W) + 0.5) * cell;
    g.shadowBlur = col ? 7 : 0; g.shadowColor = col || "transparent";
    g.fillStyle = col || "#15181d";
    g.beginPath(); g.arc(x, y, cell * 0.36, 0, 7); g.fill();
  }
}

// ---------- which plane to show ----------
function pick() {
  if (lock) { const l = flights.find(p => p.callsign === lock); if (l) return l; }
  const pool = cfg.air ? flights.filter(p => p.code === cfg.air) : flights;
  return pool[0] || null;
}

let renderId = 0;
async function render() {
  const id = ++renderId;
  labelAirlines();
  const p = pick();
  if (p) {
    const [logo, flag] = await Promise.all([
      p.code ? loadImg(`/img/logo/${p.code}.png`) : null,
      p.cc ? loadImg(`/img/flag/${p.cc}.svg`) : null]);
    if (id !== renderId) return;  // a newer render started while images loaded
    drawPlane(p, null, { logo, flag });
  }
  else if (cfg.air) drawPlane(null, ["NO " + (AIR_NAMES[cfg.air] || cfg.air).toUpperCase(), "IN RANGE", "TRY BIGGER RADIUS"]);
  else drawPlane(null, ["NO AIRCRAFT", "IN RANGE"]);
  paint();
  const esc = s => String(s ?? "").replace(/[&<>]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
  $("list").innerHTML = flights.slice(0, 15).map(f =>
    `<tr data-cs="${esc(f.callsign)}" class="${f === p ? "sel" : ""}"><td>${esc(f.callsign || f.reg || "?")}</td><td>${esc(f.airline)}</td>` +
    `<td>${esc(f.type)}</td><td>${esc(f.route)}</td><td>${f.ground ? "gnd" : (f.alt ?? "")}</td><td>${f.dist}</td></tr>`).join("");
  document.querySelectorAll("#list tr").forEach(tr => tr.onclick = () => { lock = tr.dataset.cs || null; G.manual = false; render(); });
  radar(p);
  globeUpdate(p);
}

function radar(sel) {
  const c = $("radar"), g = c.getContext("2d"), S = c.width, R = S / 2 - 10;
  g.clearRect(0, 0, S, S); g.strokeStyle = "#2a323c"; g.fillStyle = "#7d8896"; g.font = "16px sans-serif";
  for (const f of [0.33, 0.66, 1]) { g.beginPath(); g.arc(S/2, S/2, R*f, 0, 7); g.stroke(); }
  g.fillText("N", S/2 - 5, 18);
  flights.forEach(p => {
    const r = Math.min(p.dist / cfg.rad, 1) * R, a = p.bearing * Math.PI / 180;
    const x = S/2 + r * Math.sin(a), y = S/2 - r * Math.cos(a), hi = p === sel;
    g.fillStyle = hi ? "#ffc94a" : "#4aa8ff"; g.beginPath(); g.arc(x, y, hi ? 7 : 4, 0, 7); g.fill();
    if (hi) { g.fillStyle = "#e8eef5"; g.fillText(p.callsign, x + 9, y + 4); }
  });
  g.fillStyle = "#fff"; g.beginPath(); g.arc(S/2, S/2, 4, 0, 7); g.fill();
}

// ---------- display mode (for a wall/stand iPad): big LED + globe, no controls, screen stays awake ----------
let wake = null;
async function keepAwake() {
  try { if ("wakeLock" in navigator && document.body.classList.contains("kiosk")) wake = await navigator.wakeLock.request("screen"); } catch (e) {}
}
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") keepAwake(); });
function setKiosk(on) {
  document.body.classList.toggle("kiosk", on);
  if (on) {
    history.replaceState(null, "", "#display"); keepAwake();
    const el = document.documentElement, fs = el.requestFullscreen || el.webkitRequestFullscreen;
    try { if (fs && !document.fullscreenElement) Promise.resolve(fs.call(el)).catch(() => {}); } catch (e) {}
  } else {
    history.replaceState(null, "", location.pathname + location.search);
    try { if (wake) wake.release(); wake = null; } catch (e) {}
    try { if (document.fullscreenElement) document.exitFullscreen(); } catch (e) {}
  }
}
$("kiosk").onclick = () => setKiosk(true);
$("kexit").onclick = () => setKiosk(false);
if (location.hash === "#display") setKiosk(true);

// ---------- globe (orthographic projection, drawn on a 2D canvas) ----------
const GW = 900, GH = 560, GR = GH / 2 - 14, D2R = Math.PI / 180, MW = 1440, MH = 720;
const K_MIN = 0.9, K_MAX = 300;
const G = { lat: cfg.lat, lon: cfg.lon, k: 2, t: null, key: "", sel: null, dirty: true, manual: false,
            mask: null, rings: null, landFail: false };

// land: the server sends country polygons; they are painted once onto a 0.25-degree mask
// (for the dotted continents) and kept as rings (for the outlines when you zoom in)
fetch("/api/land").then(r => r.ok ? r.json() : Promise.reject()).then(buildLand)
  .catch(() => { G.landFail = true; G.dirty = true; });
function buildLand(data) {
  const oc = document.createElement("canvas"); oc.width = MW; oc.height = MH;
  const x = oc.getContext("2d", { willReadFrequently: true });
  x.fillStyle = "#000"; G.rings = [];
  for (const poly of data.polys) {
    x.beginPath();
    for (const ring of poly) {
      G.rings.push(ring.map(([lo, la]) => [la, lo]));
      const un = []; let sh = 0, prev = ring[0][0];   // keep rings that cross the date line in one piece
      for (const [lo, la] of ring) { if (lo - prev > 180) sh -= 360; else if (lo - prev < -180) sh += 360; prev = lo; un.push([lo + sh, la]); }
      for (const o of [-360, 0, 360]) {
        un.forEach(([lo, la], i) => { const X = (lo + o + 180) * 4, Y = (90 - la) * 4; i ? x.lineTo(X, Y) : x.moveTo(X, Y); });
        x.closePath();
      }
    }
    x.fill("evenodd");
  }
  const d = x.getImageData(0, 0, MW, MH).data;
  G.mask = new Uint8Array(MW * MH);
  for (let i = 0; i < MW * MH; i++) G.mask[i] = d[i * 4 + 3] > 100 ? 1 : 0;
  G.dirty = true;
}

// --- sphere maths ---
function proj() {
  const p0 = G.lat * D2R, l0 = G.lon * D2R, s0 = Math.sin(p0), c0 = Math.cos(p0), S = GR * G.k;
  return (la, lo) => {   // v > 0 means the point is on the visible side
    const p = la * D2R, dl = lo * D2R - l0, cp = Math.cos(p), sp = Math.sin(p), cd = Math.cos(dl);
    return { x: GW / 2 + S * cp * Math.sin(dl), y: GH / 2 - S * (c0 * sp - s0 * cp * cd), v: s0 * sp + c0 * cp * cd };
  };
}
const vec = ([la, lo]) => [Math.cos(la * D2R) * Math.cos(lo * D2R), Math.cos(la * D2R) * Math.sin(lo * D2R), Math.sin(la * D2R)];
const unvec = v => [Math.asin(Math.max(-1, Math.min(1, v[2] / Math.hypot(...v)))) / D2R, Math.atan2(v[1], v[0]) / D2R];
function angDist(a, b) { const A = vec(a), B = vec(b); return Math.acos(Math.max(-1, Math.min(1, A[0]*B[0] + A[1]*B[1] + A[2]*B[2]))); }
function midpoint(a, b) { const A = vec(a), B = vec(b), m = [A[0]+B[0], A[1]+B[1], A[2]+B[2]]; return Math.hypot(...m) < 1e-6 ? a : unvec(m); }
function arc(a, b) {   // great-circle path from a to b
  const A = vec(a), B = vec(b), om = angDist(a, b), n = Math.max(8, Math.min(160, Math.ceil(om / D2R / 1.5))), out = [];
  if (om < 1e-6 || om > Math.PI - 1e-3) return [a, b];
  for (let i = 0; i <= n; i++) {
    const t = i / n, w1 = Math.sin((1 - t) * om) / Math.sin(om), w2 = Math.sin(t * om) / Math.sin(om);
    out.push(unvec([w1*A[0] + w2*B[0], w1*A[1] + w2*B[1], w1*A[2] + w2*B[2]]));
  }
  return out;
}
function dest(lat, lon, brg, deg) {   // point `deg` degrees away along a bearing
  const p1 = lat * D2R, l1 = lon * D2R, b = brg * D2R, d = deg * D2R;
  const p2 = Math.asin(Math.sin(p1) * Math.cos(d) + Math.cos(p1) * Math.sin(d) * Math.cos(b));
  const l2 = l1 + Math.atan2(Math.sin(b) * Math.sin(d) * Math.cos(p1), Math.cos(d) - Math.sin(p1) * Math.sin(p2));
  return [p2 / D2R, l2 / D2R];
}
function trace(g, pts, P) {   // add a polyline to the current path, skipping the far side of the globe
  let pen = false;
  for (const [la, lo] of pts) {
    const q = P(la, lo);
    if (q.v > 0) { pen ? g.lineTo(q.x, q.y) : g.moveTo(q.x, q.y); pen = true; } else pen = false;
  }
}
function label(g, s, x, y, col = "#e8eef5") {
  g.font = "bold 13px system-ui, sans-serif"; g.lineWidth = 3; g.strokeStyle = "rgba(5,8,12,.9)";
  g.strokeText(s, x, y); g.fillStyle = col; g.fillText(s, x, y);
}

// --- drawing ---
function globePlane(g, P, f, hi) {
  const q = P(f.lat, f.lon); if (q.v <= 0) return null;
  const s = hi ? 8 : 5;
  g.save(); g.fillStyle = hi ? "#ffc94a" : "#4aa8ff";
  if (hi) { g.shadowColor = "#ffc94a"; g.shadowBlur = 14; }
  if ((G.k > 5 || hi) && f.heading != null && !f.ground) {   // little arrow pointing along the heading
    const q2 = P(...dest(f.lat, f.lon, f.heading, 0.2));
    let ux = q2.x - q.x, uy = q2.y - q.y; const n = Math.hypot(ux, uy) || 1; ux /= n; uy /= n;
    g.beginPath(); g.moveTo(q.x + ux * s, q.y + uy * s);
    g.lineTo(q.x - ux * s * .7 - uy * s * .55, q.y - uy * s * .7 + ux * s * .55);
    g.lineTo(q.x - ux * s * .7 + uy * s * .55, q.y - uy * s * .7 - ux * s * .55);
    g.closePath(); g.fill();
  } else { g.beginPath(); g.arc(q.x, q.y, s * 0.5, 0, 7); g.fill(); }
  g.restore();
  return q;
}

function drawGlobe() {
  const c = $("globe"), g = c.getContext("2d"), S = GR * G.k, P = proj(), p = G.sel;
  g.clearRect(0, 0, GW, GH); g.lineJoin = "round"; g.lineCap = "round";

  // ocean + glowing rim
  g.fillStyle = "#0b141d";
  if (S > 6000) g.fillRect(0, 0, GW, GH);
  else {
    g.beginPath(); g.arc(GW / 2, GH / 2, S, 0, 7);
    g.save(); g.shadowColor = "#4aa8ff"; g.shadowBlur = 24; g.fill(); g.restore();
    g.strokeStyle = "#2f6aa3"; g.lineWidth = 1.5; g.stroke();
  }
  // graticule
  if (G.k < 8) {
    g.strokeStyle = "rgba(120,160,200,.13)"; g.lineWidth = 1; g.beginPath();
    for (let la = -75; la <= 75; la += 15) trace(g, Array.from({ length: 121 }, (_, i) => [la, -180 + i * 3]), P);
    for (let lo = -180; lo < 180; lo += 15) trace(g, Array.from({ length: 61 }, (_, i) => [-90 + i * 3, lo]), P);
    g.stroke();
  }
  // land as LED-style dots
  if (G.mask && G.k < 14) {
    const step = Math.max(0.25, 7 / (S * D2R)), spx = step * S * D2R, r = Math.min(5, Math.max(0.8, spx * 0.3));
    const ext = Math.min(90, Math.asin(Math.min(1, Math.hypot(GW, GH) / 2 / S)) / D2R + step);
    const p0 = G.lat * D2R, l0 = G.lon * D2R, s0 = Math.sin(p0), c0 = Math.cos(p0);
    const near = new Path2D(), far = new Path2D();
    const la0 = Math.max(-90, Math.floor((G.lat - ext) / step) * step), la1 = Math.min(90, G.lat + ext);
    for (let la = la0; la <= la1; la += step) {
      const cp = Math.cos(la * D2R), sp = Math.sin(la * D2R), ls = step / Math.max(cp, 0.05);
      const lext = (Math.abs(G.lat) + ext >= 89 || cp < 0.02) ? 180 : Math.min(180, ext / cp);
      const my = Math.min(MH - 1, Math.max(0, Math.floor((90 - la) * 4))) * MW;
      for (let lo = Math.floor((G.lon - lext) / ls) * ls; lo <= G.lon + lext; lo += ls) {
        const dl = lo * D2R - l0, cd = Math.cos(dl), vis = s0 * sp + c0 * cp * cd;
        if (vis <= 0) continue;
        const lw = ((lo + 180) % 360 + 360) % 360;
        if (!G.mask[my + Math.min(MW - 1, Math.floor(lw * 4))]) continue;
        const sx = GW / 2 + S * cp * Math.sin(dl), sy = GH / 2 - S * (c0 * sp - s0 * cp * cd);
        if (sx < -10 || sx > GW + 10 || sy < -10 || sy > GH + 10) continue;
        const path = vis > 0.25 ? near : far;
        path.moveTo(sx + r, sy); path.arc(sx, sy, r, 0, 7);
      }
    }
    g.fillStyle = "rgba(70,125,175,.45)"; g.fill(far);
    g.fillStyle = "rgba(80,150,205,.9)"; g.fill(near);
  }
  // country outlines once you zoom in a bit
  if (G.rings && G.k >= 2.5) {
    g.strokeStyle = G.k < 6 ? "rgba(110,160,210,.45)" : "rgba(130,180,230,.75)"; g.lineWidth = 1; g.beginPath();
    for (const r of G.rings) trace(g, r, P);
    g.stroke();
  }
  // search radius around home
  g.setLineDash([4, 4]); g.strokeStyle = "rgba(255,255,255,.3)"; g.lineWidth = 1; g.beginPath();
  trace(g, Array.from({ length: 73 }, (_, i) => dest(cfg.lat, cfg.lon, i * 5, cfg.rad / 60)), P);
  g.stroke(); g.setLineDash([]);

  // route of the selected flight: flown part solid green, remaining part dashed amber
  if (p && p.o && p.d) {
    const here = [p.lat, p.lon], codes = (p.route || "").split("-");
    g.lineWidth = 2.5;
    g.strokeStyle = "#2fd27a"; g.beginPath(); trace(g, arc(p.o, here), P); g.stroke();
    g.strokeStyle = "#ffc94a"; g.setLineDash([7, 6]); g.beginPath(); trace(g, arc(here, p.d), P); g.stroke(); g.setLineDash([]);
    [[p.o, codes[0], "#2fd27a"], [p.d, codes[1], "#ffc94a"]].forEach(([pt, code, col]) => {
      const q = P(pt[0], pt[1]); if (q.v <= 0) return;
      g.fillStyle = "#0b141d"; g.strokeStyle = col; g.lineWidth = 2;
      g.beginPath(); g.arc(q.x, q.y, 5, 0, 7); g.fill(); g.stroke();
      if (code) label(g, code, q.x + 9, q.y + 4, col);
    });
  }
  // planes
  for (const f of flights) if (f !== p) globePlane(g, P, f, false);
  // home
  const h = P(cfg.lat, cfg.lon);
  if (h.v > 0) {
    g.strokeStyle = "#fff"; g.lineWidth = 1.5; g.beginPath(); g.arc(h.x, h.y, 7, 0, 7); g.stroke();
    g.fillStyle = "#fff"; g.beginPath(); g.arc(h.x, h.y, 2.5, 0, 7); g.fill();
    if (G.k > 1.5) label(g, "YOU", h.x + 11, h.y - 8, "#c9d3e6");
  }
  // selected plane on top
  if (p) { const q = globePlane(g, P, p, true); if (q) label(g, p.callsign || p.reg || "", q.x + 12, q.y - 8, "#ffc94a"); }

  // overlay text
  if (p) {
    label(g, [p.callsign, p.route].filter(Boolean).join("  "), 14, 24);
    if (p.togo_nm != null) label(g, `${p.togo_nm} nm to go`, 14, 42, "#c9d3e6");
  }
  if (G.landFail) label(g, "map data unavailable", 14, GH - 14, "#7d8896");
  else if (!G.mask) label(g, "loading map…", 14, GH - 14, "#7d8896");
}

// --- camera ---
function fitTarget() {
  const p = G.sel;
  if (p && p.o && p.d) {   // frame the whole route
    const m = midpoint(p.o, p.d), th = angDist(p.o, p.d);
    const k = 0.4 * GH / (GR * Math.max(0.02, Math.sin(Math.min(th, Math.PI) / 2)));
    G.t = { lat: m[0], lon: m[1], k: Math.max(1, Math.min(80, k)) };
  } else G.t = { lat: cfg.lat, lon: cfg.lon, k: 2 };
  G.dirty = true;
}
function globeUpdate(p) {
  G.sel = p;
  const key = p && p.o ? `${p.callsign}|${p.route}` : `home|${cfg.lat}|${cfg.lon}`;
  if (key !== G.key) { G.key = key; if (!G.manual) fitTarget(); }
  G.dirty = true;
}
function frame() {
  if (G.t) {   // ease towards the target view
    const t = G.t, dl = ((t.lon - G.lon + 540) % 360) - 180;
    G.lat += (t.lat - G.lat) * 0.1; G.lon += dl * 0.1; G.k *= Math.pow(t.k / G.k, 0.1);
    if (Math.abs(t.lat - G.lat) < 5e-4 && Math.abs(dl) < 5e-4 && Math.abs(Math.log(t.k / G.k)) < 2e-3) {
      G.lat = t.lat; G.lon = t.lon; G.k = t.k; G.t = null;
    }
    G.lon = ((G.lon + 540) % 360) - 180;
    G.dirty = true;
  }
  if (G.dirty) { G.dirty = false; drawGlobe(); }
  requestAnimationFrame(frame);
}
const gc = $("globe");
const clampK = k => Math.max(K_MIN, Math.min(K_MAX, k));
function zoomBy(f, smooth) {
  G.manual = true;
  if (smooth) G.t = { lat: G.t ? G.t.lat : G.lat, lon: G.t ? G.t.lon : G.lon, k: clampK((G.t ? G.t.k : G.k) * f) };
  else { G.t = null; G.k = clampK(G.k * f); }
  G.dirty = true;
}
const ptrs = new Map();   // active fingers: one drags the globe, two pinch to zoom
const pinchDist = () => { const [a, b] = [...ptrs.values()]; return Math.hypot(a.x - b.x, a.y - b.y) || 1; };
gc.addEventListener("pointerdown", e => { gc.setPointerCapture(e.pointerId); ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY }); });
const gUp = e => ptrs.delete(e.pointerId);
gc.addEventListener("pointerup", gUp);
gc.addEventListener("pointercancel", gUp);
gc.addEventListener("pointermove", e => {
  const prev = ptrs.get(e.pointerId); if (!prev) return;
  if (ptrs.size >= 2) {
    const d0 = pinchDist(); ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY });
    zoomBy(pinchDist() / d0, false); return;
  }
  const sc = GW / gc.getBoundingClientRect().width, dpp = 1 / (GR * G.k * D2R);   // degrees per screen pixel
  G.lon = ((G.lon - (e.clientX - prev.x) * sc * dpp / Math.max(Math.cos(G.lat * D2R), 0.15) + 540) % 360) - 180;
  G.lat = Math.max(-89, Math.min(89, G.lat + (e.clientY - prev.y) * sc * dpp));
  ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY });
  G.t = null; G.manual = true; G.dirty = true;
});
gc.addEventListener("wheel", e => { e.preventDefault(); zoomBy(Math.exp(-e.deltaY * 0.0015), false); }, { passive: false });
$("gin").onclick = () => zoomBy(1.6, true);
$("gout").onclick = () => zoomBy(1 / 1.6, true);
$("gfit").onclick = () => { G.manual = false; fitTarget(); };

async function refresh() {
  try {
    const r = await fetch(`/api/flights?lat=${cfg.lat}&lon=${cfg.lon}&r=${cfg.rad}&a=${cfg.air}`);
    if (!r.ok) throw new Error((await r.json()).error || r.status);
    flights = await r.json();
    render();
    $("status").textContent = `${flights.length} aircraft · updated ${new Date().toLocaleTimeString()}`;
  } catch (e) { $("status").textContent = "error: " + e.message; }
}
drawPlane(null, ["SCANNING", "THE SKIES..."]); paint();
globeUpdate(null); requestAnimationFrame(frame);
refresh(); setInterval(refresh, 6000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    defaults = (51.45, -0.97, 40)

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if ctype.startswith("image/") or self.path == "/api/land":
            self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        self.wfile.write(body)

    def client_ip(self):
        # behind a hosting proxy (Render, Fly, Cloudflare...) the real visitor is in X-Forwarded-For
        if os.environ.get("TRUST_PROXY") == "1":
            xf = self.headers.get("X-Forwarded-For", "")
            if xf:
                return xf.split(",")[0].strip()
        return self.client_address[0]

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            lat, lon, rad = self.defaults
            html = (PAGE.replace("__LAT__", str(lat)).replace("__LON__", str(lon))
                    .replace("__RAD__", str(rad)).replace("__AIRLINES__", json.dumps(AIRLINES)))
            self._send(200, html.encode(), "text/html; charset=utf-8")
        elif u.path == "/healthz":
            self._send(200, b"ok", "text/plain")
        elif u.path == "/api/flights":
            q = parse_qs(u.query)
            if not rate_ok(self.client_ip()):
                self._send(429, json.dumps({"error": "too many requests, slow down"}).encode(), "application/json")
                return
            try:
                lat, lon = float(q["lat"][0]), float(q["lon"][0])
                rad = min(float(q.get("r", ["40"])[0]), 250)
                air = q.get("a", [""])[0].upper()[:3]
                self._send(200, json.dumps(get_flights_cached(lat, lon, rad, air)).encode(), "application/json")
            except Exception as e:
                self._send(502, json.dumps({"error": str(e)}).encode(), "application/json")
        elif u.path == "/api/land":
            data = fetch_land()
            if data is None:
                self._send(502, json.dumps({"error": "land data unavailable"}).encode(), "application/json")
            else:
                self._send(200, data, "application/json")
        elif u.path.startswith("/img/"):
            m = re.fullmatch(r"/img/(logo|flag)/([A-Za-z0-9]{2,4})\.(png|svg)", u.path)
            data = None
            if m:
                key = m.group(2).upper() if m.group(1) == "logo" else m.group(2).lower()
                data = fetch_img(m.group(1), key)
            if data is None:
                self._send(404, b"", "text/plain")
            else:
                self._send(200, data, "image/png" if m.group(1) == "logo" else "image/svg+xml")
        else:
            self._send(404, b"not found", "text/plain")

    def log_message(self, *a):
        pass


def lan_ip():
    """This computer's address on your Wi-Fi (so you know what to type on the iPad)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))  # UDP connect sends nothing; it just picks the right network interface
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "YOUR-COMPUTER-IP"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    # hosts like Render/Railway/Fly set PORT themselves; LAT / LON / RADIUS env vars set the default view
    ap.add_argument("--lat", type=float, default=float(os.environ.get("LAT", 51.45)))
    ap.add_argument("--lon", type=float, default=float(os.environ.get("LON", -0.97)))
    ap.add_argument("--radius", type=float, default=float(os.environ.get("RADIUS", 40)), help="search radius in nautical miles")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8080)))
    a = ap.parse_args()
    Handler.defaults = (a.lat, a.lon, a.radius)
    print(f"Flight tracker running -> http://localhost:{a.port}  (Ctrl+C to stop)")
    print(f"On your iPad (same Wi-Fi) open -> http://{lan_ip()}:{a.port}/#display")
    ThreadingHTTPServer(("0.0.0.0", a.port), Handler).serve_forever()
