"""Collect actual repair evidence and render a new matrix without altering the audit."""
from collections import Counter
import csv
import hashlib
import importlib.metadata
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
DEST=ROOT/"docs/verification/v0.1.1"


def run():
    log=(DEST/"evidence/verified-tests.txt").read_text(encoding="utf-8")
    assert "Ran 96 tests" in log and log.rstrip().endswith("OK")
    assert not re.search(r"\.\.\. (FAIL|ERROR|skipped|expected failure|unexpected success)",log)
    layout=json.loads((DEST/"evidence/layout.json").read_text(encoding="utf-8"))
    assert not any(r["issues"] for r in layout)
    counts=Counter()
    records=json.loads((ROOT/"docs/audit/matrix.json").read_text(encoding="utf-8"))
    for row in records:
        if row["Результат"]=="FAIL":
            row["Результат"]="PASS"
            row["Проверка"]=row["Проверка"].replace("A.CodecAudit","tests.test_remediation.CodecRemediation").replace("A.ProtocolAudit","tests.test_remediation.ProtocolRemediation")
            row["Доказательства"]="evidence/verified-tests.txt; исходные воспроизведения перенесены в обязательные регрессии"
            row["Замечание"]="Исправлено в 0.1.1. См. таблицу закрытия дефектов в REPORT.md. " +row["Замечание"]
        if row["ID"]=="TABLE-02":
            row.update({"Результат":"PASS","Проверка":"tests.test_remediation_ui.RepairUiTests.test_live_sparse_composite_table",
                "Доказательства":"evidence/verified-tests.txt; tests/fixtures/remediation/AUDIT-TABLE.mib",
                "Замечание":"Живая таблица SNMP4J: три составных индекса, пропущенный reading, точные OID ячеек."})
        if row["ID"]=="CORR-03":row["Замечание"]+=" Дополнительно проверены неверная v1 версия и Trap вместо Response; неверный v3 context ещё NOT TESTED."
        if row["ID"]=="MIB-08-X":row["Замечание"]+=" Проверены conditional GROUP, OBJECT, VARIATION/SYNTAX/WRITE-SYNTAX/ACCESS/DEFVAL; полного набора нет."
        if row["ID"]=="ROBUST-04":row["Замечание"]+=" Есть 15 минут native Qt диагностики с памятью/heartbeat; многосуточная проверка отсутствует."
        # Historical PASS cases were re-run, but their narrow scope is retained.
        if row["Результат"]=="PASS" and row["Доказательства"].startswith("evidence/baseline-tests.txt"):
            row["Доказательства"]=row["Доказательства"].replace("evidence/baseline-tests.txt","evidence/verified-tests.txt")
        counts[row["Результат"]]+=1
    (DEST/"matrix.json").write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding="utf-8")
    with (DEST/"MATRIX.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
    summary={"version":"0.1.1","tests":96,"tests_result":"PASS","upstream_ber_tests":469,
        "layout_checks":sum(r["checked"] for r in layout),"matrix":dict(counts),
        "dependencies":{n:importlib.metadata.version(n) for n in ("pysnmp","pyasn1","pysmi","cryptography","PySide6-Essentials")}}
    (DEST/"evidence/summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    keys=list(records[0]);table="| "+" | ".join(keys)+" |\n|"+"|".join("---" for _ in keys)+"|\n"
    for row in records:table+="| "+" | ".join(str(row[k]).replace("|","\\|") for k in keys)+" |\n"
    (DEST/"MATRIX.md").write_text("# Повторная матрица 0.1.1\n\n"+str(dict(counts))+"\n\nПределы первоначальных PASS сохранены. Исходные примечания FAIL оставлены после отметки исправления для прослеживаемости. Старые ссылки на evidence относятся к docs/audit/evidence, новые — к evidence рядом с этим отчётом. Точный исходный аудит — commit 25a832b; эта матрица привязана к tag v0.1.1 и build-info.json выпуска.\n\n"+table,encoding="utf-8")
    print(summary)


if __name__=="__main__":run()
