# Media rights policy (Phase 8.2)

No image is shown on any site without documented, approved rights. The system enforces this; it does not rely on
people remembering it.

## Statuses

| Status | Meaning | Shown publicly |
|---|---|---|
| `unknown` | Registered; nothing is known about the rights. Default for every upload, reference and import. | No |
| `pending_review` | Someone claims rights exist or a suggestion was accepted; a person must check. | No |
| `approved` | A person approved documented rights. | Yes, if all checks below pass |
| `rejected` | Rights refused (reason required). | No |
| `expired` | The rights' end date has passed (computed at render time; the scheduler records it). | No |
| `revoked` | Permission withdrawn after approval (reason required). | No |

## Approval requirements (checked on save and again at every render)

1. Licence type is one of own work, licensed (agreement), public domain, Creative Commons — never `unknown`.
2. Evidence is recorded (where/how the permission is documented). The database refuses an approval without it.
3. Attribution is recorded when the licence requires it (licensed, Creative Commons except CC0).
4. Creative Commons **NC** and **ND** licences are refused (commercial sites; images are resized/cropped).
5. Expiry, if any, is in the future.
6. Optional site restriction: if sites are listed, the image appears only on those sites.

Unknown rights are never approved automatically. Legacy Phase 5 approvals without evidence import as
`pending_review`. Accepting a suggestion only links the image and moves `unknown` → `pending_review`.

## Who may do what

Viewers see everything in Media Studio. Editors and admins upload, edit metadata, link/unlink and decide rights.
Every change writes `media_history` (append-only) and `audit_log`.

## Removal

Revoke (with reason) or set an expiry. The cache fingerprint includes media tables, so the image disappears from
every site on the next request and its `/media/...` URLs return 404. Files are kept for the audit trail; deleting
files is a separate, manual decision.

## External images

URL references (legacy candidates, suggestions) are never downloaded. If approved, the public page hotlinks the
https original with `referrerpolicy="no-referrer"`. Preferred practice: upload the licensed file instead.
