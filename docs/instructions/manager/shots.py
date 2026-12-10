"""Скриншоты инструкции «Менеджер» (копия рабочей базы, preview crmsto-instr). Марина — обычный менеджер."""


def U(h: str) -> str:   # id наряда из базы → адрес
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


M = "marina"
O_APPROVE = "/orders/" + U("75e724df2f3b46d899cdabad361de5fb")    # 000032 — звонок клиенту
O_WORKS = "/orders/" + U("bd90b51868f84c658262ae684ed2104d")      # 000037 — менеджер пишет работы (Ирина)
O_READY = "/orders/" + U("f5182ce7cdbe48d884e5354fab0c7253")      # 000023 — готово, ждёт оплаты
O_PAID = "/orders/" + U("cfbe892115f04fcea9461d3a791fd30f")       # 000024 — оплачено, выдать
O_INSTOCK = "/orders/" + U("80778712ce814cb79ecbaf06aaafb2af")    # 000019 — запчасти на складе
O_HANDED = "/orders/" + U("89e3774c9e4941a98838b8e158474982")     # 000058 — передали наряд
O_ARRIVED = "/orders/" + U("c1f8119d25c84f07bc9971bc044d44cd")    # 000036 — приехал по записи

FILL = """
const set = (ph, v) => { const e = [...document.querySelectorAll('input,textarea')].find(x => (x.placeholder||'') === ph);
  if (e) { e.value = v; e.dispatchEvent(new Event('input', {bubbles: true})); } };
set('067 123 45 67', '067 555 12 34'); set('Олег Коваленко', 'Андрей Петров');
set('АА 1234 ВС', 'АА 7777 КК'); set('Toyota', 'Skoda'); set('Camry', 'Octavia'); set('2018', '2017'); set('125 000', '184 500');
"""

SHOTS = {
    "menu": dict(user=M, url="/orders", clip="aside", mark=("aside a", "Наряды"), arrow=False, pad=0),
    "orders": dict(user=M, url="/orders", mark=".ord-rows", arrow=False, clip="main", pad=0),
    "card": dict(user=M, url="/orders", clip=("a", "СТО1-2026-000032"), pad=10),
    "new-top": dict(user=M, url="/orders/new", do=FILL, clip="main", pad=0),
    "new-bottom": dict(user=M, url="/orders/new", do=FILL, scroll=("button", "Создать наряд"),
                       mark=[("button", "С диагностикой"), ("button", "Без диагностики"), ("button", "Создать наряд")],
                       arrow=False, clip="main", pad=0),
    "arrived-card": dict(user=M, url="/orders", clip=("a", "СТО1-2026-000036"), pad=10,
                         mark=("a span", "Клиент приехал — оформить"), arrow=False),
    "arrived-form": dict(user=M, url=O_ARRIVED + "/intake", scroll=("button", "Принять в работу"),
                         mark=[("button", "Сохранить черновик"), ("button", "Принять в работу")], arrow=False, clip="main", pad=0),
    "head": dict(user=M, url=O_APPROVE, clip="main", pad=0, mark=[".wo-steps", ".wo-now"], arrow=False),
    "docs": dict(user=M, url=O_APPROVE, do="document.querySelector('details.docs-menu').open = true",
                 clip="mark", mark=[("details.docs-menu summary", ""), ("details.docs-menu a", "Акт приёма")],
                 pad=40, arrow=False),
    "key": dict(user=M, url=O_APPROVE, clip="mark", mark=".key-badge", pad=24, arrow=False),
    "works-write": dict(user="irina", url=O_WORKS, scroll="#works",
                        do="document.querySelector('#works details.add-finding').open = true",
                        clip="#works", mark=["#btn-works-sent", "#btn-works-noparts"], arrow=False),
    "works-call": dict(user=M, url=O_APPROVE, scroll="#works", clip="#works",
                       mark=[("#works button", "Да, делаем"), ("#works button", "Клиент отказался")], arrow=False, maxh=330),
    "parts-call": dict(user=M, url=O_APPROVE, scroll="#parts", clip="#parts",
                       mark=[("#parts button", "Да, берём"), ("#parts button", "Выбрать")], arrow=False),
    "left": dict(user=M, url=O_APPROVE, scroll="#ap-left", clip="#ap-left", pad=12),
    "refuse": dict(user=M, url=O_INSTOCK, scroll=("#parts summary", "Оформить отказ клиента"),
                   do="document.querySelector('#parts .part details').open = true",
                   clip=("#parts .part", ""), mark=("#parts summary", "Оформить отказ клиента"), pad=14),
    "ready": dict(user=M, url="/ready", clip="view"),
    "pay": dict(user=M, url=O_READY, scroll="#money",
                do="[...document.querySelectorAll('#money summary')].find(s => s.textContent.includes('Принять оплату')).parentElement.open = true",
                clip="#money", mark=[("#money button", "Нал"), ("#money button", "Провести оплату")], arrow=False),
    "handover": dict(user=M, url=O_PAID, scroll="#money", clip="#money",
                     mark=("#money button", "Выдать и закрыть наряд")),
    "docs-out": dict(user=M, url=O_PAID, do="document.querySelector('details.docs-menu').open = true",
                     clip="mark", mark=[("details.docs-menu summary", ""), ("details.docs-menu a", "Акт выдачи")],
                     pad=40, arrow=False),
    "handed": dict(user=M, url=O_HANDED, clip="view", mark=("button", "Принял")),
    "assign": dict(user=M, url=O_APPROVE, scroll="#assign-f", clip="#assign-f", mark=("#assign-f button", "Передать")),
    "msgs": dict(user=M, url=O_APPROVE, scroll="#msgs", clip="#msgs"),
    "cancel": dict(user=M, url=O_APPROVE,
                   do="[...document.querySelectorAll('summary')].find(s => s.textContent.includes('Отменить наряд')).parentElement.open = true",
                   scroll=("summary", "Отменить наряд"), clip="view"),
    "clients": dict(user=M, url="/clients", clip="view"),
    "schedule": dict(user=M, url="/schedule", clip="view", mark=[("button", "Новая запись"), ("a", "Напомнить о записи")],
                     arrow=False),
    "schedule-new": dict(user=M, url="/schedule", do="[...document.querySelectorAll('button')].find(b => b.textContent.trim() === 'Новая запись').click()",
                         clip="view"),
    "remind": dict(user=M, url="/schedule/remind", clip="view"),
    "wash": dict(user=M, url="/wash", clip="view", mark=("a", "Принять на мойку")),
    "cash": dict(user=M, url="/cash",
                 do="[...document.querySelectorAll('summary')].find(s => s.textContent.includes('Сдать кассу')).parentElement.open = true",
                 clip="view", mark=("button", "Сдать кассу")),
    "phone": dict(user=M, url=O_APPROVE, size="phone", clip="view"),
    "pult": dict(user=M, url="/pult", mark=[("a", "Загрузка мастеров"), ("a", "Ячейки ключей")], arrow=False),
    "queue": dict(user=M, url="/orders/queue", load=1.5),
    "timesheet": dict(user=M, url="/timesheet", mark=(".ptile", "Забыли отметить уход"), arrow=False),
    "notes": dict(user=M, url="/notifications"),
    "partsman": dict(user=M, url="/purchases/by-partsman"),
}
