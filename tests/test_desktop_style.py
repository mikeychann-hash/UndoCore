"""Unified diff display tests for both frontends."""
import unittest

from undocore.diff_view import diff_rows


class DiffDisplay(unittest.TestCase):
    def test_unified_diff_numbers(self):
        spans = list(diff_rows("MODIFIED   x.py\n--- a/x.py\n+++ b/x.py\n@@ -2,2 +2,3 @@\n"
                               " context\n-old\n+new\n+extra\n@@ -90 +91 @@\n more\n"))
        self.assertEqual([line.split() for line, style in spans if style == "gutter"],
                         [["2", "2"], ["3"], ["3"], ["4"], ["90", "91"]])
        self.assertFalse(any(style.endswith("_focus") for line, style in spans))
        self.assertIn(("  x.py    ", "file"), spans)
        self.assertNotIn("+++ b/", "".join(text for text, style in spans))

    def test_only_a_single_changed_token_is_emphasized(self):
        rows = list(diff_rows("@@ -40 +40 @@\n-    return n >= x\n+    return n > x\n"))
        self.assertIn((">=", "removed_focus"), rows)
        self.assertIn((">", "added_focus"), rows)
        self.assertIn("return n >= x", "".join(text for text, style in rows))
        self.assertFalse(any(style.endswith("_focus") for line, style in
                             diff_rows("@@ -1 +1 @@\n-old name\n+new value\n")))

    def test_markers_in_source_are_retained(self):
        text = "ADDED   plus\n--- a/plus\n+++ b/plus\n@@ -0,0 +1 @@\n+++ b/plus\n"
        spans = list(diff_rows(text))
        self.assertIn((" + ++ b/plus\n", "added"), spans)
        self.assertEqual(sum(style == "gutter" for _, style in spans), 1)

    def test_multiple_files_and_preview_limits(self):
        text = ("MODIFIED   a\nMode 644 -> 755\n\nDELETED   b\nBinary file · 2 to 0 bytes\n"
                "ADDED   c.dat\nLarge file · preview omitted\n")
        rendered = "".join(line for line, _ in diff_rows(text))
        for phrase in ("Mode 644 -> 755", "Binary file", "Large file", "c.dat"):
            self.assertIn(phrase, rendered)
        self.assertIn("undocore diff", list(diff_rows("x\n"*1400))[-1][0])
        self.assertIn("Baseline", next(diff_rows("Baseline · 1 file"))[0])
