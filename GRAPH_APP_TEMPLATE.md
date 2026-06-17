# Microsoft Graph App Registration Template

Use this as a concrete checklist when creating the Microsoft Entra app for Outlook sync.

## Registration

- App type: `Public client`
- Suggested name: `iPSC Plate Tracker Local`
- Supported account type:
  - usually `Accounts in any organizational directory and personal Microsoft accounts`
  - if your institution restricts this, use your tenant-specific option instead

## Authentication

- Platform: `Mobile and desktop applications`
- Redirect URI:
  - `http://localhost`
- Public client flow:
  - enabled

## API Permissions

Microsoft Graph delegated permissions:

- `User.Read`
- `Calendars.ReadWrite`

## Values To Copy Into The App

From the app registration overview:

- `Application (client) ID`

Into the app's `Calendar` page:

- `client_id` = Application (client) ID
- `authority` = `https://login.microsoftonline.com/common`
  - or your tenant-specific authority if your org requires it
- `calendar_name` = any friendly Outlook calendar name, for example `iPSC Plates`

## Expected First-Time Flow

1. Save Graph settings in the app.
2. Start device login.
3. Sign in with the same Outlook / Microsoft 365 account that owns the calendar.
4. Complete device login.
5. Ensure app calendar.
6. Turn on sync for one plate group.
7. Run sync preview.
8. Run actual sync.
