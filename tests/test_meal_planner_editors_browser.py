"""Chromium exercises the production dialog/template/CSS against isolated real APIs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading

from flask import Response, render_template_string, send_from_directory
import pytest
from werkzeug.serving import make_server

from browser_queue import browser_env, browser_scenario
from PushShoppingList.routes import main_routes
from PushShoppingList.services import recipe_url_service
from PushShoppingList.services.recipe_url_service import recipe_edit_page_url
from test_meal_prep_batches import scoped_client, sign_in


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('script', ['meal_planner_editors.cjs', 'meal_calendar_drag.cjs', 'meal_planner_yield_split.cjs', 'meal_planner_shared_portions.cjs', 'meal_planner_recipe_portions.cjs', 'meal_planner_yield_coverage.cjs', 'meal_planner_upcoming_days.cjs', 'meal_planner_people_days.cjs', 'meal_planner_serving_preferences.cjs', 'meal_planner_servings_controls.cjs', 'meal_planner_distribution_actions.cjs', 'meal_planner_calendar_switch.cjs', 'meal_planner_auto_split.cjs', 'meal_planner_editable_yield.cjs', 'meal_planner_saved_plans.cjs'])
@browser_scenario()
def test_simultaneous_meal_editors_in_chromium(scoped_client, monkeypatch, script):
    node = shutil.which('node')
    module = os.environ.get('AI_PANTRY_PLAYWRIGHT_MODULE', 'playwright')
    if not node or subprocess.run([node, '-e', 'require.resolve(process.argv[1])', module], capture_output=True).returncode:
        pytest.skip('Set AI_PANTRY_PLAYWRIGHT_MODULE to an installed Playwright module')
    recipes = [dict(url=f'recipe://{name.lower()}', name=name, default_servings=servings, yield_servings=servings,
                    image_url={'Bread': '/qa-static/images/ai-pantry-home-hero.png', 'Soup': '/qa-static/images/ai-pantry-home-banner-v4.png'}.get(name, ''),
                    image_alt=f'{name} recipe photo',
                    yield_label=f'{servings} servings', ingredient_requirements=[{
                        'id': 'oil', 'label': 'Oil', 'default_option_id': 'olive',
                        'options': [{'id': 'olive', 'label': 'Olive', 'items': []},
                                    {'id': 'sunflower', 'label': 'Sunflower', 'items': []}],
                    }]) for name, servings in [('Bread', 8), ('Soup', 4), ('Rice', 6), ('Salad', 2)]]
    monkeypatch.setattr(main_routes, 'recipe_url_rows', lambda: recipes)
    monkeypatch.setattr(recipe_url_service, 'current_user', main_routes.current_public_user)
    app = scoped_client.application
    source = (ROOT / 'PushShoppingList/static/js/app.js').read_text(encoding='utf-8')
    workspace = (ROOT / 'PushShoppingList/templates/sections/app_workspaces.html').read_text(encoding='utf-8')
    dialog = workspace[workspace.index('<dialog id="mealPlannerDialog"'):workspace.index('<dialog id="mealPlannerDeleteDialog"')]

    @app.get('/editor-qa')
    def editor_page():
        return render_template_string('''<!doctype html><html data-public-auth-theme="dark"><head>
            <meta name="viewport" content="width=device-width, initial-scale=1"><title>AI Pantry — Meal Planner</title><link rel="icon" href="data:,">
            <link rel="stylesheet" href="/qa-static/css/app.css"><link rel="stylesheet" href="/qa-static/css/recipe-preview.css">
            </head><body style="background:var(--app-bg);color:var(--app-text);padding:24px">
            <main id="mealPlannerPage"><h1>Meal Planner</h1><button onclick="openMealPlannerDialog('2026-10-05','dinner')">Add Meals</button>
            <p data-meal-planner-refresh-status hidden></p><div id="plannerMealsPanel"></div>'''
            + dialog + '''</main><script src="/qa-static/js/meal-plan-schedule.js"></script>
            <script src="/qa-static/js/meal-plan-panel.js"></script><script src="/editor-controller.js"></script>
            <script>async function refreshMealPlannerWorkspace(){return true;}</script></body></html>''',
            meal_plan_recipe_options=recipes, recipe_edit_page_url=recipe_edit_page_url)

    @app.get('/editor-qa/plan-cards')
    def plan_cards():
        from PushShoppingList.services.meal_plan_service import load_meal_plan
        card = workspace[workspace.index('<article class="app-meal-card'):]
        card = card[:card.index('</article>') + len('</article>')]
        return render_template_string('{% for meal in meals %}' + card + '{% endfor %}',
                                      meals=load_meal_plan()['meals'], day={'weekday': 'Mon', 'day_label': '10/5'}, meal_type='dinner',
                                      recipe_edit_page_url=recipe_edit_page_url)

    @app.get('/qa-static/<path:name>')
    def assets(name):
        return send_from_directory(ROOT / 'PushShoppingList/static', name)

    @app.get('/editor-controller.js')
    def controller():
        status = source[source.index('function setMealPlannerStatus('):source.index('async function toggleMealPlannerPrepStep(')]
        scheduling = source[source.index('function formatMealPlannerServingNumber'):source.index('function openMealPlannerDeleteDialog')]
        return Response(status + scheduling, mimetype='text/javascript')

    sign_in(scoped_client, 'editor-qa')
    cookie = scoped_client.get_cookie(app.config['SESSION_COOKIE_NAME'])
    server = make_server('127.0.0.1', 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = subprocess.run(
            [node, str(ROOT / 'tests/browser' / script), module, f'http://127.0.0.1:{server.server_port}'],
            env=browser_env(),
            input=json.dumps({'name': cookie.key, 'value': cookie.value, 'domain': '127.0.0.1', 'path': '/'}),
            capture_output=True, text=True, timeout=180,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
