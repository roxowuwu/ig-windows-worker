========================================
IG Target Worker (Windows Setup Guide)
========================================

How to run:
1. Download "ig-worker.exe" from the GitHub Releases tab and put it in a new empty folder.
2. (Optional) Put a "comments.txt" file in the same folder with one comment per line.
   If you skip this step, the app will create a default comments.txt automatically.
3. Double-click "ig-worker.exe".
   - If Windows SmartScreen pops up, click "More info" -> "Run anyway".
4. On the first run, follow the on-screen prompts:
   - Enter the target Instagram page username (without @).
   - Enter how many accounts you want to add (1 to 3).
   - Type the username and password for each account.
5. Leave the console window open while it runs.

Files created in this folder:
- config.json : Stores your target page and account details (keep this private!).
- sessions/   : Stores saved login cookies so you don't have to log in every time.
- state.db    : Tracks which posts have already been liked and commented on.

Troubleshooting:
- To change your accounts or target page, delete "config.json" and run the app again.
- If an account gets a "ChallengeRequired" error, log into that account normally in the
  Instagram mobile app to clear the verification prompt, then restart the worker.
- Keep it to 1-3 warmed-up accounts per Wi-Fi connection to avoid temporary action blocks.
