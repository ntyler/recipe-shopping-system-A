"""Exercise the integrated reader against an isolated saved recipe."""
from pathlib import Path

import pytest

from PushShoppingList.routes import recipe_routes
from test_recipe_preview_quick_edit import run_quick_edit


def test_preview_cover_viewer(monkeypatch, tmp_path):
    monkeypatch.setattr(recipe_routes, "_preview_cover_url", lambda *args, **kwargs: "/static/viewer-card.png")
    scenario = Path(__file__).with_name("browser").joinpath("recipe_cover_viewer.cjs").read_text(encoding="utf-8")
    run_quick_edit(monkeypatch, tmp_path, scenario, recipe_title="Aguadito de Pollo",
                   servings="4 servings", direct_preview=True, has_touch=True,
                   ingredients=[{"ingredient": "chicken thighs", "amount": 2, "unit": "piece"},
                                {"ingredient": "rice", "amount": 1, "unit": "cup"}],
                   equipment=[{"equipment": "large pot"}, {"equipment": "cutting board"}],
                   instructions=[{"instruction": "Heat the oil in a large pot over medium heat."}],
                   cover_image={"url": "/static/viewer-original.png", "source": "structured_data"})


@pytest.mark.parametrize("cover", [{}, {"url": "/static/broken-cover.png", "source": "uploaded_image"}])
def test_unavailable_cover_has_no_viewer(monkeypatch, tmp_path, cover):
    run_quick_edit(monkeypatch, tmp_path, r"""
        await page.route('**/static/broken-cover.png', route => route.fulfill({contentType:'image/png',body:'invalid'}));
        await page.goto(base + '/test-quick-edit#recipe-preview');
        await ready();
        for (const quick of [false,true]) {
            if (quick) await render('Quick Edit');
            const image = preview.locator('[data-preview-image] img');
            if (await image.count()) await image.evaluate(img => img.decode().catch(() => {}));
            assert(!await preview.locator('.reading-expand-photo').isVisible());
            assert(await preview.locator('.recipe-preview-favorite').isVisible());
            if (quick) assert(await preview.locator('button.quick-photo').isVisible());
        }
        assert.equal(saves, 0);
    """, direct_preview=True, cover_image=cover)
