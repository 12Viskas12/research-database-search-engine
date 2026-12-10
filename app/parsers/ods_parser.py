import zipfile
import xml.etree.ElementTree as ET
from app.parsers.base import BaseParser
from app.parsers.utils import check_zip_container

NS = {
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
}
T = "{%s}" % NS["table"]
X = "{%s}" % NS["text"]
MAX_REPEAT = 256
MAX_COL_REPEAT = 64
MAX_COLS = 256


def cell_value(cell):
    parts = ["".join(p.itertext()) for p in cell.findall(f"{X}p")]
    return "\n".join(parts).strip()


def row_values(row):
    values = []
    for cell in row:
        if cell.tag not in (f"{T}table-cell", f"{T}covered-table-cell"):
            continue
        if len(values) >= MAX_COLS:
            break
        try:
            repeat = int(cell.get(f"{T}number-columns-repeated", "1"))
        except ValueError:
            repeat = 1
        repeat = max(1, min(repeat, MAX_COL_REPEAT))
        value = cell_value(cell)
        count = min(repeat if value else 1, MAX_COLS - len(values))
        values.extend([value] * count)
    while values and not values[-1]:
        values.pop()
    return values


class OdsParser(BaseParser):
    def parse(self):
        check_zip_container(self.path)
        with zipfile.ZipFile(self.path) as z:
            with z.open("content.xml") as f:
                header = None
                for _, elem in ET.iterparse(f, events=("end",)):
                    if elem.tag == f"{T}table":
                        header = None
                        elem.clear()
                    elif elem.tag == f"{T}table-row":
                        values = row_values(elem)
                        if any(values):
                            if header is None:
                                header = [h or f"col{i + 1}" for i, h in enumerate(values)]
                            else:
                                try:
                                    raw_rep = int(elem.get(f"{T}number-rows-repeated", "1"))
                                except ValueError:
                                    raw_rep = 1
                                repeat = max(1, min(raw_rep, MAX_REPEAT))
                                record = {
                                    (header[i] if i < len(header) else f"col{i + 1}"): v
                                    for i, v in enumerate(values)
                                }
                                for _ in range(repeat):
                                    yield dict(record)
                        elem.clear()