"""Read and update the monthly schedule workbook used by the workbench."""

import hashlib
import json
import os
import re
import tempfile
from calendar import monthrange
from datetime import date, datetime, time
from io import BytesIO
from pathlib import Path
from threading import Lock
from time import sleep
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.xml.constants import MAX_COLUMN

from .columns import digest
from .fields import CHINA, PLATFORMS
from .schedule_rules import HOSTS


PLAN_SHEET = "计划班次"
ACTUAL_SHEET = "实播明细"
PLAN_START = 8
ACTUAL_START = 9
ACTUAL_METADATA_HEADER = "工作台实播元数据 v1"
SOURCE_METADATA_ROW = 6
HASH = re.compile(r"[0-9a-f]{64}")
DAY_START = 15
WEEKDAYS = "一二三四五六日"
DATE_FORMAT = "yyyy-mm-dd"
TIME_FORMAT = "hh:mm:ss"
DATETIME_FORMAT = "mm-dd hh:mm:ss"
REPLACE_RETRY_DELAYS = (0.05, 0.10, 0.20)
WINDOWS_REPLACE_ERRORS = (5, 32, 33)  # Access denied, sharing violation, lock violation.
_write_lock = Lock()


class ScheduleConflictError(ValueError):
    """The workbook changed after it was last loaded."""


class ScheduleWorkbookError(ValueError):
    """The existing workbook cannot be read as a monthly schedule."""


def _read_bytes(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except PermissionError as exc:
        raise PermissionError("无法读取排班表，请关闭 Excel 中的文件后重试。") from exc


def _revision(data):
    return hashlib.sha256(data).hexdigest() if data is not None else ""


def _open(data):
    try:
        return load_workbook(BytesIO(data))
    except (BadZipFile, InvalidFileException, KeyError, ValueError) as exc:
        raise ScheduleWorkbookError("无法读取此排班表，请检查 Excel 文件。") from exc


def _sheets(workbook, month):
    month_number = int(month[-2:])
    try:
        overview = workbook[f"{month_number}月排班"]
        plan = workbook[PLAN_SHEET]
        actual = workbook[ACTUAL_SHEET]
    except KeyError as exc:
        raise ScheduleWorkbookError("排班表缺少月排班、计划班次或实播明细工作表。") from exc
    first_day = _as_date(overview["B15"].value)
    if first_day and first_day.isoformat() != f"{month}-01":
        raise ScheduleWorkbookError("排班表里的日期和所选月份不一致。")
    return overview, plan, actual


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _as_time(value):
    if isinstance(value, datetime):
        return value.time()
    if isinstance(value, time):
        return value
    try:
        return time.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _local_datetime(value, day=None):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, time) and day:
        parsed = datetime.combine(day, value)
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            clock = _as_time(value)
            if day is None or clock is None:
                return None
            parsed = datetime.combine(day, clock)
    else:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(CHINA).replace(tzinfo=None)
    return parsed


def _plan_entries(sheet, month):
    for row, values in enumerate(
        sheet.iter_rows(min_row=PLAN_START, min_col=2, max_col=9, values_only=True), PLAN_START
    ):
        day, _, _, host, start, end, _, note = values
        day = _as_date(day)
        start, end = _as_time(start), _as_time(end)
        if day and day.isoformat().startswith(month) and host in HOSTS and start and end:
            if end <= start:
                raise ScheduleWorkbookError(f"排班 Excel 的「计划班次」第 {row} 行结束时间早于或等于开始时间，请核对。")
            yield row, {
                "date": day.isoformat(), "host": host, "start": start.isoformat(timespec="seconds"),
                "end": end.isoformat(timespec="seconds"), "note": str(note or ""),
            }


def _metadata_column(sheet, *, create=False):
    for cell in sheet[ACTUAL_START - 1][8:]:
        if cell.value == ACTUAL_METADATA_HEADER:
            return cell.column
    if create:
        rightmost_dimension = max((dim.max or column_index_from_string(name)
                                   for name, dim in sheet.column_dimensions.items()), default=0)
        column = max(sheet.max_column, rightmost_dimension, 8) + 1
        if column <= MAX_COLUMN:
            sheet.cell(ACTUAL_START - 1, column, ACTUAL_METADATA_HEADER)
            sheet.column_dimensions[get_column_letter(column)].hidden = True
            return column
    return None


def _metadata_value(cell):
    if not isinstance(cell.value, str):
        return {}
    try:
        value = json.loads(cell.value)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _source_metadata(record):
    key, kind = record.get("source_key"), record.get("source_kind")
    result = {}
    if isinstance(key, str) and HASH.fullmatch(key):
        result["source_key"] = key
    if kind in ("bitable", "sheet"):
        result["source_kind"] = kind
    return result


def _actual_metadata(record):
    platform, session = record.get("platform"), record.get("session")
    result = {}
    if platform in PLATFORMS:
        result["platform"] = platform
    if isinstance(session, str) and HASH.fullmatch(session):
        result["session"] = session
    return result


def _actual_metadata_key(day, host, start, record_id):
    # Keep metadata tied to these cells if only the visible range is edited or reordered.
    return digest([day.isoformat(), str(host or ""), start.isoformat(timespec="seconds") if start else "",
                   str(record_id or "")])


def _actual_entries(sheet, month, metadata_column):
    for row, values in enumerate(
        sheet.iter_rows(min_row=ACTUAL_START, min_col=2, max_col=8, values_only=True), ACTUAL_START
    ):
        day, host, start, end, hours, reason, record_id = values
        day = _as_date(day)
        if not day or not day.isoformat().startswith(month):
            continue
        start, end = _local_datetime(start, day), _local_datetime(end, day)
        reason = str(reason or "")
        if reason == "计入":
            reason = ""
        if host not in HOSTS and not reason:
            reason = "非排班主播"
        record = {
            "id": str(record_id or ""), "date": day.isoformat(), "host": str(host or ""),
            "start": start.isoformat(timespec="seconds") if start else "",
            "end": end.isoformat(timespec="seconds") if end else "",
            "seconds": round(hours * 3600) if isinstance(hours, (int, float)) else 0,
            "reason": reason,
        }
        if metadata_column:
            metadata = _metadata_value(sheet.cell(row, metadata_column))
            if metadata.get("row") == _actual_metadata_key(day, host, start, record_id):
                record.update(_actual_metadata(metadata))
        yield record


def load_month(path: Path, month: str) -> dict:
    """Load source detail, scheduled shifts, and target hours for the selected month."""
    data = _read_bytes(path)
    state = {
        "revision": _revision(data), "exists": data is not None,
        "targets": dict.fromkeys(HOSTS), "shifts": [], "actuals": [], "refreshed_at": "",
        "source": "", "source_key": "", "source_kind": "",
    }
    if data is None:
        return state
    workbook = _open(data)
    try:
        overview, plan, actual = _sheets(workbook, month)
        for row in range(7, 11):
            host = overview[f"B{row}"].value
            hours = overview[f"C{row}"].value
            if host in HOSTS and type(hours) in (int, float):
                state["targets"][host] = hours
        state["shifts"] = sorted(
            (shift for _, shift in _plan_entries(plan, month)),
            key=lambda shift: (shift["date"], shift["start"], shift["host"]),
        )
        metadata_column = _metadata_column(actual)
        state["actuals"] = list(_actual_entries(actual, month, metadata_column))
        source_link = actual["B6"].hyperlink
        if source_link and source_link.target:
            state["source"] = source_link.target
        if metadata_column:
            state.update(_source_metadata(_metadata_value(actual.cell(SOURCE_METADATA_ROW, metadata_column))))
        snapshot_day = _as_date(actual["C5"].value)
        if snapshot_day:
            snapshot_time = _as_time(actual["D5"].value) or time.min
            state["refreshed_at"] = datetime.combine(snapshot_day, snapshot_time, CHINA).isoformat()
        return state
    finally:
        workbook.close()


def _new_workbook(month):
    workbook = Workbook()
    workbook.calculation.calcMode = "autoNoTable"
    workbook.calculation.iterate = True
    workbook.calculation.iterateCount = 100
    workbook.calculation.iterateDelta = 0.001
    number = int(month[-2:])
    heading = f"{month[:4]}年{number}月"
    overview = workbook.active
    overview.title = f"{number}月排班"
    plan = workbook.create_sheet(PLAN_SHEET)
    actual = workbook.create_sheet(ACTUAL_SHEET)

    layout = (
        (overview, f"{heading}直播排班", 14,
         (14, 12, 17, 16, 16, 17, 18, 18, 17)),
        (plan, f"{heading}计划班次", 7, (14, 8, 10, 12, 12, 12, 22, 34)),
        (actual, f"{heading}飞书实播明细", 8, (14, 12, 19, 19, 23, 18, 23)),
    )
    for sheet, title, header_row, widths in layout:
        sheet.sheet_view.showGridLines = False
        sheet.column_dimensions["A"].width = 3
        for column, width in enumerate(widths, 2):
            sheet.column_dimensions[get_column_letter(column)].width = width
        sheet["B2"] = title
        sheet["B2"].font = Font(name="Microsoft YaHei", size=14, bold=True, color="193A38")
        sheet.row_dimensions[2].height = 28
        sheet["B3"] = sheet.title
        sheet.freeze_panes = f"A{header_row + 1}"
        sheet.print_title_rows = f"$1:${header_row}"
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0

    overview["B5"] = "主播工时"
    overview["B13"] = "逐日实播与班次覆盖"
    plan["B5"] = "计划班次可按实际需求填写开始和结束时间。"
    actual["B5"] = "实播读取截至"
    actual["B6"] = "飞书《直播数据登记》"
    headers = (
        (overview, 6, ("主播", "月目标（小时）", "已播（小时）", "实播缺口（小时）",
                       "已排（小时）", "待排（小时）", "月目标说明")),
        (overview, 14, ("日期", "星期", *HOSTS, "实播合计（小时）", "上午计划班次", "下午计划班次")),
        (plan, 7, ("日期", "周", "时段", "主播", "开始", "结束", "计划工时（小时）", "备注")),
        (actual, 8, ("直播日期", "主播", "开始时间", "结束时间", "实际直播时长（小时）",
                     "计入工时", "飞书记录编号")),
    )
    for sheet, row, values in headers:
        sheet.row_dimensions[row].height = 24
        for column, value in enumerate(values, 2):
            cell = sheet.cell(row, column, value)
            cell.fill = PatternFill("solid", fgColor="255653")
            cell.font = Font(name="Microsoft YaHei", bold=True, color="FFFFFF")
            cell.alignment = Alignment(vertical="center", wrap_text=True)

    for row, host in enumerate(HOSTS, 7):
        overview[f"B{row}"] = host
        overview[f"C{row}"].fill = PatternFill("solid", fgColor="EDF5F3")

    validation = DataValidation(type="list", formula1=f'"{",".join(HOSTS)}"', allow_blank=True)
    validation.add("E8:E507")
    plan.add_data_validation(validation)
    return workbook


def _put(cell, value):
    cell.value = value
    if isinstance(value, str) and value.startswith("="):
        cell.data_type = "s"


def _row_values(sheet, row, first_column, values, style_row):
    for column, value in enumerate(values, first_column):
        cell = sheet.cell(row, column)
        if row > style_row and not cell.has_style:
            cell._style = sheet.cell(style_row, column)._style
        _put(cell, value)


def _shift_key(shift):
    return (shift["date"], shift["host"], shift["start"], shift["end"])


def _plan_band(start):
    return "上午" if start.hour < 12 else "下午"


def _write_plans(sheet, month, shifts):
    existing = {row: _shift_key(shift) for row, shift in _plan_entries(sheet, month)}
    available = set(range(PLAN_START, sheet.max_row + 1))
    placements = {}
    for index, shift in enumerate(shifts):
        row = next((row for row, key in existing.items() if row in available and key == _shift_key(shift)), None)
        if row is not None:
            placements[index] = row
            available.remove(row)

    reusable = []
    for row in sorted(available):
        if row in existing:
            for column in (5, 6, 7, 9):
                sheet.cell(row, column).value = None
        if all(sheet.cell(row, column).value is None for column in (5, 6, 7, 9)):
            reusable.append(row)

    for index, shift in enumerate(shifts):
        day = date.fromisoformat(shift["date"])
        start = time.fromisoformat(shift["start"])
        end = time.fromisoformat(shift["end"])
        band = _plan_band(start)
        row = placements.get(index)
        if row is None:
            row = next((r for r in reusable if _as_date(sheet[f"B{r}"].value) == day
                        and sheet[f"D{r}"].value == band), None)
            if row is None:
                row = next((r for r in reusable if sheet[f"B{r}"].value is None), None)
            if row is None:
                row = max(PLAN_START, sheet.max_row + 1)
            else:
                reusable.remove(row)
        _row_values(sheet, row, 2, (day, WEEKDAYS[day.weekday()], band, shift["host"], start, end,
                                    None, shift.get("note") or None), PLAN_START)
        sheet[f"B{row}"].number_format = DATE_FORMAT
        for column in "FG":
            if sheet[f"{column}{row}"].number_format == "General" or start.second or end.second:
                sheet[f"{column}{row}"].number_format = TIME_FORMAT

    for validation in sheet.data_validations.dataValidation:
        if validation.type == "list" and "E8" in validation:
            covered = max(area.max_row for area in validation.ranges if area.min_col <= 5 <= area.max_col)
            if sheet.max_row > covered:
                validation.add(f"E{covered + 1}:E{sheet.max_row}")


def _write_actuals(sheet, state):
    snapshot = _local_datetime(state.get("refreshed_at"))
    if snapshot:
        sheet["C5"] = snapshot.date()
        sheet["C5"].number_format = DATE_FORMAT
        snapshot_time = sheet["D5"]
        if isinstance(snapshot_time.value, str):
            if _as_time(snapshot_time.value) != snapshot.time():
                snapshot_time.value = snapshot.strftime("%H:%M:%S")
        else:
            snapshot_time.value = snapshot.time()
            snapshot_time.number_format = TIME_FORMAT
    source_cell = sheet["B6"]
    if state.get("source") and (not source_cell.hyperlink or source_cell.hyperlink.target != state["source"]):
        source_cell.hyperlink = state["source"]
        if not source_cell.has_style:
            source_cell.style = "Hyperlink"

    actuals = state["actuals"]
    source_metadata = _source_metadata(state)
    row_metadata = [_actual_metadata(record) for record in actuals]
    metadata_column = _metadata_column(sheet, create=bool(source_metadata or any(row_metadata)))
    if metadata_column:
        sheet.cell(SOURCE_METADATA_ROW, metadata_column).value = json.dumps(source_metadata) if source_metadata else None
    for row, record in enumerate(actuals, ACTUAL_START):
        day = date.fromisoformat(record["date"])
        reason = record.get("reason") or ("计入" if record["host"] in HOSTS else "非排班主播")
        start = _local_datetime(record["start"], day)
        values = (day, record["host"], start,
                  _local_datetime(record["end"], day), record["seconds"] / 3600, reason, record["id"])
        _row_values(sheet, row, 2, values, ACTUAL_START)
        if metadata_column:
            metadata = row_metadata[row - ACTUAL_START]
            if metadata:
                metadata["row"] = _actual_metadata_key(day, record["host"], start, record["id"])
            sheet.cell(row, metadata_column).value = json.dumps(metadata, ensure_ascii=False) if metadata else None
        for column, number_format in (("B", DATE_FORMAT), ("D", DATETIME_FORMAT), ("E", DATETIME_FORMAT),
                                      ("F", "0.0000")):
            if sheet[f"{column}{row}"].number_format == "General":
                sheet[f"{column}{row}"].number_format = number_format
    for row in sheet.iter_rows(min_row=ACTUAL_START + len(actuals), min_col=2, max_col=8):
        for cell in row:
            cell.value = None
        if metadata_column:
            sheet.cell(row[0].row, metadata_column).value = None


def _update_formulas(overview, plan, actual, month, state):
    year, month_number = map(int, month.split("-"))
    last_day = monthrange(year, month_number)[1]
    date_last = DAY_START + last_day - 1
    plan_last = max(PLAN_START, plan.max_row)
    actual_last = max(ACTUAL_START + 499, actual.max_row)
    plan_ranges = {col: f"'{PLAN_SHEET}'!${col}${PLAN_START}:${col}${plan_last}" for col in "BDEH"}
    actual_ranges = {col: f"'{ACTUAL_SHEET}'!${col}${ACTUAL_START}:${col}${actual_last}" for col in "BCFG"}
    cutoff = f"'{ACTUAL_SHEET}'!$C$5"
    no_snapshot = f"COUNT({cutoff})=0"
    hours = "0.00"

    for row in range(PLAN_START, plan_last + 1):
        cell = plan[f"H{row}"]
        cell.value = (
            f'=IF(OR(COUNTIF(\'{overview.title}\'!$B$7:$B$10,E{row})=0,'
            f'COUNT(B{row},F{row},G{row})<3,B{row}<DATE({year},{month_number},1),'
            f'B{row}>DATE({year},{month_number},{last_day}),F{row}>=G{row},B{row}+F{row}<NOW()),'
            f'"",24*(G{row}-F{row}))'
        )
        if cell.number_format == "General":
            cell.number_format = hours

    for row, fallback_host in enumerate(HOSTS, 7):
        host = overview[f"B{row}"].value
        if host not in HOSTS:
            host = fallback_host
            overview[f"B{row}"] = host
        target = state["targets"].get(host)
        overview[f"C{row}"].value = target
        if overview[f"H{row}"].value in (None, "无固定目标"):
            overview[f"H{row}"].value = "无固定目标" if target is None else None
        day_column = get_column_letter(4 + HOSTS.index(host))
        overview[f"D{row}"] = f'=IF({no_snapshot},"",SUM({day_column}{DAY_START}:{day_column}{date_last}))'
        overview[f"E{row}"] = f'=IF(OR({no_snapshot},COUNT(C{row})=0),"",MAX(0,C{row}-D{row}))'
        overview[f"F{row}"] = f'=SUMIFS({plan_ranges["H"]},{plan_ranges["E"]},B{row})'
        overview[f"G{row}"] = f'=IF(OR({no_snapshot},COUNT(C{row})=0),"",MAX(0,ROUND(E{row}-F{row},10)))'
        for column in "CDEFG":
            if overview[f"{column}{row}"].number_format == "General":
                overview[f"{column}{row}"].number_format = hours

    for number in range(1, last_day + 1):
        row = DAY_START + number - 1
        day = date(year, month_number, number)
        overview[f"B{row}"] = day
        overview[f"B{row}"].number_format = DATE_FORMAT
        overview[f"C{row}"] = f"周{WEEKDAYS[day.weekday()]}"
        guard = f'OR({no_snapshot},$B{row}>{cutoff})'
        for column in "DEFG":
            overview[f"{column}{row}"] = (
                f'=IF({guard},"",SUMIFS({actual_ranges["F"]},{actual_ranges["B"]},$B{row},'
                f'{actual_ranges["C"]},{column}$14,{actual_ranges["G"]},"计入"))'
            )
        overview[f"H{row}"] = f'=IF({guard},"",SUM(D{row}:G{row}))'
        for column in "DEFGH":
            if overview[f"{column}{row}"].number_format == "General":
                overview[f"{column}{row}"].number_format = hours
        for column, band in (("I", "上午"), ("J", "下午")):
            overview[f"{column}{row}"] = (
                f'=IF($B{row}<INT(NOW()),"",COUNTIFS({plan_ranges["B"]},$B{row},'
                f'{plan_ranges["D"]},"{band}",{plan_ranges["H"]},">0"))'
            )

    snapshot = _local_datetime(state.get("refreshed_at"))
    overview["B11"] = (
        f"飞书实播截至 {snapshot:%Y-%m-%d %H:%M:%S}。工时按飞书实际直播时长加总，排除备注标有【不计工时】的场次。"
        if snapshot else "实播数据待刷新。工时按飞书实际直播时长加总。"
    )


def _check_save_destination(path, expected_revision):
    if path.with_name("~$" + path.name).exists():
        raise PermissionError()
    if _revision(_read_bytes(path)) != expected_revision:
        raise ScheduleConflictError("写入期间 Excel 排班表已更新，请重新载入月份后再保存。")


def _replace_workbook(temporary, path, expected_revision):
    for delay in (*REPLACE_RETRY_DELAYS, None):
        _check_save_destination(path, expected_revision)
        try:
            os.replace(temporary, path)
            return
        except PermissionError as exc:
            if delay is None or getattr(exc, "winerror", None) not in WINDOWS_REPLACE_ERRORS:
                raise
            sleep(delay)


def save_month(path: Path, month: str, state: dict) -> str:
    """Replace the selected workbook only if its reviewed revision is still current."""
    with _write_lock:
        current = _read_bytes(path)
        if state["revision"] != _revision(current):
            raise ScheduleConflictError("Excel 排班表已由其他操作更新，请重新载入月份后再保存。")
        workbook = _open(current) if current is not None else _new_workbook(month)
        temporary = None
        try:
            overview, plan, actual = _sheets(workbook, month)
            _write_plans(plan, month, state["shifts"])
            _write_actuals(actual, state)
            _update_formulas(overview, plan, actual, month, state)
            workbook.calculation.fullCalcOnLoad = True

            if path.with_name("~$" + path.name).exists():
                raise PermissionError()
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=".tmp", dir=path.parent)
            temporary = Path(temp_name)
            with os.fdopen(fd, "w+b") as stream:
                workbook.save(stream)
                stream.flush()
                os.fsync(stream.fileno())
                stream.seek(0)
                revision = _revision(stream.read())

            if current is None:
                _check_save_destination(path, state["revision"])
                try:
                    os.link(temporary, path)
                except FileExistsError as exc:
                    raise ScheduleConflictError("此月份的 Excel 排班表已创建，请重新载入。") from exc
            else:
                _replace_workbook(temporary, path, state["revision"])
            return revision
        except PermissionError as exc:
            raise PermissionError("无法保存排班表，请关闭 Excel 或 WPS 中的文件后重试。") from exc
        finally:
            workbook.close()
            if temporary is not None:
                temporary.unlink(missing_ok=True)
