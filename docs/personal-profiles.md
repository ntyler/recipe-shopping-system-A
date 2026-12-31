# Shopping for

Use **Shopping for** in the header or under **Settings → Rules & Automation**.
**Only** switches immediately to one person. Check several people and choose
**Use selection** to combine their rules. **Entire Household** follows active
family members, including people added later. The selection is saved for the
account. Reload other open tabs after switching.

## People and rules

- My Profile owns your existing rules, dietary profiles and private condition
  links. Other people start with shared household rules only. **This is me**
  links an unused Family Members record to My Profile for meal planning.
- A dietary profile groups rules within one person's settings. Disabling a
  dietary profile affects the rules it activates, including any shared ones.
  Always active rules stay on.
- In the compact view choose **Applies to** on a saved rule, or use
  **Assign or copy rules** for several. Sharing keeps one original. Its owner
  controls the terms and activation. Copying makes independent, always active
  rules with new IDs. It omits dietary groups, health links and review decisions.
- Open **Shared with** to remove a rule for one recipient or make a personal
  copy. Assigning the original to the whole household again resets its exclusions.
- The combined table groups identical terms within each rule type. Open a
  rule to see the owners and recipients. Edit one person's rules at a time.
  Combined AI review is a preview. A single person's review still uses the
  usual consent, draft and save steps.
- **Shopping lists** can pin the current list or a saved meal shopping list
  to specific participants. **Follow Shopping for** clears the pin.
  Meal shopping preview checks the people in each saved meal's portions.
  Unassigned meals follow Shopping for.
- An ingredient name can flag a possible match. Check the package for missing
  details. **Check label** accepts ingredient text and can look for an existing
  barcode in pantry data. Scanning a photo depends on browser support. This
  feature has no external product database.

## Selecting several people

Open **Shopping for → Manage profiles**, or choose **Personal profiles** from
Family Members. Hold a profile for half a second or choose **Select**. Tap more
cards or use Tab and Space. Shift-click selects a range. Search and the status
filter keep previous selections, including hidden profiles. **More → Select all
visible profiles** adds all matches. **Select all active profiles** includes
active people outside the filter. **Cancel** clears the temporary selection.

- **Shopping for** previews the combined active rules before switching.
  **More → Pin to shopping list** changes the chosen list independently.
- **Share rules** lets you choose an active owner and saved rules. Sharing
  adds recipients to each rule without removing earlier assignments. Copies
  are independent and always active. The review lists skipped matches.
- **Archive selected** and **Restore selected** also update Family Members.
  My Profile is protected. If the last named shopper is archived, the selection
  returns to My Profile. Entire Household continues to follow active members.

After saving, use **Undo** or **Redo** in Personal profiles. The session's
edit history treats a batch as one change. If the household or rules have
changed in the meantime, review the current settings before making a new edit.

## Storage and recovery

Personal profiles use one sign-in and share account access. Family member IDs
and portions come from Meal Planner. The root of the account's
`recipe-extractor/data/food_rules.json` still stores the owner's document.
`_household` version 1 stores other people's documents, recipients, selections
and list pins. Reading legacy settings leaves the file unchanged. The first
saved personal profile action creates `food_rules.before-personal-profiles.json`
beside an existing file before committing the new format. Keep both private.

To roll back, stop writes and preserve a copy of the current document outside
the workspace. Restore the original backup as `food_rules.json` for that account
and reload. This restores rules as of migration and omits later rule edits,
assignments and list pins. Family members and meals live in separate storage
and are unaffected by restoring the rules file.
