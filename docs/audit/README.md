# Воспроизведение аудита

Сначала прочитайте [заключение](REPORT.md), [профиль](PROFILE.md),
[матрицу](MATRIX.md) и [дефекты](FINDINGS.md). Отчёт относится к опубликованному
commit `25a832b`, tag v0.1.0; внутренняя Python-версия 1.0.0 зафиксирована отдельно.

Архив аудита является дополнением к исходникам приложения. Для чистого
воспроизведения клонируйте репозиторий из отчёта, выполните
`git checkout 25a832be718a1cb5b5df590ce0757198c53f56af` и скопируйте содержимое
`Fieldwork-audit/` из архива в корень checkout с сохранением относительных путей.

Ниже команды PowerShell из корня репозитория. Нужны CPython3.14 x64, JDK17+
(`JAVA_HOME` при необходимости), готовая `.venv` по BUILD.md и SNMP4J3.9.6.
Готовое приложение не требует JDK/Python; они нужны лаборатории.
Все сетевые испытания используют loopback и динамические порты, прав администратора
не требуют. Запускайте GUI-тесты последовательно, не закрывайте их окна вручную.

```powershell
./tools/Get-TestPeer.ps1
./.venv/Scripts/python.exe tools/audit_origin.py
./.venv/Scripts/python.exe -m unittest -v tests.test_core tests.test_network tests.test_observations tests.test_ui tests.test_mib_library tests.test_mib_ui
./.venv/Scripts/python.exe tools/run_rfc_audit.py
```

`audit_origin.py` проверяет производственные файлы и готовую portable-папку:
локально нужны существующие `release/Fieldwork-windows-x64.zip` и распакованная
`release/Fieldwork`. Их можно получить из release v0.1.0. Только этот origin-check
и native smoke требуют готового EXE; протокольные source-тесты запускаются без него.

**Код возврата audit runner — 1 при подтверждённых дефектах.** Это ожидаемый
результат исходной версии, не успешный conformance gate. Текстовый unittest вывод
`OK (expected failures=10)` означает воспроизведение зарегистрированных дефектов;
источник статуса — JSON: 15 PASS, 10 FAIL. Из них F07 дважды, всего дефектов9.
Если дефект исправлен, unittest сообщает unexpected success (REVIEW), отчёт требует
пересмотра для нового commit. Не удаляйте `expectedFailure`, чтобы искусственно
сделать отчёт зелёным.

Отдельные воспроизведения:

```powershell
./.venv/Scripts/python.exe -m unittest -v tests.audit_protocol.CodecAudit.test_F07_negative_integer_minimal_ber
./.venv/Scripts/python.exe -m unittest -v tests.audit_protocol.ProtocolAudit.test_F07_negative_integer_independent_decoder
./.venv/Scripts/python.exe -m unittest -v tests.audit_protocol.ProtocolAudit.test_F06_unexpected_source_is_discarded
```

Тестовая fixture — ограниченный симулятор ошибок на штатных PySNMP/pyasn1 codecs,
а не самостоятельная реализация SNMP. `tests/AuditClient.java` компилируется в
`.tools` и декодирует ответы независимым SNMP4J. Пороговые значения/ошибки и
ожидаемые результаты заданы в исходниках тестов.

Опциональные независимые/интерфейсные проверки:

```powershell
./tools/Get-MibReference.ps1
./.venv/Scripts/python.exe tools/check_mib_reference.py
./.venv/Scripts/python.exe tools/check_layout.py
./.venv/Scripts/python.exe tools/smoke_portable.py release/Fieldwork/Fieldwork.exe
```

Сравнение MIB/проверка layout создают JSON в `.qa`; снимки выполненного аудита
включены в `evidence`. Smoke открывает опубликованный EXE с изолированным временным
DPAPI workspace и очищенным runtime environment. Первичная неудача UI Automation
и прошедший повтор сохранены раздельно. Она не замаскирована статусом PASS первого запуска.

Обновление официальных нормативных данных требует интернета, не отправляет файлы проекта:

```powershell
./.venv/Scripts/python.exe tools/audit_rfc_sources.py
./.venv/Scripts/python.exe tools/audit_matrix.py
```

Metadata/errata скачиваются с RFC Editor, TXT остаются в `.qa/rfc`.
Оценки матрицы — результат анализа аудитора, не автоматически вычисляемая
сертификация по числу прошедших тестов. Скрипт матрицы только создаёт CSV/JSON/Markdown
из зафиксированных оценок. После смены production commit потребуется новый анализ.

PCAP в `evidence` открываются Wireshark; nonstandard UDP-порты при необходимости
выберите через **Decode As → SNMP**. `notifications.json` содержит наблюдавшуюся
расшифрованную metadata authPriv, но не ключи. Raw v1/v2c содержит лабораторную
community. Файл F01 содержит один PCAP header: запрос был отклонён до сети.

Для упаковки отчёта, сценариев, исходных fixture и всех трасс:

```powershell
./.venv/Scripts/python.exe tools/package_audit.py
```

Итог — `release/Fieldwork-v0.1.0-RFC-audit.zip` и файл SHA-256 рядом.
Архив аудита не включает новый бинарный выпуск, JAR/JDK или сторонние runtime.
Собственные проверочные сценарии подпадают под корневую MIT LICENSE.
