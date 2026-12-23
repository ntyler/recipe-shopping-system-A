# Guest storage rollout and cleanup

Use this guide alongside the [durable data runbook](durable-data-migration-runbook.md).

## Clean up expired sessions before migration

In **Settings → System Maintenance → Guest Sessions**, administrators can use
**Preview Cleanup** with the original JSON registry and recipe database before
installing the application tables. Review the expired sessions, local files and
guest recipe row counts, then use the confirmation phrase and final dialog to
authorize that batch. A changed batch requires a fresh preview.

File cleanup skips active and undated guests, ambiguous identities, unsafe paths,
registered users and guests with linked jobs or unverified temporary data.
Orphan scanning is read-only. File cleanup commits recipe removal first, removes
verified guest directories next, and atomically updates the registry last. If
interrupted, refresh and preview expired sessions again. The registry retains
the affected IDs so the remaining steps can be retried.

Once application tables are installed or shadow mode starts, complete the
verified database cutover below before cleaning up guests. The database workflow
also supports orphan cleanup and separate retries.

## Inspect without writing

Run from the repository root with the same Python environment, working paths,
and storage configuration as the web process and workers.

```powershell
python -B scripts/guest_storage_rollout.py
```

This is the default read-only preview. Keep the report with the change record.
Check the configured mode, schema compatibility, missing tables, guest inventory,
active and expired counts, unmatched owners, unverified directories, document
statuses, artifacts, and coverage. The review fingerprint binds the source
inventory to the following stages. Do not hard-code counts or expect expired
sessions and orphaned owners to match.

- Resolve guest source errors before applying anything. Investigate every
  `other_inventory_issues` entry separately. Document the disposition of any
  blocking findings before a live change. This tool never migrates accounts
  or assigns ownership to an unmapped user directory.
- Only registered guest workspaces and guest identities supported by recipe or
  job records are considered. A folder without ownership evidence is excluded.
  Files inventoried as specialized or otherwise outside the durable document
  catalog stay in the workspace. Check their retention requirements.
- Confirm the application database is the recipe master database. Check that
  the jobs database, guest registry and workspace root are the intended sources.
  Review any shared or external files. Arrange independent recovery for external
  objects, including R2 versions, and any sources outside the backup below.
- Rehearse on isolated copies. Redirect all databases and file roots and disable
  external side effects. The automated rehearsal uses synthetic data.

## Approved maintenance window

Obtain approval for a backup and the specific migration stages before modifying
live storage. Stop all writers including web processes, queue workers and
schedulers. Repeat the preview and review any changes. The tool relies on the
operator to enforce this freeze. The `--writers-stopped` argument only records
that assertion.

Choose a new directory on protected storage outside the project and guest tree.
Restrict it to authorized operators. Run one command per approved stage, replacing
the placeholders. Reuse the same backup directory and reviewed fingerprint for
that window.

```powershell
python -B scripts/guest_storage_rollout.py --stage "<stage>" --backup-dir "<private-backup-directory>" --review "<review-from-preview>" --writers-stopped --approval "<exact-stage-phrase>"
```

| Order | Stage | Exact stage phrase | Check before continuing |
| --- | --- | --- | --- |
| 1 | `backup` | `BACK UP GUEST STORAGE` | Verified SQLite snapshots including jobs if present, registry, workspace tree and manifest |
| 2 | `schema` | `INSTALL APPLICATION DATA SCHEMA` | Application schema installed and compatible |
| 3 | `sessions` | `APPLY GUEST SESSION MIGRATION` | Source counts, identities, timestamps, active guest digest and registry coverage agree |
| 4 | `documents` | `APPLY DURABLE JSON MIGRATION` | Guest document hashes and source coverage agree |
| 5 | `artifacts` | `APPLY ARTIFACT OWNERSHIP BACKFILL` | Ownership verified, shared artifacts remain non-exclusive |

Check the manifest and restore the backup into a separate directory before
continuing past step 1. Check both SQLite snapshots with `PRAGMA integrity_check`,
compare record counts and compare the restored registry and workspace hashes.
Never replace an existing backup. A changed source, invalid backup, conflicting
ownership, or failed check means stop and investigate. Start a fresh window
with a new preview and backup if inputs change.

Run the following read-only verification while the writers remain stopped.

```powershell
python -B scripts/guest_storage_rollout.py --stage verify
```

Require complete coverage, matching counts and the expected separate previews
for expired sessions, orphaned data and retries. Reconcile exclusions manually.
Confirm repeat migration is idempotent in rehearsal. Retain the backup, reports,
approvals and rollback decision securely.

## Switch guest storage separately

The script never changes runtime settings or deletes guest data. Obtain approval
for the cutover. Change only `SHOPPING_APP_GUEST_SESSION_BACKEND` consistently
across the web app and workers, restarting each affected process. Keep the
other storage flags unchanged.

1. Move from `json` to `shadow`. Check existing and new demos, expiration,
   sign-out and registered account access through an expiration boundary.
   Investigate any shadow write errors. Cleanup stays blocked.
2. Freeze writers again. Re-preview, back up and reconcile changed sources
   using the approved stages. Verify coverage and repeatability before
   switching to `db_preferred`.
3. Check guest reads, writes and expiration against the authoritative database.
   Validate counts under **Settings → System Maintenance → Guest Sessions**.
   Switch to `db_only` only after coverage and recovery checks pass. After
   database writes begin, the old registry can be stale. Do not re-import it.

## Cleanup is a separate decision

There is no scheduled deletion. **Scan for Orphaned Data** is read-only.
In file mode it estimates unmatched owners. In verified database mode it
reports eligible orphans. Review the counts and exclusions, then preview only
the approved category. Confirm the displayed phrase and final dialog only
with separate deletion authorization. The review expires after ten minutes
and is bound to the administrator, session, category and reviewed data.

Expired cleanup excludes orphaned identities and unfinished attempts. Retry
resumes pending work. An active guest, registered account, uncertain owner or
shared file must never be selected for deletion. Check the **Maintenance Log**
and fresh counts after each batch. After a disconnect or partial failure,
inspect the result and preview retries before taking further action.
Do not invoke legacy file deletion or clear tombstones.

## Recovery

- Before cutover, keep writers stopped and preserve the failed state. Restore
  the verified SQLite snapshots using the SQLite backup API into fresh files,
  with no stale WAL or SHM files. Restore the matching registry and workspaces
  if needed. Verify integrity, identity counts and digests, restore the previous
  settings and smoke-test before releasing writers.
- After cutover, freeze writers and snapshot the current state first. Reconcile
  newer writes, purges, tombstones, jobs and external artifacts before choosing
  a recovery point. Switching back to a stale file can resurrect purged sessions
  or lose newly created ones. Resume interrupted cleanup through its recorded
  retry workflow.
