"""Shared library order, destinations and discoverability for the app shell."""
from dataclasses import dataclass
from hashlib import sha256

from flask import request, url_for


@dataclass(frozen=True)
class Library:
    key: str
    label: str
    endpoint: str
    keywords: str
    title: str = ""
    admin_only: bool = False
    workspace_scoped: bool = True
    signed_in_only: bool = False


LIBRARIES = (
    Library("ingredients", "Ingredients", "main_bp.master_data_ingredients_route",
            "ingredient management ingredient library", title="Ingredient"),
    Library("equipment", "Equipment", "main_bp.master_data_equipment_route",
            "equipment management kitchen tools"),
    Library("units", "Units", "main_bp.master_data_units_route", "measurement units"),
    Library("types", "Types", "main_bp.master_data_types_route", "ingredient types"),
    Library("cuisine_categories", "Cuisine Categories", "main_bp.master_data_cuisine_categories_route",
            "cuisines cuisine category"),
    Library("restaurant_sources", "Restaurant Sources", "main_bp.master_data_restaurant_sources_route",
            "restaurant locations menus recipes sources duplicates"),
    Library("store_sections", "Store Sections", "main_bp.master_data_store_sections_route",
            "store section aisles"),
    Library("dietary_profiles", "Dietary Profiles", "main_bp.master_dietary_profiles",
            "dietary profile food restriction rules", signed_in_only=True, workspace_scoped=False),
    Library("health_conditions", "Health Conditions", "main_bp.master_health_conditions",
            "health condition library", title="Health Conditions Master Library",
            admin_only=True, workspace_scoped=False),
)

# Only the workspace registries support the legacy scope/query canonicalizer.
PAGE_ENDPOINTS = {library.key: library.endpoint for library in LIBRARIES if library.workspace_scoped}


def navigation(user, guest):
    """Return only public library metadata allowed for this viewer, never records."""
    user_id = (user or {}).get("user_id") if not guest else None
    if not user_id and not guest:
        return {}
    libraries = [
        dict(key=item.key, label=item.label, title=item.title or item.label, active=request.endpoint == item.endpoint,
             url=url_for(item.endpoint), keywords=item.keywords)
        for item in LIBRARIES
        if (not item.signed_in_only or user_id) and (not item.admin_only or (user_id and user.get("is_admin")))
    ]
    if not libraries:
        return {}
    # Keep the browser preference opaque, independent of an admin's target scope.
    owner = sha256(f"master-data:{user_id}".encode()).hexdigest()[:24] if user_id else ""
    current = next((item for item in libraries if item["active"]), None)
    return dict(owner=owner, libraries=libraries, current=current)


def search_shortcuts(workspace):
    libraries = workspace.get("libraries", [])
    if not libraries:
        return []
    return [
        dict(key="workspace", title="Master Data Management", url=libraries[0]["url"],
             keywords="core tables reference data master tables data management"),
        *(dict(key=library["key"], title=library["label"] + " — Master Data",
               url=library["url"], keywords=library["title"] + " " + library["keywords"])
          for library in libraries),
    ]
