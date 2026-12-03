import os

from app.parsers.factory import get_parser


class Member:
    def __init__(self, name, path):
        self.name = name
        self.path = path
        self.size = max(1, os.path.getsize(path))


class ChainParser:
    def __init__(self, members):
        self.members = [Member(name, path) for name, path in members]
        self.size = sum(m.size for m in self.members) or 1
        self.done = 0
        self.current = None
        self.skipped = []

    def rows(self):
        for member in self.members:
            try:
                parser = get_parser(member.path)
            except ValueError as e:
                self.skipped.append({"name": member.name, "reason": str(e)})
                self.done += member.size
                continue
            self.current = parser
            try:
                for row in parser.rows():
                    if "source_file" not in row:
                        row = {**row, "source_file": member.name}
                    yield row
            except Exception as e:
                self.skipped.append({"name": member.name, "reason": str(e)[:200]})
            self.current = None
            self.done += member.size

    @property
    def progress(self):
        part = self.current.progress * self.current.size if self.current else 0
        return min(1.0, (self.done + part) / self.size)
