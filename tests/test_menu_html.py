"""A saved Studio design should download as one offline, guest-facing document."""
import json
from pathlib import Path

from PushShoppingList.services import menu_identity as identity
from test_cookbook_menu_picker import menu_client
from test_cookbook_restaurant_picker import library
from test_ingredient_image_lightbox import run_browser
from test_mobile_cookbooks import cookbook_client, rules_app


def test_studio_html_download(menu_client, rules_app):
    path = "/cookbooks/supper/menu-builder/studio/"
    headers = {"X-Requested-With": "fetch"}
    draft = menu_client.post(path + "original", json={}, headers=headers).json["draft"]
    art = Path(rules_app.static_folder) / "images" / "studio"
    brand = identity.profile(dict(
        banner=identity.image_data((art / "original.webp").read_bytes(), banner=True),
        logo=identity.image_data((art / "sprig.webp").read_bytes()),
        heading="Georgia", body="Arial", size=16, columns=2, flow="rows", separators=True,
        accent="#963e17", summary="Private branding notes",
    ))
    identity.apply_profile(draft, brand)
    sections = ["Small plates", "Rice & noodles", "Sushi", "Sashimi", "Hand rolls",
                "Tempura", "Grill", "Bento", "Desserts", "Tea"]
    items = [
        ("Cucumber salad", "Rice vinegar, toasted sesame and scallions"),
        ("Spring rolls", "Shiitake, cabbage and sweet chili sauce"),
        ("Pork dumplings", "Pan-seared dumplings with ginger and black vinegar"),
        ("Miso soup", "White miso, silken tofu and wakame"),
        ("Crispy tofu", "Garlic, lime and a light tamari glaze"),
        ("Edamame", "Steamed soybeans with sea salt"),
    ]
    dishes = [dict(draft["dishes"][0], section=sections[0], name=name, description=desc,
                   price=f"${i+5}.00", spicy=i == 1, origin="estimate" if i == 2 else "source")
              for i, (name, desc) in enumerate(items)]
    mains = [
        ("Salmon donburi", "Grilled salmon, pickled daikon and steamed rice"),
        ("Mushroom udon", "Thick wheat noodles in a roasted mushroom broth"),
        ("Chicken katsu curry", "Crisp chicken cutlet, carrots and Japanese curry"),
        ("Cold sesame soba", "Buckwheat noodles, cucumber and sesame dressing"),
        ("Shrimp fried rice", "Wok-fried rice with egg, scallions and shrimp"),
        ("Beef yakisoba", "Seared beef, cabbage and stir-fried noodles"),
    ]
    for section in sections[1:]:
        for i in range(24):
            name, desc = mains[i] if section == sections[1] and i < len(mains) else (f"Special {i+1}", "")
            dishes.append(dict(section=section, name=name, description=desc, price="$12",
                               origin="source", breakBefore=i == 15))
    dishes[-1].update(name="Milk tea <3", description='</style><script>alert("test")</script>')
    draft.update(restaurant="Juniper & Rice", title="Dinner", cuisine="Japanese kitchen", dishes=dishes,
                 width=9, height=12, sectionDetails=[
                     dict(name="Tea", note="Served hot or iced", image=brand["banner"])])
    saved = menu_client.post(path + "save", json={"draft": draft}, headers=headers).json
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_html.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "cookie": {"name": cookie.key, "value": cookie.value}, "id": saved["id"],
    }, timeout=300)
    assert result["errors"] == []
    assert menu_client.get("/api/menu-history?menu_id=" + saved["id"]).json["logs"] == []
