# Outlook / Microsoft Graph Setup

This app uses Microsoft Graph delegated permissions to sync future action-required plate events into your Outlook calendar.

## What You Need

- A Microsoft account or Microsoft 365 account that can sign in to Outlook
- Permission to register an app in Microsoft Entra / Azure
- A `client_id` for a public client application

## App Registration Steps

1. Go to the Microsoft Entra admin center.
2. Open `App registrations`.
3. Create a new registration.
4. Copy the generated `Application (client) ID`.
5. In `Authentication`:
   - add a platform for `Mobile and desktop applications`
   - add `http://localhost` as a redirect URI
   - enable public client flows
6. In `API permissions`:
   - add Microsoft Graph delegated `User.Read`
   - add Microsoft Graph delegated `Calendars.ReadWrite`
7. Grant consent if your tenant requires it.

## In-App Setup

1. Open the app's `Calendar` page.
2. Paste your `client_id`.
3. Keep authority as:

   `https://login.microsoftonline.com/common`

   or replace `common` with your tenant if needed.
4. Set the Outlook calendar name you want the app to create or reuse.
5. Click `Save Graph settings`.
6. Click `Start device login`.
7. Follow the Microsoft device login message and sign in.
8. Click `Complete device login`.
9. Click `Ensure app calendar`.
10. Enable Outlook sync on a plate group in the `Plates` page.
11. Click `Sync future action events now`.

Before authenticating, you can inspect the `Calendar` page preview tables to confirm which action events and daily summary events the app intends to sync.

Optional:

12. Enable daily summary sync in the `Calendar` page if you also want Outlook to show which plate groups need action and which do not on each day.

## Sync Behavior

- Only active plate groups with Outlook sync enabled are eligible.
- Only future pending `action_required` events are synced.
- Optional daily summary events can also be synced for the configured horizon.
- Events still marked as `manual_review` in protocol scheduling are not auto-synced.
- If a synced local event becomes ineligible later, the app deletes the remote Outlook event.

## Current Limits

- The app does not yet auto-resolve ambiguous protocol timing.
- Some protocols intentionally remain partially manual until their timing rules are explicitly curated.
- The app treats the local plate tracker as the source of truth and Outlook as the reminder layer.
