from collections import Counter
from lxml import etree
from app.parsers.base import BaseParser

MAX_XML_DEPTH = 32
MAX_XML_FIELDS = 200
MAX_FLAT_XML_BYTES = 50 * 1024 * 1024


def strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def flatten_xml(elem, prefix: str = "", depth: int = 0, out: dict | None = None) -> dict:
    if out is None:
        out = {}
    if depth > MAX_XML_DEPTH or len(out) >= MAX_XML_FIELDS:
        return out
    for k, v in elem.attrib.items():
        if len(out) >= MAX_XML_FIELDS:
            break
        attr_name = f"{prefix}.@{strip_ns(k)}" if prefix else f"@{strip_ns(k)}"
        out[attr_name] = v

    children = [c for c in elem if isinstance(c.tag, str)]
    if not children:
        text = (elem.text or "").strip()
        if (text or not out) and len(out) < MAX_XML_FIELDS:
            out[prefix or strip_ns(elem.tag)] = text
        return out

    for child in children:
        if len(out) >= MAX_XML_FIELDS:
            break
        tag = strip_ns(child.tag)
        next_prefix = f"{prefix}.{tag}" if prefix else tag
        flatten_xml(child, next_prefix, depth + 1, out)
    return out


class XmlParser(BaseParser):
    def _detect_record_tag(self) -> str | None:
        """Сканирует начало XML и находит повторяющийся тег строки/записи."""
        counts = Counter()
        depth_map = {}
        context = etree.iterparse(
            self.path,
            events=("start", "end"),
            recover=True,
            resolve_entities=False,
            no_network=True,
            load_dtd=False,
            huge_tree=False,
        )
        scanned = 0
        depth = 0
        for event, elem in context:
            if not isinstance(elem.tag, str):
                continue
            if event == "start":
                depth += 1
                if depth > MAX_XML_DEPTH * 2:
                    raise ValueError("XML nesting exceeds maximum allowed depth")
                if depth >= 2:
                    counts[elem.tag] += 1
                    depth_map[elem.tag] = depth
            else:
                depth -= 1
                elem.clear()
                scanned += 1
                if scanned >= 2000:
                    break
        del context

        # Берем самый частый тег на глубине >= 2
        candidates = [(tag, cnt) for tag, cnt in counts.items() if cnt >= 2]
        if not candidates:
            return None
        candidates.sort(key=lambda x: (-x[1], depth_map.get(x[0], 99)))
        return candidates[0][0]

    def parse(self):
        record_tag = self._detect_record_tag()
        if record_tag:
            context = etree.iterparse(
                self.path,
                events=("end",),
                tag=record_tag,
                recover=True,
                resolve_entities=False,
                no_network=True,
                load_dtd=False,
                huge_tree=False,
            )
            for _, elem in context:
                row = flatten_xml(elem)
                if any(v for v in row.values()):
                    yield row
                # Очищаем обработанный узел и ссылки на предыдущих соседей, чтобы RAM не росла
                elem.clear()
                while elem.getprevious() is not None:
                    del elem.getparent()[0]
            del context
        else:
            if self.size > MAX_FLAT_XML_BYTES:
                raise ValueError("Flat XML document is too large to load into memory")
            parser = etree.XMLParser(
                recover=True,
                resolve_entities=False,
                no_network=True,
                load_dtd=False,
                huge_tree=False,
            )
            tree = etree.parse(self.path, parser=parser)
            root = tree.getroot()
            if root is not None:
                yield flatten_xml(root)