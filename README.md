# subcast

Polls Reddit users and subreddits and blogposts new submissions as rich embeds into a Discord channel via webhook. No Reddit API key required.

## Setup

**1. Clone and install**
```bash
git clone <your-repo-url>
cd subcast
make install
```

**2. Create your `.env`**
```bash
cp .env.example .env
```

Then fill in `.env`:

| Variable | Description |
|---|---|
| `DISCORD_WEBHOOK_URL` | Webhook URL from channel settings → Integrations → Webhooks |
| `REDDIT_USERS` | Comma-separated Reddit usernames to track (no `u/`) |
| `SUBREDDITS` | Comma-separated subreddit names to track (no `r/`) |
| `POLL_INTERVAL` | Seconds between polls (default: `300`) |
| `POST_LIMIT` | Posts fetched per source per cycle (default: `5`) |

**3. Run**
```bash
make run
```

On first run it silently seeds existing posts so the channel isn't flooded. After that, new posts appear within one poll interval.

## Test mode

To verify your webhook and see embeds immediately without waiting for new posts:

```bash
TEST=true make run
```

## Discord webhook

1. Right-click your target channel → **Edit Channel**
2. **Integrations** → **Webhooks** → **New Webhook**
3. Copy the URL and paste it into `.env`
