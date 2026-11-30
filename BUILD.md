# Сборка Fieldwork для Windows x64

Сборка для Ubuntu/Debian выполняется в Linux: `bash build-linux.sh`.
Зависимости, выходные артефакты и статус проверки описаны в [Linux guide](docs/LINUX.md).

Для этой сборки использовались Windows x64 (build 26100), CPython 3.14.6 x64 и PowerShell. Все версии Python-пакетов зафиксированы в `requirements-lock.txt`. Для запуска готовой версии достаточно распаковать portable ZIP.

## Быстрая сборка

Откройте PowerShell в распакованном каталоге `Fieldwork-source`. Установленный Python должен быть доступен через `py -3.14`. Из исходников можно собрать приложение следующей командой.

```powershell
.\build.ps1
```

Скрипт создаёт локальное окружение `.venv`, устанавливает зависимости, компилирует офлайн-каталог MIB, формирует значок и запускает PyInstaller. Папка сборочного EXE — `build/staging/Fieldwork`. Установочные действия в систему для приложения не требуются. В `release` появляются `Fieldwork-0.1.1-windows-x64.zip`, `Fieldwork-0.1.1-source.zip` и `SHA256SUMS-0.1.1.txt`. Упаковщик проверяет AMD64, наличие каталога MIB и контрольные суммы записей ZIP. Рабочие каталоги пользователей в дистрибутив не попадают.

## Запуск из исходников и тесты

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe run.py
```

Для интеграционных тестов нужен JDK 17 или выше с `java` и `javac` в PATH либо с заданным `JAVA_HOME`. Проверено с JDK 21. `Get-TestPeer.ps1` получает фиксированный JAR из Maven Central и проверяет SHA-256. На изолированном стенде можно перенести заранее полученный JAR в `.tools/snmp4j-3.9.6.jar`. Тесты поднимают свои агенты на свободных портах loopback. Они записывают настройки во временные каталоги.

```powershell
.\tools\Get-TestPeer.ps1
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe tools/check_layout.py
.\tools\Get-MibReference.ps1
.\.venv\Scripts\python.exe tools/check_mib_reference.py
.\.venv\Scripts\python.exe tools/soak.py --seconds 120
.\.venv\Scripts\python.exe tools/capture_ui.py
.\.venv\Scripts\python.exe tools/smoke_portable.py build/staging/Fieldwork/Fieldwork.exe
```

Smoke-тест требует разблокированного интерактивного сеанса Windows. Он запускает отдельный процесс EXE, нажимает кнопку через Windows UI Automation и проверяет результат по сохранённой истории. Затем F8 открывает штатное окно опроса, UI Automation задаёт OID и нажимает Start/Stop. Независимый агент подтверждает повторные GET и прекращение опроса. Восемь изображений окна создаются в `docs/screenshots`. Машиночитаемые результаты проверки компоновки и нагрузки создаются в `.qa`. Для 15-минутной нагрузки передайте `tools/soak.py --seconds 900`. [Методика и фактические результаты](TESTING.md)

Для сборки без доступа к PyPI подготовьте колёса на таком же Windows x64/Python и перенесите каталог `wheelhouse` на стенд. Во время сборки передайте путь через переменные pip.

```powershell
.\.venv\Scripts\python.exe -m pip download --only-binary=:all: -r requirements-lock.txt -d wheelhouse
$env:PIP_NO_INDEX = '1'
$env:PIP_FIND_LINKS = (Resolve-Path wheelhouse).Path
.\build.ps1
```

## Устройство проекта

| Файлы | Ответственность |
| --- | --- |
| `run.py`, `fieldwork/window.py`, `fieldwork/runtime.py` | Окно, выбор рабочего пространства, один asyncio-поток для UDP, доставка результатов в поток Qt |
| `fieldwork/network.py`, `fieldwork/domain.py` | Настройка движков PySNMP, валидация, операции, обход, USM и уведомления |
| `fieldwork/mibs.py`, `assets/mibs`, `assets/catalog.json` | Разбор SMI, локальные IMPORTS, построение каталога и индексов таблиц |
| `fieldwork/browser.py`, `widgets.py`, `notifications.py`, `management.py` | Запросы, табличные модели и экспорт, уведомления, профили и история |
| `fieldwork/diagnostics.py`, `presentation.py` | Наблюдение за UDP и PDU, удаление секретов из диагностических полей, PCAP и локализованные пояснения |
| `fieldwork/mib_library.py`, `fieldwork/mib_manager.py` | Офлайн-индекс ASN.1-модулей, граф зависимостей, кэш и групповые действия |
| `fieldwork/storage.py` | CurrentUser DPAPI и атомарная замена файла состояния |
| `fieldwork/observations.py` | Типизированные снимки, маркеры непрерывности и точные разности счётчиков |
| `fieldwork/polling.py`, `fieldwork/comparison.py` | Периодический GET, график QPainter и сопоставление результатов в фоновых задачах |
| `fieldwork/i18n.py`, `assets/i18n` | Ресурсы, язык системы, перепривязка подписей и открытых представлений |
| `tests`, `tools`, `Fieldwork.spec` | Автотесты, независимый агент, инструменты сборки и проверки EXE |

PySNMP выполняет SNMP, USM, discovery, retries и форматирование PDU. pyasn1 предоставляет BER, cryptography предоставляет криптографические примитивы. PySMI обрабатывает SMIv1/SMIv2 и возвращает промежуточные структуры. Импортированные определения используются как данные.

## Добавление языка

Скопируйте `assets/i18n/en.json` в `assets/i18n/<код языка>.json`. Сохраните полный набор ключей, имена подстановок в фигурных скобках и типы форматирования. Укажите самоназвание в `language.native`. Выбор в Settings и сопоставление основного языка Windows берут список языков из файлов каталога. Для стандартных окон Qt потребуется перевод `qtbase_<код>.qm` в каталоге переводов Qt. Английский служит резервным языком. В исходниках передавайте в элементы интерфейса ключ ресурса. Для сообщений, сохраняемых в истории, используйте существующие `pack` и `render` с параметрами. После изменений повторите тесты локализации, компоновки и соберите ZIP.

## Сторонние исходники

В выданном архиве исходников в `qt-sources` и рядом с архивами в `release/qt-sources` находятся соответствующие исходники использованных библиотек Qt и PySide/Shiboken. Скрипт `.\tools\Get-QtSources.ps1` восстанавливает этот комплект по версиям и контрольным суммам. Он нужен при подготовке комплекта для повторного распространения. [Условия распространения и первоисточники](THIRD-PARTY.md)


Для независимой проверки MIB скрипт Get-MibReference.ps1 распаковывает libsmi 0.5.0 из MSYS2 в `.tools` и проверяет SHA-256. Это дополнительный тестовый инструмент. Runtime приложения включает готовую офлайн-библиотеку из 115 MIB. Проверка сравнивает OID, типы и индексы с выгрузкой smidump, сохраняя его диагностические сообщения. [Доработка MIB Manager](docs/MIB_MANAGER.md)

## Локальная зависимость и версия

Команды выполняйте из корня исходников: lock-файл ссылается на включённый `vendor/pyasn1-0.6.5+fieldwork.1-py3-none-any.whl`. Его можно воспроизводимо пересобрать без сети командой `python tools/build_pyasn1.py`, если исходный wheel из vendor/upstream сохранён. Первое получение отсутствующего wheel требует PyPI и проверки SHA-256.

Единый источник версии — fieldwork/__init__.py. prepare_build.py формирует version resource EXE и assets/build-info.json с commit и fingerprint исходников. Автоматические архивы GitHub не включают архивы исходников Qt: для полного комплекта поставки используйте приложенный к выпуску Fieldwork-0.1.1-source.zip.
