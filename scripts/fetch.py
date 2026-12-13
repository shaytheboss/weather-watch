#!/usr/bin/env python3
"""Watch Open-Meteo model runs and save fresh forecasts for 6 cities.

Each run:
  1. Reads each model's meta.json.
  2. If any model has a new init time, or this is a UKMO backup hour
     (01/07/13/19 UTC), or the last city fetch failed, fetches all cities.
  3. Writes data/meta.json, data/<City>.json, data/status.json.
Writes nothing (so the workflow commits nothing) when nothing changed.
Python standard library only.
"""
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
META_FILE = os.path.join(DATA, "meta.json")
STATUS_FILE = os.path.join(DATA, "status.json")

META_URL = "https://api.open-meteo.com/data/{}/static/meta.json"
META_IDS = [
    "ecmwf_ifs025",
    "ncep_gfs025",
    "dwd_icon",  # redirects to dwd_icon_global_native
    "jma_gsm",
    "meteofrance_arpege_world025",
    "ukmo_global_deterministic_10km",
    "cma_grapes_global",
]
UKMO_BACKUP_HOURS = {1, 7, 13, 19}
HISTORY_KEEP = 60  # entries per model

FORECAST = "https://api.open-meteo.com/v1/forecast?"
COMMON = (
    "&hourly=temperature_2m"
    "&daily=temperature_2m_max,temperature_2m_min"
    "&models=ecmwf_ifs025,gfs_seamless,icon_seamless,jma_seamless,gem_seamless,"
    "meteofrance_seamless,ukmo_seamless,cma_grapes_global"
    "&forecast_days=2"
)
CITIES = {
    "MexicoCity": "latitude=19.4363&longitude=-99.0721&timezone=America%2FMexico_City",
    "SaoPaulo": "latitude=-23.4356&longitude=-46.4731&elevation=750&timezone=America%2FSao_Paulo",
    "Madrid": "latitude=40.4722&longitude=-3.5608&timezone=Europe%2FMadrid",
    "BuenosAires": "latitude=-34.8222&longitude=-58.5358&elevation=20&timezone=America%2FArgentina%2FBuenos_Aires",
    "London": "latitude=51.5053&longitude=0.0553&timezone=Europe%2FLondon",
    "Panama": "latitude=8.9733&longitude=-79.5556&timezone=America%2FPanama",
}

HEADERS = {"User-Agent": "weather-watch/1.0 (GitHub Actions)"}


class DailyLimit(Exception):
    pass


def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def http_get(url):
    """Return response text. Retries upstream errors (20s) and minutely limit (60s)."""
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            last = "HTTP %s: %s" % (e.code, body[:300])
            low = body.lower()
            if "daily" in low and "limit" in low:
                raise DailyLimit(last)
            if "minutely" in low or e.code == 429:
                time.sleep(60)
                continue
            if "upstream connect error" in low or e.code >= 500:
                time.sleep(20)
                continue
            raise RuntimeError(last)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = "network: %s" % e
            time.sleep(20)
            continue
        finally:
            pass
    raise RuntimeError(last or "unknown error")


def check_body(text):
    """Open-Meteo sometimes returns 200 with an error JSON or proxy text."""
    low = text.lower()
    if "upstream connect error" in low:
        raise RuntimeError("upstream connect error")
    data = json.loads(text)
    if isinstance(data, dict) and data.get("error"):
        reason = str(data.get("reason", ""))
        if "daily" in reason.lower() and "limit" in reason.lower():
            raise DailyLimit(reason)
        raise RuntimeError(reason)
    return data


def get_json(url):
    for attempt in range(3):
        text = http_get(url)
        try:
            return text, check_body(text)
        except DailyLimit:
            raise
        except (RuntimeError, ValueError) as e:
            low = str(e).lower()
            if "minutely" in low:
                time.sleep(60)
            elif attempt < 2:
                time.sleep(20)
            else:
                raise RuntimeError(str(e))
    raise RuntimeError("gave up")


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def dump(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main():
    os.makedirs(DATA, exist_ok=True)
    started = now_utc()
    now_s = iso(started)
    meta_state = load(META_FILE, {"models": {}, "pending_city_fetch": True})
    models = meta_state.setdefault("models", {})
    old_meta_text = json.dumps(meta_state, sort_keys=True)
    old_status = load(STATUS_FILE, {})

    errors = []
    new_runs = []

    # 1. Meta files
    for mid in META_IDS:
        try:
            _, m = get_json(META_URL.format(mid))
        except DailyLimit as e:
            errors.append("%s meta: daily limit (%s)" % (mid, e))
            break
        except Exception as e:  # noqa: BLE001
            errors.append("%s meta: %s" % (mid, e))
            continue
        init = m.get("last_run_initialisation_time")
        avail = m.get("last_run_availability_time")
        entry = models.setdefault(mid, {"history": []})
        if init is not None and init != entry.get("init"):
            entry["init"] = init
            entry["init_iso"] = iso(dt.datetime.fromtimestamp(init, dt.timezone.utc))
            entry["availability"] = avail
            entry["availability_iso"] = (
                iso(dt.datetime.fromtimestamp(avail, dt.timezone.utc)) if avail else None
            )
            entry["first_seen"] = int(started.timestamp())
            entry["first_seen_iso"] = now_s
            hist = entry.setdefault("history", [])
            hist.append([init, avail, int(started.timestamp())])
            del hist[:-HISTORY_KEEP]
            new_runs.append(mid)
        entry["meta"] = m

    # 2. Decide whether to fetch cities
    backup_hour = started.hour in UKMO_BACKUP_HOURS
    missing = [c for c in CITIES if not os.path.exists(os.path.join(DATA, c + ".json"))]
    pending = bool(meta_state.get("pending_city_fetch"))
    reasons = []
    if new_runs:
        reasons.append("new runs: " + ", ".join(new_runs))
    if backup_hour:
        reasons.append("UKMO backup hour")
    if pending:
        reasons.append("previous city fetch failed")
    if missing:
        reasons.append("missing city files")

    changed_cities = []
    fetched = False
    if reasons and not any("daily limit" in e for e in errors):
        fetched = True
        failed = False
        for i, (city, params) in enumerate(CITIES.items()):
            path = os.path.join(DATA, city + ".json")
            try:
                text, _ = get_json(FORECAST + params + COMMON)
            except DailyLimit as e:
                errors.append("%s: daily limit (%s)" % (city, e))
                failed = True
                break
            except Exception as e:  # noqa: BLE001
                errors.append("%s: %s" % (city, e))
                failed = True
                continue
            old = None
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    old = f.read()
            # Compare ignoring generationtime_ms, which differs on every call.
            def strip(t):
                try:
                    d = json.loads(t)
                    d.pop("generationtime_ms", None)
                    return json.dumps(d, sort_keys=True)
                except (TypeError, ValueError):
                    return None
            if old is None or strip(old) != strip(text):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                changed_cities.append(city)
        meta_state["pending_city_fetch"] = failed
        if not failed:
            meta_state["last_city_fetch"] = now_s
    elif reasons:
        meta_state["pending_city_fetch"] = True

    meta_changed = json.dumps(meta_state, sort_keys=True) != old_meta_text
    # meta.json changes whenever any model's meta changes; commit it only
    # when something meaningful changed (new run, pending flag, city data).
    meaningful = bool(new_runs or changed_cities) or (
        meta_state.get("pending_city_fetch") != json.loads(old_meta_text).get("pending_city_fetch")
    )
    error_text = "; ".join(errors) or None
    if error_text != old_status.get("error"):
        meaningful = True

    if meaningful:
        meta_state["updated"] = now_s
        dump(META_FILE, meta_state)
        dump(
            STATUS_FILE,
            {
                "last_run": now_s,
                "new_runs": new_runs,
                "fetch_reasons": reasons,
                "cities_fetched": fetched,
                "changed_cities": changed_cities,
                "pending_city_fetch": meta_state.get("pending_city_fetch", False),
                "last_city_fetch": meta_state.get("last_city_fetch"),
                "error": error_text,
            },
        )
    print(json.dumps({"meaningful": meaningful, "new_runs": new_runs,
                      "changed_cities": changed_cities, "reasons": reasons,
                      "errors": errors, "meta_changed": meta_changed}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
