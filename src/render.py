"""Adim 2: carousel.json -> 1080x1350 PNG slaytlar.

    python src/render.py                      # output/carousel.json'u kullanir
    python src/render.py output/baska.json

Ilk kurulumda bir kez:
    pip install -r requirements.txt
    playwright install chromium
"""
import json
import os
import sys
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
WIDTH, HEIGHT = 1080, 1350


def load_config() -> dict:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def render(carousel: dict, out_dir: Path, cfg: dict, kind: str | None = None) -> list[Path]:
    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=True)
    template = env.get_template("slide.html.j2")
    brand = cfg.get("brand", {})

    slides = carousel["slides"]
    total = len(slides)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []

    launch_args = {}
    if os.getenv("CHROME_PATH"):  # istege bagli: sistemdeki Chrome'u kullan
        launch_args["executable_path"] = os.environ["CHROME_PATH"]

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_args)
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})

        for i, slide in enumerate(slides, start=1):
            slide_kind = kind or ("cover" if i == 1 else ("last" if i == total else "inner"))
            html = template.render(
                kind=slide_kind,
                index=i,
                total=total,
                title=slide["title"],
                body=slide["body"],
                handle=brand.get("handle", ""),
                tag=brand.get("tag", ""),
                footer=brand.get("footer", ""),
                fonts_dir=(ROOT / "assets" / "fonts").as_uri(),
            )
            html_path = out_dir / f"slide_{i:02d}.html"
            html_path.write_text(html, encoding="utf-8")

            page.goto(html_path.as_uri())
            page.wait_for_selector("body[data-ready='1']")
            png = out_dir / f"slide_{i:02d}.png"
            page.screenshot(path=str(png), full_page=False)
            html_path.unlink()  # ara dosyayi temizle
            paths.append(png)
            print(f"  ✓ {png.name}")

        browser.close()
    return paths


def main() -> None:
    cfg = load_config()
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "output" / "carousel.json"
    carousel = json.loads(src.read_text(encoding="utf-8"))
    print(f"Render: {carousel['topic']}")
    paths = render(carousel, ROOT / "output" / "slides", cfg)
    print(f"{len(paths)} slayt hazir: {paths[0].parent}")


if __name__ == "__main__":
    main()
