import codecs
import csv
import json
from collections.abc import Iterable, Iterator
from datetime import date, datetime, time, timedelta
from itertools import chain, islice
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import openpyxl
import xlrd

from ..config import Settings
from .types import IngestionError, ParsedPage


def csv_format(path: Path) -> tuple[str, str]:
    with path.open("rb") as stream:
        sample = stream.read(65536)
    if sample.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encoding = "utf-16"
    else:
        encoding = "utf-8-sig"
        try:
            codecs.getincrementaldecoder(encoding)().decode(sample)
        except UnicodeDecodeError:
            encoding = "cp1252"
    decoded = codecs.getincrementaldecoder(encoding)().decode(sample)
    if not decoded.strip():
        raise IngestionError("MALFORMED_FILE")
    if any(ord(char) < 32 and char not in "\t\r\n" for char in decoded):
        raise IngestionError("TYPE_MISMATCH")

    # A bounded sample may end halfway through a record.
    sample_lines = decoded.splitlines()
    if len(sample) == 65536 and len(sample_lines) > 1:
        sample_lines.pop()
    try:
        delimiter = csv.Sniffer().sniff("\n".join(sample_lines[:30]), delimiters=",;\t|").delimiter
    except csv.Error:
        first_line = next(line for line in sample_lines if line.strip())
        delimiter = max(",;\t|", key=first_line.count)
    return encoding, delimiter


def csv_rows(path: Path, encoding: str, delimiter: str, limit: int) -> Iterator[tuple[int, list[str]]]:
    with path.open(encoding=encoding, newline="") as stream:
        remaining = limit

        def bounded_lines() -> Iterator[str]:
            nonlocal remaining
            while line := stream.readline(remaining + 1):
                remaining -= len(line)
                if remaining < 0:
                    raise IngestionError("SHEET_LIMIT")
                yield line

        reader = csv.reader(bounded_lines(), delimiter=delimiter, strict=True)
        while True:
            remaining = limit
            start = reader.line_num + 1
            try:
                row = next(reader)
            except StopIteration:
                return
            if any(any(ord(char) < 32 and char not in "\t\r\n" for char in cell) for cell in row):
                raise IngestionError("TYPE_MISMATCH")
            yield start, row


def xlsx_open(path: Path, settings: Settings) -> openpyxl.Workbook:
    with ZipFile(path) as archive:
        entries = archive.infolist()
        names = {entry.filename for entry in entries}
        if len(entries) > 2048 or sum(entry.file_size for entry in entries) > settings.xlsx_max_expanded_bytes:
            raise IngestionError("WORKBOOK_LIMIT")
        if not {"[Content_Types].xml", "xl/workbook.xml"} <= names:
            raise IngestionError("TYPE_MISMATCH")
        if len(names) != len(entries) or any(entry.flag_bits & 1 for entry in entries):
            raise IngestionError("MALFORMED_FILE")
    return openpyxl.load_workbook(path, read_only=True, data_only=False, keep_links=False)


def raw_cell(value: Any) -> str | int | bool | None:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (float, timedelta)):
        return str(value)
    # Array/data-table formulas have their own openpyxl cell representation.
    return str(getattr(value, "text", None) or f"[{type(value).__name__}]")


def sheet_page(
    number: int,
    name: str,
    rows: Iterable[tuple[int, Iterable[Any]]],
    settings: Settings,
    metadata: dict[str, Any],
) -> ParsedPage:
    def bounded_rows() -> Iterator[tuple[int, list[Any]]]:
        for index, values in rows:
            cells = [raw_cell(value) for value in values]
            while cells and (cells[-1] is None or cells[-1] == ""):
                cells.pop()
            if index > settings.spreadsheet_max_rows or len(cells) > settings.spreadsheet_max_columns:
                raise IngestionError("SHEET_LIMIT")
            if sum(len(str(cell)) for cell in cells if cell is not None) > settings.spreadsheet_max_chars:
                raise IngestionError("SHEET_LIMIT")
            if any(cell is not None and str(cell).strip() for cell in cells):
                yield index, cells

    iterator = bounded_rows()
    sample = list(islice(iterator, 12))
    header_number, header = next(
        ((index, cells) for index, cells in sample
         if len(cells) >= 2 and all(isinstance(v, str) and v.strip() and not v.startswith("=")
                                    and any(char.isalpha() for char in v) for v in cells)),
        (None, []),
    )
    records: list[dict[str, Any]] = []
    lines: list[str] = []
    count = 0
    max_columns = len(header)
    for index, cells in chain(sample, iterator):
        max_columns = max(max_columns, len(cells))
        line = " | ".join("" if cell is None else str(cell) for cell in cells)
        count += len(line) + len(json.dumps(cells, ensure_ascii=False)) + 40
        if count > settings.spreadsheet_max_chars:
            raise IngestionError("SHEET_LIMIT")
        records.append({"row_number": index, "cells": cells})
        lines.append(line)

    columns = [
        str(header[index]) if index < len(header) else f"Column {index + 1}"
        for index in range(max_columns)
    ]
    return ParsedPage(number, "spreadsheet", "\n".join(lines), metadata={
        **metadata, "sheet_name": name, "header_row": header_number,
        "columns": columns, "rows": records,
    })


def spreadsheet_pages(path: Path, extension: str, settings: Settings) -> Iterator[ParsedPage]:
    if extension == ".xlsx":
        workbook = xlsx_open(path, settings)
        try:
            for number, sheet in enumerate(workbook.worksheets, 1):
                try:
                    sheet.reset_dimensions()
                    yield sheet_page(number, sheet.title, enumerate(sheet.values, 1), settings,
                                     {"formula_policy": "formula_source"})
                except IngestionError as exc:
                    yield ParsedPage(number, "failed", metadata={"sheet_name": sheet.title}, error=exc.code)
                except Exception:
                    yield ParsedPage(number, "failed", metadata={"sheet_name": sheet.title}, error="PAGE_FAILED")
        finally:
            workbook.close()
    elif extension == ".xls":
        workbook = xlrd.open_workbook(path, on_demand=True)
        try:
            for index, name in enumerate(workbook.sheet_names()):
                try:
                    sheet = workbook.sheet_by_index(index)
                    def rows() -> Iterator[tuple[int, list[Any]]]:
                        for row in range(sheet.nrows):
                            yield row + 1, [
                                None if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK)
                                else bool(cell.value) if cell.ctype == xlrd.XL_CELL_BOOLEAN
                                else xlrd.xldate_as_datetime(cell.value, workbook.datemode)
                                if cell.ctype == xlrd.XL_CELL_DATE
                                else cell.value
                                for cell in sheet.row(row)
                            ]
                    yield sheet_page(index + 1, name, rows(), settings,
                                     {"formula_policy": "cached_values_only"})
                except IngestionError as exc:
                    yield ParsedPage(index + 1, "failed", metadata={"sheet_name": name}, error=exc.code)
                except Exception:
                    yield ParsedPage(index + 1, "failed", metadata={"sheet_name": name}, error="PAGE_FAILED")
                finally:
                    workbook.unload_sheet(index)
        finally:
            workbook.release_resources()
    else:
        encoding, delimiter = csv_format(path)
        try:
            rows = csv_rows(path, encoding, delimiter, settings.spreadsheet_max_chars)
            yield sheet_page(1, "CSV", rows, settings, {"encoding": encoding, "delimiter": delimiter})
        except IngestionError as exc:
            yield ParsedPage(1, "failed", error=exc.code)
        except (UnicodeError, csv.Error):
            yield ParsedPage(1, "failed", error="MALFORMED_FILE")
