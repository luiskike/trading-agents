import time

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1600, "height": 900})
    page.goto("http://localhost:8501")
    page.wait_for_selector('[data-testid="stAppViewContainer"]', timeout=30000)
    time.sleep(8)

    # Full page screenshot of dashboard
    page.screenshot(path="logs/dash_full.png", full_page=True)
    print("Full dashboard page")

    # Operaciones tab
    page.evaluate("window.scrollTo(0, 0)")
    page.get_by_role("tab", name="Operaciones").click()
    time.sleep(4)
    page.screenshot(path="logs/dash_ops.png", full_page=True)
    print("Ops tab")

    # Metricas tab
    page.get_by_role("tab", name="Métricas").click()
    time.sleep(4)
    page.screenshot(path="logs/dash_metrics.png", full_page=True)
    print("Metrics tab")

    browser.close()
