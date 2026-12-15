# NRZ EMPIRE Discord Ticket + Review Bot

A Python Discord bot with private support tickets, staff claiming, close confirmation, text transcripts, anti-spam timeout, customer star reviews, and admin DM configuration.

## 1. Requirements
- Python 3.10 or newer
- A Discord application/bot created in the Discord Developer Portal

## 2. Install
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```
Copy `.env.example` to `.env` and fill in:
- `BOT_TOKEN`: bot token from Developer Portal
- `GUILD_ID`: NRZ EMPIRE server ID
- `OWNER_USER_ID`: already prefilled with the ID supplied by the server owner
- `ADMIN_IDS`: optional comma-separated extra admin user IDs

Never share `.env` or your bot token.

## 3. Developer Portal settings
In **Bot → Privileged Gateway Intents**, enable:
- Server Members Intent
- Message Content Intent

Invite the bot with `bot` and `applications.commands` scopes. Give it these permissions:
- View Channels, Send Messages, Read Message History
- Embed Links, Attach Files
- Manage Channels, Manage Roles
- Moderate Members (for spam timeout)

Place the bot role above the roles it must timeout/manage. Do not grant Administrator unless you understand the risk.

## 4. Start
```bash
python bot.py
```
Keep the process running on your VPS/hosting service. SQLite database is created automatically in the bot folder.

## 5. Configure in the server
An administrator can run:
- `/publish_ticket_panel` in the channel where the ticket panel should appear
- `/publish_review_panel` in the channel where the review panel should appear

Set the remaining IDs by DMing the bot:
```text
!set log_channel YOUR_LOG_CHANNEL_ID
!set staff_role YOUR_STAFF_ROLE_ID
!set admin_role YOUR_ADMIN_ROLE_ID
!set owner_role YOUR_OWNER_ROLE_ID
!set category YOUR_TICKET_CATEGORY_ID
```
You can also set `category` to `none`; the bot will find/create a category named NRZ EMPIRE TICKETS.

## 6. Admin DM commands
Only `OWNER_USER_ID` and IDs listed in `ADMIN_IDS` can use these commands in a direct message:
- `!help`
- `!set key value`
- `!get key`
- `!ticketconfig`
- `!panel`
- `!reviewpanel`
- `!stats`

Panel appearance settings:
```text
!set ticket_panel_title NRZ EMPIRE | SUPPORT CENTER
!set ticket_panel_text Your support message here
!set ticket_panel_media https://your-image-or-gif-url
!set review_panel_title NRZ EMPIRE | CUSTOMER REVIEWS
!set review_panel_text Share your honest feedback!
!set review_panel_media https://your-image-or-gif-url
```
Media URL should be a direct HTTPS image/GIF URL for embed display. If it is not a recognized image extension, it is displayed as a clickable link.

Anti-spam defaults: 3 ticket-opening attempts in 10 minutes trigger a 10-minute timeout. Change with:
```text
!set spam_limit 3
!set spam_window_minutes 10
!set timeout_minutes 10
```

## Notes
- One open ticket per user at a time. A repeated click while their ticket is open will direct them to the existing ticket.
- Closing is available to the ticket owner and configured Owner/Admin/Staff roles (or server administrators). Staff can claim tickets.
- A plain-text transcript is sent to the configured log channel before the ticket channel is deleted.
- Reviews are limited to one per user per server. A review can include an optional publicly accessible HTTPS image URL.
- The review form stores feedback and posts it to the configured review channel. If that channel is not set, the review remains stored and the bot tells the user.
- The bot cannot timeout members whose highest role is equal to or above the bot's role. Discord permissions and role hierarchy apply.
- Keep regular backups of `nrz_empire.sqlite3`.
