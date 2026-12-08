"""08.12.2026 (брат): на телефоне уведомления — маленькая плашка вверху, стопка «ещё N», сами уходят через 6 с.
Поведение — в браузере (app.js), здесь проверяем, что нужные части на месте и компьютерный вид не тронут."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "app" / "static"


def test_phone_toasts_parts_present():
    js = (ROOT / "js" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "css" / "layout.css").read_text(encoding="utf-8")
    # телефон: определение, стопка, «ещё N», уход через 6 с, смахивание
    for part in ("matchMedia('(max-width: 899px)')", "toasts-more", "setTimeout(() => away(), 6000)", "touchstart", "dy < -40"):
        assert part in js, part
    phone = css[css.index("@keyframes toast-drop"):]
    assert "@media (max-width: 899px)" in phone
    assert "top: calc(8px + env(safe-area-inset-top))" in phone
    assert ".toasts.stacked .toast:not(.top) { display: none; }" in phone
    # компьютер — как было: справа внизу
    assert "@media (min-width: 900px) { .toasts { bottom: 24px; left: auto; width: 392px; } }" in css
