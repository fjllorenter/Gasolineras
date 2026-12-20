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


def download():
    for i in range(5):
        p = subprocess.run(["curl", "-sS", "--compressed", "-m", "240", "-H", "Accept: application/json", URL],
                           capture_output=True)
        if p.returncode == 0 and len(p.stdout) > 1_000_000:
            return p.stdout.decode("utf-8")
        print("Intento", i + 1, "fallido:", p.returncode, p.stderr.decode()[:300], len(p.stdout), flush=True)
        time.sleep(30 * (i + 1))
    raise SystemExit("No se ha podido descargar la API del Ministerio")


def dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def main():
    out = sys.argv[1]
    txt = open(sys.argv[2], encoding="utf-8").read() if len(sys.argv) > 2 else download()
    j = json.loads(txt)
    lst = j.get("ListaEESSPrecio") or []
    if len(lst) < 5000:
        raise SystemExit("Respuesta incompleta: %d gasolineras" % len(lst))
    fecha = j.get("Fecha", "")
    base = {"Fecha": fecha, "Nota": "Copia de los datos oficiales del Ministerio", "ResultadoConsulta": "OK"}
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
    budget = int(os.environ.get("HIST_BUDGET", "90")) if len(sys.argv) <= 2 else 0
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
                                          "n": len(lst), "dias": sorted(os.listdir(os.path.join(gas, "h")))})
    print("Hecho: %d gasolineras, %d provincias, fecha %s" % (len(lst), len(prov), fecha))


if __name__ == "__main__":
    main()
