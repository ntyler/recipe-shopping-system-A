# AI Assistant

Sign in and open **Tools → AI Assistant**, or use the sparkle button on the desktop toolbar. On a phone, open **More → AI Assistant**. Use **+** for a new chat. The clock shows previous conversations and the setting for automatic single-item additions.

The assistant remembers whether you left it open or closed and which conversation you selected, including a blank **New chat**. Sign in to the same account on another device to resume. If you left the panel closed, reopening it resumes that conversation. A conversation is only available under the shopping profile you used for it.

AI Pantry checks for changes when you return to a tab and about once a minute while it is visible. An incoming change won't switch conversations while you're composing a message. Unsent drafts and attachments stay on the current page. The first browser with a saved selection imports it if your account has no assistant preferences yet.

## Try it

- “Take me to my food rules.”
- “What is expiring soon? What can I make with it?”
- “Which store has the lowest total for the items with prices?”
- “Add two apples to my pantry.”
- “Favorite this recipe.”
- “Plan five dinners for my family of four, use my pantry, follow our food rules and build a shopping list.”
- “Open a support ticket about this issue.”

Choose a prompt to edit it, then send it. Enter sends and Shift+Enter inserts a line break. Supported browsers offer dictation after microphone permission. Dictation fills the message box for review. The browser may use a network speech service. The photo button accepts one JPEG, PNG or WebP up to 5 MB and 20 megapixels. Photos go to the model with that message. AI Pantry does not store the image in chat history.

## Review and control

Opening a page or asking a question does not change your workspace. The assistant can propose current-list additions, missing ingredients for a saved recipe, new pantry lots, a quantity adjustment, moving a pantry lot to Trash, favorites, and scheduled meals with optional shopping. Only the changes listed in the preview can be applied. Check servings, dates, food rules, ingredient amounts, pantry matches and prices. Food rule checks cannot guarantee allergy safety. Unquoted items are not included in store totals.

The automatic shopping shortcut is off by default. Enable it in Chat history on this device for direct commands like “Add milk to my shopping list.” Model-generated proposals always require confirmation. A support ticket requires **Send ticket** and shares only the displayed subject and summary plus the normal requester identity. This sends it to human support. The assistant cannot place orders, change account access or billing, or perform arbitrary operations.

Pending previews expire after 15 minutes or a new message in the same chat. The server rechecks permissions, profile, current data and the proposed result on confirmation. Changes are recorded in the conversation. **Undo** uses the app's session-specific edit history where supported, subject to its 24-hour limit, edit order and conflict checks. Sending a ticket cannot be undone. Deleting a chat does not revert saved changes.

## How recommendations work

On opening the assistant, AI Pantry checks for near-term expiration dates and a free dinner slot. Suggestions do not trigger model calls or send notifications. Recommendations depend on saved recipes, active profile rules, inventory and scheduled meals. Simple requests for several dinners plus groceries prioritize usable recipes with fewer missing ingredients, then pantry matches and favorites. The preview defaults to today and one serving if omitted. Specify dates and portions in your request. Plans can include up to 14 entries. The shopping calculation uses Meal Planner's serving and pantry reconciliation logic.

## Data and administration

The assistant uses AI Pantry's existing server-side OpenAI key. **Settings → AI Model Management → AI Assistant** selects the model (`OPENAI_ASSISTANT_MODEL`, default `gpt-4o-mini`). Choose a model supporting images for photo questions. Billable model calls use the `ai-assistant` usage category for the signed-in account. Direct shortcuts and simple local schedules do not incur model charges.

For model requests, AI Pantry sends the question, up to eight recent turns, optional image, current page and a limited workspace snapshot. It includes up to 45 recipes with ingredient summaries, 90 pantry lots, 100 shopping entries, 45 upcoming meals, food review indicators and, for price questions, saved store totals. The current recipe and matching recipe titles are prioritized. Results may be incomplete in larger libraries. Profile names, credentials, addresses, private staff notes and recipe URLs are not included as dedicated model fields. Avoid typing or uploading private information.

The assistant stores the latest 500 turns in the account workspace's `.assistant.sqlite3` file. History is filtered to the active shopping profiles. The panel shows up to 40 conversations and the latest 60 turns in a conversation. Keep the workspace on persistent storage. Chat is unavailable in guest sessions.
