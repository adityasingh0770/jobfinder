"""Run manually or via the browser job in CI. Uses only loopback and synthetic data."""
from contextlib import contextmanager
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import uvicorn
from playwright.sync_api import sync_playwright, expect

from app import create_app


@contextmanager
def server():
    with TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        site = uvicorn.Server(uvicorn.Config(create_app(Path(tmp)/"smoke.db"), log_level="warning"))
        thread = Thread(target=site.run, kwargs={"sockets":[sock]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic()+10
            while not site.started:
                if monotonic()>deadline:
                    raise RuntimeError("Server did not start")
                sleep(0.05)
            yield f"http://127.0.0.1:{port}"
        finally:
            site.should_exit = True
            thread.join(10)


def main():
    with server() as url, sync_playwright() as runner:
        browser = runner.chromium.launch()
        page = browser.new_page(viewport={"width":1280,"height":900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.locator("#demo").click()
        expect(page.locator("#total")).to_have_text("8")
        page.locator("#level").select_option("Entry-level")
        expect(page.locator("#total")).to_have_text("4")
        page.locator("#keyword").fill("Python")
        expect(page.locator("#total")).to_have_text("2")
        page.locator("#window").select_option("1h")
        expect(page.locator("#total")).to_have_text("1")
        page.get_by_role("button", name="Junior Backend Engineer").click()
        page.locator("#stage").select_option("Saved")
        page.locator("#notes").fill("Check requirements")
        page.locator("#update").click()
        expect(page.locator("#detail")).not_to_be_visible()
        page.locator('[data-tab="tracked"]').click()
        expect(page.locator("#jobs .tags")).to_contain_text("Saved")
        with page.expect_download() as export:
            page.locator("#export").click()
        assert "Check requirements" in export.value.path().read_text(encoding="utf-8-sig")
        page.locator("#demo").click()
        expect(page.locator("#total")).to_have_text("0")
        page.locator("#importOpen").click()
        page.locator("#file").set_input_files({"name":"input.csv","mimeType":"text/csv",
            "buffer":b"company,title,apply_url\nExample,Test Developer,https://example.org/test"})
        expect(page.locator("#commit")).to_be_enabled()
        page.locator("#commit").click()
        expect(page.locator("#jobs")).to_contain_text("Test Developer")
        page.locator("#saveSearch").click()
        page.locator("#searchName").fill("All new roles")
        page.locator("#confirmSearch").click()
        expect(page.locator("#saveDialog")).not_to_be_visible()
        page.locator("#addOpen").click()
        page.locator('input[name="company"]').fill("Example Labs")
        page.locator('input[name="title"]').fill("Graduate Data Engineer")
        page.locator('input[name="apply_url"]').fill("https://example.org/graduate")
        page.get_by_role("button", name="Add and review").click()
        expect(page.locator("#title")).to_have_text("Graduate Data Engineer")
        page.locator("#markApplied").click()
        page.locator("#week").click()
        assert page.locator("#follow").input_value()
        page.locator("#follow").fill("2023-01-01")
        page.locator("#update").click()
        expect(page.locator("#detail")).not_to_be_visible()
        page.locator('[data-tab="inbox"]').click()
        expect(page.locator("#dueList")).to_contain_text("Graduate Data Engineer")
        expect(page.locator("#messages")).to_contain_text("All new roles · 1 new")
        with page.expect_download() as export:
            page.locator("#calendar").click()
        assert "Graduate Data Engineer" in export.value.path().read_text()
        page.get_by_role("button",name="Mark all 1 reviewed").click()
        expect(page.locator("#messages")).to_contain_text("0 new")
        page.reload()
        page.locator('[data-tab="inbox"]').click()
        expect(page.locator("#messages")).to_contain_text("0 new")
        expect(page.locator("#dueList")).to_contain_text("Graduate Data Engineer")
        page.set_viewport_size({"width":390,"height":844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
