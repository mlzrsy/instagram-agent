"""Adim 1: Tek bir LLM cagrisi ile carousel metni uretmek.

Calistirma (proje klasorunde, sanal ortam aktifken):
    python src/hello_llm.py
    python src/hello_llm.py "Kendi konun"
"""
import json
import os
import sys
import time
from pathlib import Path

import yaml
from dotenv import load_dotenv
from google import genai
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent


# ---- Modelden istedigimiz cikti formati (structured output) ----
class Slide(BaseModel):
    title: str = Field(description="Slayt basligi")
    body: str = Field(description="Slayt govde metni")


class Carousel(BaseModel):
    topic: str
    slides: list[Slide]
    caption: str
    hashtags: list[str]


def load_config() -> dict:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_system_prompt(cfg: dict) -> str:
    template = (ROOT / "prompts" / "writer.md").read_text(encoding="utf-8")
    return template.format(**cfg)


def main() -> None:
    load_dotenv(ROOT / ".env")
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        sys.exit("HATA: .env dosyasinda GEMINI_API_KEY yok.")

    cfg = load_config()
    if cfg.get("paused"):
        print("Agent durdurulmus (config.yaml -> paused: true). Cikiliyor.")
        return

    topic = sys.argv[1] if len(sys.argv) > 1 else cfg["topics"][0]

    client = genai.Client(api_key=api_key)
    print(f"Model: {cfg['model']} | Konu: {topic}")
    print("Icerik uretiliyor, bu 20-60 saniye surebilir. Lutfen bekle...")
    # Dusunme seviyesi: low = hizli. config.yaml -> thinking_level
    thinking = {"thinking_config": {"thinking_level": cfg["thinking_level"]}} if cfg.get("thinking_level") else {}
    start = time.time()
    response = client.models.generate_content(
        model=cfg["model"],
        contents=f"Konu: {topic}",          # HumanMessage
        config={
            "system_instruction": build_system_prompt(cfg),  # SystemMessage
            "temperature": cfg["temperature"],
            "response_mime_type": "application/json",
            "response_schema": Carousel,
            **thinking,
        },
    )

    print(f"Tamamlandi ({time.time() - start:.1f} sn)\n")
    carousel: Carousel = response.parsed      # AIMessage -> Python nesnesi
    print(json.dumps(carousel.model_dump(), ensure_ascii=False, indent=2))

    usage = response.usage_metadata
    if usage:
        print(f"\n[token] girdi={usage.prompt_token_count} cikti={usage.candidates_token_count}")

    out = ROOT / "output" / "carousel.json"
    out.write_text(json.dumps(carousel.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Kaydedildi: {out}")


if __name__ == "__main__":
    main()
