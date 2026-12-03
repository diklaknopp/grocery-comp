#!/usr/bin/env python3
"""השוואת מחירי סל קבוע בין רשתות - כלי אישי.

מוריד את קבצי שקיפות המחירים (לפי חוק המזון) של ויקטורי, טיב טעם, רמי לוי, קרפור, שופרסל, יוחננוף, אושר עד וחצי חינם,
מחפש בהם את המוצרים שב-basket.txt, ויוצר דף report.html עם ההשוואה.
משתמש רק בכלים שמגיעים עם Python ועם ה-Mac (בלי התקנות).
"""
import datetime
import gzip
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from ftplib import FTP_TLS

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

CHAINS = [
    {"key": "victory", "name": "ויקטורי", "kind": "laib",
     "ids": ["7290696200003", "7290058103393"]},
    {"key": "tivtaam", "name": "טיב טעם", "kind": "cerberus",
     "user": "TivTaam", "ids": ["7290873255550"]},
    {"key": "ramilevy", "name": "רמי לוי", "kind": "cerberus",
     "user": "RamiLevi", "ids": ["7290058140886"]},
    {"key": "carrefour", "name": "קרפור", "kind": "publishprice",
     "url": "https://prices.carrefour.co.il/", "ids": ["7290055700007"]},
    {"key": "shufersal", "name": "שופרסל", "kind": "publishprice",
     "url": "https://prices.shufersal.co.il/", "ids": ["7290027600007"]},
    {"key": "yochananof", "name": "יוחננוף", "kind": "cerberus",
     "user": "yohananof", "ids": ["7290803800003"]},  # approximate EDI, verify
    {"key": "osherad", "name": "אושר עד", "kind": "cerberus",
     "user": "OsherAd", "ids": ["7290103152017"]},   # approximate, verify
    {"key": "hazi", "name": "חצי חינם", "kind": "publishprice",
     "url": "https://shop.hazi-hinam.co.il/Prices", "ids": ["7290700100008"]},  # approximate
]
ONLINE_WORDS = ["אינטרנט", "אונליין", "און ליין", "און-ליין", "online", "web",
                "משלוח", "דיגיטל", "ליקוט", "מרלוג", "https://"]
TEL_AVIV = ("5000", "תל אביב", "תל-אביב")
FTP_HOST = "url.retail.publishedprices.co.il"
FNAME_RE = re.compile(r"(?i)(storesfull|stores|store|pricefull|price|promofull|promo)"
                      r"(\d{13})-(\d{1,4})(?:-(\d{1,4}))?-(\d{8,14})(?:-(\d{4,6}))?")


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- downloads
def http_get(url, timeout=180):
    """Download with the Mac's curl (uses the system certificates); fall back to urllib."""
    if shutil.which("curl"):
        r = subprocess.run(["curl", "-sSL", "--fail", "-m", str(timeout), "-A", UA, url],
                           capture_output=True)
        if r.returncode == 0:
            return r.stdout
        err = r.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"curl failed for {url}: {err}")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_fname(name):
    m = FNAME_RE.search(name)
    if not m:
        return None
    kind = m.group(1).lower()
    kind = "stores" if kind.startswith("store") else kind
    # names look like Price<chain>-<store>-<date> or Price<chain>-<subchain>-<store>-<date>-<time>
    store = m.group(4) if m.group(4) else m.group(3)
    return {"kind": kind, "chain": m.group(2), "store": int(store),
            "ts": m.group(5) + (m.group(6) or "")}


class Source:
    """Lists the files a chain publishes and downloads one of them."""

    def __init__(self, chain):
        self.chain = chain
        self.files = []  # list of (name, info, handle)
        self.raw = []    # every file name the site showed (for troubleshooting)
        self.ftp = None

    def list(self):
        kind = self.chain["kind"]
        if kind == "cerberus":
            ftp = FTP_TLS(FTP_HOST, self.chain["user"], "", timeout=90)
            ftp.trust_server_pasv_ipv4_address = True
            try:
                names = [n for n, f in ftp.mlsd() if f.get("type") == "file"]
            except Exception:  # server without MLSD
                names = ftp.nlst()
            ftp.quit()
            for n in names:
                self._add(n, n)
        elif kind == "laib":
            errors = []
            for cid in self.chain["ids"]:
                try:
                    raw = http_get(f"https://laibcatalog.co.il/webapi/api/getfiles?edi={cid}", 90)
                except RuntimeError as e:  # this chain id has no files right now
                    errors.append(str(e))
                    continue
                for e in json.loads(raw.decode("utf-8")):
                    fn = e.get("fileName") or ""
                    if fn:
                        url = f"https://laibcatalog.co.il/webapi/{self.chain['ids'][0]}/{fn}"
                        self._add(fn, url)
            if errors and not self.files:
                raise RuntimeError(errors[0])
        elif kind == "publishprice":
            page = http_get(self.chain["url"], 90).decode("utf-8", "replace")
            # Classic Carrefour-style JS
            pm = re.search(r"const\s+path\s*=\s*['\"]?([^'\";\n]*)", page)
            fm = re.search(r"const\s+files\s*=\s*(\[.*?\])\s*;?\s*\n", page, re.S)
            if fm:
                path = pm.group(1).strip() if pm else ""
                files = json.loads(fm.group(1))
                base = self.chain["url"].rstrip("/")
                for e in files:
                    n = e.get("name", "")
                    self._add(n, f"{base}/{path}/{n}" if path else f"{base}/{n}")
            else:
                # Shufersal-style: direct blob links in the HTML
                links = re.findall(r'href=["\'](https://[^"\']+\.gz[^"\']*)["\']', page)
                for url in links:
                    # extract filename from URL
                    m = re.search(r'/([^/?]+\.gz)', url)
                    if m:
                        self._add(m.group(1), url.replace("&", "&"))
        os.makedirs(DATA, exist_ok=True)
        with open(os.path.join(DATA, f"filelist_{self.chain['key']}.txt"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(sorted(self.raw)))
        return self.files

    def list_branch(self, store):
        """Victory's site may list a branch's price files only when asked for that branch."""
        if self.chain["kind"] != "laib":
            return
        for cid in self.chain["ids"]:
            for num in (store, f"{store:03d}"):
                try:
                    raw = http_get("https://laibcatalog.co.il/webapi/api/getfiles"
                                   f"?edi={cid}&branchNumber={num}", 90)
                except RuntimeError:
                    continue
                for e in json.loads(raw.decode("utf-8")):
                    fn = e.get("fileName") or ""
                    if fn and fn not in self.raw:
                        self._add(fn, f"https://laibcatalog.co.il/webapi/{self.chain['ids'][0]}/{fn}")
        with open(os.path.join(DATA, f"filelist_{self.chain['key']}.txt"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(sorted(self.raw)))

    def _add(self, name, handle):
        self.raw.append(name)
        info = parse_fname(name)
        if info:
            self.files.append((name, info, handle))

    def latest(self, kind, store=None):
        cands = [f for f in self.files if f[1]["kind"] == kind
                 and (store is None or f[1]["store"] == store)]
        if not cands:
            return None
        return max(cands, key=lambda f: (f[1]["chain"] in self.chain["ids"], f[1]["ts"]))

    def download(self, entry):
        name, _info, handle = entry
        os.makedirs(DATA, exist_ok=True)
        local = os.path.join(DATA, f"{self.chain['key']}_{os.path.basename(name)}")
        if os.path.exists(local) and os.path.getsize(local) > 0:
            with open(local, "rb") as fh:
                return fh.read()
        if self.chain["kind"] == "cerberus":
            buf = io.BytesIO()
            ftp = FTP_TLS(FTP_HOST, self.chain["user"], "", timeout=180)
            ftp.trust_server_pasv_ipv4_address = True
            ftp.retrbinary("RETR " + handle, buf.write)
            ftp.quit()
            content = buf.getvalue()
        else:
            content = http_get(handle)
        with open(local, "wb") as fh:
            fh.write(content)
        return content


# ---------------------------------------------------------------- XML parsing
def unpack(content):
    if content[:2] == b"\x1f\x8b":
        return gzip.decompress(content)
    if content[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            return z.read(z.namelist()[0])
    return content


def parse_xml(content):
    data = unpack(content)
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        for enc in ("utf-16", "utf-8-sig", "cp1255"):
            try:
                text = data.decode(enc)
                text = re.sub(r"^<\?xml[^>]*\?>", "", text.strip())
                return ET.fromstring(text)
            except (UnicodeDecodeError, ET.ParseError):
                continue
        raise


def records(root, must_have):
    """Every element whose children include all the given (lower-case) tags."""
    out = []
    for el in root.iter():
        kids = {}
        for c in el:
            tag = c.tag.split("}")[-1].lower()
            kids[tag] = (c.text or "").strip()
        if all(k in kids for k in must_have):
            out.append(kids)
    return out


def to_float(s):
    try:
        return float(str(s).replace(",", "").strip())
    except ValueError:
        return None


def price_items(root):
    items = []
    for r in records(root, ["itemcode", "itemprice"]):
        price = to_float(r.get("itemprice"))
        if not price or price <= 0:
            continue
        name = r.get("itemname") or r.get("itemnm") or r.get("manufactureritemdescription") or ""
        weighted = r.get("bisweighted", "0").strip() in ("1", "true", "True")
        unit = (r.get("unitqty", "") + " " + r.get("unitofmeasure", "")).strip()
        qty = to_float(r.get("quantity", ""))
        ppk = None
        if weighted:
            ppk = price
        elif qty and qty > 0:
            u = unit.replace('"', "").replace("'", "").replace("׳", "").replace("״", "").lower()
            if any(w in u for w in ("גר", "מל", "מיליליטר", "gr", "ml")):
                ppk = price / (qty / 1000)
            elif any(w in u for w in ("קג", "קילו", "ליטר", "kg", "lt")):
                ppk = price / qty
        items.append({"code": r.get("itemcode"), "name": name,
                      "maker": r.get("manufacturername", ""), "price": price,
                      "weighted": weighted, "ppk": ppk})
    return items


def promotions(root, today=None):
    """Promotions valid today, as {barcode: [promo, ...]}.
    Handles both layouts the chains use: one price for the whole promotion,
    or a price per item inside <Groups>/<PromotionItems>."""
    today = today or datetime.date.today().isoformat()

    def kids_of(el):
        return {c.tag.split("}")[-1].lower(): (c.text or "").strip() for c in el}

    out = {}
    for el in root.iter():
        head = kids_of(el)
        if "promotionid" not in head:
            continue
        start = (head.get("promotionstartdate") or head.get("promotionstartdatetime") or "")[:10]
        end = (head.get("promotionenddate") or head.get("promotionenddatetime") or "")[:10]
        if (start and start > today) or (end and end < today):
            continue
        club = head.get("clubid") or head.get("clubids") or ""
        for_all = club in ("", "0") or "כלל" in club or club.startswith("0 ")
        min_purchase = to_float(head.get("minpurchaseamnt") or head.get("minpurchaseamount") or "") or 0
        for g in el.iter():
            if g.tag.split("}")[-1].lower() == "group":
                gk = kids_of(g)
                min_purchase = max(min_purchase, to_float(gk.get("minpurchaseamount") or "") or 0)
        for it in el.iter():
            ik = kids_of(it)
            code = ik.get("itemcode")
            if not code or it is el:
                continue
            price = to_float(ik.get("discountedprice") or head.get("discountedprice") or "")
            if not price or price <= 0:
                continue
            min_qty = (to_float(ik.get("minqty") or "") or to_float(head.get("minqty") or "")
                       or to_float(head.get("minnoofitemofered") or "") or 1)
            weighted = (ik.get("biswighted") or ik.get("bisweighted") or
                        head.get("isweightedpromo") or "") in ("1", "true")
            out.setdefault(code, []).append({
                "desc": head.get("promotiondescription", ""), "price": price,
                "min_qty": min_qty, "for_all": for_all, "club": club, "end": end,
                "min_purchase": min_purchase, "weighted": weighted})
    return out


def best_cost(line, it):
    """(cost for the basket quantity, unit price, promo used or None) for one product."""
    qty = line["qty"] if line["qty"] > 0 else 1
    if line["by_kg"]:
        base = it["ppk"]
        best = (base * qty, base, None)
        for pr in it.get("promos", []):
            if pr["for_all"] and pr["min_purchase"] == 0 and it["weighted"] and pr["price"] < base:
                best = min(best, (pr["price"] * qty, pr["price"], pr), key=lambda b: b[0])
        return best
    base = it["price"]
    best = (base * qty, base, None)
    for pr in it.get("promos", []):
        if not pr["for_all"] or pr["min_purchase"] > 0:
            continue
        m = max(1, int(round(pr["min_qty"])))
        if pr["price"] / m >= base:
            continue
        bundles = int(qty // m)
        if bundles == 0:
            continue
        cost = bundles * pr["price"] + (qty - bundles * m) * base
        if cost < best[0]:
            best = (cost, cost / qty, pr)
    return best


def store_list(root):
    out = []
    for r in records(root, ["storeid", "storename"]):
        sid = to_float(r.get("storeid"))
        if sid is None:
            continue
        out.append({"id": int(sid), "name": r.get("storename", ""),
                    "city": r.get("city", ""), "address": r.get("address", "")})
    return out


# ---------------------------------------------------------------- basket & matching
def norm(s):
    s = (s or "").lower()
    s = re.sub(r"[׳״'\"`’‘]", "", s)
    s = re.sub(r"[,()\[\]\-_/\\+]", " ", s)
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)
    s = re.sub(r"(\d)\s*[x×\*]\s*(\d)", r"\1*\2", s)
    return " " + re.sub(r"\s+", " ", s).strip() + " "


def term_hit(alt, hay):
    alt = norm(alt).strip()
    if not alt:
        return True
    if alt.startswith("#"):  # exact barcode
        return (" " + alt + " ") in hay
    if alt[0].isdigit():
        return re.search(r"(?<![\d.])" + re.escape(alt) + r"(?![\d.])", hay) is not None
    if re.fullmatch(r"[a-z]", alt):  # single latin letter like L: whole word only
        return re.search(r"(?<![a-z])" + alt + r"(?![a-z])", hay) is not None
    return alt in hay


def load_basket():
    path = os.path.join(HERE, "basket.txt")
    if not os.path.exists(path):
        log("No basket.txt — running price sync only")
        return []
    lines = []
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            raw = raw.strip()
            if not raw or raw.startswith("#"):
                continue
            shown = re.search(r"\[(.*?)\]", raw)
            raw = re.sub(r"\[.*?\]", "", raw)
            parts = [p.strip() for p in raw.split("|")]
            while len(parts) < 4:
                parts.append("")
            qty_txt, inc, exc, sub = parts[0], parts[1], parts[2], parts[3]
            by_kg = "ק" in qty_txt
            qty = to_float(re.sub(r"[^\d.]", "", qty_txt)) or 0
            label = shown.group(1) if shown else " ".join(t.split("/")[0] for t in inc.split())
            lines.append({"label": label, "qty": qty, "by_kg": by_kg,
                          "include": [t.split("/") for t in inc.split()],
                          "exclude": exc.split(),
                          "subst": [t.split("/") for t in sub.split()]})
    return lines


def pick(line, items):
    """Cheapest of the given items for this basket line."""
    cands = []
    for it in items:
        if (line["by_kg"] and it["ppk"]) or (not line["by_kg"] and not it["weighted"]):
            cands.append((best_cost(line, it), it))
    if not cands:
        return None
    cands.sort(key=lambda c: c[0][0])
    (cost, unit_price, promo), best = cands[0]
    regular = best["ppk"] if line["by_kg"] else best["price"]
    clubs = [p for p in best.get("promos", []) if not p["for_all"]]
    return {"item": best, "unit": unit_price, "regular": regular, "promo": promo,
            "club_promos": clubs, "cost": cost if line["qty"] > 0 else 0,
            "others": len(cands) - 1, "codes": {c[1]["code"] for c in cands}}


def match(line, items, include=None):
    """Cheapest product matching the line; if none, the substitute (4th column), if given."""
    include = include or line["include"]
    cands = []
    for it in items:
        hay = norm(it["name"] + " " + it["maker"]) + "#" + str(it["code"]).strip() + " "
        if not all(any(term_hit(a, hay) for a in alts) for alts in include):
            continue
        if any(term_hit(x, hay) for x in line["exclude"]):
            continue
        cands.append(it)
    m = pick(line, cands)
    if not m and line.get("subst") and include is line["include"]:
        m = match(line, items, line["subst"])
        if m:
            m["substitute"] = True
    return m


def cross_fill(basket, results):
    """Some chains cut product names short. If a product was found by words in one chain,
    look for the same barcode in the chains where the words didn't match."""
    for i, line in enumerate(basket):
        codes = set()
        for r in results:
            m = r.get("matches", {}).get(i)
            if m and not m.get("substitute"):
                codes |= m["codes"]
        for r in results:
            cur = r.get("matches", {}).get(i)
            if r.get("items") and (not cur or cur.get("substitute")) and codes:
                m = pick(line, [it for it in r["items"] if it["code"] in codes])
                if m:
                    m["via_barcode"] = True
                    r["matches"][i] = m


# ---------------------------------------------------------------- settings
def load_settings():
    """settings.txt lines like:  ויקטורי = 12   (store number to use)."""
    out = {}
    p = os.path.join(HERE, "settings.txt")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.strip()
                if "=" in raw and not raw.startswith("#"):
                    k, v = [x.strip() for x in raw.split("=", 1)]
                    if v.isdigit():
                        out[k] = int(v)
    return out


# ---------------------------------------------------------------- main per chain
def run_chain(chain, basket, settings):
    res = {"chain": chain, "error": None, "store": None, "candidates": [],
           "file": None, "matches": {}}
    log(f"\n== {chain['name']} ==")
    src = Source(chain)
    src.list()
    log(f"  files listed: {len(src.files)}")
    stores = []
    st = src.latest("stores")
    if st:
        try:
            stores = store_list(parse_xml(src.download(st)))
        except Exception as e:  # noqa: BLE001
            log(f"  could not read stores file: {e}")
    res["all_stores"] = stores
    res["candidates"] = [s for s in stores
                         if any(w.lower() in (s["name"] + " " + s["address"]).lower()
                                for w in ONLINE_WORDS)]
    # prefer an online/picking store in Tel Aviv
    cname = chain["name"].replace(" ", "")
    res["candidates"].sort(key=lambda s: (
        0 if any(t in s["city"] + " " + s["name"] for t in TEL_AVIV) else 1,
        0 if cname in (s["name"] + s["address"]).replace(" ", "") or chain["key"] in s["address"].lower() else 1))
    sid = settings.get(chain["name"])
    if sid is None and res["candidates"]:
        sid = res["candidates"][0]["id"]
    if sid is None:
        res["error"] = ("לא מצאתי סניף אינטרנט ברשימת הסניפים. "
                        "צריך לבחור סניף ידנית (ראו רשימת סניפים בסוף הדף).")
        return res
    res["store"] = next((s for s in stores if s["id"] == sid),
                        {"id": sid, "name": f"סניף {sid}", "city": "", "address": ""})
    pf = src.latest("pricefull", sid) or src.latest("price", sid)
    if not pf:
        src.list_branch(sid)
        pf = src.latest("pricefull", sid) or src.latest("price", sid)
    if not pf:  # some chains file prices under another number shown in the store name
        for alt in re.findall(r"\d{2,5}", res["store"]["name"]):
            pf = src.latest("pricefull", int(alt)) or src.latest("price", int(alt))
            if pf:
                break
    if not pf:
        res["error"] = f"לא נמצא קובץ מחירים לסניף {sid}."
        return res
    res["file"] = pf[0]
    log(f"  store {sid}: {res['store']['name']} | file {pf[0]}")
    items = price_items(parse_xml(src.download(pf)))
    log(f"  products in file: {len(items)}")
    promo_entry = src.latest("promofull", pf[1]["store"]) or src.latest("promo", pf[1]["store"])
    res["promo_file"] = promo_entry[0] if promo_entry else None
    if promo_entry:
        try:
            promos = promotions(parse_xml(src.download(promo_entry)))
            for it in items:
                it["promos"] = promos.get(str(it["code"]).strip(), [])
            log(f"  products with promotions: {sum(1 for it in items if it['promos'])}")
        except Exception as e:  # noqa: BLE001
            log(f"  could not read promotions: {e}")
            res["promo_file"] = None
    res["items"] = items
    for i, line in enumerate(basket):
        res["matches"][i] = match(line, items)
    return res


# ---------------------------------------------------------------- report
def money(x):
    return f"₪{x:,.2f}"


def build_report(basket, results):
    esc = html.escape
    ok = [r for r in results if not r["error"]]
    totals = []
    for r in ok:
        tot = sum(m["cost"] for i, m in r["matches"].items() if m and basket[i]["qty"] > 0)
        found = sum(1 for i, m in r["matches"].items() if m and basket[i]["qty"] > 0)
        totals.append((tot, found, r))
    needed = sum(1 for b in basket if b["qty"] > 0)
    totals.sort(key=lambda t: (-t[1], t[0]))

    rows = []
    for tot, found, r in totals:
        note = "" if found == needed else f" (חסרים {needed - found} מוצרים, הסכום חלקי)"
        rows.append(f"<tr><td><b>{esc(r['chain']['name'])}</b></td><td class=num>{money(tot)}</td>"
                    f"<td>{found} מתוך {needed}{esc(note)}</td></tr>")
    summary = "\n".join(rows)

    head = "".join(f"<th>{esc(r['chain']['name'])}</th>" for _, _, r in totals)
    body = []
    for i, line in enumerate(basket):
        val = (lambda m: m["cost"]) if line["qty"] > 0 else (lambda m: m["unit"])
        costs = [val(r["matches"][i]) for _, _, r in totals if r["matches"].get(i)]
        best = min(costs) if costs else None
        qty = (f"{line['qty']:g} ק\"ג" if line["by_kg"] else
               ("לפעמים" if line["qty"] == 0 else f"{line['qty']:g}"))
        cells = []
        for _, _, r in totals:
            m = r["matches"].get(i)
            if not m:
                cells.append("<td class=miss>לא נמצא</td>")
                continue
            unit = (f"{money(m['unit'])} לק\"ג" if line["by_kg"] else f"{money(m['unit'])} ליח'")
            shown = m["cost"] if line["qty"] > 0 else m["unit"]
            more = f" · עוד {m['others']} אפשרויות" if m["others"] else ""
            cls = " class=best" if best is not None and abs(val(m) - best) < 0.005 and len(costs) > 1 else ""
            promo = ""
            if m.get("promo"):
                pr = m["promo"]
                until = f" (עד {pr['end'][8:10]}/{pr['end'][5:7]})" if len(pr["end"]) >= 10 else ""
                promo = (f"<div class=promo>מבצע: {esc(pr['desc'] or '')}{until}"
                         f" · מחיר רגיל {money(m['regular'])}</div>")
            if m.get("club_promos"):
                promo += "".join(f"<div class=club>למועדון בלבד: {esc(p['desc'] or '')}</div>"
                                 for p in m["club_promos"][:2])
            if m.get("substitute"):
                promo = "<div class=club>תחליף – המוצר המקורי לא נמכר כאן</div>" + promo
            cells.append(f"<td{cls}><b>{money(shown)}</b>{promo}<div class=sub>{esc(m['item']['name'])}"
                         f"</div><div class=sub>{unit}{more} · ברקוד {esc(m['item']['code'])}</div></td>")
        body.append(f"<tr><td><b>{esc(line['label'])}</b><div class=sub>כמות: {qty}</div></td>"
                    + "".join(cells) + "</tr>")

    info = []
    for r in results:
        name = esc(r["chain"]["name"])
        if r["error"]:
            info.append(f"<li><b>{name}:</b> <span class=miss>{esc(r['error'])}</span></li>")
        else:
            s = r["store"]
            pf = r.get("promo_file") or "לא נמצא קובץ מבצעים"
            info.append(f"<li><b>{name}:</b> סניף {s['id']} – {esc(s['name'])} "
                        f"{esc(s.get('city', ''))} <span class=sub>(מחירים: {esc(r['file'] or '')}"
                        f" · מבצעים: {esc(pf)})</span></li>")
    store_lists = []
    for r in results:
        if not r.get("all_stores"):
            continue
        lis = "".join(
            f"<li>{s['id']} – {esc(s['name'])} {esc(s['city'])} {esc(s['address'])}"
            f"{' <b>(נראה כמו סניף אינטרנט)</b>' if s in r['candidates'] else ''}</li>"
            for s in sorted(r["all_stores"], key=lambda s: s["id"]))
        store_lists.append(f"<details><summary>סניפי {esc(r['chain']['name'])} "
                           f"({len(r['all_stores'])})</summary><ul>{lis}</ul></details>")

    now = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")
    return f"""<!DOCTYPE html><html lang=he dir=rtl><head><meta charset=utf-8>
<title>השוואת מחירים – הסל שלי</title><style>
body{{font-family:-apple-system,Arial,sans-serif;margin:24px;color:#222;background:#fafafa}}
h1{{margin:0 0 4px}} .muted{{color:#777;font-size:14px}}
table{{border-collapse:collapse;background:#fff;margin:16px 0;width:100%}}
th,td{{border:1px solid #ddd;padding:8px;vertical-align:top;text-align:right}}
th{{background:#f0f0f5}} .num{{font-size:18px}} .sub{{font-size:12px;color:#666}}
.best{{background:#e3f6e3}} .promo{{color:#c2410c;font-size:13px;font-weight:600}}
.club{{color:#6b21a8;font-size:12px}} .miss{{color:#b00}} .summary td{{font-size:16px}}
details{{margin:6px 0}} li{{margin:3px 0}}
</style></head><body>
<h1>השוואת מחירים – הסל שלי</h1>
<div class=muted>עודכן: {now}. מחירים לפי קבצי השקיפות של הרשתות, <b>כולל מבצעים שפתוחים לכל הלקוחות</b>, בלי דמי משלוח. מבצעי מועדון מוצגים בסגול ולא נכללים בסכום.</div>
<h2>סיכום</h2><table class=summary><tr><th>רשת</th><th>סה"כ הסל</th><th>מוצרים שנמצאו</th></tr>
{summary}</table>
<h2>מוצר אחרי מוצר</h2><div class=muted>ירוק = הכי זול במוצר הזה. מתחת למחיר מופיע המוצר שנמצא, כדי לוודא שזה המוצר הנכון.</div>
<table><tr><th>מוצר</th>{head}</tr>{''.join(body)}</table>
<h2>מאיפה המחירים</h2><ul>{''.join(info)}</ul>
{''.join(store_lists)}
</body></html>"""


def clean_cache(days=3):
    """Remove price files this tool downloaded more than a few days ago."""
    if not os.path.isdir(DATA):
        return
    limit = datetime.datetime.now().timestamp() - days * 86400
    keys = tuple(c["key"] + "_" for c in CHAINS)
    for fn in os.listdir(DATA):
        p = os.path.join(DATA, fn)
        if fn.startswith(keys) and os.path.isfile(p) and os.path.getmtime(p) < limit:
            os.remove(p)


# ---------------------------------------------------------------- cloud (the phone app)
CLOUD_URL = "https://fptrietblmlgcffmtwzt.supabase.co"
CLOUD_KEY = ("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6ImZwdHJpZXRibG1sZ2NmZm10d3p0Iiwicm9sZSI6"
             "ImFub24iLCJpYXQiOjE3OTU1Mzc0NTQsImV4cCI6MjExMTExMzQ1NH0.x_bl2eV07nGdBRzRtszE6g7HLOhQoPRU3dn_svKFkFg")
CLOUD_TOKEN = "1e95_120PcZHlwPYkvbF9mtSbh86fIey"


def cloud(path, body=None, method=None):
    """Call the app's database. Uses curl so the Mac's own certificates are used."""
    url = f"{CLOUD_URL}/rest/v1/{path}"
    args = ["curl", "-sS", "--fail-with-body", "-m", "180", "-H", f"apikey: {CLOUD_KEY}",
            "-H", f"Authorization: Bearer {CLOUD_KEY}", "-H", "Content-Type: application/json"]
    tmp = None
    if body is not None:
        tmp = os.path.join(DATA, "_upload.json")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(body, fh, ensure_ascii=False)
        args += ["-X", method or "POST", "--data-binary", "@" + tmp]
    r = subprocess.run(args + [url], capture_output=True)
    if tmp and os.path.exists(tmp):
        os.remove(tmp)
    if r.returncode != 0:
        raise RuntimeError((r.stdout or r.stderr).decode("utf-8", "replace")[:300])
    out = r.stdout.decode("utf-8")
    return json.loads(out) if out.strip() else None


def compact_promos(promos):
    return [{"d": p["desc"], "p": p["price"], "q": p["min_qty"], "all": p["for_all"],
             "mp": p["min_purchase"], "end": p["end"], "w": p["weighted"]} for p in promos]


def cloud_sync(results):
    """Send every product's price and promotions to the phone app, then match the flexible items."""
    log("\n== Updating the phone app ==")
    done = {}
    for r in results:
        if r.get("error") or not r.get("items"):
            continue
        sk = f"{r['chain']['key']}-{r['store']['id']}"
        store = {"store_key": sk, "chain_key": r["chain"]["key"], "chain_name": r["chain"]["name"],
                 "store_id": r["store"]["id"], "store_name": r["store"]["name"],
                 "price_file": r["file"], "promo_file": r.get("promo_file")}
        rows = [{"code": str(it["code"]).strip(), "name": it["name"],
                 "norm": norm(it["name"] + " " + it["maker"]).strip(), "maker": it["maker"],
                 "price": it["price"], "ppk": it["ppk"], "weighted": it["weighted"],
                 "promos": compact_promos(it.get("promos", []))} for it in r["items"]]
        seen, uniq = set(), []
        for row in rows:  # a barcode can appear twice in a file
            if row["code"] and row["code"] not in seen:
                seen.add(row["code"])
                uniq.append(row)
        for i in range(0, len(uniq), 2500):
            cloud("rpc/gc_upload", {"p_token": CLOUD_TOKEN, "p_store": store,
                                    "p_rows": uniq[i:i + 2500], "p_first": i == 0})
        done[sk] = r["items"]
        log(f"  {r['chain']['name']}: {len(uniq)} products sent")
    if not done:
        return
    profiles = {p["id"]: p for p in cloud("gc_profiles?select=id,stores")}
    for item in cloud("gc_items?select=id,profile,qty,by_kg,words&words=not.is.null"):
        w = item["words"] or {}
        line = {"qty": float(item["qty"]), "by_kg": item["by_kg"],
                "include": w.get("include", []), "exclude": w.get("exclude", []), "subst": []}
        resolved = {}
        for sk in profiles.get(item["profile"], {}).get("stores", []):
            if sk in done:
                codes = []
                for it in done[sk]:
                    hay = norm(it["name"] + " " + it["maker"]) + "#" + str(it["code"]).strip() + " "
                    if all(any(term_hit(a, hay) for a in alts) for alts in line["include"]) and \
                            not any(term_hit(x, hay) for x in line["exclude"]):
                        if (line["by_kg"] and it["ppk"]) or (not line["by_kg"] and not it["weighted"]):
                            codes.append(str(it["code"]).strip())
                resolved[sk] = codes[:60]
        union = {c for codes in resolved.values() for c in codes}
        for sk, codes in resolved.items():  # names cut short in one chain: borrow barcodes from the others
            if not codes:
                have = {str(it["code"]).strip() for it in done[sk]}
                resolved[sk] = sorted(union & have)[:60]
        cloud("rpc/gc_set_resolved", {"p_token": CLOUD_TOKEN, "p_item": item["id"], "p_resolved": resolved})
    log("  phone app updated")


def main():
    clean_cache()
    basket = load_basket()
    settings = load_settings()
    log(f"Basket: {len(basket)} items")
    results = []
    for chain in CHAINS:
        try:
            results.append(run_chain(chain, basket, settings))
        except Exception as e:  # noqa: BLE001
            log(f"  ERROR: {e}")
            with open(os.path.join(HERE, "errors.log"), "a", encoding="utf-8") as fh:
                fh.write(f"\n--- {datetime.datetime.now()} {chain['key']}\n{traceback.format_exc()}")
            results.append({"chain": chain, "error": f"שגיאה בהורדה: {e}", "store": None,
                            "candidates": [], "file": None, "matches": {}, "all_stores": []})
    cross_fill(basket, results)
    try:
        cloud_sync(results)
    except Exception as e:  # noqa: BLE001
        log(f"  could not update the phone app: {e}")
        with open(os.path.join(HERE, "errors.log"), "a", encoding="utf-8") as fh:
            fh.write(f"\n--- {datetime.datetime.now()} cloud\n{traceback.format_exc()}")
    if basket:
        out = os.path.join(HERE, "report.html")
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(build_report(basket, results))
        log(f"\nDone. Report: {out}")
    else:
        log("\nDone. Price sync only (no basket).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
