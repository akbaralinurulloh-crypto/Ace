# Reyslar uchun mijozlarni ro‘yxatga oluvchi Telegram bot

Bot mijozdan reys, pasport rasmi, telefon, to‘lov, manba va chiqish shahri ma’lumotlarini oladi. «To‘lashi kerak summa»ni administrator kiritadi. Mijoz **Tasdiqlash**ni bosgach, bot tanlangan reys varag‘ining bo‘sh qatoriga yozadi va uni qayta o‘qib tekshiradi.

Pasport shu kompyuterning o‘zida o‘qiladi (RapidOCR). Rasm tashqi OCR xizmatiga yuborilmaydi va diskka yozilmaydi.

## 1. Sozlash

Python 3.13 kerak (bot shu versiyada sinalgan).

### 1.1. Kutubxonalar

```powershell
python -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 1.2. Telegram token

Telegram’da [@BotFather](https://t.me/BotFather) ga `/newbot` yuboring. Mavjud bot uchun `/mybots` → botni tanlang → **API Token**.

Token `1234567890:AAH...` ko‘rinishida bo‘ladi. `..._bot` bilan tugaydigan nom token emas, bot username’i.

### 1.3. Google kaliti

1. [Google Cloud Console](https://console.cloud.google.com/) da loyiha yarating.
2. **APIs & Services → Library** bo‘limida **Google Sheets API** ni yoqing.
3. **APIs & Services → Credentials → Create credentials → Service account**.
4. Yaratilgan akkauntda **Keys → Add key → Create new key → JSON**.
5. Yuklangan faylni loyiha papkasiga `credentials.json` nomi bilan qo‘ying.

### 1.4. Sinov nusxasi va ruxsat

Sinovni **ish jadvalining nusxasida** o‘tkazing: Google Sheets’da **Fayl → Nusxa yaratish**.

Nusxada **Share** tugmasini bosib, kalit faylidagi `client_email` manziliga **Editor** ruxsatini bering. Jadvalni «havolasi bor har kim» uchun ochmang.

### 1.5. `.env` fayli

```powershell
Copy-Item .env.example .env
```

`BOT_TOKEN` va `SPREADSHEET_ID` ni to‘ldiring (havolani to‘liq qo‘ysa ham bo‘ladi). `.env` allaqachon bo‘lsa, yuqoridagi buyruqni ishlatmang.

### 1.6. Jadvalni tekshirish

```powershell
.\.venv\Scripts\python.exe -m bot.check
```

Bu buyruq **hech narsa yozmaydi**. U har bir reys varag‘i uchun sana, yo‘nalish, birinchi bo‘sh qator va formulali ustunlarni, shuningdek ochiladigan ro‘yxatlarni ko‘rsatadi. Mijozlarning shaxsiy ma’lumotlari chiqmaydi.

### 1.7. Administrator va ishga tushirish

```powershell
.\.venv\Scripts\python.exe -m bot
```

`ADMIN_IDS` bo‘sh bo‘lsa, bot faqat Telegram ID raqamingizni aytadi. Raqamni `.env` dagi `ADMIN_IDS` ga yozing (bir nechta bo‘lsa, vergul bilan) va botni qayta ishga tushiring.

**Har bir administrator botga `/start` bosishi shart**, aks holda Telegram botga unga xabar yuborishga ruxsat bermaydi.

## 2. Bot jadval bilan qanday ishlaydi

### Reys varaqlari

Bot varaqni nomi bo‘yicha emas, **sarlavha qatori** bo‘yicha taniydi. Shuning uchun varaq nomini o‘zgartirish mumkin.

- **Reys ko‘rinishi uchun** varaq tepasida `Reys sanasi:` va `Yo'nalish:` to‘ldirilgan va sana o‘tmagan bo‘lishi kerak. `Avia kompaniya:` tugmada ko‘rsatiladi.
- Jadvalda joylar soni yuritilmaydi, shuning uchun bot son ko‘rsatmaydi. Faqat bo‘sh qator qolmagan reys «joy qolmagan» bo‘ladi.
- Zarur 13 ta sarlavhadan biri o‘zgarsa yoki takrorlansa, o‘sha reys ko‘rsatilmaydi, yozilmaydi va administratorga xabar boradi. Sarlavhalarning yarmidan ko‘pi o‘zgarsa, varaq umuman reys deb tanilmaydi.
- Ustunlar o‘rnini almashtirish yoki o‘z ustuningizni qo‘shish mumkin.

### Yozish qoidalari

- Bot faqat **butunlay bo‘sh** qatorga yozadi. Faqat `№` yoki formulasi bor qator bo‘sh hisoblanadi. Biror katakka izoh yozilgan qator band.
- U `Ism`, `Familiya`, `Tug'ilgan sana`, pasport, telefon, ikkala summa, komissiya, manba va chiqish shahri kataklarini to‘ldiradi.
- `№`, `Qancha qoldi` va `Reys sanasi` ustunida formula bo‘lsa, bot tegmaydi. Formula bo‘lmasa, o‘zi yozadi.
- `Yo'nalish`, `Avia kompaniya` va `To'lov holati` ustunlariga hech qachon yozmaydi.
- Qator qo‘shmaydi, o‘chirmaydi, boshqa varaqlarga yozmaydi.
- Yozgach qatorni qayta o‘qiydi: qiymatlar, qoldiq, reys sanasi va `№` to‘g‘ri bo‘lmasa, «muvaffaqiyatli» demaydi.

Bot yozayotgan soniyada xodim aynan o‘sha bo‘sh qatorga qo‘lda yozsa, to‘qnashuv bo‘lishi mumkin. Yangi mijozni qo‘lda kiritayotganda botdan kelgan xabarlarni hisobga oling.

### Ro‘yxatlar

| Nima | Qayerdan olinadi |
|---|---|
| Manba turlari, chiqish shaharlari, komissiya | Reys jadvalidagi ochiladigan ro‘yxatlar |
| Agent nomlari | `Sozlamalar` → `Agentlar (ism)` |
| Target va boshqa manbalar | `Sozlamalar` → `Target / boshqa manbalar`. «Target» turiga `Target` bilan boshlanadiganlar, qolgan turlarga boshqalari |

`Agent 3` kabi to‘ldirilmagan namuna nomlar mijozga ko‘rsatilmaydi. Ro‘yxatda yo‘q nomni administrator botda yozadi. Bot uni `Sozlamalar` varag‘iga **qo‘shmaydi**, buni o‘zingiz qilasiz.

### Bot sozlamalari (ixtiyoriy)

Boshlang‘ich holat: valyuta `USD`, komissiyani administrator belgilaydi, botga hamma kiradi, statistika va komissiyalar faqat administratorga ochiq.

Buni o‘zgartirish uchun jadvalga ikkita yangi varaq qo‘shing (mavjud varaqlarga tegilmaydi):

```powershell
.\.venv\Scripts\python.exe -m bot.check --bot-varaqlari
```

**Bot sozlamalari:**

| Kalit | Qiymatlar |
|---|---|
| Valyuta | `USD`, `so‘m` va h.k. |
| Komissiya qoidasi | `admin`, `bo‘sh`, `qat’iy`, `foiz` (faqat dollarda) |
| Komissiya qiymati | `qat’iy` uchun dollarda, `foiz` uchun 0–100 |
| Komissiya mijozga ko‘rsatilsin | `ha`, `yo‘q` |
| Kirish rejimi | `ochiq`, `yopiq` |

**Bot foydalanuvchilari:** `Telegram ID`, `Ism`, `Ruxsat` (bo‘sh yoki `ha` — kiradi), `Statistika` va `Komissiya` (faqat `ha` — ochiladi).

Jadvalni tahrirlay oladigan odam bu ruxsatlarni ham o‘zgartira oladi. O‘zgarishlar taxminan 20 soniyada kuchga kiradi.

## 3. Administrator

Har bir arizada «To‘lashi kerak summa»ni administrator kiritadi. Komissiya jadvaldagi ro‘yxatdan tugma bilan tanlanadi yoki bo‘sh qoldiriladi.

| Buyruq | Vazifasi |
|---|---|
| `/arizalar` | Tugallanmagan arizalar: ko‘rish, qiymat kiritish, qayta yozish, rad etish |
| `/tekshir` | Jadvalni tekshirish va ochiq reyslarni ko‘rish |
| `/bekor` | Kiritishni (yoki o‘z arizangizni) bekor qilish |

Bot quyidagi holatlarda xabar beradi:

- summa, komissiya yoki manba kerak bo‘lsa;
- har bir yangi yozuv haqida. To‘lovni arizani to‘ldirgan shaxs kiritadi, **uni tekshiring**;
- jadvalga yozib bo‘lmasa («Qayta yozish» takroriy qator yaratmaydi);
- shu reys varag‘ida shu pasport allaqachon bo‘lsa. Yangi qator faqat ruxsatingiz bilan yoziladi;
- shu reysda shu telefon bo‘lsa. Yozuv qo‘shiladi, lekin ogohlantirish keladi;
- mijoz reys tanlamoqchi bo‘lib, ochiq reys topilmasa.

## 4. Maxfiylik

- Rasm faqat xotirada o‘qiladi. U Telegram chatida qoladi: bot xabarlarni o‘chirmaydi.
- Tugallanmagan arizalar `data/arizalar.db` faylida **shifrlanmagan** holda turadi. Kompyuter yoki serverga kirishni cheklang.
- Ariza yozilgach yoki bekor qilingach, undagi shaxsiy ma’lumot o‘chiriladi. Tashlab ketilgan qoralamalar 30 kundan keyin tozalanadi.
- Jurnalda pasport raqami, telefon, sana, MRZ qatori va token yashiriladi.
- Token va Google kaliti faqat `.env` va `credentials.json` da turadi. Bu fayllarni hech kimga yubormang.
- `ADMIN_IDS` ga faqat vakolatli shaxslarni yozing.

## 5. Serverda ishlatish

- Bot uzluksiz ishlaydigan jarayon (long polling), domen kerak emas.
- **Faqat bitta nusxa** ishga tushiring: qator tanlash va takroriy yozuv himoyasi shunga tayanadi.
- `data/` papkasi qayta ishga tushganda o‘chmaydigan diskda bo‘lsin.
- Fayl o‘rniga `GOOGLE_CREDENTIALS_JSON` muhit o‘zgaruvchisidan foydalanish mumkin.

## 6. Testlar

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Testlar soxta jadval va soxta Telegram bilan ishlaydi. OCR testlari haqiqiy modelni sun’iy chizilgan pasport rasmlarida ishlatadi. Hammasi taxminan 2–3 daqiqa davom etadi.

## 7. Ishga topshirishdan oldin sinov

Quyidagilar **haqiqiy akkauntlarda hali sinalmagan**. Jadvaldagi formulalar va ochiladigan ro‘yxatlar ham hali ko‘rilmagan: bot faqat jadvalning matn ko‘rinishi asosida moslangan. Jadval **nusxasida** bajaring:

- [ ] `bot.check` hamma reys varaqlarini topadi, «bot yozolmaydi» ogohlantirishi yo‘q, birinchi bo‘sh qator to‘g‘ri.
- [ ] `bot.check` ko‘rsatgan manba turlari, shaharlar va komissiya variantlari jadvaldagidek.
- [ ] Kelgusi bitta reys varag‘ining tepasida sana, yo‘nalish va avia kompaniya to‘ldirilgan.
- [ ] To‘liq ro‘yxatga olish: qator to‘g‘ri sarlavhalar ostiga tushdi, formulalar va `Umumiy hisobot` ishladi.
- [ ] Bitta sarlavhani vaqtincha o‘zgartiring: bot yozmasligi va administratorga xabar berishi kerak.
- [ ] Haqiqiy telefonda olingan 10–20 ta pasport surati (egalarining roziligi bilan): nechtasi birinchi urinishda to‘g‘ri o‘qildi?

Shundan keyingina `.env` ga ish jadvali havolasini yozing va unga `Editor` ruxsatini bering.

## 8. Cheklovlar

- Faqat pastida ikki qatorli MRZ bo‘lgan **pasport** o‘qiladi. ID-karta (uch qatorli MRZ) o‘qilmaydi.
- OCR faqat sun’iy rasmlarda sinalgan. Haqiqiy suratlarda yaltirash, fon naqshi va qiyshiqlik natijani yomonlashtirishi mumkin.
- Raqam va sana nazorat raqami bilan tekshiriladi, **ism va familiya esa tekshirilmaydi**. MRZ’da apostrof yozilmaydi (`O‘KTAM` → `OKTAM`).
- Pasportdan faqat ismning birinchi bo‘lagi olinadi, otasining ismi yozilmaydi. Ismi ikki so‘zli mijoz ismni «Tahrirlash» orqali to‘ldiradi.
- Rasm ikki marta o‘qilmasa, mijozga «Qo‘lda kiritish» tugmasi chiqadi. Qo‘lda yozilgan maydonlar administratorga ko‘rsatiladi.
- Takroriy yozuv faqat tanlangan reys varag‘i ichida tekshiriladi.
- TZ’da aytilgan namuna rasm ilova qilinmagan.

## 9. Kod tuzilishi

| Fayl | Vazifasi |
|---|---|
| `bot/flow.py` | Mijoz suhbati va jadvalga yozish natijasi |
| `bot/admin.py` | Administrator amallari |
| `bot/service.py` | Ruxsatlar, yo‘naltirish, xatolarni ushlash |
| `bot/sheets.py`, `bot/gsheets.py` | Reys jadvali qoidalari va gspread ulanishi |
| `bot/check.py` | Jadvalni tekshirish |
| `bot/ocr.py`, `bot/mrz.py` | Pasportni o‘qish va nazorat raqamlari |
| `bot/storage.py` | Tugallanmagan arizalar |
| `bot/views.py`, `bot/reports.py` | Matnlar, tugmalar, hisobotlar |
| `bot/telegram_app.py` | aiogram ulanishi |
