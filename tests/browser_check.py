"""Optional real-browser validation for release CI. No external pages or sign-in."""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def check(browser, tmp):
    try:
        env = {**os.environ, "UNDOCORE_HOME": tmp, "PYTHONUTF8": "1"}
        tool = [sys.executable, str(ROOT / "run_undocore.py")]
        demo = subprocess.check_output([*tool, "demo"], text=True, encoding="utf-8", env=env)
        root = Path(next(line[9:] for line in demo.splitlines() if line.startswith("Example: ")))
        standard = root.parent / "UndoCore-Demo.html"
        summary = root.parent / "short.html"
        multiple = root.parent / "multiple.html"
        subprocess.run([*tool, "-C", str(root), "report", "--summary", "--out", str(summary)],
                       check=True, env=env)
        subprocess.run([*tool, "-C", str(root), "replay", "--from", "4", "--to", "6",
                        "--", "@python", "-c", "print('Checks clean')"], check=True, env=env)
        subprocess.run([*tool, "-C", str(root), "report", "--out", str(multiple)], check=True, env=env)

        for width, height in ((1366, 950), (390, 844), (320, 568)):
            # Windows WebKit rejects even file:// navigation in offline mode.
            # Intercept requests before navigation and allow only local files.
            win_webkit = sys.platform == "win32" and browser.browser_type.name == "webkit"
            tab = browser.new_page(viewport={"width": width, "height": height},
                                   offline=not win_webkit, service_workers="block")
            if win_webkit:
                tab.route("**/*", lambda route: route.continue_()
                          if route.request.url.startswith("file:") else route.abort())
            errors = []
            tab.on("pageerror", lambda exc: errors.append(str(exc)))
            tab.on("request", lambda req: errors.append(req.url) if not req.url.startswith("file:") else None)
            tab.goto(standard.as_uri())
            assert not errors, errors
            assert tab.locator("#headline").inner_text() == "Regression at #05"
            assert tab.locator(".entry").count() == 7
            assert tab.evaluate("document.documentElement.scrollWidth") <= width
            assert "+    return stars > cost" in tab.locator("#body").inner_text()
            assert "#05" in tab.locator(".point[aria-current=true]").inner_text()
            tab.locator("#output").click()
            assert "exactly 10 stars" in tab.locator("#body").inner_text()
            tab.locator("#prev").click()
            assert "3 gate checks passed" in tab.locator("#body").inner_text()
            tab.keyboard.press("ArrowRight")
            assert "#05" in tab.locator("#title").inner_text()
            tab.locator(".point").nth(6).click()
            assert tab.locator("#next").is_disabled()
            tab.locator("#changes").click()
            assert "hud.py" in tab.locator("#body").inner_text()
            tab.locator(".entry").first.click()
            assert tab.locator("#prev").is_disabled()
            assert "Baseline" in tab.locator("#body").inner_text()
            tab.locator(".entry").nth(4).click()
            tab.locator("#copy").click()
            tab.locator("#fallback").wait_for()
            assert "undocore recover 4" in tab.locator("#fallback").inner_text()
            tab.goto(summary.as_uri())
            assert "Summary" in tab.locator("#project").inner_text()
            assert tab.locator("#copy").is_hidden()
            assert tab.locator("#output").is_hidden()
            assert tab.evaluate("document.documentElement.scrollWidth") <= width
            payload = tab.locator("#payload").text_content()
            for private in ("gate.py", "Moonrunner", "exactly 10 stars", "@python"):
                assert private not in payload, private

            # A partial second run must show only its own results. Switching
            # runs must refresh the output and the restore target together.
            tab.goto(multiple.as_uri())
            assert tab.locator("#headline").inner_text() == "All shown checks passed"
            assert tab.locator("#copy").get_attribute("title") == "undocore recover 6"
            assert tab.locator(".point.unknown").count() == 4
            tab.locator("#output").click()
            assert "Checks clean" in tab.locator("#body").inner_text()
            tab.locator(".entry").last.click()
            assert "No test result" in tab.locator("#body").inner_text()
            tab.locator("#runs").select_option("1")
            assert tab.locator("#headline").inner_text() == "Regression at #05"
            assert "exactly 10 stars" in tab.locator("#body").inner_text()
            assert tab.locator("#copy").get_attribute("title") == "undocore recover 4"
            assert tab.evaluate("document.documentElement.scrollWidth") <= width
            assert not errors, errors
            tab.close()
    finally:
        browser.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("engine", choices=("chromium", "webkit", "firefox"))
    parser.add_argument("--if-available", action="store_true",
                        help="exit 77 if Playwright or the requested browser is absent")
    args = parser.parse_args()
    engine = args.engine
    try:
        from playwright.sync_api import Error, sync_playwright
    except ModuleNotFoundError as exc:
        if args.if_available and exc.name == "playwright":
            print("Playwright is not installed in this Python environment.")
            raise SystemExit(77)
        raise
    with sync_playwright() as playwright, TemporaryDirectory() as tmp:
        # Try the actual headless binary before creating any checkpoints.
        # Once it launches, fixture and page errors must fail even in optional mode.
        try:
            browser = getattr(playwright, engine).launch(headless=True)
        except Error as exc:
            if args.if_available and "Executable doesn't exist" in str(exc):
                print(f"The {engine} browser binary is missing.")
                raise SystemExit(77)
            raise
        check(browser, tmp)
        print(f"{engine} passed standard, summary and multi-run checks at all three widths")


if __name__ == "__main__":
    main()
