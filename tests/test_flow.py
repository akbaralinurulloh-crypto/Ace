"""Butun suhbat oqimi va texnik topshiriqdagi xato holatlari."""
import asyncio

from bot.context import User
from bot.mrz import MrzResult
from bot.ocr import PassportRead
from bot.sheets import SheetsRepository

from .fakes import ADMIN, CLIENT, HEADER, HEADER_ROW, FakeBackend, World, good_passport

SUCCESS = "Ma’lumotlaringiz ro‘yxatga olindi"
OTHER = User(101, 101)


def run(coroutine):
    asyncio.run(coroutine)


async def register(world, user=CLIENT, passport=None, **kwargs):
    if passport:
        world.reader.results = [good_passport(passport_no=passport)]
    await world.to_summary(user, **kwargs)
    await world.press(user, "Tasdiqlash")


def test_full_registration_writes_only_after_confirmation():
    async def scenario():
        world = World()
        header_before = [list(row) for row in world.backend.sheets["REYS 111"][:HEADER_ROW]]
        await world.text(CLIENT, "🗂 Reyslar")
        label = world.messenger.sent[-1][2].rows[0][0].text
        assert label == "✈️ Toshkent - Madina → 15-aprel · Sinov Air"  # joy soni taxmin qilinmaydi
        await world.press(CLIENT, "Madina")
        assert world.said(CLIENT, "Pasport rasmini yuboring")
        await world.photo()
        assert world.said(CLIENT, "AA1234567")
        await world.press(CLIENT, "To‘g‘ri")
        await world.service.contact(CLIENT, "998901112233")
        assert world.said(CLIENT, "USD")
        await world.text(CLIENT, "500")
        await world.press(CLIENT, "Agent")
        await world.press(CLIENT, "Agent Bir")
        await world.press(CLIENT, "Namangan")
        assert world.step() == "waiting_admin"  # narx va komissiyani bot o‘zi qo‘ymaydi
        assert world.said(CLIENT, "summani administrator belgilaydi")
        await world.admin_price()
        await world.admin_commission()
        assert world.step() == "confirm"
        summary = world.texts(CLIENT)[-1]
        for piece in ("SINOV", "TESTOV", "12.08.1990", "AA1234567", "+998901112233",
                      "1 200 USD", "500 USD", "700 USD", "50 $", "Agent Bir", "15.04.2027",
                      "Chiqish shahri: Namangan"):
            assert piece in summary, piece
        assert world.backend.writes == 0

        app_id = world.store.current(CLIENT.id).id
        await world.press(CLIENT, "Tasdiqlash")
        assert world.backend.rows() == [{
            "№": 1, "Ism": "SINOV", "Familiya": "TESTOV", "Tug'ilgan sana": "12.08.1990",
            "Pasport seriya raqami": "AA1234567", "Telefon raqami": "+998901112233",
            "To'lashi kerak summa": 1200, "Qilgan to'lovi": 500, "Qancha qoldi": 700,
            "Komissiya ($)": 50, "Manba turi": "Agent", "Manba nomi (agent / target)": "Agent Bir",
            "Reys sanasi": "15.04.2027 (Shanba)", "Yo'nalish": "Toshkent - Madina",
            "Avia kompaniya": "Sinov Air", "Chiqish shahri": "Namangan",
            "To'lov holati": "To'liq to'langan",
        }]
        # formulali ustunlarga umuman tegilmagan, sarlavha qismi o‘zgarmagan
        written = {name for _, _, name in world.backend.written_cells}
        assert written.isdisjoint({"№", "Qancha qoldi", "Reys sanasi", "Yo'nalish",
                                   "Avia kompaniya", "To'lov holati"})
        assert world.backend.sheets["REYS 111"][:HEADER_ROW] == header_before
        assert world.said(CLIENT, SUCCESS) and world.said(CLIENT, "Qoldiq: 700 USD")
        assert world.said(ADMIN, "Yangi mijoz yozildi: № 1") and world.said(ADMIN, "7-qator")
        stored = world.store.get(app_id)
        assert stored.step == "done" and stored.passport_no is None and stored.phone is None

    run(scenario())


def test_occupied_rows_are_never_overwritten():
    async def scenario():
        backend = FakeBackend()
        title = backend.add_flight(capacity=5)
        backend.put(title, 7, Ism="BOSHQA", Familiya="ODAM")
        backend.put(title, 8, **{"To'lashi kerak summa": 100})  # chala to‘ldirilgan
        backend.sheets[title][8].extend(["", "qo‘lda yozilgan izoh"])  # sarlavhasiz ustunda
        world = World(backend=backend)
        await register(world)
        assert {row for _, row, _ in backend.written_cells} == {10}
        assert world.said(CLIENT, SUCCESS)

    run(scenario())


def test_manual_number_cell_is_kept():
    async def scenario():
        backend = FakeBackend()
        automatic = ("Qancha qoldi", "Reys sanasi", "Yo'nalish", "Avia kompaniya", "To'lov holati")
        title = backend.add_flight(automatic=automatic)
        backend.put(title, 7, **{"№": 41})
        world = World(backend=backend)
        await register(world)
        assert backend.rows()[0]["№"] == 41 and world.said(ADMIN, "№ 41")

    run(scenario())


def test_sheet_without_formulas_gets_calculated_values_from_bot():
    async def scenario():
        backend = FakeBackend()
        title = backend.add_flight(automatic=())
        world = World(backend=backend)
        await register(world)
        (row,) = backend.rows(title)
        assert row["№"] == 1 and row["Qancha qoldi"] == 700 and row["Reys sanasi"] == "15.04.2027"

    run(scenario())


def test_columns_are_found_by_header_not_position():
    async def scenario():
        backend = FakeBackend()
        title = backend.add_flight(header=["Izoh", *reversed(HEADER)])
        world = World(backend=backend)
        await register(world)
        (row,) = backend.rows(title)
        assert row["Ism"] == "SINOV" and row["Qancha qoldi"] == 700 and row["Izoh"] == ""
        assert row["Chiqish shahri"] == "Toshkent" and row["№"] == 1

    run(scenario())


def test_cancel_writes_nothing():
    async def scenario():
        world = World()
        await world.to_summary()
        await world.press(CLIENT, "Bekor qilish")
        assert world.backend.writes == 0 and world.step() is None

    run(scenario())


def test_renamed_header_blocks_write_then_admin_retries():
    async def scenario():
        world = World()
        await world.to_summary()
        header = world.backend.sheets["REYS 111"][HEADER_ROW - 1]
        position = header.index("Qancha qoldi")
        header[position] = "Qoldi"
        await world.press(CLIENT, "Tasdiqlash")
        assert world.backend.writes == 0 and world.step() == "failed"
        assert not world.said(CLIENT, SUCCESS)
        assert world.said(ADMIN, "Qancha qoldi")
        header[position] = "Qancha qoldi"
        await world.press(ADMIN, "Qayta yozish")
        assert world.backend.writes == 1 and world.said(CLIENT, SUCCESS)

    run(scenario())


def test_broken_flight_tab_is_hidden_and_reported():
    async def scenario():
        world = World()
        title = world.backend.add_flight("222", "Namangan - Jidda")
        header = world.backend.sheets[title][HEADER_ROW - 1]
        header[header.index("Telefon raqami")] = "Tel"
        await world.text(CLIENT, "➕ Mijoz qo‘shish")
        labels = [row[0].text for row in world.messenger.sent[-1][2].rows[:-1]]
        assert len(labels) == 1 and "Madina" in labels[0]
        assert world.said(ADMIN, "Telefon raqami")

    run(scenario())


def test_outage_keeps_application_and_never_claims_success():
    async def scenario():
        world = World()
        await world.to_summary()
        world.backend.down = True
        await world.press(CLIENT, "Tasdiqlash")
        assert world.step() == "failed" and not world.said(CLIENT, SUCCESS)
        assert world.said(ADMIN, "jadvalga yozilmadi")
        assert world.store.current(CLIENT.id).passport_no == "AA1234567"
        world.backend.down = False
        await world.press(CLIENT, "Qayta urinish")
        assert world.backend.writes == 1 and world.said(CLIENT, SUCCESS)

    run(scenario())


def test_retry_after_lost_response_does_not_duplicate():
    async def scenario():
        world = World()
        await world.to_summary()
        world.backend.lose_response = True
        await world.press(CLIENT, "Tasdiqlash")
        assert world.step() == "failed" and not world.said(CLIENT, SUCCESS)
        await world.press(ADMIN, "Qayta yozish")
        assert world.backend.writes == 1 and len(world.backend.rows()) == 1
        assert world.said(CLIENT, SUCCESS)

    run(scenario())


def test_retry_finds_the_row_even_if_rows_were_moved():
    async def scenario():
        world = World()
        await world.to_summary()
        world.backend.lose_response = True
        await world.press(CLIENT, "Tasdiqlash")
        grid = world.backend.sheets["REYS 111"]
        grid[6], grid[9] = grid[9], grid[6]  # kimdir qatorlarni saraladi
        await world.press(ADMIN, "Qayta yozish")
        assert world.backend.writes == 1 and world.said(CLIENT, SUCCESS)

    run(scenario())


def test_failed_verification_is_not_success():
    async def scenario():
        world = World()
        await world.to_summary()
        world.backend.corrupt_column = "Familiya"
        await world.press(CLIENT, "Tasdiqlash")
        assert world.step() == "failed" and not world.said(CLIENT, SUCCESS)
        assert world.said(ADMIN, "tekshiruvdan o‘tmadi")

    run(scenario())


def test_wrong_remaining_formula_is_not_success():
    async def scenario():
        from .fakes import Formula

        world = World()
        title = "REYS 111"
        position = HEADER.index("Qancha qoldi")
        for cells in world.backend.sheets[title][HEADER_ROW:]:
            cells[position] = Formula(lambda sheet, row: 5)
        await register(world)
        assert world.step() == "failed" and not world.said(CLIENT, SUCCESS)

    run(scenario())


def test_duplicate_is_blocked_until_admin_allows_a_new_row():
    async def scenario():
        world = World()
        await register(world)
        first = dict(world.backend.rows()[0])

        await register(world, OTHER)
        assert world.backend.writes == 1 and world.step(OTHER) == "duplicate_review"
        assert world.said(OTHER, "allaqachon ro‘yxatdan o‘tgan") and not world.said(OTHER, SUCCESS)
        assert world.said(ADMIN, "Takroriy ariza")
        assert await world.press(OTHER, "Tasdiqlash") is not None  # eski tugma yozmaydi

        await world.press(ADMIN, "Baribir yangi qator")
        rows = world.backend.rows()
        assert len(rows) == 2 and rows[0] == first and rows[1]["№"] == 2

    run(scenario())


def test_forced_duplicate_with_lost_response_is_written_exactly_once():
    async def scenario():
        world = World()
        await register(world)
        await register(world, OTHER)
        world.backend.lose_response = True
        await world.press(ADMIN, "Baribir yangi qator")
        assert world.step(OTHER) == "failed"
        await world.press(ADMIN, "Qayta yozish")
        assert world.backend.writes == 2 and len(world.backend.rows()) == 2

    run(scenario())


def test_duplicate_on_other_flight_asks_and_moves_when_approved():
    async def scenario():
        backend = FakeBackend()
        backend.add_flight("111", "Toshkent - Madina", "15.04.2027")
        backend.add_flight("222", "Toshkent - Makka", "20.04.2027")
        world = World(backend=backend)
        await register(world, CLIENT, flight="Madina")
        assert len(backend.rows("REYS 111")) == 1

        await world.to_summary(OTHER, flight="Makka")
        app_id = world.store.current(OTHER.id).id
        await world.press(OTHER, "Tasdiqlash")
        assert world.step(OTHER) == "duplicate_review"
        assert len(backend.rows("REYS 111")) == 1 and len(backend.rows("REYS 222")) == 0
        assert world.said(ADMIN, "15.04.2027")
        assert world.said(ADMIN, "O‘sha sanada qolsinmi yoki 20.04.2027 sanasiga o‘tkazilsinmi?")
        assert world.said(OTHER, "15.04.2027")

        await world.press(ADMIN, "Ha, bu sanaga o‘tkazilsin")
        assert len(backend.rows("REYS 111")) == 0
        assert len(backend.rows("REYS 222")) == 1
        assert world.store.get(app_id).step == "done"
        assert world.said(OTHER, SUCCESS) and world.said(OTHER, "o‘tkazildi")
        assert world.said(ADMIN, "o‘tkazildi")

    run(scenario())


def test_duplicate_on_other_flight_keeps_old_when_declined():
    async def scenario():
        backend = FakeBackend()
        backend.add_flight("111", "Toshkent - Madina", "15.04.2027")
        backend.add_flight("222", "Toshkent - Makka", "20.04.2027")
        world = World(backend=backend)
        await register(world, CLIENT, flight="Madina")

        await world.to_summary(OTHER, flight="Makka")
        app_id = world.store.current(OTHER.id).id
        await world.press(OTHER, "Tasdiqlash")
        assert world.step(OTHER) == "duplicate_review"

        await world.press(ADMIN, "Yo‘q, o‘z sanasida qolsin")
        assert len(backend.rows("REYS 111")) == 1 and len(backend.rows("REYS 222")) == 0
        assert world.store.get(app_id).step == "cancelled"
        assert world.said(ADMIN, "o‘z sanasida (15.04.2027) qoldirildi")
        assert world.said(OTHER, "o‘z sanasida (15.04.2027) qoldirildi")

    run(scenario())


def test_move_with_lost_response_retries_cleanly_without_duplicating():
    async def scenario():
        backend = FakeBackend()
        backend.add_flight("111", "Toshkent - Madina", "15.04.2027")
        backend.add_flight("222", "Toshkent - Makka", "20.04.2027")
        world = World(backend=backend)
        await register(world, CLIENT, flight="Madina")
        await register(world, OTHER, flight="Makka")

        world.backend.lose_response = True
        await world.press(ADMIN, "Ha, bu sanaga o‘tkazilsin")
        assert world.step(OTHER) == "failed"
        await world.press(ADMIN, "Qayta yozish")
        assert len(backend.rows("REYS 111")) == 0
        assert len(backend.rows("REYS 222")) == 1

    run(scenario())


def test_same_phone_other_passport_is_written_with_warning():
    async def scenario():
        world = World()
        await register(world)
        await register(world, OTHER, passport="AB7654321")
        assert world.backend.writes == 2
        assert world.said(OTHER, "Shu telefon raqami")
        assert world.said(ADMIN, "Shu telefon va reys")

    run(scenario())


def test_phone_already_in_sheet_without_country_code_is_recognised():
    async def scenario():
        world = World()
        world.backend.put("REYS 111", 7, **{"Ism": "ESKI", "Telefon raqami": 901112233})
        await register(world)
        assert world.said(CLIENT, "Shu telefon raqami")

    run(scenario())


def test_overpayment_is_confirmed_after_admin_sets_price():
    async def scenario():
        world = World()
        await world.to_source_done(paid="1300")
        await world.admin_price("1200")
        assert world.step() == "waiting_admin"  # komissiya ham kerak
        await world.press(ADMIN, "Bo‘sh qoldirish")
        assert world.step() == "overpay" and world.said(CLIENT, "Ortiqcha: 100 USD")
        await world.press(CLIENT, "Ha, to‘g‘ri")
        assert world.step() == "confirm" and world.said(CLIENT, "Qancha qoldi: −100 USD")
        await world.press(CLIENT, "Tasdiqlash")
        (row,) = world.backend.rows()
        assert row["Qancha qoldi"] == -100 and row["Qilgan to'lovi"] == 1300
        assert row["Komissiya ($)"] == ""

    run(scenario())


def test_overpayment_amount_can_be_corrected():
    async def scenario():
        world = World()
        await world.to_source_done(paid="1500")
        await world.admin_price("1200")
        await world.admin_commission()
        await world.press(CLIENT, "Summani o‘zgartirish")
        await world.text(CLIENT, "1200")
        assert world.step() == "confirm" and world.said(CLIENT, "Qancha qoldi: 0 USD")
        await world.press(CLIENT, "Tasdiqlash")
        assert world.said(CLIENT, SUCCESS)

    run(scenario())


def test_commission_comes_only_from_sheet_dropdown():
    async def scenario():
        world = World()
        await world.to_source_done()
        await world.admin_price()
        await world.press(ADMIN, "Komissiyani kiritish")
        labels = [b.text for row in world.messenger.sent[-1][2].rows for b in row]
        assert labels[0] == "10 $" and "100 $" in labels
        app = world.store.current(CLIENT.id)
        assert await world.service.callback(ADMIN, f"a:{app.id}:comm_pick:55") == "Bu tugma eskirgan."
        assert world.step() == "waiting_admin"

    run(scenario())


def test_commission_is_typed_when_sheet_has_no_dropdown():
    async def scenario():
        world = World()
        del world.backend.dropdown_lists["Komissiya ($)"]
        await world.to_source_done()
        await world.admin_price()
        await world.press(ADMIN, "Komissiyani kiritish")
        await world.text(ADMIN, "55")
        assert world.step() == "confirm" and world.said(CLIENT, "55 $")

    run(scenario())


def test_departure_is_skipped_when_tab_has_no_such_column():
    async def scenario():
        backend = FakeBackend()
        title = backend.add_flight(header=[name for name in HEADER if name != "Chiqish shahri"])
        world = World(backend=backend)
        await register(world)
        assert backend.rows(title) and not world.said(CLIENT, "Chiqish shahri")

    run(scenario())


def test_invalid_values_are_asked_again():
    async def scenario():
        world = World()
        await world.text(CLIENT, "➕ Mijoz qo‘shish")
        await world.press(CLIENT, "Madina")
        await world.photo()
        await world.press(CLIENT, "To‘g‘ri")
        await world.text(CLIENT, "salom")
        assert world.step() == "input:phone" and world.said(CLIENT, "+998901234567")
        await world.text(CLIENT, "90 111 22 33")
        for bad in ("-5", "ming", "500 so'm"):
            await world.text(CLIENT, bad)
            assert world.step() == "input:paid", bad
        assert world.said(CLIENT, "manfiy")
        await world.text(CLIENT, "0")
        assert world.step() == "source_type"

    run(scenario())


def test_unreadable_photo_asks_again_and_offers_manual_entry():
    async def scenario():
        world = World()
        world.reader.results = [PassportRead(MrzResult(), "blurry"), PassportRead(MrzResult(), "dark")]
        await world.text(CLIENT, "➕ Mijoz qo‘shish")
        await world.press(CLIENT, "Madina")
        await world.photo()
        assert world.said(CLIENT, "Rasm xira") and world.step() == "passport_photo"
        assert world.store.current(CLIENT.id).passport_no is None
        await world.photo()
        await world.press(CLIENT, "Qo‘lda kiritish")
        for value in ("Sinov", "Testov", "31.02.1990"):
            await world.text(CLIENT, value)
        assert world.step() == "input:birth_date" and world.said(CLIENT, "kun.oy.yil")
        await world.text(CLIENT, "12.08.1990")
        await world.text(CLIENT, "aa 1234567")
        assert world.step() == "passport_review"
        app = world.store.current(CLIENT.id)
        assert app.passport_no == "AA1234567" and len(app.manual_fields) == 4

    run(scenario())


def test_partly_read_passport_asks_only_missing_field():
    async def scenario():
        world = World()
        world.reader.results = [good_passport(first_name=None)]
        await world.text(CLIENT, "➕ Mijoz qo‘shish")
        await world.press(CLIENT, "Madina")
        await world.photo()
        assert world.step() == "input:first_name"
        await world.text(CLIENT, "o‘g‘il")
        assert world.step() == "passport_review" and world.said(CLIENT, "Ism: O'G'IL")

    run(scenario())


def test_edit_returns_to_new_summary_and_old_button_is_dead():
    async def scenario():
        world = World()
        await world.to_summary()
        old_confirm = world.buttons(CLIENT, "Tasdiqlash")
        await world.press(CLIENT, "Tahrirlash")
        await world.press(CLIENT, "Qilgan to‘lovi")
        await world.text(CLIENT, "600")
        assert world.step() == "confirm" and world.said(CLIENT, "Qancha qoldi: 600 USD")
        assert await world.service.callback(CLIENT, old_confirm) == "Bu tugma eskirgan."
        assert world.backend.writes == 0
        await world.press(CLIENT, "Tahrirlash")
        await world.press(CLIENT, "Chiqish shahri")
        await world.press(CLIENT, "Namangan")
        await world.press(CLIENT, "Tasdiqlash")
        (row,) = world.backend.rows()
        assert row["Qilgan to'lovi"] == 600 and row["Chiqish shahri"] == "Namangan"

    run(scenario())


def test_changing_source_asks_commission_again():
    async def scenario():
        world = World()
        await world.to_summary()
        await world.press(CLIENT, "Tahrirlash")
        await world.press(CLIENT, "Manba turi")
        await world.press(CLIENT, "Target")
        await world.press(CLIENT, "Target - Instagram")
        assert world.step() == "waiting_admin"
        app = world.store.current(CLIENT.id)
        assert app.commission is None and app.price == 1200

    run(scenario())


def test_flight_date_changed_before_confirm():
    async def scenario():
        world = World()
        await world.to_summary()
        world.backend.sheets["REYS 111"][1][2] = "22.04.2027"
        await world.press(CLIENT, "Tasdiqlash")
        assert world.backend.writes == 0 and world.step() == "flight"
        assert world.said(CLIENT, "endi mavjud emas") and not world.said(CLIENT, SUCCESS)

    run(scenario())


def test_only_filled_upcoming_flights_are_offered():
    async def scenario():
        backend = FakeBackend()
        full = backend.add_flight("1", "Toshkent - Jidda", capacity=2)
        for row in (7, 8):
            backend.put(full, row, Ism="BAND")
        backend.add_flight("2", "Eski", when="19.11.2026")
        backend.add_flight("3", "", when="01.05.2027")  # yo‘nalish yo‘q
        backend.add_flight("4", "Sanasiz", when="")
        backend.add_flight("5", "Bugungi", when="30.11.2026")
        world = World(backend=backend)
        await world.text(CLIENT, "➕ Mijoz qo‘shish")
        labels = [row[0].text for row in world.messenger.sent[-1][2].rows[:-1]]
        assert labels == [
            "✈️ Bugungi → 30-noyabr · Sinov Air",
            "✈️ Toshkent - Jidda → 15-aprel · Sinov Air (joy qolmagan)",
        ]
        assert await world.press(CLIENT, "Jidda") == "Bu reysda joy qolmagan."
        assert world.store.current(CLIENT.id).flight_id is None

    run(scenario())


def test_no_open_flight_tells_admin_what_to_fill():
    async def scenario():
        backend = FakeBackend()
        backend.add_flight(when="")
        world = World(backend=backend)
        await world.text(CLIENT, "➕ Mijoz qo‘shish")
        assert world.said(CLIENT, "ochiq reys yo‘q")
        assert world.said(ADMIN, "tepasida sana va yo‘nalishni to‘ldiring")

    run(scenario())


def test_last_seat_taken_before_confirm():
    async def scenario():
        backend = FakeBackend()
        backend.add_flight(capacity=2)
        backend.put("REYS 111", 7, Ism="BAND")
        backend.add_flight("222", "Namangan - Jidda", when="20.04.2027")
        world = World(backend=backend)
        await world.to_summary()
        world.reader.results = [good_passport(passport_no="AB7654321")]
        await world.to_summary(OTHER, phone="+998907778899")
        await world.press(CLIENT, "Tasdiqlash")
        await world.press(OTHER, "Tasdiqlash")
        assert backend.writes == 1 and not world.said(OTHER, SUCCESS)
        assert world.said(OTHER, "joy qolmadi") and world.step(OTHER) == "flight"
        await world.press(OTHER, "Namangan - Jidda")
        app = world.store.current(OTHER.id)
        assert app.step == "waiting_admin" and app.price is None  # boshqa reys — narx qayta
        assert app.passport_no == "AB7654321"

    run(scenario())


def test_commission_rules_from_bot_settings():
    async def scenario():
        for rule, value, expected in (("qat’iy", 40, 40), ("foiz", 10, 120), ("bo‘sh", "", "")):
            world = World()
            world.backend.setting("Komissiya qoidasi", rule)
            world.backend.setting("Komissiya qiymati", value)
            await world.to_source_done()
            await world.admin_price()
            assert world.step() == "confirm", rule
            await world.press(CLIENT, "Tasdiqlash")
            assert world.backend.rows()[0]["Komissiya ($)"] == expected, rule

    run(scenario())


def test_percent_is_not_computed_for_non_dollar_prices():
    async def scenario():
        world = World()
        world.backend.setting("Valyuta", "so'm")
        world.backend.setting("Komissiya qoidasi", "foiz")
        world.backend.setting("Komissiya qiymati", 10)
        await world.to_source_done()
        await world.admin_price()
        assert world.step() == "waiting_admin"

    run(scenario())


def test_hidden_commission_is_not_shown_to_client():
    async def scenario():
        world = World()
        world.backend.setting("Komissiya mijozga ko‘rsatilsin", "yo‘q")
        await world.to_summary()
        assert "Komissiya" not in world.texts(CLIENT)[-1]

    run(scenario())


def test_admin_defines_sources_when_there_is_no_list():
    async def scenario():
        backend = FakeBackend(lists=False)
        backend.add_flight()
        world = World(backend=backend)
        await world.to_payment()
        await world.text(CLIENT, "100")
        await world.press(CLIENT, "Toshkent")
        assert world.step() == "waiting_admin"
        await world.press(ADMIN, "Manba turini belgilash")
        await world.press(ADMIN, "Boshqa")  # jadvaldagi ochiladigan ro‘yxatdan
        await world.press(ADMIN, "Manba nomini belgilash")
        await world.press(ADMIN, "Yangisini yozish")
        await world.text(ADMIN, "Do‘st orqali")
        assert world.said(ADMIN, "varag‘iga qo‘shing")
        await world.admin_price()
        await world.press(ADMIN, "Bo‘sh qoldirish")
        await world.press(CLIENT, "Tasdiqlash")
        (row,) = backend.rows()
        assert row["Manba turi"] == "Boshqa" and row["Manba nomi (agent / target)"] == "Do‘st orqali"
        assert "Sozlamalar" not in backend.sheets

    run(scenario())


def test_name_not_in_list_goes_to_admin_and_lists_stay_untouched():
    async def scenario():
        world = World()
        before = [list(row) for row in world.backend.sheets["Sozlamalar"]]
        await world.to_payment()
        await world.text(CLIENT, "100")
        await world.press(CLIENT, "Agent")
        await world.press(CLIENT, "Ro‘yxatda yo‘q")
        await world.press(CLIENT, "Toshkent")
        assert world.step() == "waiting_admin"
        await world.press(ADMIN, "Manba nomini belgilash")
        await world.press(ADMIN, "Yangisini yozish")
        await world.text(ADMIN, "Yangi Agent")
        assert world.store.current(CLIENT.id).source_name == "Yangi Agent"
        assert world.backend.sheets["Sozlamalar"] == before

    run(scenario())


def test_access_rules():
    async def scenario():
        world = World()
        for button in ("📊 Statistika", "💰 Komissiyalar"):
            await world.text(CLIENT, button)
            assert world.said(CLIENT, "ruxsat etilgan")
        world.backend.add_user(**{"Telegram ID": 100, "Statistika": "ha"})
        await world.text(CLIENT, "📊 Statistika")
        assert world.said(CLIENT, "Jami mijozlar: 0")
        since = len(world.messenger.sent)
        await world.text(CLIENT, "💰 Komissiyalar")
        assert world.said(CLIENT, "ruxsat etilgan", since)

        world.backend.setting("Kirish rejimi", "yopiq")
        stranger = User(555, 555)
        await world.text(stranger, "➕ Mijoz qo‘shish")
        assert world.said(stranger, "ruxsat yo‘q") and world.store.current(555) is None
        world.backend.bot_sheet("users")[1][2] = "yo‘q"
        since = len(world.messenger.sent)
        await world.text(CLIENT, "➕ Mijoz qo‘shish")
        assert world.said(CLIENT, "ruxsat yo‘q", since)

    run(scenario())


def test_admin_reports_are_built_from_flight_tabs():
    async def scenario():
        world = World()
        await register(world)
        await world.text(ADMIN, "📊 Statistika")
        assert world.said(ADMIN, "Jami mijozlar: 1")
        assert world.said(ADMIN, "15.04.2027 (Toshkent - Madina): 1 ta")
        await world.text(ADMIN, "💰 Komissiyalar")
        assert world.said(ADMIN, "Jami: 50 $")
        await world.service.command(ADMIN, "tekshir")
        assert world.said(ADMIN, "Jadval tuzilishi to‘g‘ri")

    run(scenario())


def test_strangers_cannot_use_admin_or_foreign_buttons():
    async def scenario():
        world = World()
        await world.to_source_done()
        admin_button = world.buttons(ADMIN, "Komissiyani kiritish")
        assert await world.service.callback(CLIENT, admin_button) == "Ruxsat yo‘q."
        foreign = world.buttons(CLIENT, "Bekor qilish")
        assert await world.service.callback(User(555, 555), foreign) == "Bu tugma eskirgan."
        await world.service.command(CLIENT, "arizalar")
        assert world.said(CLIENT, "faqat administrator")
        assert world.step() == "waiting_admin"

    run(scenario())


def test_admin_reviews_and_rejects_unfinished_application():
    async def scenario():
        world = World()
        await world.to_source_done()
        await world.service.command(ADMIN, "arizalar")
        await world.press(ADMIN, "SINOV TESTOV")
        assert world.said(ADMIN, "AA1234567")
        await world.press(ADMIN, "Rad etish")
        await world.press(ADMIN, "Ha, rad etish")
        assert world.step() is None and world.said(CLIENT, "bekor qilindi")
        assert world.backend.writes == 0

    run(scenario())


def test_rejecting_after_failed_write_points_admin_to_the_row():
    async def scenario():
        world = World()
        await world.to_summary()
        world.backend.lose_response = True
        await world.press(CLIENT, "Tasdiqlash")
        await world.press(ADMIN, "Rad etish")
        await world.press(ADMIN, "Ha, rad etish")
        assert world.said(ADMIN, "7-qatorida")

    run(scenario())


def test_sheet_outage_in_the_middle_is_recoverable():
    async def scenario():
        world = World()
        await world.to_payment()
        world.backend.down = True  # jadval tuzilishi keshda, ro‘yxatlar hali o‘qilmagan
        await world.text(CLIENT, "500")
        assert world.said(CLIENT, "Arizangiz saqlandi") and world.said(ADMIN, "Google Sheets xatosi")
        assert world.store.current(CLIENT.id).paid == 500
        world.backend.down = False
        await world.press(CLIENT, "Davom ettirish")
        assert world.step() == "source_type"

    run(scenario())


def test_outage_with_empty_cache_keeps_collected_data():
    async def scenario():
        world = World()
        await world.to_payment()
        world.repo.forget_cache()
        world.backend.down = True
        await world.text(CLIENT, "500")
        app = world.store.current(CLIENT.id)
        assert app.passport_no == "AA1234567" and app.phone == "+998901112233"
        assert app.paid is None  # valyutani bilmasdan summa qabul qilinmaydi
        world.backend.down = False
        await world.press(CLIENT, "Davom ettirish")
        assert world.step() == "input:paid"

    run(scenario())


def test_application_survives_restart_and_recovers_interrupted_write(tmp_path):
    async def scenario():
        database = tmp_path / "arizalar.db"
        world = World(database)
        await world.to_summary()
        app = world.store.current(CLIENT.id)
        app.step = "writing"
        world.store.save(app)
        world.store.close()

        restarted = World(database, backend=world.backend)
        await restarted.service.recover()
        assert restarted.step() == "failed"
        await restarted.press(ADMIN, "Qayta yozish")
        assert world.backend.writes == 1

    run(scenario())


def test_unfinished_draft_is_offered_to_continue():
    async def scenario():
        world = World()
        await world.to_payment()
        first = world.store.current(CLIENT.id).id
        await world.text(CLIENT, "➕ Mijoz qo‘shish")
        assert world.said(CLIENT, "tugallanmagan ariza")
        await world.press(CLIENT, "Davom ettirish")
        assert world.store.current(CLIENT.id).id == first and world.step() == "input:paid"
        await world.text(CLIENT, "➕ Mijoz qo‘shish")
        await world.press(CLIENT, "Yangi ariza")
        assert world.store.get(first).step == "cancelled" and world.step() == "flight"

    run(scenario())


def test_finishing_an_older_application_keeps_the_newer_draft_active():
    async def scenario():
        world = World()
        await world.to_source_done()  # birinchi ariza administratorni kutmoqda
        first = world.store.current(CLIENT.id).id
        world.reader.results = [good_passport(passport_no="AB7654321")]
        await world.to_payment(CLIENT, phone="+998907778899")
        second = world.store.current(CLIENT.id).id
        assert second != first

        await world.service.callback(ADMIN, f"a:{first}:price")
        await world.text(ADMIN, "1200")
        await world.service.callback(ADMIN, f"a:{first}:comm_skip")
        await world.service.callback(CLIENT, f"c:{first}:ok:{world.store.get(first).revision}")
        assert world.backend.writes == 1
        assert world.store.current(CLIENT.id).id == second
        await world.text(CLIENT, "300")
        assert world.store.get(second).paid == 300

    run(scenario())


def test_network_error_while_sending_never_leaves_application_stuck():
    async def scenario():
        world = World()
        await world.to_summary()
        original = world.messenger.send

        async def flaky(chat_id, text, keyboard=None):
            if "yozilmoqda" in text or ("ro‘yxatga olindi" in text and chat_id == CLIENT.chat_id):
                raise ConnectionError
            await original(chat_id, text, keyboard)

        world.messenger.send = flaky
        await world.press(CLIENT, "Tasdiqlash")
        assert world.step() == "confirm" and world.backend.writes == 0

        async def lose_success(chat_id, text, keyboard=None):
            if "ro‘yxatga olindi" in text:
                raise ConnectionError
            await original(chat_id, text, keyboard)

        world.messenger.send = lose_success
        await world.press(CLIENT, "Tasdiqlash")
        assert world.backend.writes == 1 and world.step() is None
        assert world.said(ADMIN, "Yangi mijoz yozildi")

    run(scenario())


def test_stale_drafts_are_purged_but_pending_ones_kept():
    async def scenario():
        world = World()
        await world.to_source_done()  # administratorni kutmoqda
        await world.to_payment(OTHER)
        assert world.service.purge(days=-1) == 1
        assert world.step() == "waiting_admin" and world.step(OTHER) is None

    run(scenario())


def test_setup_mode_only_reveals_id():
    async def scenario():
        world = World(admins=())
        await world.text(CLIENT, "➕ Mijoz qo‘shish")
        assert world.said(CLIENT, "ID raqamingiz: 100") and world.store.current(100) is None

    run(scenario())


def test_repository_default_cache_is_used_during_outage():
    backend = FakeBackend()
    now = [0.0]
    repo = SheetsRepository(backend, clock=lambda: now[0])
    assert repo.settings().currency == "USD"
    now[0] = 1000
    backend.down = True
    assert repo.settings().currency == "USD"
