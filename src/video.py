"""Konu -> senaryo -> seslendirme -> 3D animasyon -> output/video/reel.mp4

    python src/video.py "Konu"        # sadece video uretir, PAYLASMAZ

Cizim tamamen kodla yapilir (video/ klasoru, Three.js); goruntu icin ucret odenmez.
Ses: Gemini TTS (video basina 1 istek). Altyazi zamanlari: faster-whisper (bilgisayarda calisir).
"""
import base64
import difflib
import io
import json
import os
import re
import subprocess
import sys
import wave
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output" / "video"
FPS = 30
SR = 24000

SetName = Literal["office", "studio", "store", "stage", "street", "beach", "night_city", "space"]
ObjectName = Literal["phone", "ab_test", "magnifier", "stars", "coins", "chart_up", "chart_down", "clock", "calendar",
                     "megaphone", "globe", "funnel", "lightbulb", "target", "trophy", "rocket", "gift", "lock",
                     "checklist", "bell", "envelope", "heart", "puzzle", "shop_shelf"]
ScreenName = Literal["store_listing", "search", "reviews", "onboarding", "paywall", "notification", "chart",
                     "event_card", "icon_grid"]


class Scene(BaseModel):
    narration: str = Field(description="Bu sahnede seslendirilecek metin")
    set: SetName
    character: Literal["dev", "user", "none"]
    pose: Literal["idle", "point", "cheer", "think", "sad", "wave", "explain"]
    objects: list[ObjectName]
    screen: ScreenName = Field(description="phone nesnesinin ekrani; phone yoksa store_listing yaz")
    label: str
    bubble: str
    effect: Literal["none", "confetti", "coins", "stars", "rain"]


class VideoScript(BaseModel):
    hook: str
    scenes: list[Scene]
    caption: str
    hashtags: list[str]


# ---------- Senaryo ----------
def system_prompt(cfg: dict) -> str:
    v = cfg["video"]
    return (ROOT / "prompts" / "video.md").read_text(encoding="utf-8").format(
        **{k: cfg[k] for k in ("niche", "audience", "tone")},
        video_language={"tr": "Türkçe", "en": "English"}[v["language"]],
        style_rules=v.get("style_rules", "Konunun gerektirdiği sırayla, adım adım ilerle."), scene_count=v["scene_count"], min_words=v["min_words"], max_words=v["max_words"])


def check_script(s: dict, cfg: dict) -> list[str]:
    v, errors, sc = cfg["video"], [], s["scenes"]
    if abs(len(sc) - v["scene_count"]) > 1:
        errors.append(f"Sahne sayisi {v['scene_count']} olmali, {len(sc)} var.")
    n = sum(len(x["narration"].split()) for x in sc)
    if not v["min_words"] * .7 <= n <= v["max_words"] * 1.15:
        errors.append(f"Toplam seslendirme {n} kelime; {v['min_words']}-{v['max_words']} arasi olmali (sahne basina yaklasik {v['min_words'] // v['scene_count'] + 2} kelime).")
    if len(s["hook"].split()) > 7 or not s["hook"].strip():
        errors.append("hook 1-6 kelime olmali.")
    for i, x in enumerate(sc, 1):
        if not x["narration"].strip():
            errors.append(f"{i}. sahnenin seslendirmesi bos.")
        if len(x["label"].split()) > 5:
            errors.append(f"{i}. sahnenin label'i cok uzun (en fazla 4 kelime).")
        if len(x["bubble"].split()) > 7:
            errors.append(f"{i}. sahnenin bubble'i cok uzun (en fazla 6 kelime).")
        if not x["objects"]:
            errors.append(f"{i}. sahnede en az 1 nesne olmali.")
        if re.search(r"[()\[\]*#]|https?:", x["narration"]):
            errors.append(f"{i}. sahnenin seslendirmesinde parantez, isaret ya da link olmamali.")
    return errors


class Fixed(BaseModel):
    texts: list[str]


def _fold(w: str) -> str:
    return re.sub(r"\s+", " ", w.translate(str.maketrans("çğıİöşüÇĞÖŞÜâîû", "cgiIosuCGOSUaiu"))).strip().lower()


def polish(s: dict, cfg: dict, generate) -> dict:
    """Ekran yazilarindaki eksik Turkce harfleri duzelttirir; harf disinda bir sey degismisse yok sayar."""
    for x in s["scenes"]:
        x["objects"] = sorted(dict.fromkeys(x["objects"]), key=lambda o: o != "phone")[:2]   # telefon hep ana nesne
        if x["effect"] == "rain" and x["set"] not in ("street", "beach", "night_city"):
            x["effect"] = "none"
        if x["character"] == "none":
            x["bubble"] = ""
    if cfg["video"]["language"] != "tr":
        return s
    refs = [(s, "hook")] + [(x, k) for x in s["scenes"] for k in ("label", "bubble", "narration") if x[k].strip()]
    old = [d[k] for d, k in refs]
    light = {**cfg, "model": "gemini-3.5-flash-lite", "fallback_models": [cfg["model"]]}
    new = generate(light, contents=json.dumps(old, ensure_ascii=False), config={
        "system_instruction": "Listedeki Türkçe metinlerde eksik ya da yanlış Türkçe harfleri (ç, ğ, ı, İ, ö, ş, ü) düzelt. "
                              "Örnek: 'Arama Esleme' -> 'Arama Eşleme'. Kelimeleri, sırayı ve noktalamayı DEĞİŞTİRME. "
                              "Aynı sayıda metni aynı sırayla döndür.",
        "temperature": 0, "response_mime_type": "application/json", "response_schema": Fixed}).parsed.texts
    if len(new) == len(old):
        for (d, k), o, n in zip(refs, old, new):
            if n != o and _fold(n) == _fold(o):
                print(f"  yazim: {o[:50]} -> {n[:50]}")
                d[k] = n
    return s


# ---------- Ses ----------
def synthesize(client, cfg: dict, text: str, retry) -> np.ndarray:
    """Butun anlatimi TEK istekte seslendirir (ucretsiz katmanda gunluk istek sayisi sinirli)."""
    v = cfg["video"]
    from google import genai
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options={"api_version": "v1beta"})  # TTS modelleri v1beta'da

    def call(model):
        it = client.interactions.create(
            model=model,
            input=[{"type": "user_input", "content": [{"type": "text", "text": text, "annotations": [
                {"type": "speech_metadata", "style": v["voice_style"]}]}]}],
            response_format={"type": "audio"},
            generation_config={"speech_config": [{"voice": v["voice"]}]})
        return base64.b64decode(it.output_audio.data)

    raw = retry(v["tts_models"], call)
    with wave.open(io.BytesIO(raw)) as w:
        sr, ch = w.getframerate(), w.getnchannels()
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    a = a.reshape(-1, ch).mean(1)
    if sr != SR:
        a = np.interp(np.arange(0, len(a), sr / SR), np.arange(len(a)), a).astype(np.float32)
    loud = np.flatnonzero(np.abs(a) > .01)
    if not len(loud):
        raise RuntimeError("TTS sessiz bir dosya dondurdu.")
    return a[max(0, loud[0] - SR // 20): loud[-1] + SR // 8]


def _norm(w: str) -> str:
    w = w.replace("İ", "i").replace("I", "ı").lower().replace("ı", "i")
    return re.sub(r"[^\w]", "", w)


def align(audio: np.ndarray, words: list[str], lang: str) -> tuple[list[list[float]], float]:
    """Her kelimenin [baslangic, bitis] zamani + sesin metinle ne kadar ortustugu (0-1)."""
    from faster_whisper import WhisperModel
    a16 = np.interp(np.arange(0, len(audio), SR / 16000), np.arange(len(audio)), audio).astype(np.float32)
    model = WhisperModel(os.getenv("WHISPER_MODEL", "small"), device="cpu", compute_type="int8")
    segs, _ = model.transcribe(a16, language=lang, word_timestamps=True, initial_prompt=" ".join(words[:40]))
    heard = [(_norm(w.word), w.start, w.end) for s in segs for w in s.words if _norm(w.word)]
    return match_times(words, heard, len(audio) / SR)


def match_times(words, heard, total):
    want = [_norm(w) for w in words]
    ratio = difflib.SequenceMatcher(None, " ".join(want), " ".join(h[0] for h in heard), autojunk=False).ratio()
    t: list = [None] * len(words)
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, want, [h[0] for h in heard], autojunk=False).get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                t[i1 + k] = [heard[j1 + k][1], heard[j1 + k][2]]
    i = 0  # eslesmeyen kelimeleri iki komsu arasina harf sayisina gore dagit
    while i < len(t):
        if t[i] is None:
            j = i
            while j < len(t) and t[j] is None:
                j += 1
            a = t[i - 1][1] if i else 0.0
            b = max(a, t[j][0] if j < len(t) else total)
            lens = np.cumsum([0] + [len(w) + 1 for w in words[i:j]])
            for k in range(i, j):
                t[k] = [a + (b - a) * lens[k - i] / lens[-1], a + (b - a) * lens[k - i + 1] / lens[-1]]
            i = j
        i += 1
    for k in range(1, len(t)):
        t[k][0] = max(t[k][0], t[k - 1][0])
        t[k][1] = max(t[k][1], t[k][0] + .05)
    return t, ratio


def music(dur: float, cuts: list[float]) -> np.ndarray:
    """Telifsiz: hafif bir fon melodisi + sahne gecis sesi, sifirdan uretilir."""
    n = int(dur * SR)
    out = np.zeros(n + SR * 2, dtype=np.float32)

    def note(at, f, amp, d=.9):
        t = np.arange(int(d * SR)) / SR
        i = int(at * SR)
        if i < n:
            out[i:i + len(t)] += (amp * np.exp(-t * 6) * np.minimum(1, t * 300)
                                  * (np.sin(2 * np.pi * f * t) + .25 * np.sin(8 * np.pi * f * t) * np.exp(-t * 18)))
    chords = [[261.6, 329.6, 392.0, 493.9], [220.0, 261.6, 329.6, 392.0], [174.6, 220.0, 261.6, 329.6], [196.0, 246.9, 293.7, 392.0]]
    beat, k = .3, 0
    while k * beat < dur:
        c = chords[(k // 8) % 4]
        if k % 8 in (0, 2, 3, 5, 6):
            note(k * beat, c[(k * 3) % 4] * 2, .05)
        if k % 8 in (0, 4):
            note(k * beat, c[0] / 2, .09, 1.4)
        k += 1
    rng = np.random.default_rng(3)
    for c in cuts:
        t = np.arange(int(.4 * SR)) / SR
        w = np.convolve(rng.standard_normal(len(t)), np.ones(9) / 9, "same") * np.sin(np.pi * t / .4) ** 2 * .10
        i = max(0, int((c - .2) * SR))
        out[i:i + len(w)] += w
        note(c + .22, 880, .06, .4)
    out = out[:n]
    out[-SR:] *= np.linspace(1, 0, SR)
    return out


# ---------- Cizim ----------
def _render_part(job):
    from playwright.sync_api import sync_playwright
    timeline, a, b, path = job
    args = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--allow-file-access-from-files"]
    launch = {"executable_path": os.environ["CHROME_PATH"]} if os.getenv("CHROME_PATH") else {}
    tmp = path.with_name("tmp_" + path.name)
    with sync_playwright() as p:
        br = p.chromium.launch(args=args, **launch)
        page = br.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto((ROOT / "video" / "index.html").as_uri())
        page.evaluate("d => setup(d)", timeline)
        ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "image2pipe", "-c:v", "mjpeg", "-framerate", str(FPS), "-i", "-",
                               "-vf", "scale=in_range=full:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                               "-crf", "19", "-g", "60", str(tmp)], stdin=subprocess.PIPE)
        for i in range(a, b):
            ff.stdin.write(base64.b64decode(page.evaluate("i => frame(i)", i).split(",", 1)[1]))
        ff.stdin.close()
        code = ff.wait()
        br.close()
    if code or errs:
        raise RuntimeError(f"Cizim hatasi (ffmpeg {code}): {errs[:2]}")
    tmp.rename(path)
    return path


def render_video(tl: dict, audio: np.ndarray) -> tuple[Path, Path]:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.mp4"):
        old.unlink()
    (OUT / "timeline.json").write_text(json.dumps(tl, ensure_ascii=False, indent=1), encoding="utf-8")
    total = round(tl["duration"] * FPS)
    edges = [round(s["start"] * FPS) for s in tl["scenes"]] + [total]
    jobs = [(tl, a, b, OUT / f"part_{i:02d}.mp4") for i, (a, b) in enumerate(zip(edges, edges[1:]))]
    with ProcessPoolExecutor(max_workers=max(1, min(4, os.cpu_count() or 2))) as ex:
        parts = list(ex.map(_render_part, jobs))
    with wave.open(str(OUT / "mix.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    (OUT / "parts.txt").write_text("".join(f"file '{p.name}'\n" for p in parts))
    final = OUT / "reel.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(OUT / "parts.txt"), "-i", str(OUT / "mix.wav"),
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", "loudnorm=I=-15:TP=-1.5,aresample=48000", "-c:a", "aac", "-b:a", "128k",
                    "-movflags", "+faststart", str(final)], check=True)
    cover = OUT / "cover.jpg"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "1.4", "-i", str(final), "-frames:v", "1", "-q:v", "2", str(cover)], check=True)
    for p in parts:
        p.unlink()
    return final, cover


# ---------- Hepsi ----------
def make_timeline(script: dict, cfg: dict, times: list, voice_len: float) -> dict:
    v, b = cfg["video"], cfg["brand"]
    texts = v["texts"][v["language"]]
    lead, tail = .25, 1.4
    blocks = [s["narration"] for s in script["scenes"]] + [texts["outro_voice"]]
    scenes, k, spans = [], 0, []
    for txt in blocks:
        ws = txt.split()
        spans.append([{"w": w, "s": round(times[k + i][0] + lead, 3), "e": round(times[k + i][1] + lead, 3)} for i, w in enumerate(ws)])
        k += len(ws)
    dur = round((voice_len + lead + tail) * FPS) / FPS
    cuts = [0.0] + [round((a[-1]["e"] + z[0]["s"]) / 2 * FPS) / FPS for a, z in zip(spans, spans[1:])] + [dur]
    for i, ws in enumerate(spans):
        base = {"outro": True} if i == len(spans) - 1 else {x: script["scenes"][i][x] for x in
                ("set", "character", "pose", "objects", "screen", "label", "bubble", "effect")}
        scenes.append({**base, "start": cuts[i], "end": cuts[i + 1], "words": ws})
    return {"fps": FPS, "lang": v["language"], "duration": dur, "hook": script["hook"],
            "brand": {"handle": b["handle"], "tag": b["tag"]},
            "outro": {"line": texts["outro_line"], "follow": texts["follow"], "following": texts["following"]}, "scenes": scenes}


def produce(script: dict, cfg: dict, client, retry, photo: str | None = None) -> tuple[Path, Path]:
    v = cfg["video"]
    blocks = [s["narration"].strip() for s in script["scenes"]] + [v["texts"][v["language"]]["outro_voice"]]
    words = " ".join(blocks).split()
    for attempt in (1, 2):
        print(f"  Seslendiriliyor ({len(words)} kelime, deneme {attempt})...", flush=True)
        voice = synthesize(client, cfg, "\n\n".join(blocks), retry)
        times, ratio = align(voice, words, v["language"])
        secs = len(voice) / SR
        print(f"  Ses {secs:.1f} sn, metinle ortusme %{ratio * 100:.0f}", flush=True)
        if ratio >= .65 and 15 <= secs <= 58:
            break
    else:
        raise RuntimeError("Seslendirme metinle ortusmuyor; video uretilmedi.")
    tl = make_timeline(script, cfg, times, secs)
    tl["photo"] = photo
    mix = music(tl["duration"], [s["start"] for s in tl["scenes"][1:]])
    at = int(.25 * SR)
    voice = voice * (.8 / max(.05, float(np.abs(voice).max())))
    mix[at:at + len(voice)] += voice[:len(mix) - at]
    print(f"  Ciziliyor: {len(tl['scenes'])} sahne, {tl['duration']:.1f} sn...", flush=True)
    return render_video(tl, mix)


if __name__ == "__main__":
    import run
    sys.argv = [sys.argv[0], "--dry-run", *(["--topic", sys.argv[1]] if len(sys.argv) > 1 else [])]
    run.main()
