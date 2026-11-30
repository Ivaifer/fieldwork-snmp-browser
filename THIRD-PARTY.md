# Библиотеки, исходники и условия распространения

Собственный код и созданные для Fieldwork ресурсы распространяются по лицензии MIT из корневого файла `LICENSE`. В уведомлении используется обозначение правообладателей `Fieldwork SNMP Browser contributors`. Для сторонних библиотек, MIB, текстов RFC и других материалов действуют соответствующие исходные лицензии и уведомления, перечисленные ниже. Они сохраняются при публикации репозитория и выпуске сборок.

## Выбор реализации

Для сравнения рабочих сценариев использовалось руководство iReasoning MIB Browser. Дерево MIB, обход, просмотр таблицы и уведомления служили функциональным ориентиром. Исходный код интерфейса Fieldwork, значок и оформление созданы для этого проекта. [Руководство iReasoning](https://www.ireasoning.com/browser/help.shtml)

Рассматривались C# SNMP Library, SNMP4J и PySNMP. В линейке C# отдельная Pro MIB Library отвечает за работу с MIB. SNMP4J предоставляет независимый Java-движок с USM и уведомлениями. Для поставки выбран PySNMP вместе с PySMI и Qt Widgets. Эта комбинация даёт асинхронный SNMP, офлайн-разбор SMIv1/SMIv2, смену языка в открытом окне и сборку с включённой средой выполнения. Библиотеки и их версии проверены реальным обменом. [Документация C# SNMP](https://docs.lextudio.com/sharpsnmplib/) · [SNMP4J](https://www.snmp4j.org/) · [PySNMP](https://pypi.org/project/pysnmp/) · [PySMI](https://pypi.org/project/pysmi/)

## Компоненты приложения и инструментов

Версии соответствуют этой сборке. Таблица включает прямые и транзитивные зависимости окружения. Пакеты для разработки и тестов перечислены отдельно. В обоих ZIP-каталог `legal/packages` содержит тексты лицензий и уведомления, предоставленные дистрибутивами Python-пакетов.

| Компонент | Версия | Использование | Лицензия |
| --- | --- | --- | --- |
| CPython | 3.14.6 x64 | Интерпретатор, стандартная библиотека, DLL | PSF License и включённые уведомления |
| Qt Core, Gui, Widgets, Network, Svg, плагины изображений, переводы | 6.12.0 | Интерфейс, DPI, список интерфейсов, стандартные диалоги | Для поставляемых модулей выбрана LGPL-3.0. У сторонних частей собственные лицензии |
| PySide6 Essentials, Shiboken6 | 6.12.0 | Привязки Qt к Python | LGPL-3.0-only из вариантов дистрибутива |
| PySNMP | 7.1.34 | Менеджер, USM, Trap и Inform | BSD-2-Clause |
| PySMI | 2.0.0 | Разбор и разрешение MIB | BSD-2-Clause |
| pyasn1 | 0.6.5+fieldwork.1 | ASN.1 и BER | BSD-2-Clause |
| cryptography | 50.0.2 | Криптографический backend | Apache-2.0 или BSD-3-Clause |
| OpenSSL | 3.5.7 в CPython, 4.0.3 в cryptography | Нативные криптографические библиотеки | Apache-2.0 |
| cffi, pycparser | 2.1.1, 3.12 | Нативные привязки и разбор C | MIT-0, BSD-3-Clause соответственно |
| Lark | 1.3.1 | Парсер | MIT |
| Jinja2, MarkupSafe | 3.1.6, 3.0.4 | Зависимости PySMI | BSD-3-Clause |
| requests, urllib3 | 2.34.2, 2.8.0 | Транзитивные зависимости | Apache-2.0, MIT соответственно |
| certifi, charset-normalizer, idna | 2026.11.20, 3.5.3, 3.20 | Транзитивные зависимости | MPL-2.0, MIT, BSD-3-Clause соответственно |
| packaging | 26.4 | Обработка версий пакетов | Apache-2.0 или BSD-2-Clause |
| Microsoft Visual C++ Runtime, Universal CRT | x64 из среды Windows, дистрибутивов Qt и Python | Нативные модули | Microsoft Software License Terms для распространяемых компонентов |

Динамические Qt, PySide и Shiboken находятся в `_internal`. Пользователь может заменить их совместимыми сборками и отлаживать такие изменения. Поставка не ограничивает модификацию библиотек и обратную разработку для отладки этих модификаций. В архиве исходников `qt-sources` содержит соответствующие исходные тексты Qt Base, SVG, Image Formats, Translations и PySide/Shiboken 6.12.0. Код этих библиотек поставляется в исходном виде. [LGPLv3](legal/LGPL-3.0-only.txt) · [GPLv3](legal/GPL-3.0-only.txt) · [Уведомления сторонних компонентов Qt](legal/Qt-third-party.txt) · [Qt и LGPL](https://www.qt.io/development/open-source-lgpl-obligations)

Для воспроизведения комплекта используйте `tools/Get-QtSources.ps1` и хеши в `legal/qt-sources.sha256`. [Исходники Qt Base](https://github.com/qt/qtbase/tree/v6.12.0) · [Исходники Qt for Python](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.0-src/) · [Релиз CPython](https://www.python.org/downloads/release/python-3146/) · [Лицензия OpenSSL](https://github.com/openssl/openssl/blob/openssl-3.5/LICENSE.txt) · [Условия компонентов Microsoft](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files?view=msvc-170)

| Сборка и тестирование | Версия | Лицензия или назначение |
| --- | --- | --- |
| PyInstaller | 6.22.3 | GPL-2.0-or-later со специальным исключением для распространения собранных приложений. Загрузчик входит в EXE |
| pyinstaller-hooks-contrib | 2026.10 | Стандартные hooks GPL-2.0-or-later, runtime hooks Apache-2.0 |
| altgraph, pefile, setuptools | 0.17.5, 2024.8.26, 84.2.1 | MIT |
| pywin32-ctypes | 0.2.3 | BSD-3-Clause |
| SNMP4J | 3.9.6 | Apache-2.0, используется только независимым тестовым стендом |
| JDK | Проверено с 21.0.9 | Внешний инструмент компиляции и запуска тестового агента. JDK не входит в поставку |

## Базовые MIB

| Модуль | Происхождение |
| --- | --- |
| RFC1155-SMI | RFC 1155 |
| RFC-1212 | Определение OBJECT-TYPE из раздела 4 RFC 1212. Добавлена оболочка модуля для IMPORTS |
| RFC1213-MIB | RFC 1213 |
| RFC-1215 | RFC 1215 |
| SNMPv2-SMI, SNMPv2-TC, SNMPv2-CONF | RFC 2578, 2579 и 2580 |
| IF-MIB | RFC 2863 |
| SNMPv2-MIB | RFC 3418 |
| IANAifType-MIB | Реестр IANA, редакция от 17 августа 2022 года |

Поставляемые тексты стандартных модулей, кроме отдельно извлечённого макроса RFC 1212, получены из коллекции Net-SNMP v5.9.4. Исходные RFC с полными авторскими и лицензионными уведомлениями включены в `legal/rfcs`. Для прав IANA/IETF на данные реестров используется посвящение CC0. Условия публикаций RFC приведены в самих документах. [Коллекция Net-SNMP](https://github.com/net-snmp/net-snmp/tree/v5.9.4/mibs) · [Уведомления Net-SNMP](legal/Net-SNMP-COPYING.txt) · [Пояснение IETF Trust о коде](https://trustee.ietf.org/about/faq/) · [Условия реестров IANA](https://www.iana.org/help/licensing-terms) · [CC0](legal/CC0-1.0.txt)

Контроль доступа к данным пользователя реализован через системную Windows DPAPI. Правила authoritative engine и проверки времени соответствуют роли отправителя или получателя SNMPv3. [Microsoft CryptProtectData](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) · [RFC 3414](https://datatracker.ietf.org/doc/html/rfc3414)


## Дополнение стандартной библиотеки MIB

В поставку добавлены 105 модулей, общий состав составляет 115. Полный список, оригинальные источники и SHA-256 находятся в `assets/mib-sources.json`. Дополнения получены из Net-SNMP 5.9.4, коллекции IETF/IANA в libsmi и официального каталога IEEE. Оригинальные определения и уведомления в файлах сохранены. [Список добавлений](docs/MIB_MANAGER.md)

Для коллекции libsmi включён её COPYING. IEEE разрешает воспроизведение опубликованных MIB для использования по назначению. В поставке сохранена копия страницы с разрешением. [COPYING libsmi](legal/libsmi-COPYING.txt) · [Разрешение IEEE](https://1.ieee802.org/mib-modules/) · [Локальная копия](legal/IEEE-MIB-permission.html)

libsmi 0.5.0 и smidump использовались как независимый тестовый инструмент. Они получены из MSYS2 с проверкой SHA-256. Скрипт их получения находится в исходниках, пакет скачивается в `.tools`. [MSYS2 libsmi](https://packages.msys2.org/packages/mingw-w64-x86_64-libsmi)

## Исправление pyasn1 в 0.1.1

В поставку включён локально сопровождаемый wheel pyasn1 0.6.5+fieldwork.1. Исправлена одна строка определения ширины отрицательного Python INTEGER в существующем helper библиотеки; собственный BER-кодировщик не добавлялся. Исходный официальный wheel, его SHA-256 и метаданные PyPI сохранены в vendor/upstream, исправление и способ воспроизводимой сборки — в [vendor/README.md](vendor/README.md). Исходная BSD-лицензия сохранена в обоих wheel и уведомлениях поставки. Это локальная сборка Fieldwork, а не официальный выпуск pyasn1.

## Дополнения для Linux

Linux использует SecretStorage 3.5.0 (BSD-3-Clause, https://github.com/mitya57/secretstorage)
и Jeepney 0.9.0 (MIT, https://gitlab.com/takluyver/jeepney) для доступа к системному
Secret Service. Windows не требует этих пакетов. Упаковщик Linux собирает их
лицензии из метаданных установленных пакетов вместе с лицензиями остальных
закреплённых зависимостей. Системные библиотеки из зависимостей .deb устанавливаются
дистрибутивом. Условия поставки Qt/PySide и соответствующих исходников сохраняются.
