"""Run against a fresh demo server: python tests/browser_smoke.py."""
import os, time
from pathlib import Path
from playwright.sync_api import sync_playwright
BASE=os.getenv("TEST_BASE_URL","http://127.0.0.1:8765")
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"),headless=True,args=["--no-sandbox"])
    page=browser.new_page(viewport={"width":1440,"height":1000});errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(BASE);page.wait_for_selector("#provider:text('Demo tool planner')")
    page.get_by_role("button",name="Earbuds under ₹3,000").click()
    page.wait_for_selector(".bubble.assistant:text('AirBeat Lite')")
    page.screenshot(path="/tmp/sales-customer.png",full_page=True)
    page.locator("#contactForm [name=name]").fill("Browser Journey")
    page.locator("#contactForm [name=email]").fill(f"browser-{int(time.time())}@example.invalid")
    page.locator("#contactForm [name=budget]").fill("3000")
    page.locator("#contactForm [name=timeline_days]").fill("10")
    page.locator("#contactForm [name=consent]").check()
    page.get_by_role("button",name="Submit enquiry").click()
    page.wait_for_selector("#contactResult:text('Quote total')")
    page.get_by_role("button",name="Staff console").click()
    page.locator("#loginForm [name=password]").fill("DemoSales!2026")
    page.get_by_role("button",name="Sign in",exact=True).click()
    page.wait_for_selector(".kpi")
    page.screenshot(path="/tmp/sales-dashboard.png",full_page=True)
    page.locator('[data-tab="leads"]').click()
    row=page.get_by_role("row").filter(has_text="Browser Journey").last
    row.get_by_role("button",name="Open").click()
    page.wait_for_selector("#leadDetail:text('Qualification evidence')")
    page.get_by_role("button",name="Draft quote email").click()
    page.wait_for_selector("#staffStatus:text('Quote approval requested')")
    page.locator('[data-tab="approvals"]').click()
    page.wait_for_selector(".listcard:text('Customer quote dispatch')")
    page.on("dialog",lambda d:d.accept())
    page.locator(".listcard").filter(has_text="Customer quote dispatch").last.get_by_role("button",name="Approve",exact=True).click()
    page.wait_for_selector(".listcard:text('succeeded')")
    page.locator('[data-tab="outbox"]').click()
    page.wait_for_selector("table:text('browser-')")
    assert not errors,errors
    print("Browser smoke: customer chat → quote → manager sign-in → lead → approval → outbox passed; no JavaScript errors")
    browser.close()
