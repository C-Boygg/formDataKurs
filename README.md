# Маршрутная сеть и расписание рейсов

Курсовой проект по формализованным моделям данных. Это консольная программа на Python и SQLite для работы с расписанием междугородних автобусов. Данные в примерах учебные, а не реальные.

## Как запустить

Нужны Python 3.11+ и SQLite 3.37+ в составе модуля `sqlite3`. Ставить пакеты не нужно. Если в Windows нет команды `python`, используй `py -3`.

```bash
git clone https://github.com/C-Boygg/formDataKurs.git
cd formDataKurs
python main.py --db demo.db load
python main.py --db demo.db query 4 --trip T002
python main.py --db demo.db query 5 --origin S02 --destination S03 --day 2026-12-02
python main.py --db demo.db analytics
```

Загрузятся 7 позиций маршрутов и 4 рейса. Рейс T999 специально ссылается на несуществующий маршрут и будет отклонён. В примере T002 выезжает из Москвы 1 декабря в 23:30, а из Клина можно уехать на нём 2 декабря в 01:05.

## Проверка и выгрузка

```bash
python -m unittest discover -s tests -v
python main.py benchmark
python main.py --db demo.db status T001 cancelled --simulate-failure
python main.py --db demo.db status T001 cancelled
python main.py --db demo.db export demo-export.json
```

Первый вызов `status` специально завершается ошибкой: статус и журнал не меняются. Второй отменяет рейс и записывает событие. `export` пишет рейсы и журнал в новый JSON, не перезаписывая существующие файлы. Чтобы повторить пример с нуля, укажи другие имена базы и JSON.

Список аргументов: `python main.py query --help`. Номера запросов соответствуют порядку в `queries.sql`: выборки 1–10 доступны через `query`, операции 11–12 выполняются вместе через `status`.

## Что где

- `main.py` — импорт, команды и проверка работы индекса.
- `schema.sql`, `queries.sql`, `analytics.sql` — таблицы, запросы и аналитические представления.
- `data/`, `tests/` — учебные данные и тесты.
- `docs/`, `results/` — схемы и результаты контрольного прогона.
