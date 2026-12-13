"""API anahtarinin erisebildigi, metin uretebilen Gemini modellerini listeler.

    python src/list_models.py
"""
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from google import genai

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
key = os.getenv("GEMINI_API_KEY")
if not key:
    sys.exit("HATA: .env dosyasinda GEMINI_API_KEY yok.")

client = genai.Client(api_key=key)
names = []
for m in client.models.list():
    actions = getattr(m, "supported_actions", None) or []
    if "generateContent" in actions:
        names.append(m.name.replace("models/", ""))

for n in sorted(names):
    print(n)
print("\nconfig.yaml -> model: satirina 'flash' iceren guncel bir isim yaz (or. en yuksek surumlu ...-flash).")
