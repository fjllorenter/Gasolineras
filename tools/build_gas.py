#!/usr/bin/env python3
"""Copia de respaldo de los precios oficiales de carburantes (Ministerio) para la app TusRepostajes.

Algunos iPhone no pueden conectar directamente con el servidor del Ministerio. Esta copia se publica
en la rama «datos» del repositorio y la app la usa solo cuando la conexión directa falla.

Genera, en el formato de la API del Ministerio:
  gas/p/{IDProvincia}.json     todas las gasolineras de la provincia con todos sus precios
  gas/es/{IDProducto}.json     toda España para un combustible
  gas/h/{dd-mm-aaaa}/{IDProvincia}_{IDProducto}.json   precios del día (para «Evolución»), 35 días
  gas/meta.json
Uso: python3 tools/build_gas.py SALIDA [fichero.json]   (sin fichero, lo descarga con curl)
"""
import datetime, json, os, shutil, subprocess, sys, time

URL = "https://energia.serviciosmin.gob.es/ServiciosRestCarburantes/PreciosCarburantes/EstacionesTerrestres/"
PKEY = {4: 'Gasoleo A', 1: 'Gasolina 95 E5', 3: 'Gasolina 98 E5', 5: 'Gasoleo Premium', 20: 'Gasolina 95 E5 Premium',
        17: 'Gases licuados del petróleo', 27: 'Diésel Renovable', 26: 'Adblue', 6: 'Gasoleo B', 23: 'Gasolina 95 E10',
        21: 'Gasolina 98 E10', 28: 'Gasolina Renovable', 18: 'Gas Natural Comprimido', 19: 'Gas Natural Licuado',
        31: 'Biogas Natural Comprimido', 32: 'Biogas Natural Licuado', 8: 'Biodiesel', 16: 'Bioetanol', 22: 'Hidrogeno'}
HIST = (4, 1, 3, 5, 20, 17, 23)  # combustibles con historial
KEEP = ("IDEESS", "Rótulo", "Dirección", "Localidad", "Municipio", "Provincia", "IDProvincia", "IDMunicipio", "C.P.",
        "Horario", "Latitud", "Longitud (WGS84)")
DAYS = 35


CSV_URL = "https://preciosgasolina.es/datos/gasolineras-hoy.csv"
PROVS = {'01': 'Araba/Álava Álava Araba Alava', '02': 'Albacete', '03': 'Alicante Alacant', '04': 'Almería', '05': 'Ávila',
         '06': 'Badajoz', '07': 'Illes Balears Baleares Balears', '08': 'Barcelona', '09': 'Burgos', '10': 'Cáceres', '11': 'Cádiz',
         '12': 'Castellón Castelló', '13': 'Ciudad Real', '14': 'Córdoba', '15': 'A Coruña La Coruña Coruña', '16': 'Cuenca',
         '17': 'Girona Gerona', '18': 'Granada', '19': 'Guadalajara', '20': 'Gipuzkoa Guipúzcoa', '21': 'Huelva', '22': 'Huesca',
         '23': 'Jaén', '24': 'León', '25': 'Lleida Lérida', '26': 'La Rioja Rioja', '27': 'Lugo', '28': 'Madrid', '29': 'Málaga',
         '30': 'Murcia', '31': 'Navarra Nafarroa', '32': 'Ourense Orense', '33': 'Asturias', '34': 'Palencia', '35': 'Las Palmas Palmas',
         '36': 'Pontevedra', '37': 'Salamanca', '38': 'Santa Cruz de Tenerife Tenerife', '39': 'Cantabria', '40': 'Segovia',
         '41': 'Sevilla', '42': 'Soria', '43': 'Tarragona', '44': 'Teruel', '45': 'Toledo', '46': 'Valencia València',
         '47': 'Valladolid', '48': 'Bizkaia Vizcaya', '49': 'Zamora', '50': 'Zaragoza', '51': 'Ceuta', '52': 'Melilla'}
# columnas del CSV de Gasolina hoy -> clave de precio del Ministerio
CSV_PRICES = {'gasolina_95_eur_l': 'Gasolina 95 E5', 'gasolina_98_eur_l': 'Gasolina 98 E5', 'gasoleo_a_eur_l': 'Gasoleo A',
              'gasoleo_premium_eur_l': 'Gasoleo Premium', 'glp_eur_l': 'Gases licuados del petróleo', 'gnc_eur_kg': 'Gas Natural Comprimido',
              'adblue_eur_l': 'Adblue', 'gasoleo_b_eur_l': 'Gasoleo B', 'hvo_eur_l': 'Diésel Renovable',
              'gasolina_95_e10_eur_l': 'Gasolina 95 E10', 'gasolina_95_premium_eur_l': 'Gasolina 95 E5 Premium', 'gnl_eur_kg': 'Gas Natural Licuado'}


def fold(s):
    import unicodedata
    s = "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").lower()
    return " ".join(s.replace("/", " ").replace("-", " ").split())


PIDX = {}
for k, v in PROVS.items():
    PIDX[fold(v)] = k
    for w in v.split(" "):
        if len(w) > 3: PIDX.setdefault(fold(w), k)
PIDX.update({fold("Santa Cruz de Tenerife"): "38", fold("Las Palmas"): "35", fold("Ciudad Real"): "13", fold("La Rioja"): "26", fold("A Coruña"): "15"})


def pid_of(name):
    f = fold(name)
    if f in PIDX: return PIDX[f]
    for k, v in PIDX.items():
        if k in f: return v
    return ""


def curl(url, timeout, connect=20):
    p = subprocess.run(["curl", "-sS", "-L", "--compressed", "--connect-timeout", str(connect), "-m", str(timeout), "-A",
                        "TusRepostajes/3.8 (github.com/fjllorenter/Gasolineras)", url], capture_output=True)
    if p.returncode != 0: raise RuntimeError("curl %d: %s" % (p.returncode, p.stderr.decode()[:200]))
    return p.stdout


def from_csv():
    import csv, io
    raw = curl(CSV_URL, 180).decode("utf-8-sig")
    updated, lines = "", []
    for line in raw.splitlines():
        t = line.strip()
        if t.startswith("#"):
            if "Actualizado" in t: updated = t.split("Actualizado:", 1)[1].strip(" |·")
            continue
        if t: lines.append(line)
    rows = list(csv.DictReader(io.StringIO("\n".join(lines))))
    def dec(v):
        v = (v or "").strip().replace(",", ".")
        try:
            x = float(v)
            return ("%.3f" % x).replace(".", ",") if x > 0 else ""
        except ValueError:
            return ""
    lst = []
    for r in rows:
        if not (r.get("id_ministerio") or "").strip(): continue
        e = {"IDEESS": r["id_ministerio"].strip(), "Rótulo": (r.get("rotulo") or r.get("marca") or "").strip(),
             "Dirección": r.get("direccion", ""), "Localidad": r.get("municipio", ""), "Municipio": r.get("municipio", ""),
             "Provincia": r.get("provincia", ""), "IDProvincia": pid_of(r.get("provincia", "")), "IDMunicipio": "", "C.P.": "",
             "Horario": "L-D: 24H" if (r.get("abierta_24h") or "").strip().lower() in ("si", "sí", "true", "1") else "",
             "Latitud": (r.get("latitud") or "").replace(".", ","),
             "Longitud (WGS84)": (r.get("longitud") or "").replace(".", ",")}
        for col, key in CSV_PRICES.items():
            v = dec(r.get(col))
            if v: e["Precio " + key] = v
        lst.append(e)
    # fecha en formato del Ministerio
    fecha = updated
    import re as _re
    m = _re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})\D+(\d{1,2}):(\d{2})", updated) or _re.search(r"(\d{4})-(\d{2})-(\d{2})\D+(\d{1,2}):(\d{2})", updated)
    if m:
        g = m.groups()
        d, mo, y = (g[0], g[1], g[2]) if len(g[0]) <= 2 else (g[2], g[1], g[0])
        fecha = "%02d/%02d/%s %02d:%s:00" % (int(d), int(mo), y, int(g[3]), g[4])
    return {"Fecha": fecha, "ListaEESSPrecio": lst}, "Gasolina hoy (preciosgasolina.es), con datos del Ministerio para la Transición Ecológica y el Reto Demográfico. CC BY 4.0"


PNAME = {'01': 'Araba/Álava', '02': 'Albacete', '03': 'Alicante', '04': 'Almería', '05': 'Ávila', '06': 'Badajoz', '07': 'Illes Balears', '08': 'Barcelona', '09': 'Burgos', '10': 'Cáceres', '11': 'Cádiz', '12': 'Castellón', '13': 'Ciudad Real', '14': 'Córdoba', '15': 'A Coruña', '16': 'Cuenca', '17': 'Girona', '18': 'Granada', '19': 'Guadalajara', '20': 'Gipuzkoa', '21': 'Huelva', '22': 'Huesca', '23': 'Jaén', '24': 'León', '25': 'Lleida', '26': 'La Rioja', '27': 'Lugo', '28': 'Madrid', '29': 'Málaga', '30': 'Murcia', '31': 'Navarra', '32': 'Ourense', '33': 'Asturias', '34': 'Palencia', '35': 'Las Palmas', '36': 'Pontevedra', '37': 'Salamanca', '38': 'Santa Cruz de Tenerife', '39': 'Cantabria', '40': 'Segovia', '41': 'Sevilla', '42': 'Soria', '43': 'Tarragona', '44': 'Teruel', '45': 'Toledo', '46': 'Valencia', '47': 'Valladolid', '48': 'Bizkaia', '49': 'Zamora', '50': 'Zaragoza', '51': 'Ceuta', '52': 'Melilla'}
PM = "https://puntomuerto.es/api/"
PM_KEYS = {"g95e5": "Gasolina 95 E5", "g98e5": "Gasolina 98 E5", "gasoleo-a": "Gasoleo A",
           "gasoleo-premium": "Gasoleo Premium", "glp": "Gases licuados del petróleo", "gnc": "Gas Natural Comprimido"}


def fdate(f):
    """'dd/mm/yyyy HH:MM:SS' -> (yyyy, mm, dd, HH, MM) para comparar."""
    import re as _re
    m = _re.match(r"(\d{2})/(\d{2})/(\d{4})(?: (\d{2}):(\d{2}))?", f or "")
    return (m.group(3), m.group(2), m.group(1), m.group(4) or "00", m.group(5) or "00") if m else ("0",)


def from_puntomuerto(cat):
    """Precios de Punto Muerto (sincroniza con el Geoportal cada 30 min); la ficha de cada gasolinera
    (provincia, dirección, horario) sale del catálogo de Gasolina hoy."""
    info = json.loads(curl(PM + "precio-combustible?producto=diesel", 40))
    fd = str(info.get("fechaDatos") or "")
    print("Punto Muerto: fechaDatos", fd, flush=True)
    import re as _re
    m2 = _re.match(r"(\d{2})/(\d{2})/(\d{4})(?: (\d{2}):(\d{2}))?", fd)
    if m2: fd = "%s-%s-%s" % (m2.group(3), m2.group(2), m2.group(1)) + (" %s:%s" % (m2.group(4), m2.group(5)) if m2.group(4) else "")
    m = _re.match(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?", fd)
    if not m: raise RuntimeError("sin fecha: " + fd[:40])
    if m.group(4):
        hh, mi = m.group(4), m.group(5)
    else:
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc) + timedelta(hours=1)  # hora peninsular (invierno)
        hh, mi = ("%02d" % now.hour, "%02d" % (now.minute // 30 * 30)) if now.strftime("%Y-%m-%d") == fd[:10] else ("00", "00")
    fecha = "%s/%s/%s %s:%s:00" % (m.group(3), m.group(2), m.group(1), hh, mi)
    if fdate(fecha) <= fdate(cat["Fecha"]):
        print("Punto Muerto no es más reciente que la copia (%s)" % cat["Fecha"], flush=True)
        return None
    seen, out, calls = {}, [], [0]

    def box(w, s, e, n, depth=0):
        calls[0] += 1
        if calls[0] > 400: raise RuntimeError("demasiadas peticiones")
        url = PM + "gasolineras?minLng=%.4f&minLat=%.4f&maxLng=%.4f&maxLat=%.4f&limit=1000" % (w, s, e, n)
        r = json.loads(curl(url, 60))
        est = r.get("estaciones") or []
        time.sleep(0.3)
        if len(est) >= 1000 and depth < 8:
            mx, my = (w + e) / 2, (s + n) / 2
            for bb in ((w, s, mx, my), (mx, s, e, my), (w, my, mx, n), (mx, my, e, n)): box(*bb, depth + 1)
            return
        for x in est:
            k = str(x.get("id"))
            if k not in seen: seen[k] = x
    for bb in ((-10, 35.5, -5.5, 40), (-5.5, 35.5, -1, 40), (-1, 35.5, 4.5, 40), (-10, 40, -5.5, 44.5),
               (-5.5, 40, -1, 44.5), (-1, 40, 4.5, 44.5), (-18.5, 27, -13, 29.6), (-5.5, 35.1, -2.8, 35.5)):
        box(*bb)
    byid = {e["IDEESS"]: e for e in cat["ListaEESSPrecio"]}
    grid = {}
    for e in cat["ListaEESSPrecio"]:
        try:
            la, lo = float(e["Latitud"].replace(",", ".")), float(e["Longitud (WGS84)"].replace(",", "."))
            grid.setdefault((int(la * 4), int(lo * 4)), []).append((la, lo, e["IDProvincia"]))
        except ValueError:
            pass
    def near(la, lo):
        best = (9e9, "")
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for a, b2, pid in grid.get((int(la * 4) + di, int(lo * 4) + dj), ()):
                    d = (a - la) ** 2 + (b2 - lo) ** 2
                    if d < best[0]: best = (d, pid)
        return best[1]
    hit = 0
    for k, x in seen.items():
        pr = x.get("precios") or {}
        prices = {}
        for pk, mk in PM_KEYS.items():
            v = pr.get(pk)
            try:
                v = float(str(v).replace(",", "."))
            except (TypeError, ValueError):
                continue
            if v > 0: prices["Precio " + mk] = ("%.3f" % v).replace(".", ",")
        if not prices: continue
        if k in byid:
            hit += 1
            e = {kk: vv for kk, vv in byid[k].items() if not kk.startswith("Precio ")}
        else:
            la, lo = float(x["lat"]), float(x["lng"])
            e = {"IDEESS": k, "Rótulo": x.get("rotulo") or "", "Dirección": x.get("direccion") or "", "Localidad": x.get("localidad") or "",
                 "Municipio": x.get("localidad") or "", "Provincia": "", "IDProvincia": near(la, lo), "IDMunicipio": "", "C.P.": "",
                 "Horario": "", "Latitud": ("%.6f" % la).replace(".", ","), "Longitud (WGS84)": ("%.6f" % lo).replace(".", ",")}
            from_pid = e["IDProvincia"]
            e["Provincia"] = PNAME.get(from_pid, "")
        e.update(prices)
        out.append(e)
    print("Punto Muerto: %d gasolineras (%d peticiones), %d con ficha de Gasolina hoy" % (len(out), calls[0], hit), flush=True)
    if len(out) < 0.7 * len(cat["ListaEESSPrecio"]) or hit < len(out) * 0.6: raise RuntimeError("datos incompletos o identificadores distintos")
    return {"Fecha": fecha, "ListaEESSPrecio": out}


def download():
    try:
        j = json.loads(curl(URL, 150, 15).decode("utf-8"))
        if len(j.get("ListaEESSPrecio") or []) > 5000:
            print("Ministerio: datos de", j.get("Fecha"), flush=True)
            return j, "Ministerio para la Transición Ecológica y el Reto Demográfico"
        print("Ministerio: respuesta incompleta", flush=True)
    except Exception as e:
        print("Ministerio no disponible desde aquí:", str(e)[:200], flush=True)
    cat, src = None, ""
    for i in range(3):
        try:
            cat, src = from_csv()
            if len(cat["ListaEESSPrecio"]) > 5000: break
            print("Gasolina hoy: respuesta incompleta", len(cat["ListaEESSPrecio"]), flush=True)
        except Exception as e:
            print("Gasolina hoy intento", i + 1, "fallido:", str(e)[:200], flush=True)
        cat = None
        time.sleep(20 * (i + 1))
    if cat is None: raise SystemExit("No se ha podido descargar ninguna fuente")
    print("Gasolina hoy: datos de", cat["Fecha"], flush=True)
    try:
        j = from_puntomuerto(cat)
        if j: return j, "Punto Muerto (puntomuerto.es) y Gasolina hoy (preciosgasolina.es), con datos del Ministerio para la Transición Ecológica y el Reto Demográfico"
    except Exception as e:
        print("Punto Muerto no disponible:", str(e)[:200], flush=True)
    return cat, src


def dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def main():
    out = sys.argv[1]
    if len(sys.argv) > 2:
        j, src = json.load(open(sys.argv[2], encoding="utf-8")), "fichero"
    else:
        j, src = download()
    MINISTERIO = src.startswith("Ministerio")
    lst = j.get("ListaEESSPrecio") or []
    if len(lst) < 5000:
        raise SystemExit("Respuesta incompleta: %d gasolineras" % len(lst))
    fecha = j.get("Fecha", "")
    base = {"Fecha": fecha, "Nota": "Copia de respaldo. Fuente: " + src, "ResultadoConsulta": "OK"}
    try:
        prev = json.load(open(os.path.join(out, "gas", "meta.json"), encoding="utf-8"))
        if prev.get("fecha") == fecha and prev.get("fuente") == src and os.environ.get("FORCE") != "1":
            print("Sin cambios desde la última copia (%s)" % fecha); open(os.path.join(out, ".sin-cambios"), "w").close(); return
    except Exception:
        pass
    gas = os.path.join(out, "gas")
    for d in ("p", "es"):
        shutil.rmtree(os.path.join(gas, d), ignore_errors=True)
    prov, es = {}, {f: [] for f in PKEY}
    for e in lst:
        st = {k: e.get(k, "") for k in KEEP}
        prices = {k: v for k, v in e.items() if k.startswith("Precio ") and v}
        prov.setdefault(e.get("IDProvincia", ""), []).append(dict(st, **prices))
        for f, k in PKEY.items():
            v = e.get("Precio " + k)
            if v: es[f].append(dict(st, PrecioProducto=v))
    for pid, l in prov.items():
        if pid: dump(os.path.join(gas, "p", pid + ".json"), dict(base, ListaEESSPrecio=l))
    for f, l in es.items():
        if l: dump(os.path.join(gas, "es", "%d.json" % f), dict(base, ListaEESSPrecio=l))
    # historial: un fichero por día, provincia y combustible
    try:
        day = datetime.datetime.strptime(fecha.split(" ")[0], "%d/%m/%Y").date()
    except ValueError:
        day = datetime.date.today()
    hd = os.path.join(gas, "h", day.strftime("%d-%m-%Y"))
    for pid, l in prov.items():
        for f in HIST:
            k = "Precio " + PKEY[f]
            rows = [{"IDEESS": s["IDEESS"], "Rótulo": s["Rótulo"], "PrecioProducto": s[k]} for s in l if s.get(k)]
            if rows and pid: dump(os.path.join(hd, "%s_%d.json" % (pid, f)), dict(base, ListaEESSPrecio=rows))
    # completa poco a poco los días anteriores con la API histórica del Ministerio (unas 90 consultas por ejecución)
    budget = int(os.environ.get("HIST_BUDGET", "90")) if MINISTERIO else 0
    for back in range(1, DAYS):
        if budget <= 0: break
        d = day - datetime.timedelta(days=back); ds = d.strftime("%d-%m-%Y")
        for f in HIST:
            for pid in sorted(p for p in prov if p):
                if budget <= 0: break
                fp = os.path.join(gas, "h", ds, "%s_%d.json" % (pid, f))
                if os.path.exists(fp) or os.path.exists(fp + ".vacio"): continue
                budget -= 1
                r = subprocess.run(["curl", "-sS", "--compressed", "-m", "60", "-H", "Accept: application/json",
                                    URL.replace("EstacionesTerrestres/", "EstacionesTerrestresHist/FiltroProvinciaProducto/%s/%s/%d" % (ds, pid, f))], capture_output=True)
                try:
                    jj = json.loads(r.stdout.decode("utf-8"))
                    rows = [{"IDEESS": e.get("IDEESS"), "Rótulo": e.get("Rótulo", ""), "PrecioProducto": e.get("PrecioProducto")} for e in jj.get("ListaEESSPrecio") or [] if e.get("PrecioProducto")]
                    if rows: dump(fp, dict(base, Fecha=jj.get("Fecha", ds), ListaEESSPrecio=rows))
                    else: dump(fp + ".vacio", {})
                except Exception:
                    pass
                time.sleep(0.25)
    old = day - datetime.timedelta(days=DAYS)
    for name in os.listdir(os.path.join(gas, "h")):
        try:
            if datetime.datetime.strptime(name, "%d-%m-%Y").date() < old:
                shutil.rmtree(os.path.join(gas, "h", name))
        except ValueError:
            pass
    dump(os.path.join(gas, "meta.json"), {"fecha": fecha, "generated": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
                                          "n": len(lst), "fuente": src, "dias": sorted(os.listdir(os.path.join(gas, "h")))})
    print("Hecho: %d gasolineras, %d provincias, fecha %s, fuente: %s" % (len(lst), len(prov), fecha, src))


if __name__ == "__main__":
    main()
