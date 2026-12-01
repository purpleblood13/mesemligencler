"""Sayfa başına paylaşım (Open Graph) kartlarını üretir: og/<sayfa>.jpg, 1200x630.

Neden: tek bir og.jpg her bağlantıda aynı görünüyordu. Kartlar scripts/og/card.html şablonundan,
sitenin yazı tipleri, renkleri ve js/data.js verisiyle çizilir; Pillow sitedeki woff2 yazı tiplerinin
Türkçe karakterlerini (ayrı alt kümelerde) birlikte basamadığı için görüntüyü başsız Edge/Chrome alır.

Günlük güncelleme: .github/workflows/og.yml her sabah kartları yeniden üretir; yalnızca görünümü
değişen kart (ör. yeni kayıp, haber, önerge, mektup) commit'lenir. Sayfaların og:image adresindeki ?h=
sürümü build_chrome.py ile kartın içeriğinden hesaplanır.

Kullanım:
    python scripts/og/make_cards.py            # bütün sayfalar
    python scripts/og/make_cards.py kayiplar   # tek sayfa
Gerekenler: Microsoft Edge ya da Google Chrome, Pillow.
"""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "scripts" / "og" / "card.html"
OUT_DIR = ROOT / "og"
PAGES = ["index", "biz-kimiz", "kayiplar", "mektuplar", "haberler", "onergeler", "akis", "iletisim"]
WIDTH, HEIGHT = 1200, 630
# Kartın çizilmiş HTML'inin özeti. Aynıysa görüntü yeniden alınmaz: aynı kart iki çizimde birkaç piksel
# farklı çıkabildiği için günlük iş her gün gereksiz commit atardı.
MANIFEST = OUT_DIR / "kartlar.json"
BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "msedge", "google-chrome", "chromium", "chrome",
]


def browser():
    for b in BROWSERS:
        path = b if Path(b).exists() else shutil.which(b)
        if path:
            return path
    sys.exit("Edge ya da Chrome bulunamadı.")


def chrome(exe, tmp, page, *args):
    extra = ["--no-sandbox"] if sys.platform.startswith("linux") else []  # Actions sunucusunda gerekli
    url = TEMPLATE.as_uri() + f"?p={page}"
    return subprocess.run([exe, *extra, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                           "--force-device-scale-factor=1", "--allow-file-access-from-files",
                           f"--window-size={WIDTH},{HEIGHT}", "--virtual-time-budget=4000",
                           f"--user-data-dir={Path(tmp) / 'profile'}", *args, url],
                          check=True, capture_output=True, timeout=120)


def render(exe, page, tmp, manifest):
    """Kartı çizer; içeriği değişmediyse dosyaya dokunmaz. Değiştiyse True."""
    dom = chrome(exe, tmp, page, "--dump-dom").stdout
    key = hashlib.sha1(dom).hexdigest()
    out = OUT_DIR / f"{page}.jpg"
    if out.exists() and manifest.get(page) == key:
        print(f"{out.relative_to(ROOT)} değişmedi")
        return False
    png = Path(tmp) / f"{page}.png"
    chrome(exe, tmp, page, f"--screenshot={png}")
    img = Image.open(png).convert("RGB")
    if img.size != (WIDTH, HEIGHT):
        img = img.crop((0, 0, WIDTH, HEIGHT))
    img.save(out, "JPEG", quality=88, optimize=True, progressive=True)
    manifest[page] = key
    print(f"{out.relative_to(ROOT)} yazıldı, {out.stat().st_size // 1024} KB")
    return True


def main():
    pages = sys.argv[1:] or PAGES
    OUT_DIR.mkdir(exist_ok=True)
    exe = browser()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}
    with tempfile.TemporaryDirectory() as tmp:
        changed = [page for page in pages if render(exe, page, tmp, manifest)]
    if changed:
        MANIFEST.write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    main()
