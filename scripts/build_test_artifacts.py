"""Build the Excel test-case/result workbook from evidence JSON files.

Requires openpyxl. Example:
    python scripts/build_test_artifacts.py
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "evidence" / "test_results.json"
UI_RESULTS = ROOT / "evidence" / "ui_smoke_results.json"
OUTPUT = ROOT / "docs" / "测试用例.xlsx"

MODULE_ORDER = ["AUTH", "CAT", "ORD", "FLOW", "SEC", "ADM", "CONC"]
MODULE_TEXT = {
    "AUTH": "认证与账号",
    "CAT": "店铺与菜单",
    "ORD": "下单 / 支付 / 取消",
    "FLOW": "订单状态流转",
    "SEC": "权限与数据安全",
    "ADM": "运营统计",
    "CONC": "并发与幂等",
}
RESULT_TEXT = {"passed": "通过", "failed": "失败", "skipped": "跳过"}

HEADER_FILL = PatternFill("solid", fgColor="146C43")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
TITLE_FONT = Font(color="146C43", bold=True, size=16)
PASS_FILL = PatternFill("solid", fgColor="E8F4EC")
FAIL_FILL = PatternFill("solid", fgColor="FDE8E4")
THIN = Side(style="thin", color="D9D2C5")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
CENTER = Alignment(horizontal="center", vertical="center")
LEFT = Alignment(vertical="center", wrap_text=True)


def case_prefix(case_id: str) -> str:
    match = re.match(r"TC-([A-Z]+)-", case_id)
    return match.group(1) if match else "?"


def case_number(case_id: str) -> int:
    match = re.search(r"-(\d+)$", case_id)
    return int(match.group(1)) if match else 0


def build_case_sheet(workbook: Workbook, results: dict) -> Counter:
    sheet = workbook.create_sheet("用例明细")
    headers = ["序号", "用例编号", "模块", "用例标题", "自动化脚本", "执行结果", "耗时(秒)"]
    sheet.append(headers)
    for cell in sheet[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = CENTER
        cell.border = BORDER
    sheet.freeze_panes = "A2"

    tests = results["tests"]
    tests.sort(key=lambda item: (MODULE_ORDER.index(case_prefix(item["case_id"])) if case_prefix(item["case_id"]) in MODULE_ORDER else 99, case_number(item["case_id"])))
    module_counts: Counter = Counter()
    for index, test in enumerate(tests, start=1):
        case_id = test["case_id"]
        prefix = case_prefix(case_id)
        module_counts[prefix] += 1
        outcome = test["outcome"]
        sheet.append(
            [
                index,
                case_id,
                MODULE_TEXT.get(prefix, prefix),
                test["title"],
                test["nodeid"],
                RESULT_TEXT.get(outcome, outcome),
                test["duration_seconds"],
            ]
        )
        row = sheet.max_row
        for col in range(1, len(headers) + 1):
            cell = sheet.cell(row=row, column=col)
            cell.border = BORDER
            if col in (1, 2, 6, 7):
                cell.alignment = CENTER
            else:
                cell.alignment = LEFT
        result_cell = sheet.cell(row=row, column=6)
        result_cell.fill = PASS_FILL if outcome == "passed" else FAIL_FILL if outcome == "failed" else PatternFill()

    widths = [6, 14, 20, 46, 58, 10, 10]
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.auto_filter.ref = f"A1:G{sheet.max_row}"
    return module_counts


def build_summary_sheet(workbook: Workbook, results: dict, module_counts: Counter, ui_results: dict | None):
    sheet = workbook.active
    sheet.title = "汇总"
    sheet.merge_cells("A1:E1")
    sheet["A1"] = "校园点餐配送系统 · 自动化测试执行结果"
    sheet["A1"].font = TITLE_FONT
    sheet["A1"].alignment = Alignment(horizontal="left", vertical="center")
    sheet.row_dimensions[1].height = 28

    total = results["total"]
    passed = results["passed"]
    rate = f"{(passed / total * 100):.2f}%" if total else "0.00%"
    rows = [
        ("生成时间（UTC）", results["generated_at"]),
        ("测试环境", f"Python {results['python']} · SQLite · Windows"),
        ("自动化用例总数", total),
        ("通过", passed),
        ("失败", results["failed"]),
        ("跳过", results["skipped"]),
        ("通过率", rate),
        ("用例明细", "见「用例明细」工作表"),
    ]
    for offset, (label, value) in enumerate(rows, start=3):
        sheet.cell(row=offset, column=1, value=label).font = Font(bold=True)
        sheet.cell(row=offset, column=2, value=value)

    start = 12
    sheet.cell(row=start, column=1, value="模块").font = HEADER_FONT
    sheet.cell(row=start, column=2, value="用例数").font = HEADER_FONT
    sheet.cell(row=start, column=3, value="通过").font = HEADER_FONT
    sheet.cell(row=start, column=4, value="通过率").font = HEADER_FONT
    for col in range(1, 5):
        cell = sheet.cell(row=start, column=col)
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = BORDER
    by_module: dict[str, dict[str, int]] = {}
    for test in results["tests"]:
        prefix = case_prefix(test["case_id"])
        by_module.setdefault(prefix, {"total": 0, "passed": 0})
        by_module[prefix]["total"] += 1
        if test["outcome"] == "passed":
            by_module[prefix]["passed"] += 1
    row = start + 1
    for prefix in MODULE_ORDER:
        stats = by_module.get(prefix, {"total": 0, "passed": 0})
        sheet.cell(row=row, column=1, value=MODULE_TEXT.get(prefix, prefix)).border = BORDER
        sheet.cell(row=row, column=2, value=stats["total"]).border = BORDER
        sheet.cell(row=row, column=3, value=stats["passed"]).border = BORDER
        sheet.cell(
            row=row,
            column=4,
            value=f"{(stats['passed'] / stats['total'] * 100):.1f}%" if stats["total"] else "—",
        ).border = BORDER
        row += 1

    if ui_results:
        row += 1
        sheet.cell(row=row, column=1, value="UI 冒烟").font = Font(bold=True)
        sheet.cell(
            row=row,
            column=2,
            value=f"{ui_results['passed']}/{ui_results['total']} 通过（{ui_results.get('browser', 'Selenium')}）",
        )
        sheet.cell(row=row + 1, column=1, value="UI 冒烟明细").font = Font(bold=True)
        sheet.cell(row=row + 1, column=2, value="见「UI冒烟」工作表")

    sheet.column_dimensions["A"].width = 24
    sheet.column_dimensions["B"].width = 46
    sheet.column_dimensions["C"].width = 12
    sheet.column_dimensions["D"].width = 12
    sheet.column_dimensions["E"].width = 12


def build_ui_sheet(workbook: Workbook, ui_results: dict):
    sheet = workbook.create_sheet("UI冒烟")
    sheet.merge_cells("A1:E1")
    sheet["A1"] = "Selenium 端到端冒烟执行结果"
    sheet["A1"].font = TITLE_FONT
    info = f"浏览器：{ui_results.get('browser', '')} · 结果：{ui_results['passed']}/{ui_results['total']} 通过 · 时间（UTC）：{ui_results.get('generated_at', '')}"
    sheet["A2"] = info
    headers = ["序号", "步骤编号", "步骤标题", "结果", "耗时(秒)"]
    sheet.append([])
    sheet.append(headers)
    header_row = sheet.max_row
    for cell in sheet[header_row]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = CENTER
        cell.border = BORDER
    for index, step in enumerate(ui_results["steps"], start=1):
        sheet.append(
            [
                index,
                step["case_id"],
                step["title"],
                RESULT_TEXT.get(step["outcome"], step["outcome"]),
                step["duration_seconds"],
            ]
        )
        row = sheet.max_row
        for col in range(1, 6):
            cell = sheet.cell(row=row, column=col)
            cell.border = BORDER
            cell.alignment = CENTER if col in (1, 2, 4, 5) else LEFT
        if step["outcome"] == "passed":
            sheet.cell(row=row, column=4).fill = PASS_FILL
    sheet.freeze_panes = f"A{header_row + 1}"
    for col, width in zip("ABCDE", [6, 12, 46, 10, 12]):
        sheet.column_dimensions[col].width = width


def main():
    results = json.loads(RESULTS.read_text(encoding="utf-8"))
    ui_results = json.loads(UI_RESULTS.read_text(encoding="utf-8")) if UI_RESULTS.exists() else None
    workbook = Workbook()
    module_counts = build_case_sheet(workbook, results)
    build_summary_sheet(workbook, results, module_counts, ui_results)
    if ui_results:
        build_ui_sheet(workbook, ui_results)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(OUTPUT)
    print(f"wrote {OUTPUT} ({results['total']} API cases, {ui_results['total'] if ui_results else 0} UI steps)")


if __name__ == "__main__":
    main()
