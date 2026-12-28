"""Paylasilan videolari analiz eder: yayindan ~1 gun sonra izlenme/begeni/yorum/paylasim sayilarini
data/history.json'a yazar ve yeni konu secerken hangi konularin ilgi gordugunu modele soyler. Format degismez."""
from datetime import datetime

FIELDS = "like_count,comments_count,shares_count,total_views_count"


def score(m: dict, w: dict) -> float:
    return sum(m.get(k, 0) * w.get(k, 0) for k in ("views", "likes", "comments", "shares"))


def measure(history: list[dict], cfg: dict, now: datetime, read) -> bool:
    """Her videoyu BIR kez, benzer yasta olcer (karsilastirma adil olsun)."""
    changed = False
    for h in history[-20:]:
        if h.get("format") != "video" or h.get("metrics") or not h.get("at"):
            continue
        age = (now - datetime.fromisoformat(h["at"])).total_seconds() / 3600
        if age < cfg["analysis"]["measure_after_hours"]:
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
        print(f"  analiz: {h.get('kind')} | {h['topic'][:50]} | {h['metrics']}")
        changed = True
    return changed


def topic_hint(history: list[dict], cfg: dict) -> str:
    """En az 4 olculmus ipucu videosu birikince konu onerisini yonlendirir."""
    done = sorted((h for h in history if h.get("format") == "video" and h.get("kind") == "tip" and h.get("metrics")),
                  key=lambda h: -score(h["metrics"], cfg["analysis"]["weights"]))
    if len(done) < 4:
        return ""
    n = min(3, len(done) // 2)
    return ("\n\nEn çok ilgi gören konular:\n" + "\n".join(f"- {h['topic']}" for h in done[:n]) +
            "\nEn az ilgi görenler:\n" + "\n".join(f"- {h['topic']}" for h in done[-n:]) +
            "\nİlgi görenlere yakın ama tekrar olmayan bir konu seç.")
