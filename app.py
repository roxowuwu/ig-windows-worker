import ctypes
import json
import random
import sqlite3
import sys
import time
from pathlib import Path
from instagrapi import Client
from instagrapi.exceptions import (
    ChallengeRequired,
    FeedbackRequired,
    LoginRequired,
    PleaseWaitFewMinutes,
)
from playwright.sync_api import sync_playwright

CONFIG_PATH = Path("config.json")
COMMENTS_PATH = Path("comments.txt")
DB_PATH = Path("state.db")
SESSIONS_DIR = Path("sessions")
BACKLOG_FETCH_LIMIT = 100


def apply_windows_tweaks():
    """Improve stability on Windows without affecting Linux/macOS."""
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if sys.platform != "win32":
        return

    # 1. Disable Command Prompt QuickEdit Mode so clicking the console doesn't pause the script
    try:
        kernel32 = ctypes.windll.kernel32
        stdin_handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(stdin_handle, ctypes.byref(mode)):
            ENABLE_QUICK_EDIT_MODE = 0x0040
            ENABLE_EXTENDED_FLAGS = 0x0080
            new_mode = (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS
            kernel32.SetConsoleMode(stdin_handle, new_mode)
    except Exception:
        pass

    # 2. Prevent Windows from going to sleep while this script is running
    try:
        ES_CONTINUOUS = 0x80000000
        ES_SYSTEM_REQUIRED = 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    except Exception:
        pass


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


def grab_sessionid_via_browser(username: str) -> str:
    """Opens a maximized visible browser window so the user logs in normally."""
    print(f"\n[{username}] A browser window will open shortly.")
    print("Please log in to Instagram normally (including any OTP/2FA).")
    print("If a captcha appears and looks tight, press Ctrl + '-' to zoom out.")
    print("The window will close automatically once login is detected.\n")

    sessionid = ""
    launch_args = [
        "--disable-blink-features=AutomationControlled",
        "--start-maximized",
    ]

    with sync_playwright() as p:
        # Use system Chrome/Edge on Windows if available, otherwise bundled Chromium
        try:
            browser = p.chromium.launch(
                headless=False,
                channel="chrome",
                args=launch_args,
                ignore_default_args=["--enable-automation"],
            )
        except Exception:
            try:
                browser = p.chromium.launch(
                    headless=False,
                    channel="msedge",
                    args=launch_args,
                    ignore_default_args=["--enable-automation"],
                )
            except Exception:
                browser = p.chromium.launch(
                    headless=False,
                    args=launch_args,
                    ignore_default_args=["--enable-automation"],
                )

        # no_viewport=True lets the page fill the real window size and scroll normally
        context = browser.new_context(no_viewport=True)
        page = context.new_page()
        page.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )
        page.goto("https://www.instagram.com/accounts/login/", wait_until="domcontentloaded")

        # Poll cookies until Instagram issues sessionid (max 5 minutes)
        for _ in range(150):
            try:
                if page.is_closed():
                    raise RuntimeError(f"Browser window was closed before login finished for @{username}.")
                cookies = context.cookies("https://www.instagram.com")
            except RuntimeError:
                raise
            except Exception:
                raise RuntimeError(f"Browser window was closed before login finished for @{username}.")

            for c in cookies:
                if c["name"] == "sessionid" and c["value"]:
                    sessionid = c["value"]
                    break
            if sessionid:
                break
            time.sleep(2)

        try:
            browser.close()
        except Exception:
            pass

    if not sessionid:
        raise RuntimeError(f"Login timed out for @{username}. No session detected.")
    print(f"[{username}] Login detected! Saving session...")
    return sessionid


def load_or_create_config() -> dict:
    if CONFIG_PATH.exists():
        old_config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        saved_users = ", ".join(f"@{a['username']}" for a in old_config.get("accounts", []))
        print(f"Saved target: @{old_config.get('target_username')} | Saved accounts: {saved_users}")
        choice = input(
            "Press Enter to continue with saved ID(s), or type 'n' to enter a different ID: "
        ).strip().lower()
        if choice != "n":
            return old_config
        print("\nStarting fresh setup...")

    print("=== Setup ===")
    target = input("Enter the target Instagram page username: ").strip().lstrip("@")
    while True:
        raw_count = input("How many Instagram IDs do you want to add (1-3)? ").strip()
        if raw_count in {"1", "2", "3"}:
            count = int(raw_count)
            break
        print("Please enter 1, 2, or 3.")

    accounts = []
    for i in range(1, count + 1):
        print(f"\nAccount {i}:")
        user = input("  Instagram Username: ").strip().lstrip("@")
        accounts.append({"username": user})

    config = {
        "target_username": target,
        "accounts": accounts,
        "poll_min_seconds": 1200,
        "poll_max_seconds": 2700,
    }
    CONFIG_PATH.write_text(json.dumps(config, indent=2), encoding="utf-8")
    print(f"\nSaved to {CONFIG_PATH}.\n")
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
    return [
        line.strip()
        for line in COMMENTS_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def get_client(username: str) -> Client:
    SESSIONS_DIR.mkdir(exist_ok=True)
    session_file = SESSIONS_DIR / f"session_{username}.json"
    cl = Client()

    if session_file.exists():
        cl.load_settings(session_file)
        try:
            cl.account_info()
            return cl
        except Exception:
            print(f"[{username}] Saved session expired, clearing old session...")
            session_file.unlink(missing_ok=True)
    else:
        cl.set_device({
            "app_version": "362.0.0.27.211",
            "android_version": 33,
            "android_release": "13.0",
            "dpi": "420dpi",
            "resolution": "1080x2400",
            "manufacturer": "Samsung",
            "device": "dm1q",
            "model": "SM-S911B",
            "cpu": "qcom",
            "version_code": "680686557",
        })

    sessionid = grab_sessionid_via_browser(username)
    cl.login_by_sessionid(sessionid)
    cl.dump_settings(session_file)
    return cl


def process_media(cl: Client, username: str, media_id: str, comments: list[str]):
    delay = random.randint(18, 45)
    print(f"[{username}] Waiting {delay}s before interacting with {media_id}...")
    time.sleep(delay)

    cl.media_like(media_id)
    print(f"[{username}] Liked {media_id}")

    if comments:
        comment = random.choice(comments)
        comment_delay = random.randint(8, 20)
        print(f"[{username}] Waiting {comment_delay}s before commenting...")
        time.sleep(comment_delay)
        cl.media_comment(media_id, comment)
        print(f"[{username}] Commented on {media_id}: {comment}")

    mark_processed(username, media_id)


def main():
    apply_windows_tweaks()
    init_db()
    config = load_or_create_config()
    comments = load_comments()
    target = config["target_username"]

    clients = {}
    for acc in config["accounts"]:
        u = acc["username"]
        try:
            print(f"Checking login for @{u}...")
            clients[u] = get_client(u)
        except Exception as e:
            print(f"Failed to log in @{u}: {e}")

    if not clients:
        print("No accounts logged in. Exiting.")
        input("Press Enter to close...")
        return

    first_client = next(iter(clients.values()))
    target_id = first_client.user_id_from_username(target)
    print(f"\nConnected! Target: @{target} (id={target_id})\n")

    print(f"Scanning recent posts (up to {BACKLOG_FETCH_LIMIT}, newest to oldest)...")
    try:
        all_medias = list(first_client.user_medias(target_id, amount=BACKLOG_FETCH_LIMIT))
        print(f"Found {len(all_medias)} posts.")
    except Exception as e:
        print(f"Error fetching posts: {e}")
        all_medias = []

    for media in all_medias:
        mid = str(media.id)
        accounts_list = list(clients.items())
        random.shuffle(accounts_list)

        for username, cl in accounts_list:
            if is_processed(username, mid):
                continue
            try:
                process_media(cl, username, mid, comments)
                wait_between = random.randint(45, 110)
                print(f"[{username}] Cooling down for {wait_between}s before next post...")
                time.sleep(wait_between)
            except (PleaseWaitFewMinutes, FeedbackRequired) as e:
                print(f"[{username}] Rate limit warning: {e}. Sleeping 45 min.")
                time.sleep(2700)
            except (ChallengeRequired, LoginRequired) as e:
                print(f"[{username}] Challenge/login required: {e}. Removing from rotation.")
                clients.pop(username, None)
                break
            except Exception as e:
                print(f"[{username}] Error on {mid}: {e}")

    print("\nInitial posts done! Watching for new posts...")
    while clients:
        try:
            recent = list(next(iter(clients.values())).user_medias(target_id, amount=5))
            for media in recent:
                mid = str(media.id)
                accounts_list = list(clients.items())
                random.shuffle(accounts_list)

                for username, cl in accounts_list:
                    if is_processed(username, mid):
                        continue
                    process_media(cl, username, mid, comments)
                    wait_between = random.randint(90, 210)
                    print(f"[{username}] Cooling down for {wait_between}s before next action...")
                    time.sleep(wait_between)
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
