# Private receipt storage

On the AI Pantry server, open **Settings → Privacy & Storage**. Local server storage is the default. The app makes no public receipt links. Cloud storage remains unavailable until the server has separate R2 credentials and an encryption key. Each account chooses its own default.

## Connect a private Cloudflare R2 bucket

1. In the [Cloudflare dashboard](https://dash.cloudflare.com/), open **Storage & databases → R2 Object Storage → Overview** and choose **Create bucket**. Use the standard default jurisdiction and a new name such as `ai-pantry-private-receipts`. The wizard uses the default jurisdiction endpoint. [Bucket instructions](https://developers.cloudflare.com/r2/buckets/create-buckets/)
2. Under the new bucket’s **Settings**, keep **Public Development URL** disabled and leave **Custom Domains** empty. Keep this bucket separate from recipe and menu publishing. The server handles each file request, so browser CORS rules are unnecessary. Avoid bucket expiration rules that could delete files before the app’s retention date. [Public access controls](https://developers.cloudflare.com/r2/buckets/public-buckets/)
3. Back on **R2 Overview**, copy your **Account ID**. Under **Account Details → API Tokens → Manage**, select **Create Account API token**. Choose **Object Read & Write** and restrict the token to the new receipt bucket only. Save the **Access Key ID** and **Secret Access Key** in a password manager. [Token instructions](https://developers.cloudflare.com/r2/api/tokens/)
4. In PowerShell, from the repository root on the server, run the interactive setup. Enter the account ID, bucket name and two S3 keys when prompted. Keep these values out of chat, source control and command history.

```powershell
.\.venv\Scripts\python.exe .\scripts\configure_receipt_storage.py
```

5. Setup verifies encrypted upload, retrieval and deletion using random bytes. It creates a Git-ignored `.env.receipts` file using a newly generated key and refuses to overwrite it. **Back up the encryption key securely** and restrict read access to the application service account and trusted administrators. A lost key makes existing cloud originals unreadable. The wizard tests S3 permissions. Public-access settings must be checked separately in Cloudflare.
6. Open **Settings → Privacy & Storage → Refresh**. Choose **Private cloud** and save. The setting applies to new uploads. Use **Move all to private cloud** or a single receipt's move action to transfer existing originals explicitly. Test a small receipt first. The app reads each copy back before removing its source.

## Operations

- The server reads `.env.receipts` when connecting. Environment variables of the same names take priority. If using a secret manager instead, provide `RECEIPT_R2_ACCOUNT_ID`, `RECEIPT_R2_BUCKET_NAME`, `RECEIPT_R2_ACCESS_KEY_ID`, `RECEIPT_R2_SECRET_ACCESS_KEY` and `RECEIPT_R2_ENCRYPTION_KEY` (32 random bytes in standard base64). Restart the server after changing process environment variables. Preserve the encryption key and bucket when rotating S3 credentials.
- Use HTTPS for any connection beyond localhost. Server-to-R2 traffic uses HTTPS. The app encrypts originals with AES-GCM before upload. R2 also provides [encryption at rest](https://developers.cloudflare.com/r2/reference/data-security/). The app server can decrypt files to fulfill authorized requests. A user who downloads a file controls their copy.
- Originals include PDFs, image sets and saved pasted text. The server temporarily stages uploads for local parsing. Purchase history, item lines, totals, transaction references and duplicate fingerprints remain on the server even after original deletion. Protect server disks, the history database and backups separately. Neither local files nor purchase history are encrypted by the R2 key.
- **Purchase history only** removes each new original when its review is confirmed. New canceled and unreadable uploads are cleaned up automatically. Earlier canceled files can be removed with **Clear canceled & failed**. Abandoned pending reviews remain until canceled, deleted or expired.
- **Automatically delete saved originals** applies to existing and new receipts. Choose never, 30, 90 or 365 days from upload. The standard `app.py` server checks at startup and hourly. Opening the panel also retries due work. Expired originals are unavailable for download. If running only WSGI workers, schedule `PushShoppingList.services.receipt_storage.run_due(app)` hourly in the same environment.
- An interrupted move can leave a pending cleanup. Restore access to the original bucket and key and use **Retry cleanup**. A bulk operation processes receipts individually. Earlier successful steps remain in effect if a later step fails. Review the refreshed list before retrying. Deletion cannot retract prior downloads or remove separate backup copies.
