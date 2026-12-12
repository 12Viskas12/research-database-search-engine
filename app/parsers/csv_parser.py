import csv

from app.parsers.text import TextParser
from app.parsers.utils import detect_delimiter

csv.field_size_limit(10 * 1024 * 1024)


class CsvParser(TextParser):
    def dialect(self):
        sample = self.sample_text()
        try:
            return csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            delim = detect_delimiter(sample.splitlines())
            if delim:
                class DetectedDialect(csv.excel):
                    delimiter = delim
                return DetectedDialect
            return csv.excel

    def parse(self):
        dialect = self.dialect()
        with self.open_text() as stream:
            for row in csv.DictReader(stream, dialect=dialect):
                yield row
