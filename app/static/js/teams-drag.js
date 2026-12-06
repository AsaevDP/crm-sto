// «Как устроена СТО → Команды» (06.12.2026, брат): плитку запчастиста / мастера перетаскивают мышкой или пальцем
// в другую команду (белое окно менеджера) или в «Без команды». Просто нажали без движения — открывается окошко человека.
// Сохраняет POST /settings/structure/team, потом страница перерисовывается на том же месте (crmReload).
(function () {
  const MOVE = 6;   // столько пикселей нужно сдвинуть, чтобы это было перетаскивание, а не нажатие
  let drag = null;

  function zoneAt(x, y) {
    const el = document.elementFromPoint(x, y);
    return el ? el.closest('.og-drop') : null;
  }

  function clear() {
    document.querySelectorAll('.og-drop.og-over').forEach(z => z.classList.remove('og-over'));
  }

  function finish(ev) {
    if (!drag) return;
    const d = drag;
    drag = null;
    document.body.classList.remove('og-dragging');
    clear();
    if (d.ghost) d.ghost.remove();
    d.card.classList.remove('og-lifted');
    if (!d.moved) return;   // это было нажатие — пусть сработает ссылка
    d.card.dataset.justDragged = '1';
    setTimeout(() => { delete d.card.dataset.justDragged; }, 400);
    const zone = ev && ev.type !== 'pointercancel' ? zoneAt(ev.clientX, ev.clientY) : null;
    if (!zone || zone === d.from) return;
    const body = new URLSearchParams({ user_id: d.card.dataset.drag, team: zone.dataset.team || '' });
    zone.classList.add('og-saving');
    fetch('/settings/structure/team', { method: 'POST', body, headers: { 'x-requested-with': 'fetch' } })
      .then(r => r.json().catch(() => ({ ok: false })))
      .then(j => {
        if (!j.ok) { zone.classList.remove('og-saving'); alert(j.error || 'Не получилось сохранить'); return; }
        (window.crmReload || (() => location.reload()))();
      })
      .catch(() => { zone.classList.remove('og-saving'); alert('Нет связи с CRM'); });
  }

  document.addEventListener('pointerdown', ev => {
    const card = ev.target.closest('[data-drag]');
    if (!card || ev.button > 0) return;
    drag = { card, from: card.closest('.og-drop'), x: ev.clientX, y: ev.clientY, moved: false, ghost: null, id: ev.pointerId };
  });

  document.addEventListener('pointermove', ev => {
    if (!drag || ev.pointerId !== drag.id) return;
    const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
    if (!drag.moved) {
      if (Math.abs(dx) < MOVE && Math.abs(dy) < MOVE) return;
      drag.moved = true;
      const r = drag.card.getBoundingClientRect();
      const g = drag.card.cloneNode(true);
      g.classList.add('og-ghost');
      g.removeAttribute('href');
      g.style.width = r.width + 'px';
      drag.dx = drag.x - r.left; drag.dy = drag.y - r.top;
      document.body.appendChild(g);
      drag.ghost = g;
      drag.card.classList.add('og-lifted');
      document.body.classList.add('og-dragging');
    }
    ev.preventDefault();
    drag.ghost.style.transform = `translate(${ev.clientX - drag.dx}px, ${ev.clientY - drag.dy}px) rotate(-2deg)`;
    const z = zoneAt(ev.clientX, ev.clientY);
    clear();
    if (z && z !== drag.from) z.classList.add('og-over');
  }, { passive: false });

  document.addEventListener('pointerup', finish);
  document.addEventListener('pointercancel', finish);
  // после перетаскивания ссылка плитки не открывается
  document.addEventListener('click', ev => {
    const card = ev.target.closest('[data-drag]');
    if (card && card.dataset.justDragged) { ev.preventDefault(); ev.stopPropagation(); }
  }, true);
  // браузер не тащит ссылку сам (иначе вместо нашей плитки — картинка ссылки)
  document.addEventListener('dragstart', ev => { if (ev.target.closest && ev.target.closest('[data-drag]')) ev.preventDefault(); });
})();
