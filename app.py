import json
import random
import sqlite3
import time
from pathlib import Path
from instagrapi import Client
from instagrapi.exceptions import (
    ChallengeRequired,
    FeedbackRequired,
    LoginRequired,
    PleaseWaitFewMinutes,
)

CONFIG_PATH = Path("config.json")
COMMENTS_PATH = Path("comments.txt")
DB_PATH = Path("state.db")
SESSIONS_DIR = Path("sessions")


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS processed (
                username TEXT,
                media_id TEXT,
                ts INTEGER,
                PRIMARY KEY (username, media_id)
            )
            """
        )


def is_processed(username: str, media_id: str) -> bool:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            "SELECT 1 FROM processed WHERE username = ? AND media_id = ?",
            (username, media_id),
        )
        return cur.fetchone() is not None


def mark_processed(username: str, media_id: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO processed (username, media_id, ts) VALUES (?, ?, ?)",
            (username, media_id, int(time.time())),
        )


def load_or_create_config() -> dict:
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

    print("=== First-Time Setup ===")
    target = input("Enter the target Instagram page username: ").strip().lstrip("@")
    count = int(input("How many Instagram IDs do you want to add (1-3)? ").strip())
    accounts = []

    for i in range(1, count + 1):
        print(f"\nAccount {i}:")
        user = input("  Username: ").strip().lstrip("@")
        pwd = input("  Password: ").strip()
        accounts.append({"username": user, "password": pwd})

    config = {
        "target_username": target,
        "accounts": accounts,
        "poll_min_seconds": 1200,
        "poll_max_seconds": 2700,
    }
    CONFIG_PATH.write_text(json.dumps(config, indent=2), encoding="utf-8")
    print(f"\nSaved to {CONFIG_PATH}. (Delete it later if you want to reconfigure.)\n")
    return config


def load_comments() -> list[str]:
    if not COMMENTS_PATH.exists():
        default_comments = [
            "Clean shot!",
            "Really like this one.",
            "Solid post as always.",
            "Great update!",
        ]
        COMMENTS_PATH.write_text("\n".join(default_comments), encoding="utf-8")
        return default_comments
    return [line.strip() for line in COMMENTS_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]


def get_client(username: str, password: str) -> Client:
    SESSIONS_DIR.mkdir(exist_ok=True)
    session_file = SESSIONS_DIR / f"session_{username}.json"
    cl = Client()
    if session_file.exists():
        cl.load_settings(session_file)
    cl.login(username, password)
    cl.dump_settings(session_file)
    return cl


def process_media(cl: Client, username: str, media_id: str, comments: list[str]):
    delay = random.randint(45, 180)
    print(f"[{username}] Waiting {delay}s before interacting with {media_id}...")
    time.sleep(delay)

    cl.media_like(media_id)
    print(f"[{username}] Liked {media_id}")

    if comments:
        comment = random.choice(comments)
        time.sleep(random.randint(15, 45))
        cl.media_comment(media_id, comment)
        print(f"[{username}] Commented on {media_id}: {comment}")

    mark_processed(username, media_id)


def main():
    init_db()
    config = load_or_create_config()
    comments = load_comments()
    target = config["target_username"]

    clients = {}
    for acc in config["accounts"]:
        u, p = acc["username"], acc["password"]
        try:
            print(f"Logging in @{u}...")
            clients[u] = get_client(u, p)
        except Exception as e:
            print(f"Failed to log in @{u}: {e}")

    if not clients:
        print("No accounts logged in. Exiting.")
        input("Press Enter to close...")
        return

    # Use the first client to resolve the target user_id
    first_client = next(iter(clients.values()))
    target_id = first_client.user_id_from_username(target)
    print(f"\nConnected! Target: @{target} (id={target_id})\n")

    # Fetch all past posts once (amount=0 means all media in instagrapi)
    print("Scanning past posts (this may take a moment)...")
    all_medias = list(reversed(first_client.user_medias(target_id, amount=0)))
    print(f"Found {len(all_medias)} total posts.")

    # Process backlog safely with staggered delays
    for media in all_medias:
        mid = str(media.id)
        accounts_list = list(clients.items())
        random.shuffle(accounts_list)

        for username, cl in accounts_list:
            if is_processed(username, mid):
                continue
            try:
                process_media(cl, username, mid, comments)
                # Stagger between accounts on the same PC/IP
                time.sleep(random.randint(120, 360))
            except (PleaseWaitFewMinutes, FeedbackRequired) as e:
                print(f"[{username}] Rate limit warning: {e}. Sleeping 45 min.")
                time.sleep(2700)
            except (ChallengeRequired, LoginRequired) as e:
                print(f"[{username}] Challenge/login required: {e}. Removing from rotation.")
                clients.pop(username, None)
                break
            except Exception as e:
                print(f"[{username}] Error on {mid}: {e}")

    # Ongoing loop for new posts
    print("\nPast posts done! Watching for new posts...")
    while clients:
        try:
            recent = list(reversed(next(iter(clients.values())).user_medias(target_id, amount=5)))
            for media in recent:
                mid = str(media.id)
                accounts_list = list(clients.items())
                random.shuffle(accounts_list)

                for username, cl in accounts_list:
                    if is_processed(username, mid):
                        continue
                    process_media(cl, username, mid, comments)
                    time.sleep(random.randint(180, 480))
        except (PleaseWaitFewMinutes, FeedbackRequired) as e:
            print(f"Rate limit warning: {e}. Sleeping 45 min.")
            time.sleep(2700)
        except Exception as e:
            print(f"Polling error: {e}")

        sleep_for = random.randint(config["poll_min_seconds"], config["poll_max_seconds"])
        print(f"Sleeping {sleep_for}s until next check...")
        time.sleep(sleep_for)


if __name__ == "__main__":
    main()
