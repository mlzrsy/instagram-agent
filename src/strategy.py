"""Hangi video formati? Once hepsini dener, sonra sonuclara gore kendisi karar verir.

- experiment.test_until tarihine kadar: en az denenmis formati secer.
- Sonra: cogunlukla en iyi puanli format, explore oraninda da digerleri (zevkler degisir).
Puan, her gonderinin yayindan ~1 gun sonraki izlenme/begeni/yorum/paylasim sayilarindan hesaplanir.
"""
import random
from datetime import date, datetime

STYLES = {
    "rehber": {"scene_count": 7, "min_words": 85, "max_words": 115, "rules":
        "Format: REHBER. Sonra: sorun neden oluyor -> ne yapmalı (adım adım, somut) -> küçük bir örnek -> tek cümlelik özet."},
    "hata": {"scene_count": 5, "min_words": 50, "max_words": 75, "rules":
        "Format: BU HATAYI YAPMA. hook tek bir yaygın hatayı söylesin ya da sorsun. Sonra: hatanın somut hali -> neye yol açıyor -> "
        "doğrusu (eski ve yeni halini yan yana örnekle) -> bugün yapılacak tek şey. Kısa ve vurucu cümleler."},
    "liste": {"scene_count": 6, "min_words": 60, "max_words": 90, "rules":
        "Format: LİSTE. hook sayıyla başlasın (örn. \"4 bedava ASO aracı\"). 2.-5. sahnelerin her biri tek bir madde: "
        "label \"1. ...\", \"2. ...\" diye numaralı olsun, narration maddeyi tek somut örnekle anlatsın. Son sahne: hangisinden başlamalı. "
        "En şaşırtıcı maddeyi sona koy. Maddelerin gerçekten var olduğundan emin ol."},
    "bilmece": {"scene_count": 6, "min_words": 50, "max_words": 80, "rules":
        "Format: SORU-CEVAP. 1. sahne izleyiciye iki seçenekli net bir soru sorsun. 2. sahne label \"A) ...\", 3. sahne label \"B) ...\". "
        "4. sahne izleyiciyi tahmine çağırsın (\"Sen olsan hangisi?\"). 5. sahne doğru cevap ve nedeni. 6. sahne kural olarak tek cümle. "
        "Cevap tartışmasız doğru ve genel kabul görmüş olmalı. caption cevabı vermesin, izleyiciye tahminini sorsun."},
}
FIELDS = "like_count,comments_count,shares_count,total_views_count"


def apply(cfg: dict, style: str) -> dict:
    s = STYLES[style]
    return {**cfg, "video": {**cfg["video"], **{k: s[k] for k in ("scene_count", "min_words", "max_words")}, "style_rules": s["rules"]}}


def _tips(history: list[dict]) -> list[dict]:
    return [h for h in history if h.get("format") == "video" and h.get("kind") == "tip"]


def score(m: dict, w: dict) -> float:
    return sum(m.get(k, 0) * w.get(k, 0) for k in ("views", "likes", "comments", "shares"))


def measure(history: list[dict], cfg: dict, now: datetime, read) -> bool:
    """Yayindan en az N saat gecmis videolarin sayilarini BIR kez kaydeder (hepsi benzer yasta olculsun)."""
    changed = False
    for h in history[-20:]:
        if h.get("format") != "video" or h.get("metrics") or not h.get("at"):
            continue
        age = (now - datetime.fromisoformat(h["at"])).total_seconds() / 3600
        if age < cfg["experiment"]["measure_after_hours"]:
            continue
        try:
            r = read(h["media_id"])
        except Exception as e:
            print(f"  ! Sayilar okunamadi ({h['topic'][:40]}): {type(e).__name__}")
            continue
        if "total_views_count" not in r:
            continue
        h["metrics"] = {"views": r["total_views_count"], "likes": r.get("like_count", 0), "comments": r.get("comments_count", 0),
                        "shares": r.get("shares_count", 0), "age_h": round(age)}
        print(f"  olcum: {h.get('style') or h.get('kind')} | {h['topic'][:45]} | {h['metrics']}")
        changed = True
    return changed


def averages(history: list[dict], cfg: dict) -> dict[str, float]:
    w, res = cfg["experiment"]["weights"], {}
    for s in STYLES:
        v = [score(h["metrics"], w) for h in _tips(history) if h.get("metrics") and h.get("style", "rehber") == s]
        if v:
            res[s] = v
    if not res:
        return {}
    mean = sum(sum(v) for v in res.values()) / sum(len(v) for v in res.values())
    # az denenmis formati tek sansli/sanssiz videoyla yargilama: ortalamaya cek
    return {s: (sum(v) + mean) / (len(v) + 1) for s, v in res.items()}


def choose(history: list[dict], cfg: dict, today: date) -> str:
    e = cfg.get("experiment") or {}
    if not e.get("enabled"):
        return "rehber"
    tried = {s: sum(h.get("style", "rehber") == s for h in _tips(history)) for s in STYLES}
    least = min(STYLES, key=lambda s: tried[s])
    avg = averages(history, cfg)
    if today <= date.fromisoformat(str(e["test_until"])) or tried[least] == 0 or not avg:
        why, pick = "deneme donemi, en az denenen", least
    elif random.Random(today.isoformat()).random() < e["explore"]:
        why, pick = "ara sira deneme", least
    else:
        why, pick = "en iyi sonuc", max(avg, key=avg.get)
    print(f"Format karari: {pick} ({why}) | denenen: {tried} | puan: { {k: round(v) for k, v in avg.items()} }")
    return pick


def topic_hint(history: list[dict], cfg: dict) -> str:
    """Konu onerirken modele hangi konularin tuttugunu soyler."""
    done = sorted((h for h in _tips(history) if h.get("metrics")), key=lambda h: -score(h["metrics"], cfg["experiment"]["weights"]))
    if len(done) < 4:
        return ""
    n = max(1, min(3, len(done) // 3))
    return ("\n\nEn çok ilgi gören konular:\n" + "\n".join(f"- {h['topic']}" for h in done[:n]) +
            "\nEn az ilgi görenler:\n" + "\n".join(f"- {h['topic']}" for h in done[-n:]) +
            "\nİlgi görenlere yakın ama tekrar olmayan bir konu seç.")
