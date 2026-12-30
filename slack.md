# Slack Integration

Setup, channels, and what is notified are described in the [documentation](docs/settings.md#slack-notifications). This file holds the details of our own Slack app, and plans.

## Slack app

- App name: **NGS Tracker** (workspace: NGS Tracker)
- App ID: `A0BBELQNL5S`
- Manage it at: [api.slack.com/apps](https://api.slack.com/apps)
- Bot Token Scopes that NGS Tracker needs: `chat:write`, `chat:write.public`, and `files:write` (for the PDF report)

## Future plans: direct messages to researchers

### Option A — Slack member ID

Researchers already have a **Slack member ID** field, now used for the `@mention` in manual notifications. The bot could send a DM by using this ID as the channel in `chat.postMessage`.

- No extra scopes needed — `chat:write` already covers DMs
- One-time manual lookup per researcher
- Researchers without an ID set simply don't receive DMs

### Option B — Automatic email lookup

Researchers already have an email field. The bot looks up the Slack Member ID automatically via the `users.lookupByEmail` API, so researchers never need to do anything.

- Requires two additional scopes: `users:read` and `users:read.email`
- Requires reinstalling the app to the workspace after adding the scopes
- Seamless — works as long as the researcher's email matches their Slack account
