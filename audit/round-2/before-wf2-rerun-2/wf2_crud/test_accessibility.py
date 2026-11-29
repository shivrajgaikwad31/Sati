"""Static accessibility checks for index.html (standard library only).

Guards pass today. Tests marked @unittest.expectedFailure document open
accessibility defects; when the fix lands they become unexpected successes
(a failure on Python 3.11+), so remove the decorator then.
Browser-level checks (focus order, screen-reader output, axe) need a real browser.
"""

import re
import unittest
from pathlib import Path

HTML = Path(__file__).with_name("index.html").read_text(encoding="utf-8")


class AccessibilityGuards(unittest.TestCase):
    def test_document_language_is_declared(self):
        self.assertRegex(HTML, r"<html[^>]*\blang=\"[a-zA-Z-]+\"")

    def test_page_has_title_one_h1_and_one_main(self):
        self.assertRegex(HTML, r"<title>\s*\S")
        self.assertEqual(len(re.findall(r"<h1[\s>]", HTML)), 1)
        self.assertEqual(len(re.findall(r"<main[\s>]", HTML)), 1)

    def test_zoom_is_not_disabled(self):
        viewport = re.search(r'<meta name="viewport" content="([^"]*)"', HTML)
        self.assertIsNotNone(viewport)
        self.assertNotIn("user-scalable=no", viewport.group(1))
        self.assertNotIn("maximum-scale", viewport.group(1))

    def test_every_static_input_has_a_label_for_it(self):
        form = HTML.split("<form", 1)[1].split("</form>", 1)[0]
        for tag in re.findall(r"<input\b[^>]*>", form):
            input_id = re.search(r'\bid="([^"]+)"', tag)
            self.assertIsNotNone(input_id, tag)
            self.assertRegex(form, r'<label[^>]*\bfor="%s"' % re.escape(input_id.group(1)))

    def test_focus_indicator_is_never_removed(self):
        self.assertIn(":focus-visible", HTML)
        self.assertNotRegex(HTML, r"outline\s*:\s*(none|0)\b")

    def test_error_region_is_announced(self):
        self.assertRegex(HTML, r'<p id="status"[^>]*role="alert"')

    def test_titles_are_never_injected_as_html(self):
        self.assertNotIn("innerHTML", HTML)

    def test_dynamic_buttons_are_typed_and_named(self):
        self.assertGreaterEqual(len(re.findall(r'\.type = "button"', HTML)), 2)
        self.assertGreaterEqual(len(re.findall(r'setAttribute\("aria-label"', HTML)), 3)


class KnownAccessibilityDefects(unittest.TestCase):
    @unittest.expectedFailure
    def test_label_uses_visually_hidden_class_not_hidden_attribute(self):
        # `hidden` is display:none; support for naming a control from it is not
        # guaranteed. Use a visible label or a visually-hidden (clip) class.
        self.assertNotRegex(HTML, r"<label[^>]*\bhidden\b")

    @unittest.expectedFailure
    def test_task_list_is_not_itself_a_live_region(self):
        # The list is rebuilt after every action, so screen readers re-read or
        # skip it. Announce short messages from a separate status region.
        self.assertNotRegex(HTML, r"<ul[^>]*aria-live")

    @unittest.expectedFailure
    def test_focus_is_restored_after_the_list_is_rebuilt(self):
        # render() calls replaceChildren(), dropping focus to <body> after
        # toggle/edit/delete. Expect focus() on the add form AND list controls.
        self.assertGreaterEqual(len(re.findall(r"\.focus\(", HTML)), 3)

    @unittest.expectedFailure
    def test_text_input_border_has_3_to_1_contrast(self):
        # --border #d5d9df on white is about 1.4:1 (WCAG 1.4.11). The input
        # needs its own darker border token.
        self.assertRegex(HTML, r"input\[type=text\]\s*\{[^}]*border:[^;}]*var\(--(?!border\b)")


if __name__ == "__main__":
    unittest.main()
