"""Справочник стран для «Настройки → Страна и форматы» (05.12.2026, брат).

Всё лежит здесь, без интернета. По каждой стране: код телефона, валюта, префикс внутри страны, сколько цифр в
мобильном номере (без кода), как группировать цифры при показе, образец мобильного, госномер (образцы-маски).

Маска госномера: «A» — буква, «9» — цифра, пробел и «-» — как разделитель при показе. Несколько масок — через «|».
Для стран, где вид госномера очень разный (Германия, США…), маски нет — номер показывается как ввели.
"""

# ISO | название | код телефона | валюта | префикс внутри страны | цифр в мобильном
_RAW = """
AF|Афганистан|93|AFN|0|9
AX|Аландские острова|358|EUR|0|9
AL|Албания|355|ALL|0|9
DZ|Алжир|213|DZD|0|9
AS|Американское Самоа|1684|USD||7
AI|Ангилья|1264|XCD||7
AO|Ангола|244|AOA||9
AD|Андорра|376|EUR||6
AG|Антигуа и Барбуда|1268|XCD||7
AR|Аргентина|54|ARS|0|10
AM|Армения|374|AMD|0|8
AW|Аруба|297|AWG||7
AU|Австралия|61|AUD|0|9
AT|Австрия|43|EUR|0|10
AZ|Азербайджан|994|AZN|0|9
BS|Багамы|1242|BSD||7
BD|Бангладеш|880|BDT|0|10
BB|Барбадос|1246|BBD||7
BH|Бахрейн|973|BHD||8
BY|Беларусь|375|BYN|80|9
BZ|Белиз|501|BZD||7
BE|Бельгия|32|EUR|0|9
BJ|Бенин|229|XOF||10
BM|Бермуды|1441|BMD||7
BG|Болгария|359|EUR|0|9
BO|Боливия|591|BOB||8
BQ|Бонайре, Синт-Эстатиус и Саба|599|USD||7
BA|Босния и Герцеговина|387|BAM|0|8
BW|Ботсвана|267|BWP||8
BR|Бразилия|55|BRL|0|11
BN|Бруней|673|BND||7
BF|Буркина-Фасо|226|XOF||8
BI|Бурунди|257|BIF||8
BT|Бутан|975|BTN||8
VU|Вануату|678|VUV||7
VA|Ватикан|39|EUR||10
GB|Великобритания|44|GBP|0|10
HU|Венгрия|36|HUF|06|9
VE|Венесуэла|58|VES|0|10
VG|Виргинские острова (Брит.)|1284|USD||7
VI|Виргинские острова (США)|1340|USD||7
TL|Восточный Тимор|670|USD||8
VN|Вьетнам|84|VND|0|9
GA|Габон|241|XAF||8
HT|Гаити|509|HTG||8
GY|Гайана|592|GYD||7
GM|Гамбия|220|GMD||7
GH|Гана|233|GHS|0|9
GP|Гваделупа|590|EUR|0|9
GT|Гватемала|502|GTQ||8
GN|Гвинея|224|GNF||9
GW|Гвинея-Бисау|245|XOF||9
DE|Германия|49|EUR|0|11
GG|Гернси|44|GBP|0|10
GI|Гибралтар|350|GIP||8
HN|Гондурас|504|HNL||8
HK|Гонконг|852|HKD||8
GD|Гренада|1473|XCD||7
GL|Гренландия|299|DKK||6
GR|Греция|30|EUR||10
GE|Грузия|995|GEL|0|9
GU|Гуам|1671|USD||7
DK|Дания|45|DKK||8
JE|Джерси|44|GBP|0|10
DJ|Джибути|253|DJF||8
DM|Доминика|1767|XCD||7
DO|Доминиканская Республика|1809|DOP||7
CD|ДР Конго|243|CDF|0|9
EG|Египет|20|EGP|0|10
ZM|Замбия|260|ZMW|0|9
EH|Западная Сахара|212|MAD|0|9
ZW|Зимбабве|263|ZWG|0|9
IL|Израиль|972|ILS|0|9
IN|Индия|91|INR|0|10
ID|Индонезия|62|IDR|0|11
JO|Иордания|962|JOD|0|9
IQ|Ирак|964|IQD|0|10
IR|Иран|98|IRR|0|10
IE|Ирландия|353|EUR|0|9
IS|Исландия|354|ISK||7
ES|Испания|34|EUR||9
IT|Италия|39|EUR||10
YE|Йемен|967|YER|0|9
CV|Кабо-Верде|238|CVE||7
KZ|Казахстан|7|KZT|8|10
KY|Каймановы острова|1345|KYD||7
KH|Камбоджа|855|KHR|0|9
CM|Камерун|237|XAF||9
CA|Канада|1|CAD||10
QA|Катар|974|QAR||8
KE|Кения|254|KES|0|9
CY|Кипр|357|EUR||8
KG|Кыргызстан|996|KGS|0|9
KI|Кирибати|686|AUD||8
CN|Китай|86|CNY|0|11
KP|КНДР|850|KPW|0|10
CC|Кокосовые острова|61|AUD|0|9
CO|Колумбия|57|COP||10
KM|Коморы|269|KMF||7
CG|Конго|242|XAF||9
XK|Косово|383|EUR|0|8
CR|Коста-Рика|506|CRC||8
CI|Кот-д’Ивуар|225|XOF||10
CU|Куба|53|CUP|0|8
KW|Кувейт|965|KWD||8
CW|Кюрасао|599|XCG||7
LA|Лаос|856|LAK|0|10
LV|Латвия|371|EUR||8
LS|Лесото|266|LSL||8
LR|Либерия|231|LRD|0|9
LB|Ливан|961|LBP|0|8
LY|Ливия|218|LYD|0|9
LT|Литва|370|EUR|0|8
LI|Лихтенштейн|423|CHF||7
LU|Люксембург|352|EUR||9
MU|Маврикий|230|MUR||8
MR|Мавритания|222|MRU||8
MG|Мадагаскар|261|MGA|0|9
YT|Майотта|262|EUR|0|9
MO|Макао|853|MOP||8
MW|Малави|265|MWK|0|9
MY|Малайзия|60|MYR|0|9
ML|Мали|223|XOF||8
MV|Мальдивы|960|MVR||7
MT|Мальта|356|EUR||8
MA|Марокко|212|MAD|0|9
MQ|Мартиника|596|EUR|0|9
MH|Маршалловы Острова|692|USD||7
MX|Мексика|52|MXN||10
FM|Микронезия|691|USD||7
MZ|Мозамбик|258|MZN||9
MD|Молдова|373|MDL|0|8
MC|Монако|377|EUR||8
MN|Монголия|976|MNT||8
MS|Монтсеррат|1664|XCD||7
MM|Мьянма|95|MMK|0|9
NA|Намибия|264|NAD|0|9
NR|Науру|674|AUD||7
NP|Непал|977|NPR|0|10
NE|Нигер|227|XOF||8
NG|Нигерия|234|NGN|0|10
NL|Нидерланды|31|EUR|0|9
NI|Никарагуа|505|NIO||8
NU|Ниуэ|683|NZD||4
NZ|Новая Зеландия|64|NZD|0|9
NC|Новая Каледония|687|XPF||6
NO|Норвегия|47|NOK||8
AE|ОАЭ|971|AED|0|9
OM|Оман|968|OMR||8
IM|Остров Мэн|44|GBP|0|10
NF|Остров Норфолк|672|AUD||6
CX|Остров Рождества|61|AUD|0|9
SH|Остров Святой Елены|290|SHP||5
CK|Острова Кука|682|NZD||5
TC|Острова Тёркс и Кайкос|1649|USD||7
PK|Пакистан|92|PKR|0|10
PW|Палау|680|USD||7
PS|Палестина|970|ILS|0|9
PA|Панама|507|PAB||8
PG|Папуа — Новая Гвинея|675|PGK||8
PY|Парагвай|595|PYG|0|9
PE|Перу|51|PEN||9
PL|Польша|48|PLN||9
PT|Португалия|351|EUR||9
PR|Пуэрто-Рико|1787|USD||7
RE|Реюньон|262|EUR|0|9
RU|Россия|7|RUB|8|10
RW|Руанда|250|RWF|0|9
RO|Румыния|40|RON|0|9
SV|Сальвадор|503|USD||8
WS|Самоа|685|WST||7
SM|Сан-Марино|378|EUR||10
ST|Сан-Томе и Принсипи|239|STN||7
SA|Саудовская Аравия|966|SAR|0|9
MK|Северная Македония|389|MKD|0|8
MP|Северные Марианские острова|1670|USD||7
SC|Сейшелы|248|SCR||7
BL|Сен-Бартелеми|590|EUR|0|9
MF|Сен-Мартен|590|EUR|0|9
PM|Сен-Пьер и Микелон|508|EUR||6
SN|Сенегал|221|XOF||9
VC|Сент-Винсент и Гренадины|1784|XCD||7
KN|Сент-Китс и Невис|1869|XCD||7
LC|Сент-Люсия|1758|XCD||7
RS|Сербия|381|RSD|0|9
SG|Сингапур|65|SGD||8
SX|Синт-Мартен|1721|XCG||7
SY|Сирия|963|SYP|0|9
SK|Словакия|421|EUR|0|9
SI|Словения|386|EUR|0|8
SB|Соломоновы Острова|677|SBD||7
SO|Сомали|252|SOS|0|9
SD|Судан|249|SDG|0|9
SR|Суринам|597|SRD||7
US|США|1|USD||10
SL|Сьерра-Леоне|232|SLE|0|8
TJ|Таджикистан|992|TJS||9
TH|Таиланд|66|THB|0|9
TW|Тайвань|886|TWD|0|9
TZ|Танзания|255|TZS|0|9
TG|Того|228|XOF||8
TK|Токелау|690|NZD||4
TO|Тонга|676|TOP||7
TT|Тринидад и Тобаго|1868|TTD||7
TV|Тувалу|688|AUD||6
TN|Тунис|216|TND||8
TM|Туркменистан|993|TMT|8|8
TR|Турция|90|TRY|0|10
UG|Уганда|256|UGX|0|9
UZ|Узбекистан|998|UZS||9
UA|Украина|380|UAH|0|9
WF|Уоллис и Футуна|681|XPF||6
UY|Уругвай|598|UYU|0|8
FO|Фарерские острова|298|DKK||6
FJ|Фиджи|679|FJD||7
PH|Филиппины|63|PHP|0|10
FI|Финляндия|358|EUR|0|9
FK|Фолклендские острова|500|FKP||5
FR|Франция|33|EUR|0|9
GF|Французская Гвиана|594|EUR|0|9
PF|Французская Полинезия|689|XPF||8
HR|Хорватия|385|EUR|0|9
CF|ЦАР|236|XAF||8
TD|Чад|235|XAF||8
ME|Черногория|382|EUR|0|8
CZ|Чехия|420|CZK||9
CL|Чили|56|CLP||9
CH|Швейцария|41|CHF|0|9
SE|Швеция|46|SEK|0|9
SJ|Шпицберген и Ян-Майен|47|NOK||8
LK|Шри-Ланка|94|LKR|0|9
EC|Эквадор|593|USD|0|9
GQ|Экваториальная Гвинея|240|XAF||9
ER|Эритрея|291|ERN|0|7
SZ|Эсватини|268|SZL||8
EE|Эстония|372|EUR||8
ET|Эфиопия|251|ETB|0|9
ZA|ЮАР|27|ZAR|0|9
KR|Южная Корея|82|KRW|0|10
SS|Южный Судан|211|SSP|0|9
JM|Ямайка|1876|JMD||7
JP|Япония|81|JPY|0|10
"""

# Валюты: код → (значок, коротко по-русски)
CURRENCIES = {
    "AED": ("د.إ", "дирхам"), "AFN": ("؋", "афгани"), "ALL": ("L", "лек"), "AMD": ("֏", "драм"),
    "AOA": ("Kz", "кванза"), "ARS": ("$", "песо"), "AUD": ("A$", "авст. долл."), "AWG": ("ƒ", "флорин"),
    "AZN": ("₼", "манат"), "BAM": ("KM", "марка"), "BBD": ("Bds$", "долл."), "BDT": ("৳", "така"),
    "BHD": ("BD", "динар"), "BIF": ("FBu", "франк"), "BMD": ("$", "долл."), "BND": ("B$", "долл."),
    "BOB": ("Bs", "боливиано"), "BRL": ("R$", "реал"), "BSD": ("B$", "долл."), "BTN": ("Nu", "нгултрум"),
    "BWP": ("P", "пула"), "BYN": ("Br", "бел. руб."), "BZD": ("BZ$", "долл."), "CAD": ("C$", "кан. долл."),
    "CDF": ("FC", "франк"), "CHF": ("CHF", "франк"), "CLP": ("$", "песо"), "CNY": ("¥", "юань"),
    "COP": ("$", "песо"), "CRC": ("₡", "колон"), "CUP": ("$", "песо"), "CVE": ("Esc", "эскудо"),
    "CZK": ("Kč", "крона"), "DJF": ("Fdj", "франк"), "DKK": ("kr", "крона"), "DOP": ("RD$", "песо"),
    "DZD": ("DA", "динар"), "EGP": ("E£", "фунт"), "ERN": ("Nfk", "накфа"), "ETB": ("Br", "быр"),
    "EUR": ("€", "евро"), "FJD": ("FJ$", "долл."), "FKP": ("£", "фунт"), "GBP": ("£", "фунт"),
    "GEL": ("₾", "лари"), "GHS": ("₵", "седи"), "GIP": ("£", "фунт"), "GMD": ("D", "даласи"),
    "GNF": ("FG", "франк"), "GTQ": ("Q", "кетсаль"), "GYD": ("G$", "долл."), "HKD": ("HK$", "долл."),
    "HNL": ("L", "лемпира"), "HTG": ("G", "гурд"), "HUF": ("Ft", "форинт"), "IDR": ("Rp", "рупия"),
    "ILS": ("₪", "шекель"), "INR": ("₹", "рупия"), "IQD": ("ع.د", "динар"), "IRR": ("﷼", "риал"),
    "ISK": ("kr", "крона"), "JMD": ("J$", "долл."), "JOD": ("JD", "динар"), "JPY": ("¥", "иена"),
    "KES": ("KSh", "шиллинг"), "KGS": ("сом", "сом"), "KHR": ("៛", "риель"), "KMF": ("CF", "франк"),
    "KPW": ("₩", "вона"), "KRW": ("₩", "вона"), "KWD": ("KD", "динар"), "KYD": ("CI$", "долл."),
    "KZT": ("₸", "тенге"), "LAK": ("₭", "кип"), "LBP": ("L£", "фунт"), "LKR": ("Rs", "рупия"),
    "LRD": ("L$", "долл."), "LSL": ("L", "лоти"), "LYD": ("LD", "динар"), "MAD": ("DH", "дирхам"),
    "MDL": ("L", "лей"), "MGA": ("Ar", "ариари"), "MKD": ("ден", "денар"), "MMK": ("K", "кьят"),
    "MNT": ("₮", "тугрик"), "MOP": ("MOP$", "патака"), "MRU": ("UM", "угия"), "MUR": ("Rs", "рупия"),
    "MVR": ("Rf", "руфия"), "MWK": ("MK", "квача"), "MXN": ("$", "песо"), "MYR": ("RM", "ринггит"),
    "MZN": ("MT", "метикал"), "NAD": ("N$", "долл."), "NGN": ("₦", "найра"), "NIO": ("C$", "кордоба"),
    "NOK": ("kr", "крона"), "NPR": ("Rs", "рупия"), "NZD": ("NZ$", "долл."), "OMR": ("OR", "риал"),
    "PAB": ("B/.", "бальбоа"), "PEN": ("S/", "соль"), "PGK": ("K", "кина"), "PHP": ("₱", "песо"),
    "PKR": ("Rs", "рупия"), "PLN": ("zł", "зл."), "PYG": ("₲", "гуарани"), "QAR": ("QR", "риал"),
    "RON": ("lei", "лей"), "RSD": ("дин.", "динар"), "RUB": ("₽", "руб."), "RWF": ("FRw", "франк"),
    "SAR": ("SR", "риял"), "SBD": ("SI$", "долл."), "SCR": ("SR", "рупия"), "SDG": ("£", "фунт"),
    "SEK": ("kr", "крона"), "SGD": ("S$", "долл."), "SHP": ("£", "фунт"), "SLE": ("Le", "леоне"),
    "SOS": ("Sh", "шиллинг"), "SRD": ("$", "долл."), "SSP": ("£", "фунт"), "STN": ("Db", "добра"),
    "SYP": ("£S", "фунт"), "SZL": ("E", "лилангени"), "THB": ("฿", "бат"), "TJS": ("смн", "сомони"),
    "TMT": ("m", "манат"), "TND": ("DT", "динар"), "TOP": ("T$", "паанга"), "TRY": ("₺", "лира"),
    "TTD": ("TT$", "долл."), "TWD": ("NT$", "долл."), "TZS": ("TSh", "шиллинг"), "UAH": ("₴", "грн"),
    "UGX": ("USh", "шиллинг"), "USD": ("$", "долл."), "UYU": ("$U", "песо"), "UZS": ("сўм", "сум"),
    "VES": ("Bs.", "боливар"), "VND": ("₫", "донг"), "VUV": ("VT", "вату"), "WST": ("WS$", "тала"),
    "XAF": ("FCFA", "франк"), "XCD": ("EC$", "долл."), "XCG": ("Cg", "гульден"), "XOF": ("CFA", "франк"),
    "XPF": ("₣", "франк"), "YER": ("﷼", "риал"), "ZAR": ("R", "рэнд"), "ZMW": ("ZK", "квача"),
    "ZWG": ("ZiG", "зиг"),
}

# Как группировать цифры. «group» — мобильный без кода (X — цифра), «disp» — весь номер с кодом, «sample» — образец
# мобильного (без кода и префикса). Нет записи — группировка по количеству цифр (GROUP_BY_LEN).
PHONE = {
    "UA": {"group": "XX XXX XX XX", "disp": "+XX XXX XXX XX XX", "sample": "671234567"},
    "PL": {"group": "XXX XXX XXX", "sample": "512345678"},
    "MD": {"group": "XX XXX XXX", "sample": "60123456"},
    "RO": {"group": "XXX XXX XXX", "sample": "712345678"},
    "RU": {"group": "XXX XXX-XX-XX", "sample": "9123456789"},
    "KZ": {"group": "XXX XXX-XX-XX", "sample": "7011234567"},
    "BY": {"group": "XX XXX-XX-XX", "sample": "291234567"},
    "GE": {"group": "XXX XX XX XX", "sample": "555123456"},
    "AM": {"group": "XX XXX XXX", "sample": "77123456"},
    "AZ": {"group": "XX XXX XX XX", "sample": "501234567"},
    "UZ": {"group": "XX XXX XX XX", "sample": "901234567"},
    "KG": {"group": "XXX XXX XXX", "sample": "700123456"},
    "TJ": {"group": "XX XXX XXXX", "sample": "917123456"},
    "DE": {"group": "XXXX XXXXXXX", "sample": "15123456789"},
    "AT": {"group": "XXX XXXXXXX", "sample": "6641234567"},
    "CH": {"group": "XX XXX XX XX", "sample": "781234567"},
    "FR": {"group": "X XX XX XX XX", "sample": "612345678"},
    "BE": {"group": "XXX XX XX XX", "sample": "470123456"},
    "NL": {"group": "X XXXXXXXX", "sample": "612345678"},
    "LU": {"group": "XXX XXX XXX", "sample": "621123456"},
    "IT": {"group": "XXX XXX XXXX", "sample": "3123456789"},
    "ES": {"group": "XXX XX XX XX", "sample": "612345678"},
    "PT": {"group": "XXX XXX XXX", "sample": "912345678"},
    "GB": {"group": "XXXX XXXXXX", "sample": "7400123456"},
    "IE": {"group": "XX XXX XXXX", "sample": "851234567"},
    "CZ": {"group": "XXX XXX XXX", "sample": "601123456"},
    "SK": {"group": "XXX XXX XXX", "sample": "912123456"},
    "HU": {"group": "XX XXX XXXX", "sample": "201234567"},
    "BG": {"group": "XX XXX XXXX", "sample": "881234567"},
    "RS": {"group": "XX XXX XXXX", "sample": "601234567"},
    "HR": {"group": "XX XXX XXXX", "sample": "911234567"},
    "SI": {"group": "XX XXX XXX", "sample": "31234567"},
    "LT": {"group": "XXX XXXXX", "sample": "61234567"},
    "LV": {"group": "XXXX XXXX", "sample": "21234567"},
    "EE": {"group": "XXXX XXXX", "sample": "51234567"},
    "FI": {"group": "XX XXX XXXX", "sample": "412345678"},
    "SE": {"group": "XX XXX XX XX", "sample": "701234567"},
    "NO": {"group": "XXX XX XXX", "sample": "40612345"},
    "DK": {"group": "XX XX XX XX", "sample": "32123456"},
    "GR": {"group": "XXX XXX XXXX", "sample": "6912345678"},
    "CY": {"group": "XX XXXXXX", "sample": "96123456"},
    "TR": {"group": "XXX XXX XX XX", "sample": "5012345678"},
    "IL": {"group": "XX-XXX-XXXX", "sample": "501234567"},
    "AE": {"group": "XX XXX XXXX", "sample": "501234567"},
    "US": {"group": "(XXX) XXX-XXXX", "disp": "+X (XXX) XXX-XXXX", "sample": "2025550123"},
    "CA": {"group": "(XXX) XXX-XXXX", "disp": "+X (XXX) XXX-XXXX", "sample": "4165550123"},
    "CN": {"group": "XXX XXXX XXXX", "sample": "13123456789"},
    "IN": {"group": "XXXXX XXXXX", "sample": "8123456789"},
    "JP": {"group": "XX XXXX XXXX", "sample": "9012345678"},
}

GROUP_BY_LEN = {4: "XXXX", 5: "XXXXX", 6: "XXX XXX", 7: "XXX XXXX", 8: "XXXX XXXX", 9: "XXX XXX XXX",
                10: "XXX XXX XXXX", 11: "XXX XXXX XXXX", 12: "XXX XXX XXX XXX"}

# Госномера: маски («A» — буква, «9» — цифра), образец, буквы (cyr — кириллица, как в Украине; lat — латиница).
PLATE = {
    "UA": {"masks": "AA 9999 AA", "example": "АА 1234 ВС", "alpha": "cyr"},
    "RU": {"masks": "A 999 AA 999|A 999 AA 99", "example": "А 123 ВС 77", "alpha": "cyr"},
    "BG": {"masks": "AA 9999 AA|A 9999 AA", "example": "СА 1234 ВС", "alpha": "cyr"},
    "PL": {"masks": "AA 99999|AA 9999A|AA 999AA|AA 9A999|AA 9AA99|AAA 99999|AAA 9999A|AAA 999AA|AAA A999|AAA AA99",
           "example": "WA 12345"},
    "MD": {"masks": "AAA 999|AA A 999", "example": "ABC 123"},
    "RO": {"masks": "AA 99 AAA|A 99 AAA|A 999 AAA", "example": "B 123 ABC"},
    "BY": {"masks": "9999 AA-9", "example": "1234 AB-7"},
    "LT": {"masks": "AAA 999", "example": "ABC 123"},
    "LV": {"masks": "AA-9999|AA-999", "example": "AB-1234"},
    "EE": {"masks": "999 AAA", "example": "123 ABC"},
    "CZ": {"masks": "9A9 9999|9AA 9999", "example": "1A2 3456"},
    "SK": {"masks": "AA-999AA", "example": "BA-123AB"},
    "HU": {"masks": "AA AA-999|AAA-999", "example": "AA BC-123"},
    "FR": {"masks": "AA-999-AA", "example": "AB-123-CD"},
    "IT": {"masks": "AA 999AA", "example": "AB 123CD"},
    "ES": {"masks": "9999 AAA", "example": "1234 BCD"},
    "PT": {"masks": "AA-99-AA|99-AA-99|99-99-AA|AA-99-99", "example": "AA-12-BB"},
    "BE": {"masks": "9-AAA-999", "example": "1-ABC-123"},
    "GB": {"masks": "AA99 AAA", "example": "AB12 CDE"},
    "GE": {"masks": "AA-999-AA", "example": "AB-123-CD"},
    "AM": {"masks": "99 AA 999", "example": "12 AB 345"},
    "AZ": {"masks": "99-AA-999", "example": "10-AB-123"},
    "KZ": {"masks": "999 AAA 99|999 AA 99", "example": "123 ABC 02"},
    "UZ": {"masks": "99 A 999 AA|99 999 AAA", "example": "01 A 123 BC"},
    "RS": {"masks": "AA 999-AA|AA 9999-AA", "example": "BG 123-AB"},
    "HR": {"masks": "AA 999-A|AA 999-AA|AA 9999-A|AA 9999-AA", "example": "ZG 123-AB"},
    "GR": {"masks": "AAA-9999", "example": "ABE-1234"},
    "CY": {"masks": "AAA 999", "example": "ABC 123"},
    "FI": {"masks": "AAA-999|AA-999", "example": "ABC-123"},
    "SE": {"masks": "AAA 99A|AAA 999", "example": "ABC 12D"},
    "NO": {"masks": "AA 99999", "example": "AB 12345"},
    "DK": {"masks": "AA 99 999", "example": "AB 12 345"},
    "IL": {"masks": "999-99-999|99-999-99", "example": "123-45-678"},
    "TR": {"masks": "99 A 9999|99 AA 999|99 AA 9999|99 AAA 99|99 AAA 999", "example": "34 AB 1234"},
    "DE": {"example": "B AB 1234"}, "AT": {"example": "W 12345 A"}, "CH": {"example": "ZH 123456"},
    "NL": {"example": "AB-123-C"}, "LU": {"example": "AB 1234"}, "IE": {"example": "231-D-12345"},
    "SI": {"example": "LJ AB-123"}, "US": {"example": "ABC 1234"}, "CA": {"example": "ABCD 123"},
}
PLATE_DEFAULT = {"masks": "", "example": "", "alpha": "lat"}

COUNTRIES: dict[str, dict] = {}
for _line in _RAW.strip().splitlines():
    _iso, _name, _dial, _cur, _trunk, _nlen = _line.split("|")
    COUNTRIES[_iso] = {"iso": _iso, "name": _name, "dial": _dial, "cur": _cur, "trunk": _trunk, "nlen": int(_nlen)}

# Наверху списка в настройках — соседи и частые гости
POPULAR = ["UA", "PL", "MD", "RO", "SK", "HU", "DE", "CZ", "LT", "LV", "EE", "GE", "TR", "BG"]


def preset(iso: str) -> dict:
    """Все значения страны для настроек: телефон, госномер, валюта."""
    c = COUNTRIES.get(iso) or COUNTRIES["UA"]
    ph = PHONE.get(c["iso"], {})
    group = ph.get("group") or GROUP_BY_LEN.get(c["nlen"], "X" * c["nlen"])
    pl = {**PLATE_DEFAULT, **PLATE.get(c["iso"], {})}
    sym, cname = CURRENCIES.get(c["cur"], (c["cur"], c["cur"]))
    return {
        "country": c["iso"], "dial": c["dial"], "trunk": c["trunk"], "nlen": c["nlen"],
        "group": group, "disp": ph.get("disp") or ("+" + "X" * len(c["dial"]) + " " + group),
        "sample": ph.get("sample") or "".join(str((i + 1) % 10) for i in range(c["nlen"])),
        "plate_masks": pl["masks"], "plate_example": pl["example"], "plate_alpha": pl["alpha"],
        "cur": c["cur"], "cur_sym": sym, "cur_name": cname,
    }


def sorted_list() -> list[dict]:
    """Все страны по алфавиту (для выбора)."""
    return sorted(COUNTRIES.values(), key=lambda c: c["name"])


def by_dial(digits: str) -> dict | None:
    """Страна по началу номера (самый длинный подходящий код): 48… → Польша, 1264… → Ангилья."""
    best = None
    for c in COUNTRIES.values():
        if digits.startswith(c["dial"]) and (best is None or len(c["dial"]) > len(best["dial"])):
            best = c
    return best
