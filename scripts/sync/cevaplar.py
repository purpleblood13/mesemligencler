"""Meclis Önergeleri: bakanlıkların verdiği cevapları ve önergenin son durumunu data/onergeler.json'a ekler.

Neden ayrı: cevap, önergeden aylar sonra gelir; tbmm.py ise yalnızca yeni önergelere bakar. Bu betik her
çalıştığında henüz cevabı olmayan önergelerin TBMM sayfasını yeniden okur.

TBMM cevabı taranmış PDF olarak yayımlar (metin katmanı yok), bu yüzden sayfalar OCR'dan geçer
(tesseract, Türkçe). Üst yazı, imza ve adres atılır; yalnızca cevabın kendisi alınır. OCR harf hatası
yapabildiği için sitede aslının (PDF) bağlantısı da durur.

Yazılan alanlar:
    durum   TBMM'deki son durum ("Süresi Geçtikten Sonra Cevaplandı" gibi)
    cevap   {tarih, pdf, metin: [paragraf]}; metin okunamazsa boş liste (sitede yalnızca PDF bağlantısı çıkar)

Kullanım:
    python scripts/sync/cevaplar.py [--dry-run] [--only 7/12345]
Gerekenler: pypdf, Pillow, tesseract (Türkçe dil paketiyle).
"""
import argparse
import collections
import csv
import io
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import common as c
import tbmm

DATA_FILE = tbmm.DATA_FILE
DETAIL_MARK = "Yazili-Soru-Onergesi-Detay"
DELAY_SEC = 0.5
STATUSES = ("Süresi Geçtikten Sonra Cevaplandı", "Cevaplanmadığı Gelen Kağıtlarda İlan Edildi",
            "15 Günlük Cevaplanma Süresi Devam Ediyor", "Cevaplandı")
# Cevabın başlığı: MEB "...ÖNERGESİNE İLİŞKİN BİLGİ", Aile "...İlişkin Cevap Metni", Çalışma ve Adalet "...aşağıda
# sunulmuştur." Üst yazıdaki "konuya ilişkin bilgiler Ek'te sunulmuştur" başlık değildir, o yüzden satır sonu aranır.
START = re.compile(r"ilişki?n\s*bilgi\W*$|ilişkin\s+cevap\s+metn|aşağıda\s+sunul")
# Başlıksız tek cümlelik cevap: "...sorular Bakanlığımızın görev alanında bulunmadığından cevaplandırılamamıştır."
SHORT_START = re.compile(r"^ilgi yazınız (ile|ekinde)")
COVER = re.compile(r"(ilişikte|ekte|ek'te)\s+sunul")
END = re.compile(r"bilgi(leri)?nize\s+(arz|sunul)|arz\s+ederim")
# Sayfa altı ve e-imza satırları. Yalnızca sayfanın altında aranır.
FOOTER = re.compile(r"telefon|faks|e-posta|elektronik ağ|bilgi için|kep adresi|doğrulama|güvenli elektronik|irtibat|erişebilir|"
                    r"\bpk:|çankaya|kızılay|www\.|uyap|\btel\b")
FOOTER_FROM = 0.86
INDENT = 0.035          # paragraf girintisi, sayfa genişliğine oranla
MIN_BODY_CHARS = 60
WORD = re.compile(r"\b[a-zçğıöşüâî]+\b")
CONFUSIONS = [("m", "ın"), ("m", "nı"), ("m", "ım"), ("mm", "mın"), ("mm", "nım"), ("i", "ı"), ("ı", "i"), ("rn", "m"), ("m", "rn"), ("z", "ı")]
RARE, COMMON = 3, 8     # en çok RARE kez geçen kelime, en az COMMON kez geçen haliyle düzeltilir


# ---------- OCR ----------

def page_images(pdf_bytes):
    """Her sayfanın taranmış görüntüsü; gömülü görsel tam sayfa olduğundan ayrıca çizmek gerekmez."""
    from pypdf import PdfReader
    for page in PdfReader(io.BytesIO(pdf_bytes)).pages:
        images = [i.image for i in page.images]
        if not images:
            continue
        img = max(images, key=lambda i: i.size[0] * i.size[1]).convert("L")
        yield img.rotate(-page.rotation, expand=True) if page.rotation else img


def ocr_lines(img):
    """Satırlar: [{t, x, y, x2}], yukarıdan aşağıya."""
    with tempfile.TemporaryDirectory() as tmp:
        png = Path(tmp) / "sayfa.png"
        img.save(png, dpi=(300, 300))
        try:
            out = subprocess.run(["tesseract", str(png), "-", "-l", "tur", "--psm", "4", "tsv"],
                                 check=True, capture_output=True).stdout.decode("utf-8")
        except (OSError, subprocess.CalledProcessError) as e:
            raise c.SyncError(f"tesseract çalışmadı: {e}") from e
    lines = {}
    for w in csv.DictReader(io.StringIO(out), delimiter="\t", quoting=csv.QUOTE_NONE):
        if w["level"] != "5" or not w["text"].strip():
            continue
        x, y, x2 = int(w["left"]), int(w["top"]), int(w["left"]) + int(w["width"])
        line = lines.setdefault((w["block_num"], w["par_num"], w["line_num"]), {"t": [], "x": x, "y": y, "x2": x2})
        line["t"].append(w["text"])
        line.update(x=min(line["x"], x), y=min(line["y"], y), x2=max(line["x2"], x2))
    return [{**v, "t": " ".join(v["t"])} for v in sorted(lines.values(), key=lambda v: v["y"])]


# ---------- Cevap metni ----------

def clean(text):
    """OCR'ın düzenli yaptığı hatalar ve satır sonu tireleri."""
    text = re.sub(r"\bMEŞEM", "MESEM", text)
    text = re.sub(r"(\w)- (?=[a-zçğıöşü])", r"\1", text)
    text = re.sub(r"(\w) ?[\[\]] ?(?=[a-zA-ZçğıöşüÇĞİÖŞÜ])", r"\1/", text)     # "kaza]olay" → "kaza/olay"
    text = re.sub(r"(\d\.\d) (?=\d\d\b)|(\d\.\d\d) (?=\d\b)", lambda m: m.group(1) or m.group(2), text)  # "144.3 82"
    text = re.sub(r"(\d)' (?=y[aeiı]\b)", r"\1'", text)
    text = re.sub(r"\bNo\.1u\b", "No'lu", text)
    text = re.sub(r"\bI ?I ?(?='[a-zçğıöşü])", "11", text)
    text = re.sub(r"\bI (?=(Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık|sayılı)\b)", "1 ", text)
    text = re.sub(r"(\d) '(?=[a-zçğıöşü])", r"\1'", text)
    text = text.replace("iceriW", "icerik/").replace("/wvM/", "/www/").replace("/vvww/", "/www/")
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    return re.sub(r"\s+", " ", text).strip(" \"“”'’")


def body_lines(pages):
    """Üst yazı, sayfa altı ve el yazısı notlar atılmış cevap satırları: (satır, sayfa ölçüleri)."""
    low = lambda line: c.tr_lower(line["t"])
    start = next(((p, i + 1) for p, (_, _, lines) in enumerate(pages) for i, l in enumerate(lines)
                  if START.search(low(l))), None)
    if start is None:
        start = next(((p, i) for p, (_, _, lines) in enumerate(pages) for i, l in enumerate(lines)
                      if SHORT_START.search(low(l))), None)
    if start is None:
        return []
    out = []
    for p, (width, height, lines) in enumerate(pages):
        if p < start[0]:
            continue
        lines = lines[start[1]:] if p == start[0] else lines
        # Ana metin sütunu: geniş satırların sol kenarı. El yazısı, damga ve sayfa numarası bunun dışında kalır.
        wide = [l["x"] for l in lines if l["x2"] - l["x"] > width * 0.5]
        if not wide:
            continue
        left = statistics.median(wide)
        for l in lines:
            if END.search(low(l)):
                return out
            if l["y"] > height * FOOTER_FROM and FOOTER.search(low(l)):
                continue
            if not left - width * 0.04 <= l["x"] <= left + width * 0.12 or len(re.findall(r"\w", l["t"])) < 3:
                continue
            out.append((l, width, height))
    return out


def paragraphs(pages):
    """Girintili satır yeni paragraf başlatır; tarama eğik olabildiği için girinti bir önceki satıra göre ölçülür."""
    out, left, prev = [], None, None
    for l, width, _ in body_lines(pages):
        indent = left is not None and l["x"] - left > width * INDENT
        ended = prev is not None and prev["x2"] < width * 0.75 and prev["t"].rstrip().endswith((".", ":", ";"))
        if not out or indent or ended:
            out.append(l["t"])
        else:
            out[-1] += " " + l["t"]
        if not indent:
            left = l["x"]
        elif len(out) == 1:
            left = None
        prev = l
    out = [clean(p) for p in out]
    if COVER.search(c.tr_lower(" ".join(out))) and len(out) == 1:
        return []  # yalnızca üst yazı okunabilmiş
    return [p for p in out if len(p) > 2] if sum(map(len, out)) >= MIN_BODY_CHARS else []


def vocabulary(data):
    """Önergelerdeki ve eski cevaplardaki kelimelerin geçiş sayısı."""
    return collections.Counter(w for r in data for t in [r.get("konu") or "", *(r.get("sorular") or []), *((r.get("cevap") or {}).get("metin") or [])]
                               for w in WORD.findall(t))


def fix_words(text, vocab):
    """OCR "ın/nı"yı "m", "ı"yı "i" okuyabiliyor ("kapsammda"). Nadir bir kelimenin böyle bir hali sık geçiyorsa o yazılır."""
    def fix(m):
        w = m.group(0)
        if len(w) < 4 or vocab[w] > RARE:
            return w
        variants = {w[:i] + new + w[i + len(old):] for old, new in CONFUSIONS
                    for i in range(1, len(w)) if w.startswith(old, i)}
        best = max(variants, key=lambda v: vocab[v], default=w)
        return best if vocab[best] >= COMMON and vocab[best] >= 10 * vocab[w] else w
    return WORD.sub(fix, text)


def read_answer(pdf_url, vocab):
    pages = [(img.width, img.height, ocr_lines(img)) for img in page_images(c.fetch(pdf_url))]
    return [fix_words(p, vocab) for p in paragraphs(pages)]


# ---------- TBMM sayfası ----------

def status(page):
    """(son durum, cevap tarihi, cevap PDF'i); cevap yoksa son ikisi None."""
    text = c.strip_tags(page)
    m = re.search(r"Son Durumu\s+(.*)", text)
    durum = next((s for s in STATUSES if m and m.group(1).startswith(s)), None)
    pdf = next((u for u, label in re.findall(r'<a[^>]+href="(https://cdn\.tbmm\.gov\.tr/[^"]+\.pdf)"[^>]*>(.*?)</a>', page, re.S)
                if "Cevap" in c.strip_tags(label)), None)
    # Geç cevapta "Cevap Bildiriliş Tarihi GG.AA.YYYY"; zamanında gelende tablo satırı: sıra, birleşim, birleşim tarihi, geldiği tarih.
    day = re.search(r"(?:Cevap Bildiriliş Tarihi|Geldiği Tarih Metni \d+ \d+ [\d.]{10}) (\d{2})\.(\d{2})\.(\d{4})", m.group(1)) if m and pdf else None
    return durum, "-".join(reversed(day.groups())) if day else None, pdf


def run(dry_run, only):
    data = c.load_json(DATA_FILE)
    targets = [r for r in data if DETAIL_MARK in (r.get("url") or "")
               and (r.get("esasNo") in only if only else not r.get("cevap"))]
    print(f"cevabı aranacak: {len(targets)} önerge", flush=True)
    op = tbmm.session()
    vocab = vocabulary(data)
    changed = False
    for i, rec in enumerate(targets):
        if i:
            time.sleep(DELAY_SEC)
        label = f"{rec['esasNo']} {rec['vekil']}"
        try:
            durum, day, pdf = status(c.fetch_text(rec["url"], opener=op))
            new = {"durum": durum} if durum else {}
            if pdf:
                new["cevap"] = {"tarih": day, "pdf": pdf, "metin": read_answer(pdf, vocab)}
        except c.SyncError as e:  # sonraki çalıştırmada yeniden denenir
            print(f"  ! {label}: {e}", flush=True)
            continue
        if all(rec.get(k) == v for k, v in new.items()):
            continue
        rec.update(new)
        changed = True
        text = new.get("cevap", {}).get("metin")
        print(f"  + {label}: {durum}" + (f", cevap {len(text)} paragraf" if text is not None else ""), flush=True)
        if dry_run and text:
            print("\n".join(f"      {p}" for p in text), flush=True)
    if not changed:
        print("değişiklik yok.", flush=True)
    elif dry_run:
        print("--dry-run: hiçbir şey yazılmadı.", flush=True)
    else:
        c.write_json(DATA_FILE, data)
        c.rebuild()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", nargs="*", default=[], metavar="ESAS", help="yalnızca bu esas numaraları (cevabı olsa da yeniden okur)")
    args = ap.parse_args()
    try:
        run(args.dry_run, args.only)
    except (c.SyncError, KeyError, ValueError) as e:
        print(f"HATA: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
