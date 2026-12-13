import json, subprocess, sys, datetime, os

OUT = sys.argv[1] if len(sys.argv) > 1 else "."
UA = "wdw-crowd-planner (personal use)"
LAT, LON = "28.3852", "-81.5639"  # Walt Disney World


def get(url, ua=False):
    cmd = ["curl", "-s", "-m", "20", "--fail"]
    if ua:
        cmd += ["-H", "User-Agent: " + UA]
    r = subprocess.run(cmd + [url], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("download failed: " + url)
    return json.loads(r.stdout)


now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()
errors = []

# Wait times (Queue-Times)
parks = {}
for k, pid in [("mk", 6), ("ep", 5), ("hs", 7), ("ak", 8)]:
    try:
        j = get(f"https://queue-times.com/parks/{pid}/queue_times.json")
    except Exception as e:
        errors.append(str(e))
        continue
    out = []
    def add(r, land):
        out.append({"i": r["id"], "n": r["name"], "l": land, "o": bool(r["is_open"]), "w": int(r["wait_time"] or 0)})
    for r in j.get("rides", []):
        add(r, "")
    for land in j.get("lands", []):
        for r in land.get("rides", []):
            add(r, land["name"])
    parks[k] = out
if len(parks) == 4:
    json.dump({"at": now, "source": "queue-times.com", "parks": parks}, open(os.path.join(OUT, "snapshot.json"), "w"))

# Weather: Open-Meteo, National Weather Service, NWS alerts
w = {"at": now}
try:
    d = get(f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}"
            "&hourly=temperature_2m,precipitation_probability,weather_code"
            "&minutely_15=precipitation&forecast_minutely_15=12&forecast_days=16"
            "&temperature_unit=fahrenheit&precipitation_unit=inch&timezone=America/New_York")
    h = d["hourly"]
    w["om"] = {"t0": h["time"][0][:13],
               "temp": [None if v is None else round(v) for v in h["temperature_2m"]],
               "pop": [None if v is None else int(v) for v in h["precipitation_probability"]],
               "code": [None if v is None else int(v) for v in h["weather_code"]],
               "m15t0": d["minutely_15"]["time"][0],
               "m15": [0 if v is None else round(v, 3) for v in d["minutely_15"]["precipitation"]]}
except Exception as e:
    errors.append("open-meteo: " + str(e))
try:
    pts = get(f"https://api.weather.gov/points/{LAT},{LON}", ua=True)["properties"]
    per = get(pts["forecastHourly"], ua=True)["properties"]["periods"]
    w["nws"] = {"t0": per[0]["startTime"][:13],
                "temp": [p["temperature"] for p in per],
                "pop": [(p.get("probabilityOfPrecipitation") or {}).get("value") or 0 for p in per],
                "txt": [p["shortForecast"] for p in per]}
except Exception as e:
    errors.append("nws: " + str(e))
try:
    feats = get(f"https://api.weather.gov/alerts/active?point={LAT},{LON}", ua=True)["features"]
    w["alerts"] = [{"e": f["properties"]["event"], "s": f["properties"].get("onset") or "",
                    "x": f["properties"].get("ends") or f["properties"].get("expires") or ""} for f in feats]
except Exception as e:
    errors.append("nws alerts: " + str(e))
import re, html as H


def page(url):
    r = subprocess.run(["curl", "-s", "-m", "25", "-L", "--fail", "-A", UA, url], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("download failed")
    return r.stdout


def clean(x):
    return H.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", x))).strip()


def num(x):
    m = re.search(r"-?\d+", x or "")
    return int(m.group(0)) if m else None


ET = datetime.timezone(datetime.timedelta(hours=-5))  # Eastern (standard); only used to pick dates
today = datetime.datetime.now(datetime.timezone.utc).astimezone(ET).date()
DAYS = 5

# Weather Underground: hourly table, one page per date
wu = {"h": [], "temp": [], "pop": [], "txt": []}
for i in range(DAYS):
    day = today + datetime.timedelta(days=i)
    try:
        t = page(f"https://www.wunderground.com/hourly/us/fl/lake-buena-vista/date/{day.isoformat()}")
        j = t.find("<table"); k = t.find("</table>", j)
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", t[j:k], re.S):
            cells = [clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
            m = re.match(r"(\d+):00 ([ap]m)", cells[0]) if cells else None
            if not m or len(cells) < 5:
                continue
            hr = int(m.group(1)) % 12 + (12 if m.group(2) == "pm" else 0)
            wu["h"].append(f"{day.isoformat()}T{hr:02d}")
            wu["temp"].append(num(cells[2])); wu["pop"].append(num(cells[4])); wu["txt"].append(cells[1][:40])
    except Exception as e:
        errors.append(f"wunderground {day}: {e}")
if wu["h"]:
    w["wu"] = wu

# WeatherBug: hourly cards, one page per day (today, tomorrow, then day=3..)
wb = {"h": [], "temp": [], "pop": [], "txt": []}
for i in range(DAYS):
    q = "" if i == 0 else "?day=tomorrow" if i == 1 else f"?day={i + 1}"
    try:
        s2 = page("https://www.weatherbug.com/weather-forecast/hourly/lake-buena-vista-fl-32836" + q)
        cards = s2.split('data-test-id="hourly-forecast-card"')[1:]
        for c in cards:
            dt = re.search(r'data-test-id="hourly-current-time" dateTime="([^"]+)"', c)
            tp = re.search(r'data-test-id="hourly-temperature-reading"[^>]*>([^<]*)<', c)
            pp = re.search(r'data-test-id="hourly-precip-value"[^>]*>([^<]*)<', c)
            cd = re.search(r'<dd[^>]*data-test-id="hourly-current-card-icon"[^>]*>([^<]*)<', c)
            if not dt:
                continue
            wb["h"].append(dt.group(1)[:13]); wb["temp"].append(num(tp.group(1)) if tp else None)
            wb["pop"].append(num(pp.group(1)) if pp else None); wb["txt"].append(H.unescape(cd.group(1)).strip()[:40] if cd else "")
    except Exception as e:
        errors.append(f"weatherbug day {i + 1}: {e}")
if wb["h"]:
    w["wb"] = wb
if "om" in w or "nws" in w or "wu" in w or "wb" in w:
    json.dump(w, open(os.path.join(OUT, "weather.json"), "w"))

print(now, {k: len(v) for k, v in parks.items()}, "weather:", [k for k in ("om", "nws", "wu", "wb", "alerts") if k in w], "errors:", errors)
