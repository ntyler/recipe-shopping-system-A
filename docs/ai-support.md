# AI support in Feedback & Support

New tickets and new customer messages on existing open tickets use autonomous support when AI Pantry has its OpenAI key configured. Opening an old ticket does not trigger a reply. In **Settings → Feedback & Support → Admin Ticket Queue**, open **AI support** to switch to private drafts or human support only, set the maximum number of AI replies, and select approved answers. **AI Model Management → Customer Support** selects the model. Changes apply to subsequent requests. Turning automation off does not close tickets or send messages.

## Customer workflow

Customers can request human support during submission or in the conversation. The assistant can suggest instructions and ask for troubleshooting details. Customers can confirm resolution, report an incorrect answer, or reopen a resolved ticket. Reopening alerts staff. A subsequent customer message can receive AI help if the ticket is still unclaimed. AI replies are labeled in the conversation. Support never changes billing, accounts, orders or inventory.

Historical replies on unassigned tickets do not count as a takeover. A recorded takeover, assignment, new public staff reply or customer request for a person keeps the conversation with staff. The assistant checks older customer messages locally for human requests. Staff notes and priority edits alone do not claim a ticket. Existing sensitive handoffs, reported incorrect answers, pending staff drafts and exhausted troubleshooting limits remain with staff.

## Staff workflow

**Needs attention** shows open tickets waiting on staff and work already in progress. The other queues show AI conversations, human tickets waiting on customers, AI resolutions, or all tickets within the open or closed view. Staff can take over an AI conversation, reply, or assign the ticket. Private notes do not interrupt the assistant.

The in-app bell uses **New tickets** for human handoffs. Staff see one notification for the handoff, then normal notifications for subsequent customer activity. Existing per-person notification preferences still apply. The ticket history contains the conversation and staff can review the handoff reason, suggestions already made and model used. Private drafts become public only when staff send a reply.

## Routing and data

The model selects a reviewed answer from `PushShoppingList/services/support_agent.py`. The server rejects unknown, repeated or low-confidence choices. The model gets the category, redacted subject and description, selected form details, optional device type, previous answer identifiers and latest customer message. Redaction is best effort. Customers should leave private information out of the text. Account records, private notes and attachments are excluded.

Direct handoffs include requests for a person, sensitive issues, attachments, reports of widespread failures, repeated matching issue subjects from three customers within an hour, unsupported questions, exhausted attempts and provider errors. The default is two AI replies. The next unresolved reply goes to staff. With no configured key, new tickets use the original human queue.

Usage is recorded separately under `system-support-ai` so support calls do not debit the customer's AI usage. The queue settings show customer-confirmed resolutions, incorrect-answer reports, token usage and cost when pricing is configured. These figures are a snapshot of the ticket store when the page loads. The service limits concurrent AI work to three calls per process and checks recent usage before model calls. Model requests run outside the ticket write lock and the server rechecks the conversation before posting.
