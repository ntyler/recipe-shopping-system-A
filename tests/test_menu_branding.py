"""Brand evidence, custom design, print dimensions and safe round trips."""
import json
from io import BytesIO
from pathlib import Path
import subprocess

import pytest
from bs4 import BeautifulSoup
from PIL import Image

from browser_queue import browser_env, browser_scenario
from PushShoppingList.services import menu_studio_service as studio, menu_studio_sources as sources
from PushShoppingList.services import menu_brand_service as branding, menu_identity as identity
from PushShoppingList.services import menu_pdf_service as pdf


def image_bytes():
    raw = BytesIO()
    Image.new("RGB", (200, 120), "orange").save(raw, "PNG")
    return raw.getvalue()


def test_website_uses_real_images_and_layout(monkeypatch):
    url = "https://example.org/menu"
    soup = BeautifulSoup('<style>body{font-family:Verdana}</style><img src="/logo.png" alt="Logo">'
                         '<div class="banner-header"><h2>Menu</h2><img src="/banner.png" alt="Menu banner"></div>',
                         "html.parser")
    def read(action, system, body):
        assert action == "branding"
        assert "Verdana" in body[0]["text"]
        assert sum(item["type"] == "image_url" for item in body) == 2
        return dict(brand=dict(logoIndex=1, bannerIndex=2, heading="Verdana", columns=2, flow="rows",
                               accent="#e44514", logo="https://example.net/not-a-logo"))
    monkeypatch.setattr(studio, "complete", read)
    result = branding.analyze_website(lambda path: (path, "image/png", image_bytes()), url, soup)
    brand = result["brand"]
    assert brand["source"] == "example.org" and brand["bannerText"] is True
    assert brand["logo"] == brand["banner"] == identity.image_data(image_bytes())
    assert (brand["heading"], brand["columns"], brand["accent"]) == ("Verdana", 2, "#e44514")
    assert branding.suggested_url(dict(recipes=[dict(menu_section="Lunch", menu_order_url=
        "https://example.org/rs/order.action?resInput=RES4902&unrelated=remove")])) == (
        "https://example.org/rs/menu_home.action?resInput=RES4902")


def test_brand_only_upload_crops_artwork(monkeypatch):
    monkeypatch.setattr(studio, "complete", lambda *args: dict(brand=dict(
        logoBox=[.1, .1, .7, .45], bannerBox=[0, 0, 1, 1], heading="style;url(evil)", ink="invalid")))
    result = sources.read_reference("", [BytesIO(image_bytes())], design_only=True)
    assert result["theme"] == "source" and result["font"] == "source"
    assert result["brand"]["logo"] and not result["brand"]["banner"]
    assert result["brand"]["heading"] == "Georgia" and result["ink"] == "#252525"
    with pytest.raises(ValueError):
        identity.profile({"logo": "https://example.org/graphic.svg"})


def test_pdf_first_page_artwork_crop():
    raw = BytesIO()
    Image.new("RGB", (200, 120), "black").save(raw, "PDF")
    data = identity.image_data(raw.getvalue(), box=[.1, .1, .6, .4])
    assert data and identity.safe_image(data) == data


def test_custom_ai_style_and_refine_preserve_size_and_art(monkeypatch):
    book = dict(id="cafe", name="Cafe", recipes=[dict(name="Tea", url="https://example.org/a")])
    recipes = studio.catalog(book)
    design = dict(body="Verdana", heading="Arial", columns=3, accent="#aa4400")
    monkeypatch.setattr(studio, "complete", lambda *args: dict(brand=design, dishes=[dict(recipe=1)]))
    draft = studio.compose(book, recipes, dict(mode="design", brief="Tea room"))
    assert (draft["theme"], draft["columns"]) == ("source", 3)
    draft.update(width=8.25, height=14)
    draft["brand"]["logo"] = identity.image_data(image_bytes())
    draft["sectionDetails"] = [dict(name=draft["dishes"][0]["section"], note="Served hot",
                                    image=draft["brand"]["logo"])]
    draft["dishes"][0].update(code="T1", spicy=True)

    def refine(action, rules, content):
        assert action == "refine" and "data:image" not in content
        assert json.loads(content)["current"]["brand"]["body"] == "Verdana"
        return dict(brandChanges={"price": "dots", "logo": "invalid"}, theme="wine")
    monkeypatch.setattr(studio, "complete", refine)
    result = studio.compose(book, recipes, dict(mode="refine", brief="Dotted prices", draft=draft))
    assert result["brand"]["logo"] == draft["brand"]["logo"]
    assert result["sectionDetails"] == draft["sectionDetails"]
    assert result["dishes"] == draft["dishes"] and result["brand"]["price"] == "dots"
    assert result["theme"] == "source" and result["width"] == 8.25 and result["height"] == 14


@pytest.mark.parametrize("width", [0, 3.4, 37, float("nan"), "inf", None])
def test_paper_size_bounds(width):
    with pytest.raises(ValueError):
        identity.dimensions({"width": width})


def test_exact_custom_print_size_and_old_default(monkeypatch):
    assert identity.dimensions({}) == dict(width=8.5, height=11)
    monkeypatch.setattr(studio, "saved_draft", lambda detail: dict(width=12, height=8.25))
    html, options = pdf.studio_print_document({})
    assert "size:12.0in 8.25in" in html
    assert options["print_options"]["paperWidth"] == 12
    assert options["print_options"]["paperHeight"] == 8.25


@browser_scenario()
def test_branded_preview_and_print_pagination():
    from test_ingredient_image_lightbox import playwright_runtime

    node, module = playwright_runtime()
    script = Path(__file__).with_name("browser") / "menu_paper.cjs"
    subprocess.run([node, str(script), module], check=True, timeout=180, env=browser_env())
