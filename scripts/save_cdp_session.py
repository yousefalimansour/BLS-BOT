"""Connect to a browser running with --remote-debugging-port=9222 and save session.

Usage: python scripts/save_cdp_session.py

The browser (Chrome or Brave) must already be running with:
  --remote-debugging-port=9222
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def main():
    from bls_bot.config import load_config
    from bls_bot.session_store import storage_state_path
    from playwright.async_api import async_playwright

    cfg = load_config("config.yaml")
    acc = cfg.accounts[0]
    st_path = storage_state_path(Path("state"), acc.name)

    async with async_playwright() as pw:
        print("Connecting to browser at localhost:9222...")
        try:
            browser = await pw.chromium.connect_over_cdp("http://localhost:9222", timeout=10000)
        except Exception as e:
            print(f"ERROR: {e}")
            print("\nMake sure your browser is running with --remote-debugging-port=9222")
            print("Run this in your terminal first:")
            print('  "C:\\Program Files\\BraveSoftware\\Brave-Browser\\Application\\brave.exe" --remote-debugging-port=9222')
            return 1

        ctx = browser.contexts[0] if browser.contexts else None
        if not ctx:
            print("ERROR: No browser context found")
            return 1

        pages = ctx.pages
        print(f"Connected! {len(pages)} tab(s) open.")

        for p in pages:
            if "blsinternational" in p.url:
                print(f"  BLS tab: {p.url}")
                content = (await p.content()).lower()
                if "no slots available" in content or "appointment" in content:
                    print("  Session is ACTIVE!")

        st_path.parent.mkdir(parents=True, exist_ok=True)
        await ctx.storage_state(path=str(st_path))
        print(f"\nSession saved -> {st_path}")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
