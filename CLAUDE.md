# business-model-radar

Тестовое задание. Ответы и тексты для пользователя — по-русски.

- Выход — одна статическая страница `docs/index.html`, генерируется Jinja-шаблоном
  `src/bmr/templates/index.html.j2`. Это переопределяет глобальные frontend-rules (Next.js,
  folder-per-component): фреймворка нет намеренно. Из них остаются дизайн-токены в CSS-переменных
  и безопасность (autoescape, только http(s)-ссылки).
- Не коммитить и не пушить без явной команды Олега. Секреты — только через env.
- Дизайн: `docs/specs/2026-12-07-business-model-radar-design.md`.
- Проверка: `uv run ruff check . && uv run pytest`.
