"""`SheetBackend` ning gspread orqali amalga oshirilishi."""
from __future__ import annotations

import functools
import threading
from typing import Any

import gspread
import requests
from google.auth.exceptions import GoogleAuthError
from gspread.utils import ValueInputOption, absolute_range_name, rowcol_to_a1

from .sheets import SchemaError, SheetInfo, SheetsUnavailable

# Faqat jadvallar uchun ruxsat: Drive’ga kirish so‘ralmaydi.
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
TIMEOUT_SECONDS = 20


def _translate_errors(method):
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            with self._lock:
                return method(self, *args, **kwargs)
        except gspread.exceptions.WorksheetNotFound as error:
            raise SchemaError(f"«{error}» nomli varaq topilmadi.") from error
        except gspread.exceptions.SpreadsheetNotFound as error:
            raise SheetsUnavailable("Jadval topilmadi yoki unga ruxsat berilmagan.") from error
        except PermissionError as error:
            raise SheetsUnavailable("Jadvalga ruxsat berilmagan.") from error
        except (gspread.exceptions.GSpreadException, requests.RequestException,
                GoogleAuthError, OSError) as error:
            # Xato matnida so‘rov mazmuni bo‘lishi mumkin, shuning uchun faqat turi saqlanadi.
            code = getattr(getattr(error, "response", None), "status_code", None)
            detail = type(error).__name__ + (f" (HTTP {code})" if code else "")
            raise SheetsUnavailable(f"Google Sheets bilan aloqa xatosi: {detail}.") from error

    return wrapper


class GSpreadBackend:
    def __init__(self, spreadsheet_id: str, credentials: dict[str, Any]):
        self.client = gspread.service_account_from_dict(credentials, scopes=SCOPES)
        self.client.set_timeout(TIMEOUT_SECONDS)
        self._spreadsheet_id = spreadsheet_id
        self._spreadsheet: gspread.Spreadsheet | None = None
        # gspread sessiyasi bir vaqtda bir nechta oqimdan ishlatilmasin.
        self._lock = threading.RLock()

    @property
    def spreadsheet(self) -> gspread.Spreadsheet:
        if self._spreadsheet is None:
            self._spreadsheet = self.client.open_by_key(self._spreadsheet_id)
        return self._spreadsheet

    @_translate_errors
    def list_sheets(self) -> list[SheetInfo]:
        return [SheetInfo(str(sheet.id), sheet.title) for sheet in self.spreadsheet.worksheets()]

    @_translate_errors
    def read(self, titles: list[str], *, formulas: bool = False) -> list[list[list[Any]]]:
        if not titles:
            return []
        response = self.spreadsheet.values_batch_get(
            [absolute_range_name(title) for title in titles],
            params={
                "valueRenderOption": "FORMULA" if formulas else "UNFORMATTED_VALUE",
                "dateTimeRenderOption": "SERIAL_NUMBER",
            },
        )
        return [item.get("values", []) for item in response["valueRanges"]]

    @_translate_errors
    def write_cells(self, title: str, cells: list[tuple[int, int, Any]]) -> None:
        self.spreadsheet.values_batch_update({
            # RAW: «=...» bilan boshlangan matn formulaga aylanmaydi,
            # telefon raqamidagi «+» ham saqlanadi.
            "valueInputOption": ValueInputOption.raw.value,
            "data": [
                {"range": absolute_range_name(title, rowcol_to_a1(row, column + 1)),
                 "values": [[value]]}
                for row, column, value in cells
            ],
        })

    @_translate_errors
    def dropdowns(self, title: str, row: int) -> dict[int, list[str]]:
        response = self.spreadsheet.fetch_sheet_metadata(params={
            "ranges": absolute_range_name(title, f"{row}:{row}"),
            "includeGridData": "true",
            "fields": "sheets(data(rowData(values(dataValidation))))",
        })
        try:
            cells = response["sheets"][0]["data"][0]["rowData"][0]["values"]
        except (KeyError, IndexError):
            return {}
        result: dict[int, list[str]] = {}
        for column, cell in enumerate(cells):
            condition = cell.get("dataValidation", {}).get("condition", {})
            entered = [item.get("userEnteredValue", "") for item in condition.get("values", [])]
            if condition.get("type") == "ONE_OF_LIST":
                result[column] = [value for value in entered if value]
            elif condition.get("type") == "ONE_OF_RANGE" and entered:
                reference = entered[0].lstrip("=").replace("$", "")
                values = self.spreadsheet.values_batch_get([reference])["valueRanges"][0]
                result[column] = [
                    str(value) for line in values.get("values", []) for value in line if str(value)
                ]
        return result
