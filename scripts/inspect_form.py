"""Headed browser: login -> /book -> dump every form field + screenshots."""
from __future__ import annotations
import asyncio, json, random, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bls_bot.browser import launch_browser, open_account_context
from bls_bot.config import load_config
from bls_bot.session_store import storage_state_path
from playwright.async_api import async_playwright

OUT = Path(r"C:\Users\morad\AppData\Local\Temp\claude\3232ab133238bedb\be65b402-2ddd-44a0-8f62-dde7e52d1abd\scratchpad\form_dump")
OUT.mkdir(parents=True, exist_ok=True)

EXTRACT_JS = """() => {
    const els = [...document.querySelectorAll("input,select,textarea,label,button")];
    return els.map(e => {
        const lbl = e.tagName === "LABEL"
            ? e.innerText
            : (document.querySelector('label[for="' + e.id + '"]') || {}).innerText || "";
        return {
            tag: e.tagName,
            type: (e.type || "").toLowerCase(),
            name: e.name || "",
            id: e.id || "",
            ph: e.placeholder || "",
            lbl: (lbl || "").trim().substring(0, 80),
            txt: (e.innerText || e.textContent || "").trim().substring(0, 60),
            vis: e.offsetParent !== null,
            req: !!e.required,
            aria: e.getAttribute("aria-label") || "",
            opts: e.tagName === "SELECT"
                ? [...e.options].map(o => o.text + "=" + o.value).join("|")
                : ""
        };
    });
}"""


async def main():
    cfg = load_config("config.yaml")
    acc = cfg.accounts[0]
    base = cfg.site.base_url.rstrip("/")
    st_path = storage_state_path(Path("state"), acc.name)

    async with async_playwright() as pw:
        browser = await launch_browser(pw, headless=False, channel="")
        ctx = await open_account_context(
            browser, st_path if st_path.exists() else None, stealth=True
        )
        page = await ctx.new_page()

        book_path = "/book-appointment"
        print(f"→ Navigating to {base}{book_path} ...")
        await page.goto(base + book_path, wait_until="networkidle", timeout=30_000)
        await asyncio.sleep(4)

        # Auto-login if the login form is showing
        em_loc = page.locator('input[type="email"]')
        if await em_loc.count() > 0 and await em_loc.first.is_visible():
            print("→ Login form detected — auto-logging in ...")
            await em_loc.first.click()
            await asyncio.sleep(0.3 + random.random() * 0.3)
            await em_loc.first.type(acc.email, delay=65)
            pw_loc = page.locator('input[type="password"]').first
            await pw_loc.click()
            await asyncio.sleep(0.3)
            await pw_loc.type(acc.password, delay=75)
            await asyncio.sleep(1.3 + random.random() * 0.5)
            btn = page.locator('button[type="submit"], button:has-text("Login")').first
            await btn.click()
            await page.wait_for_load_state("networkidle", timeout=20_000)
            await asyncio.sleep(3)
            # Navigate to book-appointment after login
            await page.goto(base + book_path, wait_until="networkidle", timeout=30_000)
            await asyncio.sleep(5)

        print(f"URL: {page.url}")

        # Dump pass 1
        await page.screenshot(path=str(OUT / "step1.png"), full_page=True)
        html = await page.content()
        (OUT / "step1.html").write_text(html, encoding="utf-8")

        fields = await page.evaluate(EXTRACT_JS)
        (OUT / "step1_fields.json").write_text(json.dumps(fields, indent=2), encoding="utf-8")

        vis = [f for f in fields if f["vis"]]
        print(f"\n=== Visible fields (pass 1): {len(vis)} ===")
        for f in vis:
            print(f"  [{f['tag']}] type={f['type']!r:12} name={f['name']!r:20} "
                  f"id={f['id']!r:30} ph={f['ph']!r:30} lbl={f['lbl']!r:40} "
                  f"req={f['req']} opts={f['opts'][:60]}")

        print("\nWaiting 12 s for lazy content ...")
        await asyncio.sleep(12)

        # Dump pass 2 (after lazy load)
        await page.screenshot(path=str(OUT / "step2.png"), full_page=True)
        html2 = await page.content()
        (OUT / "step2.html").write_text(html2, encoding="utf-8")
        fields2 = await page.evaluate(EXTRACT_JS)
        (OUT / "step2_fields.json").write_text(json.dumps(fields2, indent=2), encoding="utf-8")

        vis2 = [f for f in fields2 if f["vis"]]
        print(f"\n=== Visible fields (pass 2): {len(vis2)} ===")
        for f in vis2:
            print(f"  [{f['tag']}] type={f['type']!r:12} name={f['name']!r:20} "
                  f"id={f['id']!r:30} ph={f['ph']!r:30} lbl={f['lbl']!r:40} "
                  f"req={f['req']} opts={f['opts'][:80]}")

        await browser.close()
    print("\nDONE — screenshots + HTML saved to:", OUT)


if __name__ == "__main__":
    asyncio.run(main())
