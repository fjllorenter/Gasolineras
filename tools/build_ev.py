#!/usr/bin/env python3
"""Genera ev/ (puntos de recarga) para la app Gasolineras.

Fuentes
 - Ubicación, potencia, conectores y horario: registro oficial del MITECO publicado por la
   DGT en el Punto de Acceso Nacional (DATEX II v3, se actualiza a diario).
   No permite lecturas desde otra web (sin CORS) y pesa ~84 MB, por eso se trocea aquí.
 - Precios: mapa REVE (Red Eléctrica / MITECO), tarifa sin suscripción que declara cada operador.
   Con la variable REVE_API_KEY usa la API oficial; si no, la API pública del propio mapa.

Uso: python3 tools/build_ev.py [electrolineras.xml] [reve.json]
Sin argumentos descarga las fuentes. Si una fuente falla se conservan los datos anteriores.
Solo usa la biblioteca estándar de Python.
"""
import collections, datetime, glob, json, math, os, re, sys, time, urllib.error, urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "ev")
NAP = "https://nap.dgt.es/datex2/v3/miterd/EnergyInfrastructureTablePublication/electrolineras.xml"
REVE_PUBLIC = "https://www.mapareve.es/api/public/v1/locations"
REVE_EXT = "https://www.mapareve.es/api/external/v1"
UA = "Gasolineras-app/3.3 (github.com/fjllorenter/Gasolineras; datos abiertos)"
NS = {
    "com": "http://datex2.eu/schema/3/common",
    "loc": "http://datex2.eu/schema/3/locationReferencing",
    "locx": "http://datex2.eu/schema/3/locationExtension",
    "fac": "http://datex2.eu/schema/3/facilities",
    "egi": "http://datex2.eu/schema/3/energyInfrastructure",
}
# conectores DATEX II -> código corto de la app
CONN = {
    "iec62196T2COMBO": "CCS", "iec62196T1COMBO": "CCS", "iec62196T2": "T2", "iec62196T1": "T1",
    "chademo": "CHAdeMO", "domesticF": "Schuko", "domesticE": "Schuko", "teslaS": "Tesla", "teslaR": "Tesla",
}
# conectores OCPI (REVE) -> código corto
OCPI = {
    "IEC_62196_T2_COMBO": "CCS", "IEC_62196_T1_COMBO": "CCS", "IEC_62196_T2": "T2", "IEC_62196_T1": "T1",
    "CHADEMO": "CHAdeMO", "DOMESTIC_F": "Schuko", "DOMESTIC_E": "Schuko", "TESLA_S": "Tesla", "TESLA_R": "Tesla",
}
DC = {"CCS", "CHAdeMO", "Tesla"}
DAYS = {"lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6}
PAY = {"creditCard": "tarjeta", "debitCard": "tarjeta", "bankCard": "tarjeta", "rfid": "rfid", "app": "app",
       "apps": "app", "mobileApp": "app", "website": "web", "qrCode": "qr", "cash": "efectivo", "contactless": "tarjeta",
       "plugAndCharge": "plug&charge", "free": "gratis"}


def log(*a):
    print(*a, flush=True)


def get(url, path=None, data=None, headers=None, timeout=300):
    h = {"User-Agent": UA, "Accept": "*/*"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        hdr = dict(r.headers)
    if path:
        with open(path, "wb") as f:
            f.write(body)
        return path
    return body, hdr


def q(tag):
    p, t = tag.split(":")
    return "{%s}%s" % (NS[p], t)


def txt(node, path):
    n = node.find(path, NS)
    return n.text.strip() if n is not None and n.text else ""


def hav(a, b, c, d):
    R = 6371000
    p1, p2 = math.radians(a), math.radians(c)
    x = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(d - b) / 2) ** 2
    return 2 * R * math.asin(min(1, math.sqrt(x)))


def fold(s):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").lower()


def hours(label):
    """'Lunes (00:00 - 23:59) Martes (...)' -> '24h' o {dia:[[ini,fin],...]} en minutos (lunes=0)."""
    if not label:
        return None
    out = collections.defaultdict(list)
    for d, a1, a2, b1, b2 in re.findall(r"([A-Za-zéáÁÉ]+)\s*\((\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\)", label):
        k = DAYS.get(fold(d))
        if k is None:
            continue
        a, b = int(a1) * 60 + int(a2), int(b1) * 60 + int(b2)
        if b >= 23 * 60 + 59 or (a == 0 and b == 0):
            b = 1440
        out[k].append([a, b])
    if not out:
        return None
    if len(out) == 7 and all(v == [[0, 1440]] for v in out.values()):
        return "24h"
    return {str(k): v for k, v in sorted(out.items())}


def norm_id(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def tile(lat, lon):
    return "%d_%d" % (math.floor(lat * 2), math.floor(lon * 2))


# ---------------------------------------------------------------- registro oficial (NAP)
def parse_nap(path):
    sites = []
    for _, el in ET.iterparse(path, events=("end",)):
        if el.tag != q("egi:energyInfrastructureSite"):
            continue
        try:
            lat = float(txt(el, "fac:locationReference/loc:coordinatesForDisplay/loc:latitude"))
            lon = float(txt(el, "fac:locationReference/loc:coordinatesForDisplay/loc:longitude"))
        except ValueError:
            el.clear(); continue
        if not (27 < lat < 44.5 and -19 < lon < 5):
            el.clear(); continue
        addr = muni = prov = ""
        for line in el.findall(".//locx:addressLine", NS):
            v = txt(line, "locx:text/com:values/com:value")
            if v.startswith("Dirección:"): addr = v.split(":", 1)[1].strip()
            elif v.startswith("Municipio:"): muni = v.split(":", 1)[1].strip()
            elif v.startswith("Provincia:"): prov = v.split(":", 1)[1].strip()
        conns, ids, pay = {}, set(), set()
        points = 0
        for st in el.findall("egi:energyInfrastructureStation", NS):
            for a in st.findall("egi:authenticationAndIdentificationMethods", NS):
                if a.text: pay.add(PAY.get(a.text.strip(), a.text.strip()))
            for rp in st.findall("egi:refillPoint", NS):
                points += 1
                for v in [rp.get("id")] + [n.text for n in rp.iter() if n.text and "*" in n.text and len(n.text) < 60]:
                    if v and len(norm_id(v)) >= 6: ids.add(norm_id(v))
                seen = set()
                for c in rp.findall("egi:connector", NS):
                    ct = CONN.get(txt(c, "egi:connectorType"), "Otro")
                    try: kw = float(txt(c, "egi:maxPowerAtSocket") or 0) / 1000
                    except ValueError: kw = 0
                    if kw > 1000: kw = 0
                    cur = conns.setdefault(ct, [0, 0])
                    if ct not in seen:
                        cur[0] += 1; seen.add(ct)
                    cur[1] = max(cur[1], round(kw, 1))
        hl = txt(el, "fac:operatingHours/fac:label")
        sites.append({
            "i": el.get("id") or "", "n": txt(el, "fac:name/com:values/com:value"), "a": addr, "m": muni, "p": prov,
            "la": round(lat, 6), "lo": round(lon, 6), "op": txt(el, "fac:operator/fac:name/com:values/com:value"),
            "np": points, "kw": max([v[1] for v in conns.values()] or [0]), "c": conns, "h": hours(hl),
            "pay": sorted(pay), "_ids": ids,
        })
        el.clear()
    return sites


# ---------------------------------------------------------------- precios (REVE)
def fetch_reve_public():
    """Descarga todas las ubicaciones con tarifa del mapa REVE (25 por página: límite de la API)."""
    bbox = {"latitude_ne": 44, "longitude_ne": 4.6, "latitude_sw": 27.4, "longitude_sw": -18.5}
    out, page, per = [], 1, 25
    body = dict(bbox, only_ocpi=True)
    while page <= 4000:
        url = "%s?page=%d&per_page=%d" % (REVE_PUBLIC, page, per)
        for attempt in range(4):
            try:
                raw, hdr = get(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "Accept": "application/json"}, timeout=60)
                break
            except Exception as e:  # noqa
                if page == 1 and attempt == 0 and "only_ocpi" in body and "400" in str(e):
                    body = dict(bbox); continue
                if attempt == 3: raise
                time.sleep(5 * (attempt + 1))
        j = json.loads(raw)
        data = j.get("data") if isinstance(j, dict) else j
        if not data:
            break
        out.extend(data)
        if page % 40 == 0:
            log("  REVE: página %d, %d ubicaciones" % (page, len(out)))
        if len(data) < per:
            break
        page += 1
        time.sleep(0.2)  # ritmo tranquilo con el servidor
    return out


def fetch_reve_external(key):
    """API oficial: /locations y /connectors/tariffs (5 peticiones por hora y consulta)."""
    h = {"x-api-key": key, "Accept": "application/json"}
    def all_pages(ep):
        res, page = [], 1
        while page <= 5:
            raw, hdr = get("%s%s?page=%d&limit=100" % (REVE_EXT, ep, page), headers=h, timeout=120)
            d = json.loads(raw)
            d = d.get("data", d) if isinstance(d, dict) else d
            if not d: break
            res.extend(d)
            tp = int(hdr.get("Total-Pages") or hdr.get("total-pages") or 0)
            if (tp and page >= tp) or len(d) < 100: break
            page += 1
        return res
    locs = all_pages("/locations")
    tars = {t.get("connector_id") or t.get("id"): t for t in all_pages("/connectors/tariffs")}
    for l in locs:
        for e in l.get("evses") or []:
            for c in e.get("connectors") or []:
                t = tars.get(c.get("id"))
                if t and not c.get("tariffs"):
                    c["tariffs"] = t.get("tariffs") or [{"tariff": t}]
    return locs


def comps(tariff):
    """Componentes de una tarifa OCPI con IVA: e €/kWh, t €/min, f € por sesión, pk €/min de ocupación."""
    els = (tariff or {}).get("elements") or []
    if not els:
        return None
    def val(pc):
        p = float(pc.get("price") or 0)
        vat = pc.get("vat")
        return p * (1 + float(vat) / 100) if vat not in (None, "") else p
    base = next((e for e in els if not e.get("restrictions")), els[0])
    r = {"e": 0.0, "t": 0.0, "f": 0.0, "pk": 0.0}
    for pc in base.get("price_components") or []:
        ty = pc.get("type")
        if ty == "ENERGY": r["e"] = val(pc)
        elif ty == "TIME": r["t"] = val(pc) / 60
        elif ty == "FLAT": r["f"] = val(pc)
        elif ty == "PARKING_TIME": r["pk"] = val(pc) / 60
    energies = {round(val(pc), 3) for e in els for pc in e.get("price_components") or [] if pc.get("type") == "ENERGY"}
    r["v"] = 1 if len(energies) > 1 or any(e.get("restrictions") for e in els) else 0
    if not (0 <= r["e"] <= 2.5 and r["t"] <= 3 and r["f"] <= 30):
        return None
    if r["e"] == 0 and r["t"] == 0 and r["f"] == 0:
        r["free"] = 1
    return {k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()}


def ref_cost(c, kw, dc):
    kwh = 30 if dc else 20
    minutes = kwh / max(3.7, min(kw or (50 if dc else 11), 150 if dc else 22) * (0.8 if dc else 1)) * 60
    return c["f"] + c["e"] * kwh + c["t"] * minutes


def reve_prices(locs):
    """Por ubicación REVE: precio más barato en AC y en DC, coordenadas, ids de EVSE y medios de pago."""
    out = []
    for l in locs:
        try:
            co = l.get("coordinates") or {}
            lat, lon = float(co.get("latitude")), float(co.get("longitude"))
        except (TypeError, ValueError):
            continue
        best, ids, pay, conns = {}, set(), set(), {}
        for e in l.get("evses") or []:
            if e.get("evse_id"): ids.add(norm_id(e["evse_id"]))
            for pm in e.get("payment_methods") or []:
                f = fold(pm)
                pay.add("tarjeta" if "tarjeta" in f or "card" in f or "contactless" in f else "app" if "app" in f else "rfid" if "rfid" in f else "qr" if "qr" in f else pm[:20])
            for c in e.get("connectors") or []:
                ct = OCPI.get(c.get("standard"), "Otro")
                kw = round((c.get("max_electric_power") or 0) / 1000, 1)
                cur = conns.setdefault(ct, [0, 0]); cur[0] += 1; cur[1] = max(cur[1], kw)
                cls = "dc" if ct in DC else "ac"
                for t in c.get("tariffs") or []:
                    cp = comps(t.get("tariff") if isinstance(t, dict) and "tariff" in t else t)
                    if not cp: continue
                    cp["kw"] = kw
                    if cls not in best or ref_cost(cp, kw, cls == "dc") < ref_cost(best[cls], best[cls]["kw"], cls == "dc"):
                        best[cls] = cp
        own = (l.get("owner") or {}).get("name") or ""
        out.append({"id": l.get("id"), "la": lat, "lo": lon, "ids": ids, "pr": best, "pay": sorted(pay),
                    "n": l.get("name") or "", "a": l.get("address") or "", "op": own, "c": conns, "cp": l.get("postal_code") or ""})
    return out


# ---------------------------------------------------------------- unión y salida
def previous():
    old = {}
    for f in glob.glob(os.path.join(OUT, "t", "*.json")):
        try:
            for s in json.load(open(f, encoding="utf-8")):
                old[s["i"]] = s
        except Exception:
            pass
    meta = {}
    try: meta = json.load(open(os.path.join(OUT, "meta.json"), encoding="utf-8"))
    except Exception: pass
    return old, meta


def main():
    os.makedirs(os.path.join(OUT, "t"), exist_ok=True)
    old, oldmeta = previous()
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()
    # 1. registro oficial
    try:
        xml = sys.argv[1] if len(sys.argv) > 1 else get(NAP, "/tmp/electrolineras.xml")
        pub = ""
        with open(xml, encoding="utf-8") as f:
            m = re.search(r"<com:publicationTime>([^<]+)", f.read(6000))
            pub = m.group(1) if m else ""
        sites = parse_nap(xml)
        log("NAP: %d ubicaciones" % len(sites))
        if len(sites) < 1000 and len(sys.argv) <= 1:
            raise RuntimeError("muy pocas ubicaciones, se conserva la versión anterior")
    except Exception as e:
        log("ERROR NAP:", e)
        if old:
            log("Se conservan los datos anteriores."); return 0
        raise
    # 2. precios
    reve, reve_ok, src = [], False, ""
    try:
        if len(sys.argv) > 2:
            reve = json.load(open(sys.argv[2], encoding="utf-8")); src = "fichero"
        else:
            # La API oficial solo deja 5 peticiones por hora y 100 ubicaciones por página (una pasada
            # completa tarda ~30 h), así que la pública del mapa va primero. La oficial se comprueba
            # con una petición mínima y se usa solo si la pública falla.
            key = (os.environ.get("REVE_API_KEY") or "").strip().strip('"').strip("'")
            if key:
                try:
                    _, hdr = get("%s/locations?page=1&limit=1" % REVE_EXT, headers={"x-api-key": key, "Accept": "application/json"}, timeout=60)
                    log("API oficial de REVE: clave válida (%s ubicaciones en total)" % (hdr.get("total-count") or hdr.get("Total-Count") or "?"))
                except urllib.error.HTTPError as e:
                    try: msg = e.read()[:200].decode("utf-8", "replace")
                    except Exception: msg = ""
                    log("API oficial de REVE rechaza la clave: HTTP %s %s (longitud de la clave: %d)" % (e.code, msg, len(key)))
                    key = ""
                except Exception as e:
                    log("API oficial de REVE no responde:", e); key = ""
            try:
                reve = fetch_reve_public(); src = "publica"
            except Exception as e:
                log("API pública de REVE falló:", e)
            if not reve and key:
                reve = fetch_reve_external(key); src = "oficial"
        reve_ok = len(reve) > 0
        log("REVE (%s): %d ubicaciones" % (src, len(reve)))
    except Exception as e:
        log("ERROR REVE:", e)
    prices = reve_prices(reve) if reve_ok else []
    # 3. unir: primero por identificador de punto (EVSE), si no por cercanía (< 60 m)
    byid = {}
    grid = collections.defaultdict(list)
    for s in sites:
        for i in s["_ids"]: byid[i] = s
        grid[(round(s["la"], 2), round(s["lo"], 2))].append(s)
    today = now[:10]
    matched = added = 0
    for r in prices:
        if not r["pr"] and not r["ids"]:
            continue
        s = next((byid[i] for i in r["ids"] if i in byid), None)
        if s is None:
            # misma ubicación con coordenadas algo distintas: hasta 60 m, o 200 m si el operador coincide
            rop = set(w for w in re.findall(r"[a-z0-9]{3,}", fold(r["op"])) if w not in ("sl", "sau", "slu", "energia", "sociedad"))
            bd = 1e9
            for dx in (-0.01, 0, 0.01):
                for dy in (-0.01, 0, 0.01):
                    for x in grid.get((round(r["la"] + dx, 2), round(r["lo"] + dy, 2)), []):
                        d = hav(x["la"], x["lo"], r["la"], r["lo"])
                        lim = 200 if rop & set(re.findall(r"[a-z0-9]{3,}", fold(x["op"]))) else 60
                        if d <= lim and d < bd: s, bd = x, d
        if s is not None:
            matched += 1
            if r["pr"]:
                pr = s.get("pr") or {}
                for k, v in r["pr"].items():
                    if k not in pr or ref_cost(v, v["kw"], k == "dc") < ref_cost(pr[k], pr[k]["kw"], k == "dc"): pr[k] = v
                s["pr"], s["pu"] = pr, today
            if r["pay"]: s["pay"] = sorted(set(s["pay"]) | set(r["pay"]))
            if r.get("id") and not s.get("rv"): s["rv"] = str(r["id"])
        elif r["pr"]:
            added += 1
            s = {"i": "r" + str(r["id"])[:12], "n": r["n"], "a": r["a"], "m": "", "p": "", "la": round(r["la"], 6), "lo": round(r["lo"], 6),
                 "op": r["op"], "np": sum(v[0] for v in r["c"].values()), "kw": max([v[1] for v in r["c"].values()] or [0]),
                 "c": r["c"], "h": None, "pay": r["pay"], "pr": r["pr"], "pu": today, "rv": str(r["id"]), "_ids": set()}
            sites.append(s)
    # si REVE no respondió hoy, se conservan los precios anteriores con su fecha
    kept = 0
    if not reve_ok:
        for s in sites:
            o = old.get(s["i"])
            if o and o.get("pr"):
                s["pr"], s["pu"] = o["pr"], o.get("pu"); kept += 1
    # la fecha de un precio solo cambia cuando cambia el precio (menos cambios en el repositorio)
    for s in sites:
        o = old.get(s["i"])
        if o and o.get("pu") and s.get("pr") == o.get("pr"): s["pu"] = o["pu"]
    log("Precios: %d unidas, %d nuevas solo en REVE, %d conservadas" % (matched, added, kept))
    # 4. escribir teselas de 0,5°
    tiles = collections.defaultdict(list)
    ops = collections.Counter()
    for s in sites:
        s.pop("_ids", None)
        s = {k: v for k, v in s.items() if v not in ("", None, [], {})}
        tiles[tile(s["la"], s["lo"])].append(s)
        if s.get("op"): ops[s["op"]] += 1
    for f in glob.glob(os.path.join(OUT, "t", "*.json")):
        os.remove(f)
    meta_t = {}
    for k, lst in tiles.items():
        lst.sort(key=lambda x: x["i"])
        with open(os.path.join(OUT, "t", k + ".json"), "w", encoding="utf-8") as f:
            json.dump(lst, f, ensure_ascii=False, separators=(",", ":"))
        meta_t[k] = len(lst)
    priced = sum(1 for l in tiles.values() for s in l if s.get("pr"))
    # historial diario de precios medios (para «Evolución» en el modo recarga)
    try: hist = json.load(open(os.path.join(OUT, "hist.json"), encoding="utf-8"))
    except Exception: hist = {"days": []}
    if reve_ok:
        acc = collections.defaultdict(lambda: [[], []])
        for l in tiles.values():
            for s in l:
                pr = s.get("pr") or {}
                for i, k in enumerate(("ac", "dc")):
                    e = (pr.get(k) or {}).get("e")
                    if e and 0.05 < e < 1.5:
                        acc[s.get("p") or "?"][i].append(e); acc["ES"][i].append(e)
        def stat(v): return [round(sum(v) / len(v), 4), round(min(v), 4), len(v)] if v else None
        day = {"d": today, "pv": {p: [stat(v[0]), stat(v[1])] for p, v in acc.items() if p != "?"}}
        hist["days"] = [d for d in hist["days"] if d["d"] != today] + [day]
        hist["days"] = sorted(hist["days"], key=lambda d: d["d"])[-400:]
        with open(os.path.join(OUT, "hist.json"), "w", encoding="utf-8") as f:
            json.dump(hist, f, ensure_ascii=False, separators=(",", ":"))
    meta = {"v": 1, "generated": now, "nap": pub, "reve": now if reve_ok else oldmeta.get("reve"), "reveSrc": src if reve_ok else oldmeta.get("reveSrc"),
            "n": sum(meta_t.values()), "priced": priced, "tiles": meta_t, "ops": [o for o, _ in ops.most_common(120)]}
    with open(os.path.join(OUT, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=0)
    log("Hecho: %d ubicaciones (%d con precio) en %d teselas" % (meta["n"], priced, len(meta_t)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
