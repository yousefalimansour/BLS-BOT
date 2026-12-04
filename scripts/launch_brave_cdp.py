"""Kill Brave, relaunch with remote debugging, and save the BLS session.

Brave restores your tabs automatically (--restore-last-session).
The bot then connects via CDP to your real Brave browser.
"""
import subprocess
import sys
import time
import asyncio
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

BRAVE_EXE = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"

def main():
    print("[1/3] Stopping Brave...")
    r = subprocess.run(["taskkill", "/F", "/IM", "brave.exe"], capture_output=True, text=True)
    if "SUCCESS" in r.stdout:
        print("      Brave stopped. Waiting 3s for cleanup...")
        time.sleep(3)
    else:
        print("      No Brave processes found (already closed)")

    print("[2/3] Launching Brave with --remote-debugging-port=9222...")
    subprocess.Popen(
        [BRAVE_EXE, "--remote-debugging-port=9222", "--restore-last-session"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    print("      Brave launched. Waiting 5s for startup...")
    time.sleep(5)

    print("[3/3] Connecting via CDP and saving session...")
    asyncio.run(_save_session())


async def _save_session():
    from bls_bot.config import load_config
    from bls_bot.session_store import storage_state_path
    from playwright.async_api import async_playwright

    cfg = load_config("config.yaml")
    acc = cfg.accounts[0]
    st_path = storage_state_path(Path("state"), acc.name)

    async with async_playwright() as pw:
        try:
            browser = await pw.chromium.connect_over_cdp("http://localhost:9222", timeout=10000)
        except Exception as e:
            print(f"      ERROR: Cannot connect to Brave CDP: {e}")
            return

        contexts = browser.contexts
        if not contexts:
            print("      ERROR: No browser contexts found")
            return

        ctx = contexts[0]
        pages = ctx.pages
        print(f"      Connected. {len(pages)} tab(s) open.")

        # Check if any tab is on BLS
        bls_page = None
        for p in pages:
            if "blsinternational" in p.url:
                bls_page = p
                print(f"      Found BLS tab: {p.url}")
                break

        if bls_page:
            content = (await bls_page.content()).lower()
            if "unusual activity" in content or "bls_alert" in content:
                print("      WARNING: BLS tab shows fraud check page")
            elif "no slots available" in content or "manage" in content or "appointment" in content:
                print("      BLS session is ACTIVE!")
        else:
            print("      No BLS tab found. Navigate to BLS in Brave and re-run.")

        # Save session regardless
        st_path.parent.mkdir(parents=True, exist_ok=True)
        await ctx.storage_state(path=str(st_path))
        print(f"\n      Session saved -> {st_path}")
        print(f"      Now start the bot:")
        print(f"        .venv\\Scripts\\python.exe -m bls_bot run --config config.yaml --state-dir state")
        print(f"\n      Or use the dashboard:")
        print(f"        .venv\\Scripts\\python.exe dashboard.py")


if __name__ == "__main__":
    main()
