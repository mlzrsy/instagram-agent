"""Adim 3: output/slides/*.png -> Cloudinary -> Instagram carousel.

    python src/publish.py              # config.yaml'daki dry_run'a uyar
    python src/publish.py --dry-run    # ne olursa olsun PAYLASMAZ
    python src/publish.py --live       # dry_run: true olsa bile bu sefer PAYLASIR

Akis (Instagram Content Publishing API):
  1) Her gorsel herkese acik bir URL'ye yuklenir (Cloudinary, JPEG'e cevrilir)
  2) Her gorsel icin bir "carousel item" container olusturulur
  3) Bu container'lari iceren CAROUSEL container olusturulur (caption + AI etiketi)
  4) media_publish ile yayinlanir
"""
import base64
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

import certifi
import cloudinary
import cloudinary.uploader
import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
API = "https://graph.facebook.com/v26.0"
SSL_CTX = ssl.create_default_context(cafile=certifi.where())


# ---------- Graph API yardimcilari ----------
def graph(method: str, path: str, token: str, data: dict | None = None) -> dict:
    url = f"{API}/{path}"
    body = None
    if method == "GET" and data:
        url += "?" + urllib.parse.urlencode(data)
    elif data:
        body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=60, context=SSL_CTX) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Graph API hatasi {e.code} ({path}): {e.read().decode()}") from None


def wait_until_ready(container_id: str, token: str, timeout_s: int = 120) -> None:
    """Container FINISHED olana kadar bekle (Meta gorseli indirip isliyor)."""
    start = time.time()
    while True:
        status = graph("GET", container_id, token, {"fields": "status_code"}).get("status_code")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Container {container_id} durumu: {status}")
        if time.time() - start > timeout_s:
            raise RuntimeError(f"Container {container_id} {timeout_s} sn'de hazir olmadi (son durum: {status})")
        time.sleep(3)


def configure_cloudinary() -> None:
    cl_url = (os.getenv("CLOUDINARY_URL") or "").strip().strip("\"'")
    cl_url = cl_url.removeprefix("CLOUDINARY_URL=")  # panelden satirin tamami kopyalanirsa
    if not cl_url.startswith("cloudinary://"):
        sys.exit("HATA: CLOUDINARY_URL 'cloudinary://' ile baslamali (.env veya GitHub Secret).")
    # cloudinary://API_KEY:API_SECRET@CLOUD_NAME adresini parcalayip acikca veriyoruz
    # (paket .env yuklenmeden import edildigi icin ortam degiskenini kendisi okuyamiyor)
    parsed = urllib.parse.urlparse(cl_url)
    cloudinary.config(cloud_name=parsed.hostname, api_key=parsed.username,
                      api_secret=urllib.parse.unquote(parsed.password or ""), secure=True)


# ---------- Adimlar ----------
def upload_images(paths: list[Path]) -> list[str]:
    folder = f"instagram-agent/{datetime.now():%Y-%m-%d_%H%M%S}"
    urls = []
    for p in paths:
        res = cloudinary.uploader.upload(str(p), folder=folder, format="jpg")  # IG yalnizca JPEG kabul eder
        urls.append(res["secure_url"])
        print(f"  ↑ {p.name} -> {res['secure_url']}")
    return urls


def build_caption(carousel: dict) -> str:
    tags = " ".join(carousel.get("hashtags", []))
    return f"{carousel['caption']}\n\n{tags}".strip()


def publish_carousel(ig_id: str, token: str, image_urls: list[str], caption: str) -> dict:
    children = []
    for url in image_urls:
        res = graph("POST", f"{ig_id}/media", token, {"image_url": url, "is_carousel_item": "true"})
        children.append(res["id"])
        print(f"  □ item container {res['id']}")
    for cid in children:
        wait_until_ready(cid, token)

    carousel = graph("POST", f"{ig_id}/media", token, {
        "media_type": "CAROUSEL",
        "children": ",".join(children),
        "caption": caption,
        "is_ai_generated": "true",   # Instagram'in "AI info" etiketi
    })
    print(f"  ▣ carousel container {carousel['id']}")
    wait_until_ready(carousel["id"], token)

    published = graph("POST", f"{ig_id}/media_publish", token, {"creation_id": carousel["id"]})
    info = graph("GET", published["id"], token, {"fields": "permalink"})
    return {"media_id": published["id"], "permalink": info.get("permalink")}


def profile_photo(ig_id: str, token: str) -> str | None:
    """Hesabin guncel Instagram profil fotografi (data URL). Alinamazsa None: kapanista karakter gorunur."""
    try:
        url = graph("GET", ig_id, token, {"fields": "profile_picture_url"})["profile_picture_url"]
        with urllib.request.urlopen(url, timeout=30, context=SSL_CTX) as r:
            return f"data:{r.headers.get_content_type()};base64,{base64.b64encode(r.read()).decode()}"
    except Exception as e:
        print(f"  ! Profil fotografi alinamadi ({type(e).__name__}); kapanista karakter kullanilacak.")
        return None


def upload_reel(video: Path, cover: Path) -> tuple[str, str]:
    folder = f"instagram-agent/{datetime.now():%Y-%m-%d_%H%M%S}"
    v = cloudinary.uploader.upload_large(str(video), folder=folder, resource_type="video")["secure_url"]
    c = cloudinary.uploader.upload(str(cover), folder=folder, format="jpg")["secure_url"]
    print(f"  ↑ {v}\n  ↑ {c}")
    return v, c


def prepare_reel(ig_id: str, token: str, video_url: str, cover_url: str, caption: str) -> str:
    """Reel'i Instagram'a isletir ama YAYINLAMAZ (container 24 saat sonra kendiliginden silinir)."""
    res = graph("POST", f"{ig_id}/media", token, {
        "media_type": "REELS", "video_url": video_url, "cover_url": cover_url, "caption": caption,
        "share_to_feed": "true", "is_ai_generated": "true"})
    print(f"  ▣ reel container {res['id']}")
    wait_until_ready(res["id"], token, timeout_s=600)   # Meta videoyu isliyor; birkac dakika surebilir
    return res["id"]


def prepare_story(ig_id: str, token: str, video_url: str) -> str:
    """Videoyu story olarak isletir ama YAYINLAMAZ. (Story en fazla 60 sn olabilir.)"""
    res = graph("POST", f"{ig_id}/media", token, {"media_type": "STORIES", "video_url": video_url, "is_ai_generated": "true"})
    print(f"  ▣ story container {res['id']}")
    wait_until_ready(res["id"], token, timeout_s=600)
    return res["id"]


def publish_container(ig_id: str, token: str, container_id: str) -> dict:
    published = graph("POST", f"{ig_id}/media_publish", token, {"creation_id": container_id})
    info = graph("GET", published["id"], token, {"fields": "permalink"})
    return {"media_id": published["id"], "permalink": info.get("permalink")}


def main() -> None:
    load_dotenv(ROOT / ".env")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))

    if cfg.get("paused"):
        print("Agent durdurulmus (config.yaml -> paused: true). Cikiliyor.")
        return
    # --live: config.yaml dry_run: true olsa bile bu calistirmada GERCEKTEN paylas (elle test icin)
    dry_run = (cfg.get("dry_run", True) and "--live" not in sys.argv) or "--dry-run" in sys.argv

    carousel = json.loads((ROOT / "output" / "carousel.json").read_text(encoding="utf-8"))
    slides = sorted((ROOT / "output" / "slides").glob("slide_*.png"))
    if not slides:
        sys.exit("HATA: output/slides icinde gorsel yok. Once: python src/render.py")
    if not 2 <= len(slides) <= 10:
        sys.exit(f"HATA: carousel 2-10 gorsel olmali, {len(slides)} var.")

    caption = build_caption(carousel)
    print(f"Konu: {carousel['topic']}\nSlayt: {len(slides)}\n--- Caption ---\n{caption}\n---------------")

    configure_cloudinary()

    print("1) Gorseller yukleniyor...")
    urls = upload_images(slides)

    if dry_run:
        print("\nDRY RUN: Instagram'a paylasilmadi. (config.yaml -> dry_run: false yapinca paylasir)")
        return

    token = (os.getenv("IG_ACCESS_TOKEN") or "").strip()
    ig_id = str(cfg["instagram"]["user_id"])
    print("2) Instagram'a paylasiliyor...")
    result = publish_carousel(ig_id, token, urls, caption)
    print(f"\n✅ Paylasildi: {result['permalink']}")

    log = ROOT / "output" / "published.jsonl"
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"),
                            "topic": carousel["topic"], **result}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
