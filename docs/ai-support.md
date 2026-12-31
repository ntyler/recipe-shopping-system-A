# AI support in Feedback & Support

New tickets and new customer messages on existing open tickets use autonomous support when AI Pantry has its OpenAI key configured. Opening an old ticket does not trigger a reply. In **Settings → Feedback & Support → Admin Ticket Queue**, open **AI support** to switch to private drafts or human support only, set the maximum number of AI replies, and choose optional product references. **AI Model Management → Customer Support** selects the model. Changes apply to subsequent requests. Turning automation off does not close tickets or send messages.

## Customer workflow

Customers can request human support during submission or in the conversation. The assistant can suggest instructions and ask for troubleshooting details. Customers can confirm resolution, report an incorrect answer, or reopen a resolved ticket. Reopening alerts staff. A subsequent customer message can receive AI help if the ticket is still unclaimed. AI replies are labeled in the conversation. Support never changes billing, accounts, orders or inventory.

Historical replies on unassigned tickets do not count as a takeover. A takeover, assignment or new public staff reply keeps the conversation with staff until an administrator explicitly hands it back. The assistant checks older customer messages locally for human requests. Staff notes and priority edits alone do not claim a ticket.

## Staff workflow

When you select **My Tickets** or **Admin Ticket Queue**, your account remembers that tab for the next visit. **My Tickets** is the default and the fallback if you lose admin access. Opening a ticket link, viewing tickets from User Management or starting a new ticket leaves your saved tab unchanged.

The **AI support** panel starts collapsed. Use the toolbar button or the section heading to expand or collapse it. Your account remembers that choice across visits and devices. Only **Save support settings** changes the shared support rules.

**Needs attention** shows open tickets waiting on staff and work already in progress. The other queues show AI conversations, human tickets waiting on customers, AI resolutions, or all tickets within the open or closed view. Staff can take over an AI conversation, reply, or assign the ticket. Private notes do not interrupt the assistant.

To answer an unanswered customer message, open the ticket in **Admin Ticket Queue** and select **Send AI reply** above the conversation. In draft mode, **Generate AI draft** creates a private draft for staff review. Both actions use the full public conversation, including the original request, and apply the usual safety checks and reply limit. Private notes stay out of the conversation sent to the AI.

The button appears only when the latest public message is customer text without an attachment and the ticket is eligible for AI support. It disappears after a public reply. If the ticket or AI settings change during generation, reopen the ticket to review the latest state.

If staff control an open ticket, select **Hand back to AI** first. This clears the staff assignment, records the change in Activity history and moves the ticket to **AI handling**. The ticket keeps its status, conversation and usage history. No message or notification is sent by the handoff itself.

Hand-back starts a fresh allowance under the configured reply limit. Staff can request an AI reply immediately if a customer message is pending, or wait for the next one. An administrator testing their own ticket can send customer messages from **My Tickets**. A public reply written by an admin takes the ticket back for staff.

Hand-back is unavailable when AI support is off or unconfigured, the ticket is closed or resolved, or the customer requested a person or reported an incorrect AI answer. Sensitive and high-impact handoffs also stay with staff.

The in-app bell uses **New tickets** for human handoffs. Staff see one notification for the handoff, then normal notifications for subsequent customer activity. Existing per-person notification preferences still apply. The ticket history contains the conversation and staff can review the handoff reason, suggestions already made and model used. Private drafts become public only when staff send a reply.

## Routing and data

The assistant can explain what it does, give examples and describe which topics need staff. For example, it can say that staff handle billing. An actual request for a refund, a compromised account or a food safety concern goes to staff. Asking when a person is needed does not by itself opt the customer out of AI support.

The assistant writes a new reply or draft using the full customer-visible conversation in chronological order. This includes the opening description, earlier customer messages, public staff updates and resolutions, prior AI replies and the latest customer message. Product references provide facts about AI Pantry. Clearing every reference still allows responses based on the conversation. Disabling a reference removes it from the product notes. Earlier messages that mention it remain part of the conversation.

The model also receives the category, subject, selected form details and optional device type. The app strips author metadata and excludes other tickets, account records, private notes, unsent drafts, status events and attachments. It attempts to redact links, email addresses, long numbers and tokens in message text before sending it. Redaction is best effort. Customers should leave private information out of the text.

The server accepts only complete, high-confidence replies of up to 1,200 characters. It checks for repeated answers, links, requests for credentials and unsupported claims of actions. Failed checks route the ticket to staff. The admin summary distinguishes a blocked reply from an uncertain answer without saving the rejected text. A later customer message can still receive AI help if no one has taken over and the ticket remains eligible. A conversation over 96,000 characters goes to staff so the model never receives a shortened history. The assistant cannot call tools or resolve a ticket.

Direct handoffs include requests for a person, sensitive issues, attachments, reports of widespread failures, repeated matching issue subjects from three customers within an hour, unsupported questions, exhausted attempts and provider errors. The default is two AI replies. The next unresolved reply goes to staff. With no configured key, new tickets use the original human queue.

Usage is recorded separately under `system-support-ai` so support calls do not debit the customer's AI usage. The queue settings show customer-confirmed resolutions, incorrect-answer reports, token usage and cost when pricing is configured. These figures are a snapshot of the ticket store when the page loads. The service limits concurrent AI work to three calls per process and checks recent usage before model calls. Model requests run outside the ticket write lock and the server rechecks the conversation before posting.
