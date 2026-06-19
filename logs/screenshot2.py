import time

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1600, "height": 900})
    page.goto("http://localhost:8501")
    page.wait_for_selector('[data-testid="stAppViewContainer"]', timeout=30000)
    time.sleep(8)

    # Scroll to show full agent panels
    page.evaluate("window.scrollTo(0, 700)")
    time.sleep(1)
    page.screenshot(path="logs/dash_agent_panels.png")
    print("Agent panels")

    # Scroll to chart
    page.evaluate("window.scrollTo(0, 1500)")
    time.sleep(1)
    page.screenshot(path="logs/dash_chart2.png")
    print("Chart")

    # Sidebar scroll - scroll sidebar to see progress bars
    page.evaluate("document.querySelector('[data-testid=\"stSidebar\"]').scrollTop = 400")
    time.sleep(1)
    page.screenshot(path="logs/dash_sidebar.png")
    print("Sidebar")

    # Click Operaciones tab
    page.evaluate("window.scrollTo(0, 0)")
    time.sleep(0.5)
    page.get_by_text("Operaciones").click()
    time.sleep(3)
    page.screenshot(path="logs/dash_ops.png")
    print("Ops tab")

    # Click Metricas tab
    page.get_by_text("Métricas").click()
    time.sleep(3)
    page.screenshot(path="logs/dash_metrics.png")
    print("Metrics tab")

    browser.close()
