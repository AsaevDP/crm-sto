"""Скриншоты «Бухгалтер» (Оксана, buh)."""
B = "buh"

SHOTS = {
    "menu": dict(user=B, url="/payroll/weeks", clip="aside", pad=0, load=2),
    "payroll": dict(user=B, url="/payroll/weeks", mark=("main .ptile", "Проверить"), arrow=False),
    "check": dict(user=B, url="/payroll/weeks?f=open", do="const r=document.querySelector('[data-pst=open]'); if(r.tagName==='DETAILS') r.open=true; r.querySelectorAll('details').forEach(x=>x.open=true);", scroll=("[data-pst=open] button", "Проверено"),
                  mark=("[data-pst=open] button", "Проверено"), clip="mark", pad=230, arrow=False),
    "pay": dict(user=B, url="/payroll/weeks?f=approved", do="const r=document.querySelector('[data-pst=approved]'); if(r.tagName==='DETAILS') r.open=true; r.querySelectorAll('details').forEach(x=>x.open=true);", scroll=("[data-pst=approved] button", "Выдать"),
                mark=("[data-pst=approved] button", "Выдать"), clip="mark", pad=230, arrow=False),
    "timesheet": dict(user=B, url="/timesheet?v=open",
                      mark=("main td", "Вписать время"), arrow=False),
    "timesheet_info": dict(user=B, url="/timesheet?v=info"),
    "cash": dict(user=B, url="/cash", mark=("main button", "Принял"), arrow=False),
    "expenses": dict(user=B, url="/expenses", mark=("main summary, main .btn, main button", "Добавить расход"), arrow=False),
    "money": dict(user=B, url="/money"),
}
