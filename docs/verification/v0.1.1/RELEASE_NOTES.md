Исправления по итогам RFC/MIB-аудита: закрыты F01–F09 и A01–A02.

- Корректное BER отрицательных INTEGER; воспроизводимый локальный patch pyasn1 с сохранением BSD-лицензии.
- Проверка endpoint ответа, отдельные SET retries (по умолчанию 0), unknown outcome и явный GET readback.
- Честная полнота WALK, лимиты и сохранение частичных результатов.
- Конфликты OID и выбор MIB-провайдера, Strict/Compatibility, conformance metadata и DISPLAY-HINT.
- RU/EN ресурсы, миграция DPAPI-состояния с резервной копией, единая версия 0.1.1.

Проверено: 96 тестов приложения, 469 upstream BER-тестов, 576 проверок компоновки RU/EN/DPI. Native portable EXE проверен с независимым SNMP4J. За 15 минут нагрузки: 19123 запроса и 2204/2204 подтверждённых Inform.

[Отчёт, PCAP, скриншоты и ограничения](https://github.com/Ivaifer/fieldwork-snmp-browser/blob/v0.1.1/docs/verification/v0.1.1/REPORT.md). Windows 10 LTSC, отдельная чистая машина и многосуточная работа остаются непроверенными. Матрица: 55 PASS, 11 NOT TESTED, 4 N/A.

Для запуска распакуйте **Fieldwork-0.1.1-windows-x64.zip** целиком и откройте `Fieldwork/Fieldwork.exe`. Установка Python/Qt вручную не нужна. Исходники с локальным wheel и соответствующими исходниками Qt включены в **Fieldwork-0.1.1-source.zip**; отчёт с доказательствами — в **Fieldwork-0.1.1-verification.zip**. Контрольные суммы — **SHA256SUMS-0.1.1.txt**, точный commit и версии зависимостей — **build-info.json**.
