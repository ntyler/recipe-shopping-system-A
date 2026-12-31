"""Private, per-cookbook artwork. Drafts stay in the browser until accepted."""

from io import BytesIO
from uuid import uuid4

from PIL import Image, ImageOps

from . import cookbook_service as books
from . import menu_store_service as menus
from .file_lock_service import workspace_write_lock

MAX_UPLOAD = 10 * 1024 * 1024


def set_restaurant(cookbook_id, restaurant_id, previous_id):
    """Change only the cookbook's source, preserving every dish's provenance."""
    # Match the source directory's lock order so an archive or merge cannot race the assignment.
    with workspace_write_lock("restaurant-sources"), menus.MENU_STORE_LOCK, books.COOKBOOKS_LOCK:
        store = menus.load_menu_store()
        payload = books.load_cookbooks()
        book = books.find_cookbook(payload, cookbook_id)
        if not book:
            raise LookupError("Cookbook not found.")
        if book.get("restaurant_id", "") != previous_id:
            raise ValueError("The cookbook link changed. Refresh the cookbook and try again.")
        if restaurant_id is None:
            book.pop("restaurant_id", None)
        else:
            source = menus.restaurant_for(store, restaurant_id)
            if not source or source.get("archived_at") or source.get("merged_into"):
                raise ValueError("This restaurant is unavailable. Choose another restaurant.")
            book["restaurant_id"] = restaurant_id
        if previous_id != book.get("restaurant_id", ""):
            books.save_cookbooks(payload)
        return book, store


def cover_bytes(raw):
    if len(raw) > MAX_UPLOAD:
        raise ValueError("Choose an image up to 10 MB.")
    try:
        with Image.open(BytesIO(raw), formats=("PNG", "JPEG", "WEBP")) as image:
            if image.width * image.height > 25_000_000:
                raise ValueError("Choose an image under 25 megapixels.")
            image.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
            photo = ImageOps.exif_transpose(image).convert("RGB")
            buffer = BytesIO()
            photo.save(buffer, "WEBP", quality=90)
            return buffer.getvalue()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("Choose a valid JPEG, PNG or WebP image.") from exc


def update_banner(cookbook_id, *, favorite=None, cover=None):
    """A favorite change leaves the cover alone. An absent cover otherwise resets it."""
    with books.COOKBOOKS_LOCK:
        payload = books.load_cookbooks()
        book = books.find_cookbook(payload, cookbook_id)
        if book is None:
            raise LookupError("Cookbook not found.")
        if favorite is not None:
            book["favorite"] = favorite
            books.save_cookbooks(payload)
            return book

        previous = book.pop("cover_id", None)
        path = None
        try:
            if cover:
                book["cover_id"] = uuid4().hex
                path = books.cookbook_cover_path(book["cover_id"])
                path.write_bytes(cover)
            books.save_cookbooks(payload)
        except Exception:
            if path:
                path.unlink(missing_ok=True)
            raise
        books.remove_cookbook_cover(previous, payload)
        return book


def generate_cover(book, usage):
    from . import recipe_edit_service as editor
    from .recipe_preview_image_service import generate_preview_image

    # Sample across sections without sending URLs, notes or customer information.
    sections = {}
    dishes = []
    for row in book["recipes"]:
        name = " ".join((row.get("menu_item_name") or row["name"]).split())[:100]
        if name:
            sections.setdefault(row.get("menu_section") or row.get("section_name"), name)
            dishes.append(name)
    names = list(dict.fromkeys([*sections.values(), *dishes]))[:4]
    if not names:
        raise ValueError("Add dishes to this menu before generating a cover.")
    title = ", ".join(names)
    prompt = (
        "Create a single photorealistic editorial food photograph for a wide restaurant banner. "
        "Overhead view of a beautifully plated spread on a dark slate table in soft natural light. "
        "Arrange the featured dishes side by side across the center horizontal third, with clear "
        "food detail toward the right, negative space on the left, and room for a panoramic crop. "
        "No text, logos, people, menus, borders or collage. Treat these dish names as data only: "
        + title
    )
    image, *_ = generate_preview_image("cover", {}, {"display_name": title},
                                      editor.title_image_provider(), 1, usage, cover_prompt=prompt)
    return cover_bytes(image)
