# Store logos

Stores, Shopping Lists, Compare Prices, the cart, receipts, purchase history, shopping trips and settings share local SVGs from `PushShoppingList/static/images/stores/`. The files are named after the built-in store keys.

| Store | Artwork source |
| --- | --- |
| ALDI | [ALDI US](https://dm.cms.aldi.cx/is/content/prod1amer/aldius-logo) |
| Kroger | [The Kroger Co.](https://www.thekrogerco.com/wp-content/uploads/2026/06/logo.svg) |
| Walmart | [Walmart Spark via Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Walmart_spark_%282025%29.svg) |
| Meijer | [Meijer Newsroom](https://newsroom.meijer.com/images/meijer-logo.svg) |
| Target | [Target bullseye via Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Target_Corporation_logo_%28vector%29.svg) |
| Costco | [Costco Wholesale via Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Costco_Wholesale_logo_2010-10-26.svg) |

Use `<store-logo brand="{{ store_key }}"></store-logo>` alongside a readable label. The element is decorative and hidden from assistive technology. With four or more stores, Shopping Lists uses the logo as the compact column heading and keeps the name in the button's tooltip and accessible label. Native select options stay text-only.

## Custom stores

New and existing stores use their saved website, search link or store selector link, in that order. Older stores get logos automatically when displayed, without rewriting their settings. Built-in stores keep their bundled artwork.

Saving a store does not wait for its website. When the logo first appears, the server requests the public HTTPS homepage without the saved path, search terms, login or cookies. It looks for a published logo, then an app icon or favicon. It accepts raster images and saves only the decoded pixels as a small PNG in the account’s `store-logos` cache. Unavailable sites and unsupported images keep the storefront icon. A failed lookup can retry after 24 hours. Changing the site uses a separate cache entry.

To bundle additional artwork, save a self-contained SVG under the store key and add the key to the `data-store-logos` template in `PushShoppingList/templates/layouts/app_layout.html` and the built-in store configuration.
