"""Instagram token testi: hicbir sey PAYLASMAZ, sadece hesabi okur.

    python src/check_instagram.py
"""
import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import certifi
import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
API = "https://graph.facebook.com/v26.0"
# Mac + python.org kurulumunda sistem sertifikalari gorunmuyor -> certifi paketini kullan
SSL_CTX = ssl.create_default_context(cafile=certifi.where())


def get(path: str, token: str, params: dict | None = None) -> dict:
    url = f"{API}/{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=30, context=SSL_CTX) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        sys.exit(f"HATA {e.code} ({path}): {body}")


def main() -> None:
    load_dotenv(ROOT / ".env")
    token = (os.getenv("IG_ACCESS_TOKEN") or "").strip()
    if not token:
        sys.exit("HATA: .env dosyasinda IG_ACCESS_TOKEN yok.")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    expected = str(cfg.get("instagram", {}).get("user_id", ""))

    print("1) Token'a atanmis Instagram hesaplari:")
    accounts = get("me/assigned_instagram_accounts", token)
    print(json.dumps(accounts, ensure_ascii=False, indent=2))

    ids = [a.get("id") for a in accounts.get("data", []) if a.get("id")]
    if not ids:
        sys.exit("Token gecerli ama atanmis Instagram hesabi yok.")
    ig_id = expected if expected in ids else ids[0]

    print(f"\n2) Hesap bilgisi ({ig_id}):")
    info = get(ig_id, token, {"fields": "username,name,followers_count,media_count"})
    print(json.dumps(info, ensure_ascii=False, indent=2))

    print("\n3) Paylasim limiti (son 24 saat):")
    limit = get(f"{ig_id}/content_publishing_limit", token, {"fields": "config,quota_usage"})
    print(json.dumps(limit, ensure_ascii=False, indent=2))

    if expected and expected != ig_id:
        print(f"\nUYARI: config.yaml'daki user_id ({expected}) token'daki hesapla eslesmiyor. "
              f"Dogru deger: {ig_id}")
    print("\n✅ Token calisiyor.")


if __name__ == "__main__":
    main()
