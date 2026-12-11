"""Скриншоты для инструкций (10.12.2026): входит в CRM под сотрудником, открывает экран, выделяет нужное, снимает.

Описание одного снимка (словарь в docs/instructions/<папка>/shots.py → SHOTS):
    user    логин (пароль = логин + 123, тестовая база) или None — без входа
    url     адрес экрана, например "/orders"
    size    "pc" (1280×800, по умолчанию) | "wide" (1440×900) | "phone" (390×844)
    do      JS перед снимком (нажать вкладку, раскрыть блок); можно список
    wait    пауза после do, сек (0.5)
    scroll  что прокрутить к середине экрана (селектор или ("селектор", "текст"))
    mark    что обвести красной рамкой: селектор или ("селектор", "текст") — или список; у нескольких — номера 1, 2, 3
    arrow   стрелка к первой рамке (True)
    clip    "view" — весь экран (по умолчанию), "full" — вся страница, "mark" — область вокруг рамок,
            селектор / ("селектор", "текст") — только этот блок
    pad     поля вокруг clip, px (16)
    toasts  показывать всплывающие уведомления (False)
"""
import json
import time
from pathlib import Path

from .cdp import Browser

# 1100 — наряд в одну колонку, текст в PDF крупнее; «wide» — когда нужен весь экран как на большом мониторе
SIZES = {"pc": (1100, 760, False), "wide": (1440, 900, False), "phone": (390, 844, True)}

HELPERS = r"""
window.__find = function (sel, text) {
  const all = [...document.querySelectorAll(sel)].filter(e => e.offsetParent !== null || e.getClientRects().length);
  if (!text) return all[0] || null;
  const t = text.toLowerCase();
  // самый «узкий» элемент с этим текстом
  const txt = e => ((e.innerText || e.value || '') + ' ' + (e.getAttribute('aria-label') || '') + ' ' + (e.title || '')).toLowerCase();
  const hits = all.filter(e => txt(e).includes(t));
  hits.sort((a, b) => (a.innerText || '').length - (b.innerText || '').length);
  return hits[0] || null;
};
window.__mark = function (list, arrow) {
  document.querySelectorAll('.__ins').forEach(e => e.remove());
  const boxes = [];
  list.forEach((q, i) => {
    const el = window.__find(q[0], q[1]);
    if (!el) throw new Error('Не нашёл для рамки: ' + q.join(' / '));
    const r = el.getBoundingClientRect();
    const b = document.createElement('div');
    b.className = '__ins';
    Object.assign(b.style, {position: 'absolute', left: (r.left + scrollX - 6) + 'px', top: (r.top + scrollY - 6) + 'px',
      width: (r.width + 12) + 'px', height: (r.height + 12) + 'px', border: '3px solid #ff2d20', borderRadius: '12px',
      boxShadow: '0 0 0 4px rgba(255,45,32,.22)', zIndex: 2147483000, pointerEvents: 'none', boxSizing: 'border-box'});
    document.body.appendChild(b);
    if (list.length > 1) {
      const n = document.createElement('div');
      n.className = '__ins'; n.textContent = String(i + 1);
      Object.assign(n.style, {position: 'absolute', left: (r.left + scrollX - 18) + 'px', top: (r.top + scrollY - 18) + 'px',
        width: '26px', height: '26px', borderRadius: '50%', background: '#ff2d20', color: '#fff', font: '700 15px/26px Segoe UI, sans-serif',
        textAlign: 'center', zIndex: 2147483001, boxShadow: '0 1px 3px rgba(0,0,0,.35)'});
      document.body.appendChild(n);
    }
    boxes.push({x: r.left + scrollX - 8, y: r.top + scrollY - 8, w: r.width + 16, h: r.height + 16});
  });
  if (arrow && boxes.length) {
    const r = boxes[0];
    const a = document.createElement('div');
    a.className = '__ins';
    // стрелка — только сбоку и только где есть место (сверху вниз она перечёркивает текст)
    const mm = document.querySelector('main'), mr = mm ? mm.getBoundingClientRect() : {left: 0, right: innerWidth};
    const left = r.x - (mr.left + scrollX) > 110, right = (mr.right + scrollX) - (r.x + r.w) > 110;
    if (left || right) {
      const path = '<path d="M2 17 H70" stroke="#ff2d20" stroke-width="7" stroke-linecap="round"/><path d="M62 4 L86 17 L62 30 Z" fill="#ff2d20"/>';
      a.innerHTML = '<svg width="90" height="34" viewBox="0 0 90 34"' + (left ? '' : ' style="transform:scaleX(-1)"') + '>' + path + '</svg>';
      Object.assign(a.style, {position: 'absolute', zIndex: 2147483001, pointerEvents: 'none',
        left: (left ? r.x - 94 : r.x + r.w + 4) + 'px', top: (r.y + r.h / 2 - 17) + 'px'});
      document.body.appendChild(a);
      boxes.push(left ? {x: r.x - 96, y: r.y, w: r.w + 96, h: r.h} : {x: r.x, y: r.y, w: r.w + 96, h: r.h});
    }
  }
  return boxes;
};
window.__box = function (sel, text) {
  const el = window.__find(sel, text);
  if (!el) throw new Error('Не нашёл блок: ' + sel + ' / ' + (text || ''));
  const r = el.getBoundingClientRect();
  return {x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height};
};
"""
QUIET_CSS = """
.toasts, .toasts-pill, .demo-bar { display: none !important; }
*, *::before, *::after { animation-duration: 0s !important; animation-delay: 0s !important; transition: none !important;
  caret-color: transparent !important; }
"""


def _q(x):
    return [x, ""] if isinstance(x, str) else [x[0], x[1]]


class Shooter:
    def __init__(self, base: str, out: Path):
        self.base, self.out = base.rstrip("/"), out
        self.b = Browser()
        self.who = "?"

    def login(self, user):
        if user == self.who:
            return
        self.b.goto(self.base + "/logout", 0.2)
        self.b.call("Network.enable")
        self.b.call("Network.clearBrowserCookies")
        self.b.goto(self.base + "/login", 0.2)
        if user:
            ok = self.b.js(f"""fetch('/login', {{method: 'POST', redirect: 'manual',
                body: new URLSearchParams({{login: {json.dumps(user)}, password: {json.dumps(user + '123')}}})}})
                .then(r => r.type === 'opaqueredirect' || r.status === 303 || r.redirected)""")
            if not ok:
                raise RuntimeError(f"Не вошёл под {user}")
            # окошки уведомлений — как прочитанные и свёрнутые (не мешают на снимках)
            self.b.js("localStorage.clear(); sessionStorage.clear(); true")
        self.who = user

    def take(self, key: str, s: dict) -> Path:
        w, h, mobile = SIZES[s.get("size", "pc")]
        self.b.size(w, h, 2 if mobile else 1.5, mobile)
        base = s.get("base", self.base)   # другая копия CRM (например, с шифрованием — страница подключения)
        if base != self.base:
            self.who = "?"
        self.login(s.get("user"))
        self.b.goto(base + s["url"], s.get("load", 0.8))
        self.b.js(HELPERS + "true")
        css = QUIET_CSS if not s.get("toasts") else QUIET_CSS.split("\n", 2)[2]
        self.b.js(f"(()=>{{const st=document.createElement('style');st.textContent={json.dumps(css)};"
                  "document.head.appendChild(st);return true})()")
        for d in ([s["do"]] if isinstance(s.get("do"), str) else s.get("do", [])):
            self.b.js(HELPERS + f"(async()=>{{{d}}})().then(()=>true)")
            time.sleep(s.get("wait", 0.5))
            self.b.js(HELPERS + "true")
        if s.get("scroll"):
            q = _q(s["scroll"])
            self.b.js(f"(()=>{{const e=__find({json.dumps(q[0])},{json.dumps(q[1])}); if(!e) throw new Error('нет '+{json.dumps(q[0])});"
                      "e.scrollIntoView({block:'center'}); return true})()")
            time.sleep(0.3)
        boxes = []
        if s.get("mark"):
            marks = s["mark"] if isinstance(s["mark"], list) else [s["mark"]]
            boxes = self.b.js(f"__mark({json.dumps([_q(m) for m in marks])}, {json.dumps(s.get('arrow', True))})")
        clip = s.get("clip", "main")
        if clip == "view" and not mobile:   # экран целиком — без левого меню (меню снимаем отдельно: clip="aside")
            clip = "main"
        pad = s.get("pad", 16)
        path = self.out / f"{key}.png"
        if clip == "view":
            self.b.shot(path)
        elif clip == "full":
            self.b.shot(path, full=True)
        elif clip == "main":   # экран без левого меню: от края меню до правого края, высота — один экран
            r = self.b.js("(()=>{const e=document.querySelector('main'); if(!e) return null; const m=e.getBoundingClientRect();"
                          "return {x:m.left+scrollX, y:scrollY, w:m.width}})()")
            if r:
                self.b.shot(path, clip={"x": r["x"], "y": r["y"], "width": r["w"], "height": h})
            else:   # страница без меню (вход, проходная) — весь экран
                self.b.shot(path)
        else:
            if clip == "mark":
                xs = [b["x"] for b in boxes] + [b["x"] + b["w"] for b in boxes]
                ys = [b["y"] for b in boxes] + [b["y"] + b["h"] for b in boxes]
                r = {"x": min(xs), "y": min(ys), "w": max(xs) - min(xs), "h": max(ys) - min(ys)}
            else:
                q = _q(clip)
                r = self.b.js(f"__box({json.dumps(q[0])},{json.dumps(q[1])})")
                for bx in boxes:   # рамка со стрелкой должна попасть в кадр
                    x2, y2 = max(r["x"] + r["w"], bx["x"] + bx["w"]), max(r["y"] + r["h"], bx["y"] + bx["h"])
                    r["x"], r["y"] = min(r["x"], bx["x"]), min(r["y"], bx["y"])
                    r["w"], r["h"] = x2 - r["x"], y2 - r["y"]
            # кадр не заходит на левое меню (иначе в кадре чужие кружки дел)
            left = self.b.js("(()=>{const m=document.querySelector('main'); return m ? m.getBoundingClientRect().left + scrollX : 0})()")
            if r["x"] + r["w"] <= left + 1 or any(bx["x"] < left - 2 for bx in boxes):   # снимаем само меню / рамка на меню
                left = 0
            x, y = max(left, r["x"] - pad), max(0, r["y"] - pad)
            cw = min(w - x, r["x"] + r["w"] + pad - x)
            ch = r["h"] + 2 * pad
            if s.get("maxh"):   # длинный блок — только верх (первые строки)
                ch = min(ch, s["maxh"])
            self.b.shot(path, clip={"x": x, "y": y, "width": cw, "height": ch})
        return path

    def close(self):
        self.b.close()
