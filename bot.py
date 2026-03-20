# bot.py
"""Subcast — Reddit-to-Discord broadcaster.

Polls Reddit users and/or subreddits using the public JSON API (no
credentials required) and relays new posts as rich embeds via a Discord
webhook.

How it works:
  1. Every POLL_INTERVAL seconds, fetch recent posts from each configured
     Reddit user and subreddit:
       User:      https://www.reddit.com/user/<name>/submitted.json
       Subreddit: https://www.reddit.com/r/<name>/new.json
     Both endpoints are public — no API key or Reddit account needed.
  2. Compare returned post IDs against a local seen set to find new ones.
  3. On the very first run, only populate the seen set (no posts sent) so
     the channel isn't flooded with old content on startup.
  4. For each new post, build a Discord embed dict and POST it to the
     webhook URL. Discord renders it as a rich card in the channel.
"""

import asyncio
import logging
import os

import aiohttp
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Config — all tunable via .env
# ---------------------------------------------------------------------------
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]

# Comma-separated Reddit usernames to track (no u/ prefix). Can be empty.
_raw_users = os.getenv("REDDIT_USERS", "").strip()
REDDIT_USERS = [u.strip() for u in _raw_users.split(",") if u.strip()]

# Comma-separated subreddit names to track (no r/ prefix). Can be empty.
_raw_subs = os.getenv("SUBREDDITS", "").strip()
SUBREDDITS = [s.strip() for s in _raw_subs.split(",") if s.strip()]

POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "300"))  # seconds between polls
POST_LIMIT = int(os.getenv("POST_LIMIT", "5"))           # posts fetched per source per cycle

# Set TEST=true to skip first-run seeding and immediately post the latest
# posts on startup. Useful for verifying the webhook and embed layout.
TEST_MODE = os.getenv("TEST", "false").lower() == "true"

# Reddit requires a descriptive User-Agent — a blank one risks rate limiting.
USER_AGENT = "subcast/1.0 (personal Reddit-to-Discord relay)"

# IDs of posts already sent — prevents duplicates across poll cycles.
seen_post_ids: set[str] = set()


# ---------------------------------------------------------------------------
# Reddit fetcher
# ---------------------------------------------------------------------------
async def fetch_posts(
    session: aiohttp.ClientSession, url: str, label: str, limit: int
) -> list[dict]:
    """Fetch posts from any Reddit JSON listing endpoint.

    Reddit exposes public listing feeds at URLs like:
        https://www.reddit.com/user/<name>/submitted.json?limit=<n>
        https://www.reddit.com/r/<name>/new.json?limit=<n>

    Response shape: { "data": { "children": [ { "data": {...} } ] } }
    Returns a list of post data dicts, or an empty list on error.
    """
    headers = {"User-Agent": USER_AGENT}
    params = {"limit": limit}

    try:
        async with session.get(url, headers=headers, params=params) as resp:
            if resp.status != 200:
                log.error("Reddit returned %d for %s", resp.status, label)
                return []
            data = await resp.json()
            return [child["data"] for child in data["data"]["children"]]
    except Exception as exc:
        log.error("Failed to fetch %s: %s", label, exc)
        return []


# ---------------------------------------------------------------------------
# Embed builder
# ---------------------------------------------------------------------------
def build_embed(post: dict, source_label: str, source_url: str) -> dict:
    """Convert a Reddit post dict into a Discord webhook embed payload.

    Discord embed docs: https://discord.com/developers/docs/resources/message#embed-object
    The 'color' field is a decimal integer representing an RGB colour.
    0xFF4500 = Reddit's signature orange.
    """
    author = post.get("author") or "[deleted]"

    embed = {
        "title": post["title"][:256],
        "url": f"https://reddit.com{post['permalink']}",
        "color": 0xFF4500,  # Reddit orange
        "author": {
            "name": source_label,
            "url": source_url,
            "icon_url": "https://www.redditstatic.com/desktop2x/img/favicon/favicon-32x32.png",
        },
        "fields": [
            {"name": "Author", "value": f"u/{author}", "inline": True},
            {"name": "Subreddit", "value": f"r/{post.get('subreddit', '?')}", "inline": True},
            {"name": "Score", "value": str(post.get("score", 0)), "inline": True},
            {"name": "Comments", "value": str(post.get("num_comments", 0)), "inline": True},
        ],
        "footer": {"text": f"{source_label} • new post"},
    }

    # Self-post (text post): include a preview of the body.
    selftext = post.get("selftext", "").strip()
    if selftext:
        preview = selftext[:500]
        if len(selftext) > 500:
            preview += "\n*(truncated — click title to read more)*"
        embed["description"] = preview
    # Link post: show where the link points.
    elif not post.get("is_self") and post.get("url"):
        embed["description"] = post["url"]

    # Display image inline if the link is a direct image file.
    post_url = post.get("url", "")
    image_exts = (".jpg", ".jpeg", ".png", ".gif", ".webp")
    if post_url and any(post_url.lower().endswith(ext) for ext in image_exts):
        embed["image"] = {"url": post_url}

    return embed


# ---------------------------------------------------------------------------
# Webhook sender
# ---------------------------------------------------------------------------
async def send_embed(session: aiohttp.ClientSession, embed: dict) -> None:
    """POST a single embed to the configured Discord webhook.

    Discord's webhook API accepts a JSON body with an 'embeds' array.
    Status 204 (No Content) is the normal success response.
    """
    async with session.post(
        DISCORD_WEBHOOK_URL, json={"embeds": [embed]}
    ) as resp:
        if resp.status not in (200, 204):
            body = await resp.text()
            log.error("Webhook POST failed (%d): %s", resp.status, body)


# ---------------------------------------------------------------------------
# Poll loop
# ---------------------------------------------------------------------------
async def poll_once(session: aiohttp.ClientSession, is_first_run: bool) -> None:
    """Run one poll cycle across all configured users and subreddits."""

    # Build a unified list of (feed_url, display_label, profile_url) tuples
    # so users and subreddits are handled by the same code path.
    sources = []
    for username in REDDIT_USERS:
        sources.append((
            f"https://www.reddit.com/user/{username}/submitted.json",
            f"u/{username}",
            f"https://www.reddit.com/user/{username}",
        ))
    for subreddit in SUBREDDITS:
        sources.append((
            f"https://www.reddit.com/r/{subreddit}/new.json",
            f"r/{subreddit}",
            f"https://www.reddit.com/r/{subreddit}",
        ))

    for feed_url, label, profile_url in sources:
        posts = await fetch_posts(session, feed_url, label, POST_LIMIT)

        for post in posts:
            post_id = post["id"]

            if post_id in seen_post_ids:
                continue
            seen_post_ids.add(post_id)

            # First run: silently seed the seen set, post nothing.
            if is_first_run:
                continue

            embed = build_embed(post, label, profile_url)
            await send_embed(session, embed)
            log.info("Posted [%s] %s", label, post["title"][:80])

            # Brief pause to stay within Discord's rate limit
            # (~5 webhook requests per 2 seconds per channel).
            await asyncio.sleep(1.5)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
async def main() -> None:
    if not REDDIT_USERS and not SUBREDDITS:
        log.error("No sources configured. Set REDDIT_USERS and/or SUBREDDITS in .env")
        return

    log.info("Subcast starting up")
    if REDDIT_USERS:
        log.info("Tracking users: %s", ", ".join(f"u/{u}" for u in REDDIT_USERS))
    if SUBREDDITS:
        log.info("Tracking subreddits: %s", ", ".join(f"r/{s}" for s in SUBREDDITS))
    log.info("Poll interval: %ds  |  posts per source: %d", POLL_INTERVAL, POST_LIMIT)

    if TEST_MODE:
        log.info("TEST MODE — skipping seed, posting latest posts immediately")

    async with aiohttp.ClientSession() as session:
        first_run = True
        while True:
            # In test mode treat every run as a normal run (no seeding).
            await poll_once(session, is_first_run=(first_run and not TEST_MODE))
            if first_run:
                if not TEST_MODE:
                    log.info(
                        "Seeded %d post IDs — will post new ones from now on.",
                        len(seen_post_ids),
                    )
                first_run = False
            await asyncio.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    asyncio.run(main())
