"""HTML helpers shared by the site parsers."""
import re

from bs4 import BeautifulSoup, Tag


def soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def text(node: Tag | None) -> str | None:
    return " ".join(node.get_text(" ").split()) if node else None


def html_to_text(html: str | Tag) -> str:
    """Readable plain text: list items become `- ` lines, blocks become paragraphs."""
    node = soup(html) if isinstance(html, str) else html
    for li in node.find_all("li"):
        li.insert(0, "\n- ")
    for br in node.find_all("br"):
        br.replace_with("\n")
    for block in node.find_all(["p", "div", "ul", "ol", "h1", "h2", "h3", "h4"]):
        block.insert_before("\n")
    lines = [" ".join(line.split()) for line in node.get_text().splitlines()]
    out = re.sub(r"\n- *\n+", "\n- ", "\n".join(lines))  # <li><p>…</p></li> leaves the dash on its own line
    return re.sub(r"\n{3,}", "\n\n", out).strip()
