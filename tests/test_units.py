"""Format, MRZ, hisobot, jurnal va jadval ma’lumotlari."""
from datetime import date
from decimal import Decimal

import pytest

from bot import reports
from bot.check import describe
from bot.formats import (
    InputError, format_money, normalize_name, normalize_passport_no, normalize_phone,
    parse_cell_date, parse_cell_money, parse_money,
)
from bot.logsafe import redact
from bot.mrz import check_digit, parse_mrz
from bot.sheets import CustomerRecord, SchemaError, SheetsRepository, parse_settings
from bot.telegram_app import split_text

from .fakes import TODAY, FakeBackend

# ICAO 9303 standartidagi to‘qima namuna.
ICAO = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
        "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]


@pytest.mark.parametrize("text, expected", [
    ("500", "500"), ("1 200", "1200"), ("1,200", "1200"), ("1.200.000", "1200000"),
    ("1200,50", "1200.50"), ("1 200.50", "1200.50"), ("$1200", "1200"), ("1200 USD", "1200"),
    ("0", "0"),
])
def test_money_accepted(text, expected):
    assert parse_money(text, "USD") == Decimal(expected)


@pytest.mark.parametrize("text", ["", "-5", "abc", "12 00", "1,20,0", "500 so'm", "1e5", "5000000000000"])
def test_money_rejected(text):
    with pytest.raises(InputError):
        parse_money(text, "USD")


def test_money_other_currency_and_format():
    assert parse_money("15 000 000 so‘m", "so'm") == 15000000
    assert format_money(Decimal("1200.5"), "USD") == "1 200.50 USD"
    assert format_money(Decimal("-100"), "USD") == "−100 USD"
    assert parse_cell_money("") is None and parse_cell_money("taxminan") is None
    assert parse_cell_money("-100") == -100


def test_phone_name_passport():
    for raw in ("+998 90 123-45-67", "998901234567", "90 123 45 67"):
        assert normalize_phone(raw) == "+998901234567"
    assert normalize_phone("79001234567", from_contact=True) == "+79001234567"
    for raw in ("12345", "+99890123", "abc", "123456789012"):
        with pytest.raises(InputError):
            normalize_phone(raw)
    assert normalize_name("  o‘ktam  ") == "O'KTAM"
    for raw in ("=HYPERLINK(1)", "123", ""):
        with pytest.raises(InputError):
            normalize_name(raw)
    assert normalize_passport_no("АА 1234567") == "AA1234567"  # kirill harflari


def test_cell_dates():
    assert parse_cell_date(46492) == date(2027, 4, 15)
    assert parse_cell_date("15.04.2027") == parse_cell_date("2027-04-15") == date(2027, 4, 15)
    assert parse_cell_date("aprel") is None


def test_mrz_specimen():
    assert check_digit("L898902C3") == 6
    result = parse_mrz(ICAO, TODAY)
    assert (result.last_name, result.first_name) == ("ERIKSSON", "ANNA")
    assert (result.passport_no, result.birth_date) == ("L898902C3", date(1974, 8, 12))


def uzbek_line(number="AA1234567", born="900812", expiry="330101"):
    return (f"{number}{check_digit(number)}UZB{born}{check_digit(born)}M"
            f"{expiry}{check_digit(expiry)}<<<<<<<<<<<<<<00")


def test_mrz_uzbek_ocr_confusions_are_checked():
    good = uzbek_line()
    noisy = good.replace("UZB", "U2B").replace("900812", "9OO812", 1)
    result = parse_mrz([noisy], TODAY)
    assert result.passport_no == "AA1234567" and result.birth_date == date(1990, 8, 12)
    assert not result.complete  # ism qatori yo‘q


@pytest.mark.parametrize("position", [4, 15, 23])
def test_mrz_wrong_digit_is_never_accepted(position):
    line = uzbek_line()
    wrong = str((int(line[position]) + 1) % 10)
    broken = line[:position] + wrong + line[position + 1:]
    assert not parse_mrz([broken], TODAY).verified


@pytest.mark.parametrize("given", ["ALISHER<BAKHODIR<UGLI", "ALISHER<BAKHODIROVICH"])
def test_patronymic_is_not_taken(given):
    result = parse_mrz([f"P<UZBKARIMOV<<{given}".ljust(44, "<")], TODAY)
    assert (result.last_name, result.first_name) == ("KARIMOV", "ALISHER")


def test_mrz_names_noise_and_truncation():
    noisy = parse_mrz(["P<UZBKARIMOV<<ALISHER<<<<<<KKK<<<<<<<<<"], TODAY)
    assert (noisy.last_name, noisy.first_name) == ("KARIMOV", "ALISHER")
    cut = parse_mrz(["P<UZBKARIMOV<<ALISH"], TODAY)
    assert cut.last_name == "KARIMOV" and cut.first_name is None
    unclear = parse_mrz(["P<UZBKARIMOVALISHER<<<<<"], TODAY)
    assert unclear.first_name is None


def test_settings_fail_safe():
    settings = parse_settings([
        {"key": "Komissiya qoidasi", "value": "qandaydir"},
        {"key": "Kirish rejimi", "value": "yopik"},
    ])
    assert settings.commission_rule == "admin" and settings.access_mode == "yopiq"
    assert len(settings.warnings) == 2
    assert parse_settings([{"key": "Komissiya qoidasi", "value": "foiz"}]).commission_rule == "admin"


def test_flight_tab_details_and_form_options():
    backend = FakeBackend()
    title = backend.add_flight()
    repo = SheetsRepository(backend)
    (flight,) = repo.flights()
    assert (flight.id, flight.route, flight.airline) == ("111", "Toshkent - Madina", "Sinov Air")
    assert flight.date == date(2027, 4, 15) and flight.has_departure and not flight.full
    tab = repo.workbook().tabs[0]
    assert (tab.info.title, tab.header_row, tab.last_row) == (title, 6, 11)
    assert tab.free_row() == 7
    assert tab.automatic_columns() == {"no", "remaining", "flight_date"}
    options = repo.options("111")
    assert options.departures == ("Toshkent", "Namangan") and options.commissions[-1] == 100


def test_flight_date_may_be_a_real_date_cell_or_have_a_weekday():
    for value in (46492, "15.04.2027", "15.04.2027 (Payshanba)"):
        backend = FakeBackend()
        backend.add_flight(when=value)
        assert SheetsRepository(backend).flights()[0].date == date(2027, 4, 15), value


def test_array_formula_only_in_header_still_counts_as_automatic():
    from .fakes import HEADER, Formula

    backend = FakeBackend()
    title = backend.add_flight(automatic=())
    position = HEADER.index("Qancha qoldi")
    backend.sheets[title][5][position] = Formula(lambda sheet, row: "Qancha qoldi")
    tab = SheetsRepository(backend).workbook().tabs[0]
    assert tab.automatic_columns() == {"remaining"} and tab.last_row == 206


def test_source_lists_skip_placeholders_and_notes():
    backend = FakeBackend()
    backend.add_flight()
    assert SheetsRepository(backend).sources() == {
        "Agent": ["Agent Bir"],
        "Target": ["Target - Instagram"],
        "Boshqa": ["Tavsiya (mijoz orqali)"],
    }


def test_extra_source_types_get_only_matching_names():
    backend = FakeBackend()
    backend.add_flight()
    backend.dropdown_lists["Manba turi"] = ["Instagram", "Tavsiya", "Telegram"]
    assert SheetsRepository(backend).sources() == {
        "Instagram": ["Target - Instagram"],
        "Tavsiya": ["Tavsiya (mijoz orqali)"],
        "Telegram": [],
    }


def test_duplicate_header_is_an_error():
    backend = FakeBackend()
    title = backend.add_flight()
    backend.sheets[title][5].append("Ism")
    repo = SheetsRepository(backend)
    with pytest.raises(SchemaError):
        repo.customers()
    assert repo.flights() == []
    assert any("takrorlangan" in problem for problem in repo.check_structure())


def test_notes_point_at_tab_with_customers_but_no_date():
    backend = FakeBackend()
    title = backend.add_flight(when="", title="3.12.2026")
    backend.put(title, 7, Ism="A")
    repo = SheetsRepository(backend)
    notes = repo.notes(TODAY)
    assert any("«3.12.2026»" in note for note in notes)
    assert any("Ochiq reys yo‘q" in note for note in notes)
    assert repo.check_structure() == []


def test_check_output_has_no_personal_data():
    backend = FakeBackend()
    title = backend.add_flight()
    backend.put(title, 7, **{"Ism": "MAXFIY", "Pasport seriya raqami": "AA7777777",
                             "Telefon raqami": "+998905554433"})
    output = "\n".join(describe(SheetsRepository(backend), TODAY))
    assert "mijozlar 1" in output
    for secret in ("MAXFIY", "AA7777777", "905554433"):
        assert secret not in output


def test_formula_in_an_input_column_is_reported_and_never_overwritten():
    from .fakes import HEADER, Formula

    backend = FakeBackend()
    title = backend.add_flight()
    backend.sheets[title][6][HEADER.index("Chiqish shahri")] = Formula(lambda sheet, row: "")
    repo = SheetsRepository(backend)
    assert any("bot yozolmaydi: Chiqish shahri" in line for line in describe(repo, TODAY))
    record = CustomerRecord(
        "A", "B", date(1990, 1, 1), "AA1234567", "+998901234567", Decimal(100), Decimal(0),
        None, "Agent", "Agent Bir", "111", date(2027, 4, 15), "Toshkent",
    )
    with pytest.raises(SchemaError):
        repo.write_customer(record, TODAY)
    assert backend.writes == 0


def _table_with_customers():
    backend = FakeBackend()
    title = backend.add_flight(automatic=())
    for row, name, paid, left, fee in ((7, "A", 500, 700, 50), (8, "B", "1 300", -100, "")):
        backend.put(title, row, **{
            "Ism": name, "Qilgan to'lovi": paid, "Qancha qoldi": left, "Komissiya ($)": fee,
            "Manba turi": "Agent", "Manba nomi (agent / target)": "Agent Bir",
        })
    # Sanasi tepada yozilmagan varaqda qatordagi sana ishlatiladi.
    other = backend.add_flight("222", when="", automatic=())
    backend.put(other, 7, **{"Ism": "C", "Reys sanasi": "05.12.2026"})
    repo = SheetsRepository(backend)
    return repo.customers(), repo.flights()


def test_reports():
    table, flights = _table_with_customers()
    statistics = reports.statistics_text(table, flights, "USD")
    for piece in ("Jami mijozlar: 3", "15.04.2027 (Toshkent - Madina): 2 ta", "05.12.2026: 1 ta",
                  "To‘langan summa: 1 800 USD", "Qolgan summa: 700 USD",
                  "Ortiqcha to‘lov: 100 USD", "Agent Bir: 2 ta"):
        assert piece in statistics, piece
    commissions = reports.commissions_text(table, flights)
    assert "Jami: 50 $ (1 ta yozuv)" in commissions and "bo‘sh yozuvlar: 2" in commissions


def test_reports_skip_missing_data():
    backend = FakeBackend()
    title = backend.add_flight(automatic=())
    backend.put(title, 7, Ism="A")
    repo = SheetsRepository(backend)
    statistics = reports.statistics_text(repo.customers(), [], "USD")
    assert "To‘langan" not in statistics and "Qolgan" not in statistics and "Manba" not in statistics
    assert "komissiya ma’lumoti yo‘q" in reports.commissions_text(repo.customers(), [])


def test_logs_are_redacted():
    secret = ("token 123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw passport AA1234567 "
              "tel +998901234567 born 12.08.1990 " + ICAO[0] + " " + ICAO[1])
    cleaned = redact(secret)
    for leaked in ("AAHdqTcv", "AA1234567", "998901234567", "12.08.1990", "ERIKSSON", "L898902C3"):
        assert leaked not in cleaned, leaked


def test_long_messages_are_split():
    parts = split_text("\n".join(["x" * 100] * 100), limit=1000)
    assert all(len(part) <= 1000 for part in parts)
    assert sum(part.count("x") for part in parts) == 10000
