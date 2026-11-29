"""Browser E2E tests (Playwright). Skipped unless Playwright is installed.

Setup:  pip install playwright && python -m playwright install chromium
Run:    python -m unittest -v test_e2e
"""
import tempfile
import threading
import unittest
from pathlib import Path

from api import make_server
from tasks_repo import TaskRepository

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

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
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = TaskRepository(Path(tmp.name) / "e2e.db")
        self.server = make_server(self.repo, port=0)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/"

        self.context = self._browser.new_context()
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.page.set_default_timeout(TIMEOUT_MS)
        self.js_errors = []
        self.page.on("pageerror", lambda e: self.js_errors.append(str(e)))
        self.addCleanup(lambda: self.assertEqual(self.js_errors, []))

    # helpers
    def open(self):
        self.page.goto(self.url)
        expect(self.page.get_by_role("heading", name="Tasks")).to_be_visible()

    def add(self, title):
        self.page.get_by_label("New task title").fill(title)
        self.page.get_by_role("button", name="Add").click()
        expect(self.page.locator("#list li .title", has_text=title)).to_be_visible()

    def rows(self):
        return self.page.locator("#list li")

    # tests
    def test_page_loads_with_empty_list(self):
        self.open()
        expect(self.rows()).to_have_count(0)

    def test_add_task_shows_in_list_and_persists_after_reload(self):
        self.open()
        self.add("buy milk")
        expect(self.page.locator("#status")).to_have_text("Task added.")
        expect(self.page.get_by_label("New task title")).to_have_value("")
        self.assertEqual([t["title"] for t in self.repo.list()], ["buy milk"])
        self.page.reload()
        expect(self.rows()).to_have_count(1)
        expect(self.rows().first).to_contain_text("buy milk")

    def test_toggle_done_updates_style_and_backend(self):
        self.repo.create("walk dog")
        self.open()
        row = self.rows().first
        row.get_by_role("checkbox").check()
        expect(self.rows().first).to_have_class("done")
        self.assertTrue(self.repo.list()[0]["done"])
        self.rows().first.get_by_role("checkbox").uncheck()
        expect(self.rows().first).not_to_have_class("done")
        self.assertFalse(self.repo.list()[0]["done"])

    def test_edit_title_save(self):
        self.repo.create("old")
        self.open()
        self.rows().first.get_by_role("button", name="Edit").click()
        box = self.page.get_by_label("Edit title")
        box.fill("new title")
        self.page.get_by_role("button", name="Save").click()
        expect(self.rows().first.locator(".title")).to_have_text("new title")
        self.assertEqual(self.repo.list()[0]["title"], "new title")

    def test_edit_cancel_keeps_title(self):
        self.repo.create("keep")
        self.open()
        self.rows().first.get_by_role("button", name="Edit").click()
        self.page.get_by_label("Edit title").fill("discard")
        self.page.get_by_role("button", name="Cancel").click()
        expect(self.rows().first.locator(".title")).to_have_text("keep")
        self.assertEqual(self.repo.list()[0]["title"], "keep")

    def test_edit_escape_cancels(self):
        self.repo.create("keep")
        self.open()
        self.rows().first.get_by_role("button", name="Edit").click()
        box = self.page.get_by_label("Edit title")
        box.fill("discard")
        box.press("Escape")
        expect(self.rows().first.locator(".title")).to_have_text("keep")

    def test_delete_removes_task(self):
        self.repo.create("a")
        keep = self.repo.create("b")
        self.open()
        self.rows().first.get_by_role("button", name="Delete").click()
        expect(self.rows()).to_have_count(1)
        expect(self.page.locator("#status")).to_have_text("Task deleted.")
        self.assertEqual(self.repo.list(), [keep])

    def test_blank_title_shows_error_and_creates_nothing(self):
        self.open()
        # `required` blocks native submit on empty; whitespace passes it.
        self.page.get_by_label("New task title").fill("   ")
        self.page.get_by_role("button", name="Add").click()
        expect(self.page.locator("#status")).to_have_text("Title is required.")
        expect(self.page.locator("#status")).to_have_class("error")
        self.assertEqual(self.repo.list(), [])

    def test_server_validation_error_is_shown(self):
        self.repo.create("x")
        self.open()
        self.rows().first.get_by_role("button", name="Edit").click()
        # Remove client maxlength to reach the server-side limit check.
        self.page.get_by_label("Edit title").evaluate("e => e.removeAttribute('maxlength')")
        self.page.get_by_label("Edit title").fill("y" * 201)
        self.page.get_by_role("button", name="Save").click()
        expect(self.page.locator("#status")).to_contain_text("at most 200")
        self.assertEqual(self.repo.list()[0]["title"], "x")

    def test_task_deleted_elsewhere_surfaces_error(self):
        t = self.repo.create("ghost")
        self.open()
        self.repo.delete(t["id"])
        self.rows().first.get_by_role("button", name="Delete").click()
        expect(self.page.locator("#status")).to_have_class("error")

    def test_markup_in_title_is_rendered_as_text(self):
        payload = "<img src=x onerror=window.__pwned=1><b>hi</b>"
        self.open()
        self.add(payload)
        self.assertIsNone(self.page.evaluate("window.__pwned"))
        expect(self.page.locator("#list b")).to_have_count(0)
        expect(self.rows().first.locator(".title")).to_have_text(payload)

    def test_unicode_title_round_trip(self):
        self.open()
        self.add("café ☕ 日本語")
        self.page.reload()
        expect(self.rows().first.locator(".title")).to_have_text("café ☕ 日本語")

    def test_multiple_tasks_keep_creation_order(self):
        self.open()
        for title in ("one", "two", "three"):
            self.add(title)
        expect(self.page.locator("#list li .title")).to_have_text(["one", "two", "three"])

    def test_network_failure_shows_error_message(self):
        self.open()
        self.page.route("**/api/tasks", lambda route: route.abort())
        self.page.get_by_label("New task title").fill("offline")
        self.page.get_by_role("button", name="Add").click()
        expect(self.page.locator("#status")).to_contain_text("Network error")
        self.assertEqual(self.repo.list(), [])

    def test_failed_toggle_reverts_checkbox(self):
        self.repo.create("t")
        self.open()
        self.page.route("**/api/tasks/*", lambda route: route.abort())
        box = self.rows().first.get_by_role("checkbox")
        box.check()
        expect(self.page.locator("#status")).to_have_class("error")
        expect(box).not_to_be_checked()

    def test_keyboard_only_add(self):
        self.open()
        box = self.page.get_by_label("New task title")
        box.focus()
        box.type("typed")
        box.press("Enter")
        expect(self.page.locator("#list li .title", has_text="typed")).to_be_visible()

    # Known defects (reported by a11y review; remove decorator once fixed)
    @unittest.expectedFailure
    def test_empty_state_message_visible(self):
        self.open()
        expect(self.page.locator("#status")).to_have_text("No tasks yet.", timeout=1000)

    @unittest.expectedFailure
    def test_focus_kept_after_toggle(self):
        self.repo.create("t")
        self.open()
        self.rows().first.get_by_role("checkbox").check()
        expect(self.rows().first).to_have_class("done")
        self.assertEqual(self.page.evaluate("document.activeElement.type"), "checkbox")

    @unittest.expectedFailure
    def test_action_buttons_name_the_task(self):
        self.repo.create("groceries")
        self.open()
        expect(self.page.get_by_role("button", name="Delete groceries")).to_be_visible(timeout=1000)


if __name__ == "__main__":
    unittest.main()
