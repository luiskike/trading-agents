import time

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1600, "height": 900})
    page.goto("http://localhost:8501")
    page.wait_for_selector('[data-testid="stAppViewContainer"]', timeout=30000)
    time.sleep(8)
    page.screenshot(path="logs/dash_top.png", full_page=False)
    print("Top screenshot taken")
    page.evaluate("window.scrollTo(0, 500)")
    time.sleep(1)
    page.screenshot(path="logs/dash_panels.png", full_page=False)
    print("Panels screenshot taken")
    page.evaluate("window.scrollTo(0, 1200)")
    time.sleep(1)
    page.screenshot(path="logs/dash_chart.png", full_page=False)
    print("Chart screenshot taken")
    browser.close()
