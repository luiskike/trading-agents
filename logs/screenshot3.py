import time

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1600, "height": 900})
    page.goto("http://localhost:8501")
    page.wait_for_selector('[data-testid="stAppViewContainer"]', timeout=30000)
    time.sleep(8)

    # Agent panels
    page.evaluate("window.scrollTo(0, 700)")
    time.sleep(1)
    page.screenshot(path="logs/dash_agent_panels.png")
    print("Agent panels")

    # Sidebar progress (scroll sidebar down)
    page.evaluate("document.querySelector('[data-testid=\"stSidebar\"] section').scrollTop = 600")
    time.sleep(1)
    page.screenshot(path="logs/dash_sidebar.png")
    print("Sidebar")

    # Operaciones tab
    page.evaluate("window.scrollTo(0, 0)")
    time.sleep(0.5)
    page.get_by_role("tab", name="Operaciones").click()
    time.sleep(3)
    page.screenshot(path="logs/dash_ops.png")
    print("Ops tab")

    # Metricas tab
    page.get_by_role("tab", name="Métricas").click()
    time.sleep(3)
    page.screenshot(path="logs/dash_metrics.png")
    print("Metrics tab")

    # Scroll down on metrics
    page.evaluate("window.scrollTo(0, 600)")
    time.sleep(1)
    page.screenshot(path="logs/dash_metrics2.png")
    print("Metrics bottom")

    browser.close()
