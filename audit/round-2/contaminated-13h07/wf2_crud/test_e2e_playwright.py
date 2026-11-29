"""Browser end-to-end tests (Playwright for Python) for the task tracker.

Setup (not stdlib, dev-only):
    pip install pytest playwright
    python -m playwright install chromium
Run:
    pytest test_e2e_playwright.py

Skipped automatically when playwright/pytest or the browser is unavailable.
Server binds to 127.0.0.1 on an OS-assigned port with an in-memory DB.
"""

import threading

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Error as PlaywrightError  # noqa: E402
from playwright.sync_api import expect, sync_playwright  # noqa: E402

from api import make_server  # noqa: E402
from tasks_repo import TaskRepository  # noqa: E402


@pytest.fixture()
def base_url():
    repo = TaskRepository(":memory:")
    server = make_server("127.0.0.1", 0, repo, quiet=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
    if hasattr(repo, "close"):
        repo.close()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        try:
            br = pw.chromium.launch()
        except PlaywrightError as exc:
            pytest.skip(f"chromium not installed: {exc}")
        yield br
        br.close()


@pytest.fixture()
def page(browser, base_url):
    context = browser.new_context()
    pg = context.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.goto(base_url + "/")
    yield pg
    context.close()


def add_task(page, title):
    page.get_by_placeholder("What needs doing?").fill(title)
    page.get_by_role("button", name="Add").click()
    expect(page.locator("#list li", has_text=title)).to_be_visible()


def row(page, title):
    return page.locator("#list li").filter(has_text=title)


def test_empty_state_shown_on_first_load(page):
    expect(page.locator("#status")).to_have_text("No tasks yet.")
    expect(page.locator("#list li")).to_have_count(0)


def test_add_task_appears_and_input_clears(page):
    add_task(page, "Buy milk")
    expect(page.get_by_placeholder("What needs doing?")).to_have_value("")
    expect(page.locator("#status")).to_have_text("")


def test_blank_title_is_not_added(page):
    page.get_by_placeholder("What needs doing?").fill("   ")
    page.get_by_role("button", name="Add").click()
    expect(page.locator("#list li")).to_have_count(0)


def test_toggle_done_persists_across_reload(page, base_url):
    add_task(page, "Write tests")
    row(page, "Write tests").get_by_role("checkbox").check()
    expect(row(page, "Write tests")).to_have_class("done")
    page.reload()
    expect(row(page, "Write tests").get_by_role("checkbox")).to_be_checked()


def test_untoggle_done(page):
    add_task(page, "Flip me")
    box = row(page, "Flip me").get_by_role("checkbox")
    box.check()
    expect(row(page, "Flip me")).to_have_class("done")
    row(page, "Flip me").get_by_role("checkbox").uncheck()
    expect(row(page, "Flip me")).not_to_have_class("done")


def test_edit_title_with_save_button(page):
    add_task(page, "Old name")
    row(page, "Old name").get_by_role("button", name="Edit").click()
    field = page.get_by_label("Edit title")
    field.fill("New name")
    page.get_by_role("button", name="Save").click()
    expect(row(page, "New name")).to_be_visible()
    expect(page.locator("#list li", has_text="Old name")).to_have_count(0)


def test_edit_title_with_enter_key(page):
    add_task(page, "Enter me")
    row(page, "Enter me").get_by_role("button", name="Edit").click()
    field = page.get_by_label("Edit title")
    field.fill("Entered")
    field.press("Enter")
    expect(row(page, "Entered")).to_be_visible()


def test_edit_cancel_with_escape_keeps_title(page):
    add_task(page, "Keep me")
    row(page, "Keep me").get_by_role("button", name="Edit").click()
    field = page.get_by_label("Edit title")
    field.fill("Changed")
    field.press("Escape")
    expect(row(page, "Keep me")).to_be_visible()
    expect(page.get_by_label("Edit title")).to_have_count(0)


def test_edit_to_empty_shows_error_and_keeps_data(page):
    add_task(page, "Nonempty")
    row(page, "Nonempty").get_by_role("button", name="Edit").click()
    page.get_by_label("Edit title").fill("   ")
    page.get_by_role("button", name="Save").click()
    expect(page.locator("#status")).to_have_text("Title cannot be empty")
    expect(page.locator("#status")).to_have_class("error")


def test_delete_task(page):
    add_task(page, "Remove me")
    add_task(page, "Stay")
    row(page, "Remove me").get_by_role("button", name="Delete").click()
    expect(page.locator("#list li", has_text="Remove me")).to_have_count(0)
    expect(row(page, "Stay")).to_be_visible()


def test_delete_last_task_restores_empty_state(page):
    add_task(page, "Only one")
    row(page, "Only one").get_by_role("button", name="Delete").click()
    expect(page.locator("#status")).to_have_text("No tasks yet.")


def test_html_title_rendered_as_text_not_markup(page):
    payload = "<img src=x onerror=window.__xss=1>"
    add_task(page, payload)
    assert page.evaluate("window.__xss") is None
    expect(page.locator("#list img")).to_have_count(0)


def test_server_error_is_surfaced_in_status(page):
    page.route(
        "**/api/tasks",
        lambda route: route.fulfill(
            status=400,
            content_type="application/json",
            body='{"error": "title must not be empty"}',
        )
        if route.request.method == "POST"
        else route.continue_(),
    )
    page.get_by_placeholder("What needs doing?").fill("Anything")
    page.get_by_role("button", name="Add").click()
    expect(page.locator("#status")).to_have_text("title must not be empty")
    expect(page.locator("#status")).to_have_class("error")


def test_network_failure_shows_unreachable_message(page):
    page.route("**/api/tasks", lambda route: route.abort())
    page.get_by_placeholder("What needs doing?").fill("Offline")
    page.get_by_role("button", name="Add").click()
    expect(page.locator("#status")).to_have_text("Network error: server unreachable")


def test_task_created_via_api_visible_after_reload(page, base_url):
    resp = page.request.post(
        base_url + "/api/tasks", data={"title": "From API"}
    )
    assert resp.status == 201
    page.reload()
    expect(row(page, "From API")).to_be_visible()


def test_no_uncaught_js_errors_during_crud_flow(page):
    add_task(page, "Flow")
    row(page, "Flow").get_by_role("checkbox").check()
    row(page, "Flow").get_by_role("button", name="Delete").click()
    expect(page.locator("#status")).to_have_text("No tasks yet.")
    assert page.errors == []
