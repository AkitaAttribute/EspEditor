"""Regression checks for unique HTML IDs in the browser interfaces.

The Flow Editor owns an intentionally large canvas #board.  A hardware
selector named #board would inherit both its CSS and its JS resize behavior.
"""
from collections import Counter
from html.parser import HTMLParser

from django.test import SimpleTestCase


class ElementIDs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []

    def handle_starttag(self, tag, attrs):
        identifier = dict(attrs).get("id")
        if identifier:
            self.elements.append((tag, identifier))


class TemplateLayoutTests(SimpleTestCase):
    def test_all_pages_use_unique_ids(self):
        for path in ("/", "/native/", "/micropython/"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                parser = ElementIDs()
                parser.feed(response.content.decode("utf-8"))
                count = Counter(identifier for _, identifier in parser.elements)
                duplicates = [identifier for identifier, number in count.items() if number > 1]
                self.assertEqual(duplicates, [])
                self.assertIn(("select", "board-profile"), parser.elements)

    def test_flow_canvas_not_hardware_selector(self):
        response = self.client.get("/")
        html = response.content.decode("utf-8")
        parser = ElementIDs()
        parser.feed(html)
        self.assertIn(("div", "board"), parser.elements)
        self.assertNotIn(("select", "board"), parser.elements)
        self.assertIn('ESPDevicePicker.create($("port"),$("board-profile"),', html)
        self.assertIn("resizeBoard()", html)
        self.assertIn("$('board').style.width", html)
        self.assertIn("board:$('board-profile').value", html)
