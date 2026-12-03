from __future__ import annotations

from html.parser import HTMLParser

# Ported from EventCPH automation/src/eventcph_nightly/scraping.py (_PageParser).


class PageParser(HTMLParser):
    """Visible text, anchors and meta tags; script/style/noscript content is ignored."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[str] = []
        self.meta: dict[str, str] = {}
        self.text: list[str] = []
        self.pre_heading_text: list[str] = []
        self.title_parts: list[str] = []
        self._seen_heading = False
        self._in_title = False
        self._ignored: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript"}:
            self._ignored.append(tag)
            return
        if self._ignored:
            return
        values = {key.lower(): value or "" for key, value in attrs}
        if tag == "a" and values.get("href"):
            self.anchors.append(values["href"])
        if tag == "meta":
            key = values.get("property") or values.get("name")
            if key and values.get("content"):
                self.meta[key.casefold()] = values["content"].strip()
        if tag == "title":
            self._in_title = True
        if tag in {"h1", "h2"}:
            self._seen_heading = True

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._ignored:
            if tag == self._ignored[-1]:
                self._ignored.pop()
            return
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._ignored:
            return
        value = " ".join(data.split())
        if value:
            self.text.append(value)
            if not self._seen_heading:
                self.pre_heading_text.append(value)
            if self._in_title:
                self.title_parts.append(value)


def parse_page(html: str) -> PageParser:
    parser = PageParser()
    parser.feed(html)
    return parser
