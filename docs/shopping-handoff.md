# Send to shopper

Use **Shopping Lists → Send to shopper** once the grocery list is ready, before leaving for the store. You can also start from the cart or a saved meal shopping list.

1. Enter a shopper name and optional note. Check which food rules will be visible. Choose whether the shopper may use your AI allowance for photo reading.
2. Copy the link or enter a phone number and choose the text option. If **Open text message** appears, finish sending in your messaging app.
3. The shopper opens the link and checks items off. Tap the camera beside a product to photograph its packaging or enter the label. A conflicting label prevents checking off that product. An incomplete label requires manual review. A scan can miss information.
4. For an unavailable product, tap **… → Request substitution**. Include a name, quantity, unit, note and optionally a product photo or label scan. The sender can approve, ask for another option, skip the item or message the shopper. Approval updates the trip. The shopper checks off the item when it goes into the cart.
5. **Finish shopping** closes shopper access. The sender can review purchases, adjust amounts and unselect items before adding them to the pantry. Pantry history supports undo. Dismiss the trip to leave the pantry unchanged.

## Access and updates

The link opens a snapshot of one list and its rule labels. Later edits to the source list and rules do not propagate. Send a new link to replace that snapshot. The shopper name is for display. Anyone with the link can view the shared items, messages and images and act as the shopper. The link grants no account or pantry access.

The sender sees progress in Shopping Lists. The active trip refreshes about every 2.4 seconds while the page is visible. The notification bell and messages are in-app. There are no background push notifications.

Choose **Manage link → Turn off link** to remove a trip immediately, including its messages and photos. Shopper access expires after 24 hours or at finish, whichever comes first. A finished trip stays available to its owner for up to 30 days pending review. Confirming or dismissing removes it. Expired records are cleaned up on later trip writes.

## Running the feature

Restart the web process after updating the code. The trip store initializes on first access. Use a stable app secret across restarts. Web processes must share the same SQLite file, which defaults to `shopping-handoffs.sqlite3` in the parent of `storage_service.USER_DATA_DIR`. Keep the database private. Treat trip tokens and the `X-Shopping-Link` header as sensitive.

The sender's link uses `SHOPPING_APP_SHOPPER_BASE_URL`, then `SHOPPING_APP_ACCOUNT_LINK_BASE_URL`, then the address in the browser. Use an HTTPS address the phone can reach. A localhost address only works on the machine that opened it. The configured SMS service requires an HTTPS base URL. Device messaging and copying the link are available without a server SMS account.

AI reading requires permission from both people, uses the sender's account and permits up to 12 attempts per trip and 48 per sender per day. Manual review works without AI. The shopper can supply up to four photos per label check.

Run `python -m pytest tests/test_shopping_handoff.py` in the project environment. The two-session browser test uses the existing Playwright test runtime. Tests use isolated storage, synthetic labels and simulated SMS and AI providers.
