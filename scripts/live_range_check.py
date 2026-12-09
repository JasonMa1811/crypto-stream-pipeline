"""Temporary: open the dashboard against live BigQuery and report what each range button shows."""
import time

from playwright.sync_api import sync_playwright

with sync_playwright() as pw:
    b = pw.chromium.launch()
    p = b.new_page(viewport={"width": 1300, "height": 1150})
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)))
    p.goto("http://localhost:8501")
    p.wait_for_selector("iframe", timeout=120000)
    time.sleep(10)
    for sym in ["Bitcoin", "XRP"]:
        p.get_by_text(sym, exact=True).first.click()
        time.sleep(6)
        for r in ["15m", "1H", "6H", "1D", "5D", "1W", "1M", "3M", "1Y", "All"]:
            p.get_by_role("button", name=r, exact=True).first.click()
            time.sleep(7)
            label = p.locator("text=/bars ·/").first.inner_text()
            cap = p.locator("text=/bars loaded/").first.inner_text().split(" · ")[0]
            print(f"{sym:8} {r:4} | {label} | {cap.split('days. ')[-1]}", flush=True)
    p.get_by_text("Pipeline health", exact=True).click()
    time.sleep(8)
    print(p.locator("text=/Last rebuilt|last rebuilt/").first.inner_text())
    print([m.inner_text().replace("\n", " = ") for m in p.locator('[data-testid="stMetric"]').all()][-4:])
    print("page errors:", errs)
    b.close()
