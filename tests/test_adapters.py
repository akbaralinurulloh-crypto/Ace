"""aiogram, gspread va sozlamalar bilan bog‘lanish (tarmoqsiz)."""
import asyncio
import threading
from datetime import datetime, timezone
from unittest.mock import AsyncMock, create_autospec

import gspread
import pytest
import requests
from aiogram import Bot
from aiogram.types import (
    CallbackQuery, Chat, Contact, Document, Message, PhotoSize, Sticker, Update, User,
)
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from bot.check import create_bot_sheets
from bot.config import ConfigError, load_config
from bot.gsheets import SCOPES, GSpreadBackend
from bot.service import BotService
from bot.sheets import SchemaError, SheetInfo, SheetNames, SheetsUnavailable
from bot.telegram_app import build_dispatcher, to_markup
from bot.ui import MAIN_MENU, PHONE_MENU, Button, Inline

PERSON = User(id=100, is_bot=False, first_name="T")
PRIVATE = Chat(id=100, type="private")


def message(chat=PRIVATE, **content):
    return Message(message_id=1, date=datetime.now(timezone.utc), chat=chat,
                   from_user=PERSON, **content)


def route(*updates):
    service = create_autospec(BotService, instance=True)
    service.callback.return_value = "javob"

    async def scenario():
        bot = Bot("123456:" + "A" * 35)
        bot.session.make_request = AsyncMock(return_value=True)
        dispatcher = build_dispatcher(service)
        for number, update in enumerate(updates, start=1):
            await dispatcher.feed_update(bot, Update(update_id=number, **update))
        calls = bot.session.make_request.call_args_list
        await bot.session.close()
        return calls

    calls = asyncio.run(scenario())
    return service, calls


def test_messages_reach_the_right_handler():
    photo = PhotoSize(file_id="p", file_unique_id="p", width=1000, height=700)
    image = Document(file_id="d", file_unique_id="d", mime_type="image/jpeg")
    pdf = Document(file_id="x", file_unique_id="x", mime_type="application/pdf")
    sticker = Sticker(file_id="s", file_unique_id="s", type="regular", width=1, height=1,
                      is_animated=False, is_video=False)
    service, _ = route(
        {"message": message(text="/start")},
        {"message": message(text=" ➕ Mijoz qo‘shish ")},
        {"message": message(contact=Contact(phone_number="998901112233", first_name="T"))},
        {"message": message(photo=[photo])},
        {"message": message(document=image)},
        {"message": message(document=pdf)},
        {"message": message(sticker=sticker)},
    )
    assert service.command.await_args.args[1] == "start"
    assert service.text.await_args.args[1] == "➕ Mijoz qo‘shish"
    assert service.contact.await_args.args[1] == "998901112233"
    assert service.photo.await_count == 2
    assert service.unsupported.await_count == 2


def test_group_messages_are_ignored():
    service, _ = route({"message": message(chat=Chat(id=-5, type="group"), text="salom")})
    assert service.text.await_count == 0


def test_callback_is_answered():
    query = CallbackQuery(id="1", from_user=PERSON, chat_instance="x", data="c:1:resume",
                          message=message(text="x"))
    service, calls = route({"callback_query": query})
    assert service.callback.await_args.args[1] == "c:1:resume"
    assert calls[-1].args[1].text == "javob"


def test_keyboards_are_valid_telegram_objects():
    assert len(to_markup(MAIN_MENU).keyboard) == 2
    assert to_markup(PHONE_MENU).keyboard[0][0].request_contact is True
    assert to_markup(Inline([[Button("a", "c:1:x")]])).inline_keyboard[0][0].callback_data == "c:1:x"
    assert to_markup(None) is None


# --- gspread ------------------------------------------------------------------

def test_real_gspread_client_uses_only_spreadsheet_scope():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    backend = GSpreadBackend("id", {
        "type": "service_account", "client_email": "bot@example.iam.gserviceaccount.com",
        "private_key": key, "token_uri": "https://oauth2.googleapis.com/token",
    })
    assert backend.client.http_client.timeout == 20
    assert SCOPES == ["https://www.googleapis.com/auth/spreadsheets"]


def stub_backend():
    backend = object.__new__(GSpreadBackend)
    backend._lock = threading.RLock()
    backend._spreadsheet = create_autospec(gspread.Spreadsheet, instance=True)
    return backend, backend._spreadsheet


def test_list_sheets_uses_stable_ids():
    backend, spreadsheet = stub_backend()
    sheet = create_autospec(gspread.Worksheet, instance=True)
    sheet.id, sheet.title = 42, "3.12.2026"
    spreadsheet.worksheets.return_value = [sheet]
    assert backend.list_sheets() == [SheetInfo("42", "3.12.2026")]


def test_values_and_formulas_are_read_in_one_batch_request():
    backend, spreadsheet = stub_backend()
    spreadsheet.values_batch_get.return_value = {"valueRanges": [{"values": [["№"]]}, {}]}
    assert backend.read(["3.12.2026", "Tab'li"]) == [[["№"]], []]
    ranges = spreadsheet.values_batch_get.call_args.args[0]
    assert ranges == ["'3.12.2026'", "'Tab''li'"]
    assert spreadsheet.values_batch_get.call_args.kwargs["params"]["valueRenderOption"] == "UNFORMATTED_VALUE"
    backend.read(["a", "b"], formulas=True)
    assert spreadsheet.values_batch_get.call_args.kwargs["params"]["valueRenderOption"] == "FORMULA"
    assert backend.read([]) == []


def test_cells_are_written_raw_into_exact_addresses():
    backend, spreadsheet = stub_backend()
    backend.write_cells("REYS 5", [(7, 1, "=1+1"), (7, 6, 1200)])
    body = spreadsheet.values_batch_update.call_args.args[0]
    assert body["valueInputOption"] == "RAW"  # matn formulaga aylanmaydi
    assert body["data"] == [
        {"range": "'REYS 5'!B7", "values": [["=1+1"]]},
        {"range": "'REYS 5'!G7", "values": [[1200]]},
    ]
    spreadsheet.add_worksheet.assert_not_called()


def test_dropdowns_from_inline_list_and_from_range():
    backend, spreadsheet = stub_backend()
    spreadsheet.fetch_sheet_metadata.return_value = {"sheets": [{"data": [{"rowData": [{"values": [
        {},
        {"dataValidation": {"condition": {"type": "ONE_OF_LIST", "values": [
            {"userEnteredValue": "Toshkent"}, {"userEnteredValue": "Namangan"}]}}},
        {"dataValidation": {"condition": {"type": "ONE_OF_RANGE", "values": [
            {"userEnteredValue": "=Sozlamalar!$E$2:$E$41"}]}}},
    ]}]}]}]}
    spreadsheet.values_batch_get.return_value = {"valueRanges": [{"values": [["A"], [], ["B"]]}]}
    assert backend.dropdowns("REYS 5", 7) == {1: ["Toshkent", "Namangan"], 2: ["A", "B"]}
    assert spreadsheet.values_batch_get.call_args.args[0] == ["Sozlamalar!E2:E41"]
    spreadsheet.fetch_sheet_metadata.return_value = {"sheets": [{}]}
    assert backend.dropdowns("REYS 5", 7) == {}


@pytest.mark.parametrize("raised, expected", [
    (requests.ConnectionError("ma'lumot AA1234567"), SheetsUnavailable),
    (PermissionError(), SheetsUnavailable),
    (gspread.exceptions.SpreadsheetNotFound(), SheetsUnavailable),
    (gspread.exceptions.WorksheetNotFound("Mijozlar"), SchemaError),
])
def test_gspread_errors_are_translated_without_request_details(raised, expected):
    backend, spreadsheet = stub_backend()
    spreadsheet.values_batch_get.side_effect = raised
    with pytest.raises(expected) as error:
        backend.read(["Mijozlar"])
    assert "AA1234567" not in str(error.value)


# --- bot varaqlari va sozlamalar ----------------------------------------------

def test_bot_sheets_are_added_without_touching_existing_ones():
    names = SheetNames()
    theirs = create_autospec(gspread.Worksheet, instance=True)
    theirs.title = names.lists  # buyurtmachining «Sozlamalar» varag‘i
    existing = create_autospec(gspread.Worksheet, instance=True)
    existing.title = names.users
    created = []

    def add_worksheet(title, rows, cols):
        created.append(title)
        return create_autospec(gspread.Worksheet, instance=True)

    backend, spreadsheet = stub_backend()
    spreadsheet.worksheets.return_value = [theirs, existing]
    spreadsheet.add_worksheet.side_effect = add_worksheet
    create_bot_sheets(backend, names)
    assert created == [names.settings]
    theirs.update.assert_not_called()
    existing.update.assert_not_called()


def test_key_text_is_accepted_in_either_variable_and_never_echoed():
    base = {"BOT_TOKEN": "t", "SPREADSHEET_ID": "x"}
    for name in ("GOOGLE_CREDENTIALS_JSON", "GOOGLE_CREDENTIALS_FILE"):
        assert load_config({**base, name: ' {"type": "x"} '}).credentials == {"type": "x"}
    for value in ('{"private_key": "MAXFIY', "MAXFIY" * 200, '"private_key": "MAXFIY"'):
        for name in ("GOOGLE_CREDENTIALS_JSON", "GOOGLE_CREDENTIALS_FILE"):
            with pytest.raises(ConfigError) as error:
                load_config({**base, name: value})
            assert "MAXFIY" not in str(error.value)
            assert error.value.__cause__ is None and error.value.__suppress_context__


def test_config(tmp_path):
    key = tmp_path / "key.json"
    key.write_text("{}", encoding="utf-8")
    env = {"BOT_TOKEN": "t", "ADMIN_IDS": "1, 2", "GOOGLE_CREDENTIALS_FILE": str(key),
           "SPREADSHEET_ID": "https://docs.google.com/spreadsheets/d/ABC123/edit#gid=0"}
    config = load_config(env)
    assert config.spreadsheet_id == "ABC123" and config.admin_ids == {1, 2}
    for broken in ({**env, "BOT_TOKEN": ""}, {**env, "ADMIN_IDS": "@admin"},
                   {**env, "GOOGLE_CREDENTIALS_FILE": str(tmp_path / "yoq.json")}):
        with pytest.raises(ConfigError):
            load_config(broken)
