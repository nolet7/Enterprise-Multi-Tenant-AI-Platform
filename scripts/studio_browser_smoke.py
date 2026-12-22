"""Local disposable browser integration test. Requires python playwright and Chromium."""
import os
from urllib.parse import urlparse
import httpx
from playwright.sync_api import sync_playwright

def main():
    url=os.environ.get("STUDIO_URL","http://127.0.0.1:8765")
    if urlparse(url).hostname not in ("127.0.0.1","localhost","::1"): raise SystemExit("Local lab only")
    with httpx.Client(base_url=url,trust_env=False) as client:
        r=client.post("/v1/tenants",headers={"Authorization":"Bearer "+os.environ["BOOTSTRAP_TOKEN"]},json={"name":"Studio browser demo","daily_budget":1000000})
        r.raise_for_status(); admin=r.json()["token"]
        r=client.post("/v1/identities",headers={"Authorization":"Bearer "+admin},json={"role":"developer"})
        r.raise_for_status(); dev=r.json()["token"]
    with sync_playwright() as p:
        browser=p.chromium.launch(**({"executable_path":os.environ["CHROMIUM_PATH"]} if os.getenv("CHROMIUM_PATH") else {}),headless=True)
        page=browser.new_page(viewport={"width":1440,"height":1000})
        errors=[];page.on("pageerror",lambda error:errors.append(str(error)))
        page.goto(url)
        def login(credential):
            page.locator("#token").fill(credential);page.locator("#loginForm button").click()
            page.wait_for_function("document.querySelector('#status').textContent === 'Connected.'")
        def nav(name):page.get_by_role("navigation").get_by_role("button",name=name,exact=True).click();page.wait_for_function("!document.body.hasAttribute('aria-busy')")
        def done(message):page.wait_for_function("(message)=>document.querySelector('#status').textContent===message",arg=message)
        login(dev)
        page.locator("#appName").fill("Maintenance knowledge")
        page.locator("#appForm button").click();done("Application created.")
        nav("Knowledge base")
        page.locator("#docTitle").fill("Travel policy");page.locator("#docText").fill("Travel claims must be filed within thirty days.")
        page.locator("#docForm button[type=submit]").click();done("Document ingested.")
        nav("Agent builder")
        page.locator("#agentName").fill("Reliability Copilot")
        page.locator("#instructions").fill("Use policy evidence and answer concisely.")
        page.locator("#testCases .case").nth(0).locator("input").nth(0).fill("Travel claims deadline")
        page.locator("#testCases .case").nth(0).locator("input").nth(1).fill("thirty days")
        page.locator("#testCases .case").nth(1).locator("input").nth(0).fill("astronomy telescope galaxy")
        page.locator("#saveVersion").click();done("Immutable version saved.")
        page.locator("#evaluate").click();done("Evaluation passed.")
        nav("Deployments")
        for environment in ("development","staging","production"):
            page.locator("#releaseEnv").select_option(environment)
            page.locator("#releaseForm button").click();done("Release submitted. Review pipeline status.")
        page.locator("#disconnect").click();login(admin)
        nav("Deployments")
        page.get_by_role("button",name="Approve",exact=True).click();done("Release reviewed.")
        page.screenshot(path="/tmp/studio-deployments.png",full_page=True)
        nav("Playground")
        page.locator("#question").fill("What is the travel claims deadline?")
        page.locator("#runForm button").click();done("Agent run completed.")
        assert "thirty days" in page.locator("#answer").inner_text()
        page.set_viewport_size({"width":390,"height":844})
        page.screenshot(path="/tmp/studio-mobile.png",full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"),"Mobile horizontal overflow"
        assert not errors,errors
        browser.close()
    print("Browser smoke passed: create app/document/agent, evaluate, promote, approve, run, mobile layout.")
if __name__=="__main__": main()
