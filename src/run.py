"""Agent'in gunluk calismasi: konu sec -> yaz -> kontrol et -> video/slayt uret -> paylas -> hafizaya yaz.

    python src/run.py              # config.yaml'daki dry_run'a uyar
    python src/run.py --dry-run    # her seyi yapar ama PAYLASMAZ
    python src/run.py --live       # dry_run: true olsa bile PAYLASIR
    python src/run.py --force      # bugun zaten paylasildiysa bile tekrar paylasir

GitHub Actions bunu her gun otomatik calistirir (.github/workflows/daily.yml).
Kontrollerden gecemeyen icerik PAYLASILMAZ (fail-closed) ve calisma hata ile biter.
"""
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import yaml
from dotenv import load_dotenv
from google import genai
from pydantic import BaseModel

from hello_llm import Carousel, build_system_prompt
import video
from publish import (build_caption, configure_cloudinary, prepare_reel, profile_photo, publish_carousel,
                     publish_container, upload_images, upload_reel)
from render import render

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "data" / "history.json"
TZ = ZoneInfo("Europe/Istanbul")
MAX_ATTEMPTS = 2
HASHTAG_RE = re.compile(r"^#[a-z0-9_]+$", re.IGNORECASE)
# Gemini "yogunluk" (503) gibi gecici hatalarda bekleme sureleri (saniye)
RETRY_WAITS = [30, 90, 180, 300]


def _is_network_error(e: Exception) -> bool:
    """Baglanti koptu / zaman asimi (httpx ya da httpx2; SDK surumune gore degisiyor)."""
    names = {c.__name__ for c in type(e).__mro__}   # SDK bazen kendi APIConnectionError sinifini kullanir
    return isinstance(e, (httpx.TransportError, ConnectionError, TimeoutError)) or bool(names & {"TransportError", "APIConnectionError"})


# ---------- Model cagrisi: gecici hatalarda bekle, tekrar dene, gerekirse yedek modele gec ----------
def with_retry(models: list[str], call):
    """call(model) dener; gecici hatada bekler, model cevap vermezse siradaki modele gecer."""
    last_error = None
    for n, model in enumerate(models):
        for i, wait in enumerate([0, *RETRY_WAITS], 1):
            if wait:
                print(f"  ... {wait} sn bekleniyor, sonra tekrar denenecek ({model}, deneme {i})", flush=True)
                time.sleep(wait)
            try:
                return call(model)
            except Exception as e:
                code = getattr(e, "code", None) or getattr(e, "status_code", None)
                code = code if isinstance(code, int) else None
                last_error = e
                if code is None and not _is_network_error(e):
                    raise                              # kod hatasi: tekrar denemek ise yaramaz
                if code and code < 500 and code != 429:
                    if n == 0 and code != 404:
                        raise                          # ana modelde gercek hata (gecersiz istek/anahtar)
                    print(f"  ! {model}: kullanilamiyor ({code})", flush=True)
                    break                              # yedek model kabul etmedi -> siradakine gec
            print(f"  ! {model}: gecici hata ({code or type(last_error).__name__}) {str(last_error)[:160]}", flush=True)
        print(f"  ! {model} cevap vermedi; varsa yedek modele geciliyor", flush=True)
    raise last_error


def generate(client: genai.Client, cfg: dict, **kwargs):
    models = [cfg["model"], *(cfg.get("fallback_models") or [])]
    return with_retry(models, lambda m: client.models.generate_content(model=m, **kwargs))


# ---------- Hafiza ----------
def load_history() -> list[dict]:
    return json.loads(HISTORY.read_text(encoding="utf-8")) if HISTORY.exists() else []


def save_history(history: list[dict]) -> None:
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------- 1) Konu sec ----------
class NewTopic(BaseModel):
    topic: str


def pick_topic(cfg: dict, history: list[dict], client: genai.Client) -> str:
    used = {h["topic"].strip().lower() for h in history}
    for t in cfg["topics"]:
        if t.strip().lower() not in used:
            return t
    # Konu havuzu bitti -> model gecmise bakip yeni bir konu onerir
    print("Konu havuzu bitti, model yeni konu oneriyor...")
    past = "\n".join(f"- {h['topic']}" for h in history[-200:])
    for _ in range(3):  # model eski bir konuyu onerirse tekrar sor
        topic = _suggest_topic(cfg, past, client)
        if topic.strip().lower() not in used:
            return topic
        print(f"  ! Onerilen konu daha once islenmis: {topic}")
    raise SystemExit("HATA: Yeni (tekrarsiz) konu bulunamadi; bugun PAYLASILMADI.")


def _suggest_topic(cfg: dict, past: str, client: genai.Client) -> str:
    resp = generate(
        client, cfg,
        contents=(f"Alan: {cfg['niche']}\nHedef kitle: {cfg['audience']}\n"
                  f"Daha once islenen konular:\n{past}\n\n"
                  "Bunlardan FARKLI, tek bir Instagram carousel'ine sigacak, somut ve "
                  "uygulanabilir yeni bir konu oner. Turkce, en fazla 10 kelime."),
        config={"temperature": 0.9, "response_mime_type": "application/json",
                "response_schema": NewTopic},
    )
    return resp.parsed.topic


# ---------- 2) Yaz ----------
def write_carousel(cfg: dict, topic: str, client: genai.Client, feedback: list[str]) -> dict:
    thinking = {"thinking_config": {"thinking_level": cfg["thinking_level"]}} if cfg.get("thinking_level") else {}
    prompt = f"Konu: {topic}"
    if feedback:
        prompt += ("\n\nOnceki taslak su kontrollerden gecemedi, bunlari duzelterek bastan yaz:\n"
                   + "\n".join(f"- {f}" for f in feedback))
    resp = generate(
        client, cfg,
        contents=prompt,
        config={"system_instruction": build_system_prompt(cfg), "temperature": cfg["temperature"],
                "response_mime_type": "application/json", "response_schema": Carousel, **thinking},
    )
    usage = resp.usage_metadata
    if usage:
        print(f"  [token] girdi={usage.prompt_token_count} cikti={usage.candidates_token_count}")
    data = resp.parsed.model_dump()
    data["topic"] = topic
    return data


def write_script(cfg: dict, topic: str, client: genai.Client, feedback: list[str]) -> dict:
    prompt = f"Konu: {topic}"
    if feedback:
        prompt += "\n\nOnceki taslak su kontrollerden gecemedi, duzelterek bastan yaz:\n" + "\n".join(f"- {f}" for f in feedback)
    thinking = {"thinking_config": {"thinking_level": cfg["thinking_level"]}} if cfg.get("thinking_level") else {}
    resp = generate(client, cfg, contents=prompt,
                    config={"system_instruction": video.system_prompt(cfg), "temperature": cfg["temperature"],
                            "response_mime_type": "application/json", "response_schema": video.VideoScript, **thinking})
    script = video.polish(resp.parsed.model_dump(), cfg, lambda c, **k: generate(client, c, **k))
    return {**script, "topic": topic}


def approved(write, check_fn, cfg, topic, client) -> dict:
    """Yaz -> kontrol et -> gerekirse hatalarla birlikte yeniden yazdir. Gecmezse hata."""
    feedback: list[str] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        print(f"\n[{attempt}/{MAX_ATTEMPTS}] Icerik yaziliyor...", flush=True)
        draft = write(cfg, topic, client, feedback)
        feedback = check_fn(draft, cfg)
        if not feedback:
            print("  ✓ Kontroller gecti")
            return draft
        print("  ✗ Kontrollerden gecemedi:\n    - " + "\n    - ".join(feedback))
    raise RuntimeError("Icerik kontrollerden gecemedi (fail-closed).")


# ---------- 3) Otomatik kontroller (editor) ----------
def check_video(s: dict, cfg: dict) -> list[str]:
    text = " ".join([s["hook"], *(f"{x['narration']} {x['label']} {x['bubble']}" for x in s["scenes"])])
    return video.check_script(s, cfg) + check_post(s, cfg, text)


def check(c: dict, cfg: dict) -> list[str]:
    errors = []
    n = cfg["slide_count"]
    if len(c["slides"]) != n:
        errors.append(f"Slayt sayisi {n} olmali, {len(c['slides'])} var.")
    for i, s in enumerate(c["slides"], 1):
        if not s["title"].strip():
            errors.append(f"{i}. slaytin basligi bos.")
        if len(s["title"].split()) > 10:
            errors.append(f"{i}. slaytin basligi cok uzun ({len(s['title'].split())} kelime, en fazla 10).")
        if len(s["body"].split()) > 40:
            errors.append(f"{i}. slaytin govdesi cok uzun ({len(s['body'].split())} kelime, en fazla 40).")
    return errors + check_post(c, cfg, " ".join(s["title"] + " " + s["body"] for s in c["slides"]))


def check_post(c: dict, cfg: dict, body: str) -> list[str]:
    errors = []
    if not 20 <= len(c["caption"]) <= 1800:
        errors.append(f"Caption uzunlugu {len(c['caption'])} karakter; 20-1800 arasi olmali.")
    tags = c.get("hashtags", [])
    if not 3 <= len(tags) <= 10:
        errors.append(f"Hashtag sayisi {len(tags)}; 3-10 arasi olmali.")
    bad = [t for t in tags if not HASHTAG_RE.match(t)]
    if bad:
        errors.append(f"Gecersiz hashtag(ler): {', '.join(bad)} (# ile baslamali, Turkce karakter/bosluk olmamali).")
    text = f"{c['caption']} {body}".lower()
    for phrase in cfg.get("banned_phrases", []):
        if phrase.lower() in text:
            errors.append(f"Yasakli ifade kullanilmis: '{phrase}'.")
    return errors


# ---------- Ana akis ----------
def main() -> None:
    load_dotenv(ROOT / ".env")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    started = time.time()

    if cfg.get("paused"):
        print("Agent durdurulmus (config.yaml -> paused: true). Bugun bir sey yapilmadi.")
        return
    dry_run = (cfg.get("dry_run", True) and "--live" not in sys.argv) or "--dry-run" in sys.argv

    history = load_history()
    today = datetime.now(TZ).date().isoformat()
    if not dry_run and "--force" not in sys.argv and any(h.get("date") == today for h in history):
        print(f"Bugun ({today}) zaten paylasim yapilmis. Cikiliyor. (Tekrar icin --force)")
        return

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        sys.exit("HATA: GEMINI_API_KEY yok (.env veya GitHub Secret).")
    client = genai.Client(api_key=api_key)

    topic = sys.argv[sys.argv.index("--topic") + 1] if "--topic" in sys.argv else pick_topic(cfg, history, client)
    fmt = cfg.get("format", "carousel")
    print(f"Mod: {'DRY RUN (paylasmaz)' if dry_run else 'CANLI'} | Format: {fmt} | Model: {cfg['model']}\nKonu: {topic}")

    token = (os.getenv("IG_ACCESS_TOKEN") or "").strip()
    if not token and not dry_run:
        sys.exit("HATA: IG_ACCESS_TOKEN yok (.env veya GitHub Secret).")
    ig_id = str(cfg["instagram"]["user_id"])

    out = ROOT / "output"
    out.mkdir(exist_ok=True)
    reel = None
    if fmt == "video":
        try:
            content = approved(write_script, check_video, cfg, topic, client)
            (out / "script.json").write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
            reel = video.produce(content, cfg, client, with_retry, profile_photo(ig_id, token) if token else None)
            if not dry_run:
                print("\nVideo Instagram'a yukleniyor...", flush=True)
                configure_cloudinary()
                container = prepare_reel(ig_id, token, *upload_reel(*reel), build_caption(content))
        except Exception as e:
            # Son denemeye kadar videoda israr et; son denemede gun bos gecmesin diye carousel paylas
            if dry_run or os.getenv("LAST_ATTEMPT") != "true":
                raise
            print(f"\n! Video uretilemedi ({type(e).__name__}: {e}); bugun carousel paylasiliyor.", flush=True)
            fmt, reel = "carousel", None
    if reel is None:
        content = approved(write_carousel, check, cfg, topic, client)
        (out / "carousel.json").write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\nSlaytlar ciziliyor...")
        slides_dir = out / "slides"
        for old in slides_dir.glob("slide_*.png"):
            old.unlink()  # onceki gunun slaytlari karismasin
        slides = render(content, slides_dir, cfg)

    caption = build_caption(content)
    print(f"\n--- Caption ---\n{caption}\n---------------")

    if dry_run:
        print("\nDRY RUN: sonuc output/ icinde, Instagram'a paylasilmadi.")
        return

    configure_cloudinary()
    print("\nYukleniyor ve Instagram'a paylasiliyor...", flush=True)
    if reel:
        result = publish_container(ig_id, token, container)
    else:
        result = publish_carousel(ig_id, token, upload_images(slides), caption)
    print(f"\n✅ Paylasildi: {result['permalink']}")

    history.append({"date": today, "topic": topic, **result,
                    "format": fmt, "model": cfg["model"], "seconds": round(time.time() - started)})
    save_history(history)


if __name__ == "__main__":
    main()
