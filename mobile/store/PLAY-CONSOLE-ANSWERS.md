# Google Play Console answer sheet — مرصود

Prepared 2026-12-19 for internal testing only. Package `ai.manasety.marsoud`,
version `1.0.0+1`, free app, no ads.

## Listing
- Default language: Arabic (ar); add English (en) translation.
- Title: `مرصود – Marsoud`
- Arabic copy: `listing-ar.txt`; English copy: `listing-en.txt`.
- Release notes: `release-notes.txt`.
- Icon: `play-icon-512.png` (512×512, no alpha).
- Feature graphic: `feature-graphic-1024x500.png` (1024×500, no alpha).
- Phone screenshots: `screenshots-2026/` — 8 framed PNG at 1080×1920 of the
  REAL app screens (dashboard, WhatsApp, invoices, contracts, leads, tasks,
  approvals, agents) captured from the current build with demo data in the
  backend's payload shapes; benefit headlines, Marsoud logo and «تطوير منصتي»
  Manasety logo + manasety.ai/business. Regenerate: copy
  `store/tools/store_screenshots_test.dart` to `mobile/test/`, run it with
  `CAPTURE_DIR` set, then
  `CAPTURE_DIR=<caps> python mobile/store/tools/gen_play_real_screens.py`.
  Never draw invented screens (rejected 2026-12-19).
- Category: Business. Tags: Business, Productivity.
- Website: https://manasety.ai/business (Manasety Business, «تطوير منصتي»); product site https://marsoud.com
- Privacy policy: https://marsoud.com/privacy
- Contact email: abdelhamid@manasety.ai (shown publicly; confirm before production).

## App access
The app requires a Marsoud company account. For review/internal testing, use the
tester account provided separately in Play Console; do not put credentials in
the listing or repository.

## Content rating / audience
- Business/productivity app for adults (18+), not directed at children.
- No violence, sexual content, gambling, ads, or in-app purchases.
- User communication is inside a private company workspace (WhatsApp business
  inbox), not public user-generated content.
- Expected rating: Everyone / 3+ subject to questionnaire result; target
  audience answer remains 18+ because it is a workplace business tool.

## Data safety (honest declaration)
Data is collected, encrypted in transit (HTTPS), not sold, and not used for ads.
Firebase Analytics/Crashlytics SDKs are not included in this build; Firebase is
used for Cloud Messaging only.

| Data type | Collected | Shared | Purpose |
|---|---:|---:|---|
| Name, email address, phone number | Yes | No | Account management, app functionality |
| User IDs | Yes | No | Account management, security |
| Precise and approximate location | Yes | No | Attendance check-in/out only, at user action |
| Financial info entered by company users | Yes | No | Invoices, payments, contracts, accounting |
| Messages / other user content | Yes | No | WhatsApp inbox, tasks, files, assistant chats |
| App activity / other actions | Yes | No | Core company workflow and audit |
| Device or other IDs (FCM token) | Yes | No | Push notifications |

- Data deletion: in-app account deletion exists; public web path
  https://marsoud.com/account/delete (no login required; bilingual
  steps + request form), plus abdelhamid@manasety.ai.
- Location is not tracked in background; it is read only when the user taps
  attendance check-in/out.

## Internal testing
- Track: Internal testing only; do not promote to production yet.
- Tester: abdelhamid@manasety.ai.
- Enable Play App Signing with Google-managed app signing key; upload AAB signed
  with the Marsoud upload key.
- After install from the internal-test link, verify login, company switching,
  push sound/heads-up/tap destination, and notification logo.

## Sign-in details (Google Play review)
- Review account exists on production: `play-review@marsoud.com`
  (password in the locked server file only — paste it into Play
  Console from there, never commit it).
- It belongs ONLY to the isolated demo company
  «شركة المراجعة التجريبية» (play-review-demo) with fictional
  customers, invoices, tasks, leads and attendance.
- Custom limited role: can experience the app and create demo data;
  no company settings, user management, external sending, agent/API
  keys, backups or exports. External channels are off/test-mode.
- Instructions for the reviewer: Arabic RTL app; sign in with the
  account above and explore the demo company data.
- Keep the account alive for re-reviews on later updates; rotate the
  password by re-running `scripts/seed_play_review.py`.
