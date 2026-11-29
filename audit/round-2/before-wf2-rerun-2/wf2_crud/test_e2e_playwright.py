"""Browser end-to-end tests for the task tracker (Playwright for Python).

Optional dependency; the module skips cleanly when it is missing:
    pip install playwright && python -m playwright install chromium
Run:  python -m unittest test_e2e_playwright -v
"""

import threading
import unittest

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

from api import create_server
from tasks_repo import TaskRepository

TIMEOUT_MS = 5000


@unittest.skipIf(sync_playwright is None, "playwright is not installed")
class TaskTrackerE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._pw = sync_playwright().start()
        try:
            cls._browser = cls._pw.chromium.launch()
        except Exception as exc:
            cls._pw.stop()
            raise unittest.SkipTest(f"chromium unavailable: {exc}")

    @classmethod
    def tearDownClass(cls):
        cls._browser.close()
        cls._pw.stop()

    def setUp(self):
        self.repo = TaskRepository(":memory:")
        self.server = create_server(self.repo, port=0, quiet=True)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.page = self._browser.new_page()
        self.page.set_default_timeout(TIMEOUT_MS)
        self.page_errors = []
        self.page.on("pageerror", lambda e: self.page_errors.append(str(e)))
        self.addCleanup(self._teardown)

    def _teardown(self):
        self.page.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.repo.close()

    def open(self):
        self.page.goto(self.base + "/")

    def add(self, title):
        self.page.fill("#new-title", title)
        self.page.click("button[type=submit]")

    def rows(self):
        return self.page.locator("#list li:not(.empty)")

    def test_empty_state_shown_on_first_load(self):
        self.open()
        expect(self.page.locator("#list li.empty")).to_have_text("No tasks yet.")

    def test_add_task_appears_and_clears_input(self):
        self.open()
        self.add("  Buy milk  ")
        expect(self.rows()).to_have_count(1)
        expect(self.rows().first.locator(".title")).to_have_text("Buy milk")
        expect(self.page.locator("#new-title")).to_have_value("")
        self.assertEqual([t["title"] for t in self.repo.list()], ["Buy milk"])

    def test_toggle_done_persists_across_reload(self):
        self.open()
        self.add("Walk dog")
        box = self.rows().first.locator("input[type=checkbox]")
        box.check()
        expect(self.rows().first).to_have_class("done")
        self.page.reload()
        expect(self.rows().first.locator("input[type=checkbox]")).to_be_checked()
        self.assertTrue(self.repo.list()[0]["done"])

    def test_untoggle_done(self):
        self.repo.create("Task", done=True)
        self.open()
        self.rows().first.locator("input[type=checkbox]").uncheck()
        expect(self.rows().first).not_to_have_class("done")
        self.assertFalse(self.repo.list()[0]["done"])

    def test_edit_title_via_prompt(self):
        self.repo.create("Old")
        self.open()
        self.page.once("dialog", lambda d: d.accept("New title"))
        self.rows().first.get_by_role("button", name="Edit Old").click()
        expect(self.rows().first.locator(".title")).to_have_text("New title")
        self.assertEqual(self.repo.list()[0]["title"], "New title")

    def test_edit_cancel_keeps_title(self):
        self.repo.create("Keep")
        self.open()
        self.page.once("dialog", lambda d: d.dismiss())
        self.rows().first.get_by_role("button", name="Edit Keep").click()
        expect(self.rows().first.locator(".title")).to_have_text("Keep")
        self.assertEqual(self.repo.list()[0]["title"], "Keep")

    def test_edit_blank_shows_error_and_keeps_title(self):
        self.repo.create("Keep")
        self.open()
        self.page.once("dialog", lambda d: d.accept("   "))
        self.rows().first.get_by_role("button", name="Edit Keep").click()
        expect(self.page.locator("#status")).to_have_text("Title cannot be empty.")
        self.assertEqual(self.repo.list()[0]["title"], "Keep")

    def test_delete_removes_only_that_task(self):
        self.repo.create("A")
        self.repo.create("B")
        self.open()
        self.rows().first.get_by_role("button", name="Delete A").click()
        expect(self.rows()).to_have_count(1)
        expect(self.rows().first.locator(".title")).to_have_text("B")
        self.assertEqual([t["title"] for t in self.repo.list()], ["B"])

    def test_delete_last_task_returns_to_empty_state(self):
        self.repo.create("Only")
        self.open()
        self.rows().first.get_by_role("button", name="Delete Only").click()
        expect(self.page.locator("#list li.empty")).to_be_visible()

    def test_whitespace_only_title_rejected_client_side(self):
        self.open()
        # "required" passes for spaces, so the JS trim check must fire.
        self.add("   ")
        expect(self.page.locator("#status")).to_have_text("Title cannot be empty.")
        self.assertEqual(self.repo.list(), [])

    def test_html_title_rendered_as_text_not_markup(self):
        payload = "<img src=x onerror=window.__xss=1>"
        self.open()
        self.add(payload)
        expect(self.rows().first.locator(".title")).to_have_text(payload)
        self.assertEqual(self.page.locator("#list img").count(), 0)
        self.assertIsNone(self.page.evaluate("window.__xss"))

    def test_server_error_message_surfaces_in_status(self):
        # Task deleted behind the page's back: PATCH returns 404 JSON error.
        task = self.repo.create("Ghost")
        self.open()
        expect(self.rows()).to_have_count(1)
        self.repo.delete(task["id"])
        self.rows().first.locator("input[type=checkbox]").check()
        expect(self.page.locator("#status")).not_to_have_text("")
        expect(self.page.locator("#list li.empty")).to_be_visible()

    def test_full_lifecycle_and_no_js_errors(self):
        self.open()
        self.add("Lifecycle")
        self.rows().first.locator("input[type=checkbox]").check()
        self.page.once("dialog", lambda d: d.accept("Lifecycle v2"))
        self.rows().first.get_by_role("button", name="Edit Lifecycle").click()
        expect(self.rows().first.locator(".title")).to_have_text("Lifecycle v2")
        self.rows().first.get_by_role("button", name="Delete Lifecycle v2").click()
        expect(self.page.locator("#list li.empty")).to_be_visible()
        self.assertEqual(self.repo.list(), [])
        self.assertEqual(self.page_errors, [])

    def test_keyboard_add_with_enter(self):
        self.open()
        self.page.fill("#new-title", "Via keyboard")
        self.page.press("#new-title", "Enter")
        expect(self.rows()).to_have_count(1)


if __name__ == "__main__":
    unittest.main()
