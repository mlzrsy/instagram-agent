"""Agent'in gunluk calismasi: konu sec -> yaz -> kontrol et -> video/slayt uret -> paylas -> hafizaya yaz.

    python src/run.py              # config.yaml'daki dry_run'a uyar
    python src/run.py --dry-run    # her seyi yapar ama PAYLASMAZ
    python src/run.py --live       # dry_run: true olsa bile PAYLASIR
    python src/run.py --news --dry-run   # haber videosu dener
    python src/run.py --linkedin   # yalnizca ornek LinkedIn postu yazar (video yok, PAYLASMAZ)
    python src/run.py --force      # bugun zaten paylasildiysa bile tekrar paylasir

GitHub Actions bunu her gun otomatik calistirir (.github/workflows/daily.yml).
Kontrollerden gecemeyen icerik PAYLASILMAZ (fail-closed) ve calisma hata ile biter.
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import yaml
from dotenv import load_dotenv
from google import genai
from pydantic import BaseModel

from hello_llm import Carousel, build_system_prompt
import analysis
import linkedin
import news
import video
from publish import (build_caption, configure_cloudinary, graph, prepare_reel, prepare_story, profile_photo, publish_carousel,
                     publish_container, upload_images, upload_reel)
from render import render

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "data" / "history.json"
TZ = ZoneInfo("Europe/Istanbul")
MAX_ATTEMPTS = 3
MAX_HASHTAGS = 5   # Instagram gonderi basina en fazla 5 hashtag kabul ediyor
HASHTAG_RE = re.compile(r"^#[a-z0-9_]+$", re.IGNORECASE)
# Gemini "yogunluk" (503) gibi gecici hatalarda bekleme sureleri (saniye)
RETRY_WAITS = [30, 90, 180, 300]
RESTING: set[str] = set()   # bu calismada cevap vermeyen modeller: sonraki cagrilarda en sona birakilir


def _is_network_error(e: Exception) -> bool:
    """Baglanti koptu / zaman asimi (httpx ya da httpx2; SDK surumune gore degisiyor)."""
    names = {c.__name__ for c in type(e).__mro__}   # SDK bazen kendi APIConnectionError sinifini kullanir
    return isinstance(e, (httpx.TransportError, ConnectionError, TimeoutError)) or bool(names & {"TransportError", "APIConnectionError"})


# ---------- Model cagrisi: gecici hatalarda bekle, tekrar dene, gerekirse yedek modele gec ----------
def with_retry(models: list[str], call):
    """call(model) dener; gecici hatada bekler, model cevap vermezse siradaki modele gecer."""
    last_error = None
    main_model = models[0]
    for model in sorted(models, key=lambda m: m in RESTING):
        for i, wait in enumerate([0] if model in RESTING else [0, *RETRY_WAITS], 1):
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
                    if model == main_model and code != 404:
                        raise                          # ana modelde gercek hata (gecersiz istek/anahtar)
                    print(f"  ! {model}: kullanilamiyor ({code})", flush=True)
                    break                              # yedek model kabul etmedi -> siradakine gec
            print(f"  ! {model}: gecici hata ({code or type(last_error).__name__}) {str(last_error)[:160]}", flush=True)
            if code == 429:
                found = re.findall(r"""quota(?:Id|Value)['"]: ['"]([\w-]+)""", str(last_error))
                print("    kota: " + (", ".join(dict.fromkeys(found)) or str(last_error)[160:600]), flush=True)
            if code == 429 and "PerDay" in str(last_error):
                print(f"  ! {model}: gunluk kota doldu", flush=True)
                break
        RESTING.add(model)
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


def topic_name(t: str | dict) -> str:
    """Havuzdaki konu duz metin ya da {topic, facts, sites} olabilir."""
    return t["topic"] if isinstance(t, dict) else t


def topic_source(cfg: dict, topic: str) -> dict | None:
    """Konunun dogrulanmis bilgileri varsa {topic, source, sites}; duz konularda None."""
    for t in cfg["topics"]:
        if isinstance(t, dict) and t.get("facts") and t["topic"].strip().lower() == topic.strip().lower():
            return {"topic": t["topic"], "source": t["facts"], "sites": t.get("sites") or []}
    return None


def pick_topic(cfg: dict, history: list[dict], client: genai.Client) -> str:
    used = {h["topic"].strip().lower() for h in history}
    for t in map(topic_name, cfg["topics"]):
        if t.strip().lower() not in used:
            return t
    # Konu havuzu bitti -> model gecmise bakip yeni bir konu onerir
    print("Konu havuzu bitti, model yeni konu oneriyor...")
    past = "\n".join(f"- {h['topic']}" for h in history[-200:])
    if (cfg.get("analysis") or {}).get("enabled"):
        past += analysis.topic_hint(history, cfg)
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
                  "Daha once islenenlerden FARKLI, tek bir kisa Instagram videosuna sigacak, somut ve "
                  "uygulanabilir yeni bir konu öner. Doğru Türkçe karakterlerle, en fazla 10 kelime."),
        config={"temperature": 0.9, "response_mime_type": "application/json",
                "response_schema": NewTopic},
    )
    return resp.parsed.topic


# ---------- 2) Yaz ----------
def write_carousel(cfg: dict, topic: str, client: genai.Client, feedback: list[str], brief: str | None = None) -> dict:
    thinking = {"thinking_config": {"thinking_level": cfg["thinking_level"]}} if cfg.get("thinking_level") else {}
    prompt = brief or f"Konu: {topic}"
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


def write_script(cfg: dict, topic: str, client: genai.Client, feedback: list[str], brief: str | None = None) -> dict:
    prompt = brief or f"Konu: {topic}"
    if feedback:
        prompt += "\n\nOnceki taslak su kontrollerden gecemedi, duzelterek bastan yaz:\n" + "\n".join(f"- {f}" for f in feedback)
    thinking = {"thinking_config": {"thinking_level": cfg["thinking_level"]}} if cfg.get("thinking_level") else {}
    resp = generate(client, cfg, contents=prompt,
                    config={"system_instruction": video.system_prompt(cfg), "temperature": cfg["temperature"],
                            "response_mime_type": "application/json", "response_schema": video.VideoScript, **thinking})
    script = video.polish(resp.parsed.model_dump(), cfg, lambda c, **k: generate(client, c, **k))
    return {**script, "topic": topic}


def approved(write, check_fn, cfg, topic, client, attempts: int = MAX_ATTEMPTS) -> dict:
    """Yaz -> kontrol et -> gerekirse hatalarla birlikte yeniden yazdir. Gecmezse hata."""
    feedback: list[str] = []
    for attempt in range(1, attempts + 1):
        print(f"\n[{attempt}/{attempts}] Icerik yaziliyor...", flush=True)
        draft = write(cfg, topic, client, feedback)
        draft["hashtags"] = draft.get("hashtags", [])[:MAX_HASHTAGS]   # fazlasi icin yeniden yazdirma, kirp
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
    if not 3 <= len(tags) <= MAX_HASHTAGS:
        errors.append(f"Hashtag sayisi {len(tags)}; 3-{MAX_HASHTAGS} arasi olmali.")
    bad = [t for t in tags if not HASHTAG_RE.match(t)]
    if bad:
        errors.append(f"Gecersiz hashtag(ler): {', '.join(bad)} (# ile baslamali, Turkce karakter/bosluk olmamali).")
    text = f"{c['caption']} {body}".lower()
    for phrase in cfg.get("banned_phrases", []):
        if phrase.lower() in text:
            errors.append(f"Yasakli ifade kullanilmis: '{phrase}'.")
    return errors


# ---------- Paylasim saatleri (Turkiye) ----------
def window(cfg: dict) -> tuple[int, int, int]:
    """(baslangic, son baslama, bitis) saatleri. Ayar yoksa da gece korumasi gecerlidir."""
    p = cfg.get("posting_hours") or {}
    return p.get("start", 9), p.get("last_start", 22), p.get("end", 23)


def may_start(cfg: dict, now: datetime) -> bool:
    start, last_start, _ = window(cfg)
    return start <= now.hour < last_start


def may_publish(cfg: dict, now: datetime) -> bool:
    start, _, end = window(cfg)
    return start <= now.hour < end


def is_last_attempt(cfg: dict, now: datetime) -> bool:
    """Gunun son zamanlanmis denemesi ya da aksam oldu (GitHub gecikirse son deneme geceye kalip atlanir)."""
    return os.getenv("LAST_ATTEMPT") == "true" or now.hour >= window(cfg)[1] - 3


def missed_day(cfg: dict, history: list[dict], now: datetime) -> str | None:
    """Saat disinda calisirken: kapanan gunde ipucu paylasilmamissa o gunun tarihi."""
    day = (now - timedelta(days=1) if now.hour < window(cfg)[0] else now).date().isoformat()
    return None if any(h.get("date") == day and h.get("kind", "tip") == "tip" for h in history) else day


# ---------- Ana akis ----------
def choose_slot(cfg: dict, history: list[dict], now: datetime) -> str | None:
    """Siradaki is: "tip" (gunun ipucu), "news" (haber videosu) ya da None (bugunluk tamam)."""
    today = [h for h in history if h.get("date") == now.date().isoformat()]
    if not any(h.get("kind", "tip") == "tip" for h in today):
        return "tip"
    if not (cfg.get("news") or {}).get("enabled") or cfg.get("format") != "video" or any(h.get("kind") == "news" for h in today):
        return None
    last = max((h["at"] for h in today if h.get("at")), default=None)
    if last and now - datetime.fromisoformat(last) < timedelta(hours=cfg["news"]["min_gap_hours"]):
        print("Son paylasimin uzerinden yeterince zaman gecmedi; haber videosu sonraki denemede.")
        return None
    return "news"


def share_story(cfg: dict, ig_id: str, token: str, video_url: str) -> None:
    """Paylasilan videoyu story'ye de koyar. Hata olursa gonderi etkilenmez."""
    if not cfg["video"].get("share_to_story"):
        return
    try:
        publish_container(ig_id, token, prepare_story(ig_id, token, video_url))
        print("✅ Story paylasildi")
    except Exception as e:
        print(f"! Story paylasilamadi (gonderi yayinda): {type(e).__name__}: {str(e)[:300]}")


def checker(cfg: dict, client):
    """Secme ve dogrulama yedek modelle baslar: ana modelin gunluk ucretsiz kotasi metin yazimina kalsin."""
    order = [*(cfg.get("fallback_models") or [])[:1], cfg["model"], *(cfg.get("fallback_models") or [])[1:]]
    return lambda c, **k: generate(client, {**c, "model": order[0], "fallback_models": order[1:]}, **k)


def tip_content(cfg: dict, topic: str, client, write, check_fn) -> dict:
    """Gunun ipucu. Konuda hazir bilgi (facts) varsa metin yalnizca ona dayanir ve ona gore dogrulanir."""
    src = topic_source(cfg, topic)
    if not src:
        return approved(write, check_fn, cfg, topic, client)
    gen = checker(cfg, client)

    def check_facts(d, c):
        return check_fn(d, c) or news.verify(d, src, c, gen)
    content = approved(lambda c, t, cl, fb: write(c, t, cl, fb, news.tip_brief(src)), check_facts, cfg, topic, client)
    if src["sites"]:
        content["caption"] = f"{content['caption']}\n\nKaynak: {', '.join(src['sites'])}"
    return content


def news_script(cfg: dict, history: list[dict], client) -> dict | None:
    """Haber videosu. Uygun haber yoksa ya da dogrulanamazsa sessizce atlanir."""
    gen = checker(cfg, client)
    item = news.find(cfg, history, gen)
    if not item:
        print("Bugun paylasmaya deger, dogrulanabilir haber yok; haber videosu atlandi.")
        return None
    print(f"Haber: {item['topic']} | Kaynak: {', '.join(item['sites'])}")

    def check_news(s, c):
        return check_video(s, c) or news.verify(s, item, c, gen)
    script = approved(lambda c, t, cl, fb: write_script(c, t, cl, fb, news.brief(item)), check_news, cfg, item["topic"], client, attempts=3)
    script["caption"] = f"{script['caption']}\n\nKaynak: {', '.join(item['sites'])}"
    return {**script, "facts": item["source"]}   # LinkedIn postu da ayni kaynaga dayansin


def main() -> None:
    load_dotenv(ROOT / ".env")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    started = time.time()

    if cfg.get("paused"):
        print("Agent durdurulmus (config.yaml -> paused: true). Bugun bir sey yapilmadi.")
        return
    dry_run = (cfg.get("dry_run", True) and "--live" not in sys.argv) or bool({"--dry-run", "--linkedin"} & set(sys.argv))

    history = load_history()
    today = datetime.now(TZ).date().isoformat()
    if not dry_run and (cfg.get("analysis") or {}).get("enabled"):
        tok = (os.getenv("IG_ACCESS_TOKEN") or "").strip()
        if tok and analysis.measure(history, cfg, datetime.now(TZ), lambda i: graph("GET", i, tok, {"fields": analysis.FIELDS})):
            save_history(history)
    now = datetime.now(TZ)
    if not dry_run and "--force" not in sys.argv and not may_start(cfg, now):
        start, last_start, _ = window(cfg)
        print(f"Saat {now:%H:%M} (TR): paylasim saatleri disinda ({start:02d}:00-{last_start:02d}:00). Paylasim yapilmadi.")
        missed = missed_day(cfg, history, now)
        if missed and os.getenv("LAST_ATTEMPT") == "true":
            sys.exit(f"HATA: {missed} gunu paylasim yapilamadi.")   # issue acilsin
        return
    slot = "news" if "--news" in sys.argv else "tip"
    if not dry_run and not {"--force", "--news"} & set(sys.argv):
        slot = choose_slot(cfg, history, datetime.now(TZ))
        if not slot:
            print(f"Bugun ({today}) icin yapilacak paylasim yok. Cikiliyor. (Tekrar icin --force)")
            return

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        sys.exit("HATA: GEMINI_API_KEY yok (.env veya GitHub Secret).")
    client = genai.Client(api_key=api_key)

    if slot == "news":
        topic = "(haber araniyor)"
    else:
        topic = sys.argv[sys.argv.index("--topic") + 1] if "--topic" in sys.argv else pick_topic(cfg, history, client)
    fmt = cfg.get("format", "carousel")
    print(f"Mod: {'DRY RUN (paylasmaz)' if dry_run else 'CANLI'} | Format: {fmt} | Model: {cfg['model']}\nKonu: {topic}")

    token = (os.getenv("IG_ACCESS_TOKEN") or "").strip()
    if not token and not dry_run:
        sys.exit("HATA: IG_ACCESS_TOKEN yok (.env veya GitHub Secret).")
    ig_id = str(cfg["instagram"]["user_id"])

    out = ROOT / "output"
    out.mkdir(exist_ok=True)
    if "--linkedin" in sys.argv:
        content = tip_content(cfg, topic, client, write_script, check_video)
        linkedin.share(cfg, content, (topic_source(cfg, topic) or {}).get("source"), "tip", client, dry_run=True)
        return
    reel = None
    if fmt == "video":
        try:
            if slot == "news":
                content = news_script(cfg, history, client)
                if not content:
                    return
                topic, cfg = content["topic"], {**cfg, "brand": {**cfg["brand"], "tag": cfg["news"]["tag"]}}
            else:
                content = tip_content(cfg, topic, client, write_script, check_video)
            (out / "script.json").write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
            reel = video.produce(content, cfg, client, with_retry, profile_photo(ig_id, token) if token else None)
            if not dry_run:
                print("\nVideo Instagram'a yukleniyor...", flush=True)
                configure_cloudinary()
                video_url, cover_url = upload_reel(*reel)
                container = prepare_reel(ig_id, token, video_url, cover_url, build_caption(content))
        except Exception as e:
            if slot == "news" and not dry_run:   # haber ek gonderidir: olmazsa gun bos kalmaz, sonraki deneme yine dener
                print(f"\n! Haber videosu uretilemedi, atlandi: {type(e).__name__}: {str(e)[:300]}")
                return
            # Son denemeye kadar videoda israr et; son denemede gun bos gecmesin diye carousel paylas
            if dry_run or not is_last_attempt(cfg, datetime.now(TZ)):
                raise
            print(f"\n! Video uretilemedi ({type(e).__name__}: {e}); bugun carousel paylasiliyor.", flush=True)
            fmt, reel = "carousel", None
    if reel is None:
        content = tip_content(cfg, topic, client, write_carousel, check)
        (out / "carousel.json").write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\nSlaytlar ciziliyor...")
        slides_dir = out / "slides"
        for old in slides_dir.glob("slide_*.png"):
            old.unlink()  # onceki gunun slaytlari karismasin
        slides = render(content, slides_dir, cfg)

    caption = build_caption(content)
    print(f"\n--- Caption ---\n{caption}\n---------------")
    facts = content.get("facts") or (topic_source(cfg, topic) or {}).get("source")

    if dry_run:
        linkedin.share(cfg, content, facts, slot, client, dry_run=True)
        print("\nDRY RUN: sonuc output/ icinde, Instagram'a paylasilmadi.")
        return

    # Uretim uzun surduyse geceye kalmasin: yayindan hemen once saate tekrar bak
    if "--force" not in sys.argv and not may_publish(cfg, datetime.now(TZ)):
        msg = f"Saat {datetime.now(TZ):%H:%M} (TR): paylasim saati gecti, yayinlanmadi."
        if slot == "news":
            print(msg)
            return
        sys.exit(f"HATA: {msg}")

    configure_cloudinary()
    print("\nYukleniyor ve Instagram'a paylasiliyor...", flush=True)
    if reel:
        result = publish_container(ig_id, token, container)
    else:
        result = publish_carousel(ig_id, token, upload_images(slides), caption)
    print(f"\n✅ Paylasildi: {result['permalink']}")

    history.append({"date": today, "at": datetime.now(TZ).isoformat(timespec="seconds"), "kind": slot, "topic": topic, **result,
                    "format": fmt, "model": cfg["model"], "seconds": round(time.time() - started)})
    save_history(history)      # once hafiza: story hata verse bile ayni gonderi tekrarlanmaz
    if reel:
        share_story(cfg, ig_id, token, video_url)
    url = linkedin.share(cfg, content, facts, slot, client, dry_run=False,
                         allowed=lambda: "--force" in sys.argv or may_publish(cfg, datetime.now(TZ)))
    if url:
        history[-1]["linkedin"] = url
        save_history(history)


if __name__ == "__main__":
    main()
