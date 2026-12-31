# AI support in Feedback & Support

New tickets and new customer messages on existing open tickets use autonomous support when AI Pantry has its OpenAI key configured. Opening an old ticket does not trigger a reply. In **Settings → Feedback & Support → Admin Ticket Queue**, open **AI support** to switch to private drafts or human support only, set the maximum number of AI replies, and choose optional product references. **AI Model Management → Customer Support** selects the model. Changes apply to subsequent requests. Turning automation off does not close tickets or send messages.

## Customer workflow

Customers can request human support during submission or in the conversation. The assistant can suggest instructions and ask for troubleshooting details. Customers can confirm resolution, report an incorrect answer, or reopen a resolved ticket. Reopening alerts staff. A subsequent customer message can receive AI help if the ticket is still unclaimed. AI replies are labeled in the conversation. Support never changes billing, accounts, orders or inventory.

Historical replies on unassigned tickets do not count as a takeover. A takeover, assignment or new public staff reply keeps the conversation with staff until an administrator explicitly hands it back. The assistant checks older customer messages locally for human requests. Staff notes and priority edits alone do not claim a ticket.

## Staff workflow

The **AI support** panel starts collapsed. Use the toolbar button or the section heading to expand or collapse it. Your account remembers that choice across visits and devices. Only **Save support settings** changes the shared support rules.

**Needs attention** shows open tickets waiting on staff and work already in progress. The other queues show AI conversations, human tickets waiting on customers, AI resolutions, or all tickets within the open or closed view. Staff can take over an AI conversation, reply, or assign the ticket. Private notes do not interrupt the assistant.

To return an open ticket to AI, open it in **Admin Ticket Queue** and select **Hand back to AI** above the conversation. This clears the staff assignment, records the change in Activity history and moves the ticket to **AI handling**. The ticket keeps its status, conversation and usage history. No message or notification is sent by the handoff itself.

The next customer message starts a fresh allowance under the configured reply limit. In draft mode, staff still review the reply before sending it. An administrator testing their own ticket should send that message from **My Tickets**. A public reply from the admin queue takes the ticket back for staff.

Hand-back is unavailable when AI support is off or unconfigured, the ticket is closed or resolved, or the customer requested a person or reported an incorrect AI answer. Sensitive and high-impact handoffs also stay with staff.

The in-app bell uses **New tickets** for human handoffs. Staff see one notification for the handoff, then normal notifications for subsequent customer activity. Existing per-person notification preferences still apply. The ticket history contains the conversation and staff can review the handoff reason, suggestions already made and model used. Private drafts become public only when staff send a reply.

## Routing and data

The assistant writes a new reply or draft using the full customer-visible conversation in chronological order. This includes the opening description, earlier customer messages, public staff updates and resolutions, prior AI replies and the latest customer message. Product references provide facts about AI Pantry. Clearing every reference still allows responses based on the conversation. Disabling a reference removes it from the product notes. Earlier messages that mention it remain part of the conversation.

The model also receives the category, subject, selected form details and optional device type. The app strips author metadata and excludes other tickets, account records, private notes, unsent drafts, status events and attachments. It attempts to redact links, email addresses, long numbers and tokens in message text before sending it. Redaction is best effort. Customers should leave private information out of the text.

The server accepts only complete, high-confidence replies of up to 1,200 characters. It checks for repeated answers, links, requests for credentials and unsupported claims of actions. Failed checks route the ticket to staff. A conversation over 96,000 characters goes to staff so the model never receives a shortened history. The assistant cannot call tools or resolve a ticket.

Direct handoffs include requests for a person, sensitive issues, attachments, reports of widespread failures, repeated matching issue subjects from three customers within an hour, unsupported questions, exhausted attempts and provider errors. The default is two AI replies. The next unresolved reply goes to staff. With no configured key, new tickets use the original human queue.

Usage is recorded separately under `system-support-ai` so support calls do not debit the customer's AI usage. The queue settings show customer-confirmed resolutions, incorrect-answer reports, token usage and cost when pricing is configured. These figures are a snapshot of the ticket store when the page loads. The service limits concurrent AI work to three calls per process and checks recent usage before model calls. Model requests run outside the ticket write lock and the server rechecks the conversation before posting.
