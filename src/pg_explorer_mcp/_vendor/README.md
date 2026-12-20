# Зависимости в репозитории

Чистые Python-пакеты, распакованные из wheel-файлов с PyPI, чтобы сервер работал без pip и сети.
У каждого пакета сохранена папка `*.dist-info` с лицензией, а `requirements.txt` перечисляет их точные
версии, как `vendor.txt` у pip.

| Пакет | Версия | Лицензия | Зачем |
|---|---|---|---|
| pg8000 | 1.31.6 | BSD-3-Clause | драйвер PostgreSQL |
| scramp | 1.5.0 | MIT-0 | SCRAM-аутентификация для pg8000; та, что требует pg8000 |
| asn1crypto | 1.5.1 | MIT | нужен scramp |
| python-dateutil | 2.9.0.post0 | Apache-2.0 / BSD-3-Clause | разбор дат в pg8000 |
| six | 1.17.0 | MIT | нужен python-dateutil |
|---|---|---|---|
| pg8000 | 1.31.6 | BSD-3-Clause | драйвер PostgreSQL |
| scramp | 1.5.0 | MIT-0 | SCRAM-аутентификация для pg8000; та, что требует pg8000 |
| asn1crypto | 1.5.1 | MIT | нужен scramp |
| python-dateutil | 2.9.0.post0 | Apache-2.0 / BSD-3-Clause | разбор дат в pg8000 |
| six | 1.17.0 | MIT | нужен python-dateutil |

SHA-256 исходных wheel-файлов:

```
1ffe27af94fa5b37ce6885b98d591dc75562ff076859bf50ca7729af59345a80  pg8000-1.31.6-py3-none-any.whl
8280608f568e81da9e9c9d69cac1331b836622d9b48bf5c5e400e16129c6d1fa  scramp-1.5.0-py3-none-any.whl
db4e40728b728508912cbb3d44f19ce188f218e9eba635821bb4b68564f8fd67  asn1crypto-1.5.1-py2.py3-none-any.whl
a8b2bc7bffae282281c8140a97d3aa9c14da0b136dfe83f850eea9a5f7470427  python_dateutil-2.9.0.post0-py2.py3-none-any.whl
4721f391ed90541fddacab5acf947aa0d3dc7d27b2e1e8eda2be8970586c3274  six-1.17.0-py2.py3-none-any.whl
```

## Уязвимости

`requirements.txt` — манифест pip для графа зависимостей GitHub: по нему GitHub знает, какие версии
вшиты, и Dependabot присылает алерт, когда в одной из них находят уязвимость. Dependabot смотрит на
ветку по умолчанию, `main`: манифест из `develop` он увидит после выпуска, и алерт закроется, когда
исправленная версия попадёт в выпуск. Манифесты в папках вроде `vendor/` и `third_party/` GitHub не читает; `_vendor/` под его
правила не попадает, и `test_vendor.py` за этим следит.

Сами пакеты Dependabot не обновляет: записи `pip` в `.github/dependabot.yml` нет, потому что его PR поменял
бы только манифест и упал бы на `check_vendor.py`.

## Как обновить

Одной командой — она дописывает новые версии в `requirements.txt`, скачивает wheel-файлы с PyPI, сверяет
каждый с SHA-256 из его JSON, заменяет пакеты, переписывает таблицу и хеши выше и в конце зовёт
`check_vendor.py`:

   ```bash
   python3 scripts/update_vendor.py --dry-run pg8000==1.31.6   # только скачать и сверить, ничего не меняя
   python3 scripts/update_vendor.py pg8000==1.31.6             # заменить; без аргументов — версии из манифеста
   ```

Версия без чистого Python-wheel отказывается; файл с чужим хешем не распаковывается. Зависимости
обновляемого пакета вписывайте сами: пакет, покинувший манифест, удаляется, новый получает в таблице
`TODO: зачем` — допишите. Потом прогоните все тесты, включая интеграционные.
Тест `test_vendor.py` (и `python3 scripts/check_vendor.py`) сверяет каждый файл с хешем из
`RECORD` его wheel, а `requirements.txt` — с версиями в `*.dist-info`: ручная правка в
`src/pg_explorer_mcp/_vendor/` или версия, не вписанная в манифест, его уронит.

