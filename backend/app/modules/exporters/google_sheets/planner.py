from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
import hashlib
import json
from typing import Any

INTERNAL_ROW_KEY_HEADER = "_fliphq_row_key"
GOOGLE_SHEETS_HARD_CELL_CAP = 10_000_000
GOOGLE_SHEETS_SAFE_CELL_CEILING = 9_500_000
GOOGLE_SHEETS_WARN_CELL_THRESHOLD = 8_000_000
MAX_ROWS_PER_BATCH = 2_000
MAX_BYTES_PER_BATCH = 1_500_000  # Below Google's 2 MB recommended request limit


class SpreadsheetCellLimitExceededError(RuntimeError):
    """Raised when projected export rows would push a workbook past the safe 9.5M cell ceiling."""


@dataclass(frozen=True)
class ColumnMappingSpec:
    source_field_name: str
    target_column_header: str
    column_index: int  # 1-based relative to user columns (Column 0 is always _fliphq_row_key)
    format_type: str = "TEXT"  # TEXT | NUMBER | CURRENCY | PERCENT | ISO_DATE


@dataclass(frozen=True)
class OutgoingSheetRow:
    grain_hash: str
    values_by_field: dict[str, Any]


@dataclass(frozen=True)
class PlannedBatchOperation:
    batch_seq: int
    operation: str  # "UPDATE" | "APPEND"
    target_range: str
    values: list[list[Any]]
    first_row_key: str
    last_row_key: str
    payload_checksum: str


@dataclass
class SheetIndexScanResult:
    key_to_first_row_num: dict[str, int] = field(default_factory=dict)
    duplicate_key_rows: dict[str, list[int]] = field(default_factory=dict)

    @property
    def duplicate_keys_count(self) -> int:
        return sum(len(rows) for rows in self.duplicate_key_rows.values())


@dataclass
class SheetExportPlan:
    header_row: list[str]
    batches: list[PlannedBatchOperation]
    rows_source_total: int
    rows_unchanged_skipped: int
    rows_updated: int
    rows_appended: int
    duplicate_keys_warned: int
    duplicate_key_details: dict[str, list[int]]


def make_internal_row_key(grain_hash: str) -> str:
    """Stable 36-char internal row identifier stored in Column A (`_fliphq_row_key`)."""
    if len(grain_hash) < 32:
        raise ValueError("grain_hash must be at least 32 hex chars")
    return f"fk1:{grain_hash[:32]}"


def col_index_to_a1_letter(zero_based_col: int) -> str:
    """Convert 0-based column index to A1 notation letters (0 -> A, 25 -> Z, 26 -> AA)."""
    if zero_based_col < 0:
        raise ValueError("Column index must be non-negative")
    result = []
    idx = zero_based_col
    while idx >= 0:
        idx, rem = divmod(idx, 26)
        result.append(chr(ord("A") + rem))
        idx -= 1
    return "".join(reversed(result))


def serialize_raw_cell_value(val: Any, format_type: str) -> str | int | float:
    """
    Serializes values strictly for `valueInputOption='RAW'`.

    Because `RAW` mode never evaluates formulas, untrusted campaign/ad names like
    `=IMPORTDATA(...)` or `+cmd|...` are stored literally as inert strings without
    corrupting string IDs (`120210948576120001`) into scientific notation floats.
    """
    if val is None:
        return ""
    if isinstance(val, date):
        return val.isoformat()
    if format_type in ("NUMBER", "CURRENCY", "PERCENT"):
        if isinstance(val, int):
            return val
        if isinstance(val, (Decimal, float)):
            return float(val)
    return str(val)


def scan_sheet_key_column(col_a_values_from_row_2: list[list[Any]]) -> SheetIndexScanResult:
    """
    Scans Column A (`_fliphq_row_key` starting at row 2) to map keys to 1-based sheet row numbers.
    If a user manually copy-pastes rows creating duplicate keys, binds updates to the FIRST row
    and records all duplicate row numbers for warning logs without crashing or re-appending.
    """
    scan = SheetIndexScanResult()
    for offset, row_cells in enumerate(col_a_values_from_row_2):
        sheet_row_num = offset + 2
        if not row_cells:
            continue
        raw_key = str(row_cells[0]).strip()
        if not raw_key.startswith("fk1:"):
            continue
        if raw_key not in scan.key_to_first_row_num:
            scan.key_to_first_row_num[raw_key] = sheet_row_num
        else:
            scan.duplicate_key_rows.setdefault(raw_key, []).append(sheet_row_num)
    return scan


def verify_workbook_cell_budget(
    existing_workbook_cells: int,
    rows_to_append: int,
    total_columns_on_tab: int,
) -> bool:
    """
    Validates projected cell growth against Google Sheets' 10M cell workbook cap.
    Returns True if warning threshold (8.0M) is crossed; raises if safe ceiling (9.5M) is exceeded.
    """
    projected_total = existing_workbook_cells + (max(0, rows_to_append) * max(1, total_columns_on_tab))
    if projected_total > GOOGLE_SHEETS_SAFE_CELL_CEILING:
        raise SpreadsheetCellLimitExceededError(
            f"Projected workbook cells ({projected_total:,}) exceeds FlipHQ safe ceiling "
            f"({GOOGLE_SHEETS_SAFE_CELL_CEILING:,} / {GOOGLE_SHEETS_HARD_CELL_CAP:,} Google Sheets limit)"
        )
    return projected_total >= GOOGLE_SHEETS_WARN_CELL_THRESHOLD


def _checksum_rows(values: list[list[Any]]) -> str:
    encoded = json.dumps(values, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_sheet_export_plan(
    *,
    worksheet_name: str,
    write_mode: str,
    mappings: list[ColumnMappingSpec],
    outgoing_rows: list[OutgoingSheetRow],
    existing_col_a_from_row_2: list[list[Any]],
    existing_row_snapshots: dict[int, list[Any]] | None = None,
    existing_workbook_cells: int = 0,
) -> SheetExportPlan:
    """
    Builds a deterministic, chunked, idempotent RAW write plan:
    - Column A (index 0) is always `_fliphq_row_key`.
    - Mapped columns occupy bounded columns B..{LastMappedCol}, preserving any user formula
      columns to the right!
    - Coalesces adjacent row updates into contiguous A1 ranges to conserve the 60 req/min quota.
    """
    ordered_mappings = sorted(mappings, key=lambda m: m.column_index)
    header_row = [INTERNAL_ROW_KEY_HEADER] + [m.target_column_header for m in ordered_mappings]
    last_col_letter = col_index_to_a1_letter(len(header_row) - 1)

    scan = (
        scan_sheet_key_column(existing_col_a_from_row_2)
        if write_mode.upper() == "UPSERT"
        else SheetIndexScanResult()
    )
    snapshots = existing_row_snapshots or {}

    updates_by_row: list[tuple[int, str, list[Any]]] = []
    appends: list[tuple[str, list[Any]]] = []
    seen_in_current_plan: set[str] = set()
    unchanged_skipped = 0

    for item in outgoing_rows:
        row_key = make_internal_row_key(item.grain_hash)
        if row_key in seen_in_current_plan:
            continue
        seen_in_current_plan.add(row_key)

        serialized_row: list[Any] = [row_key] + [
            serialize_raw_cell_value(item.values_by_field.get(m.source_field_name), m.format_type)
            for m in ordered_mappings
        ]

        if write_mode.upper() == "UPSERT" and row_key in scan.key_to_first_row_num:
            target_row_num = scan.key_to_first_row_num[row_key]
            if snapshots.get(target_row_num) == serialized_row:
                unchanged_skipped += 1
                continue
            updates_by_row.append((target_row_num, row_key, serialized_row))
        else:
            appends.append((row_key, serialized_row))

    verify_workbook_cell_budget(
        existing_workbook_cells=existing_workbook_cells,
        rows_to_append=len(appends),
        total_columns_on_tab=len(header_row),
    )

    batches: list[PlannedBatchOperation] = []
    seq = 1

    # Coalesce contiguous row updates (e.g., rows 5, 6, 7 -> 'Sheet1'!A5:F7)
    updates_by_row.sort(key=lambda t: t[0])
    idx = 0
    while idx < len(updates_by_row):
        start_row, first_key, first_vals = updates_by_row[idx]
        block_values = [first_vals]
        last_row = start_row
        last_key = first_key
        approx_bytes = len(json.dumps(first_vals))
        idx += 1

        while idx < len(updates_by_row):
            next_row, next_key, next_vals = updates_by_row[idx]
            row_bytes = len(json.dumps(next_vals))
            if (
                next_row == last_row + 1
                and len(block_values) < MAX_ROWS_PER_BATCH
                and (approx_bytes + row_bytes) <= MAX_BYTES_PER_BATCH
            ):
                block_values.append(next_vals)
                last_row = next_row
                last_key = next_key
                approx_bytes += row_bytes
                idx += 1
            else:
                break

        a1_range = f"'{worksheet_name}'!A{start_row}:{last_col_letter}{last_row}"
        batches.append(
            PlannedBatchOperation(
                batch_seq=seq,
                operation="UPDATE",
                target_range=a1_range,
                values=block_values,
                first_row_key=first_key,
                last_row_key=last_key,
                payload_checksum=_checksum_rows(block_values),
            )
        )
        seq += 1

    # Chunk appends within row & byte limits
    app_idx = 0
    while app_idx < len(appends):
        chunk_rows: list[list[Any]] = []
        first_key = appends[app_idx][0]
        last_key = first_key
        approx_bytes = 0

        while app_idx < len(appends) and len(chunk_rows) < MAX_ROWS_PER_BATCH:
            r_key, r_vals = appends[app_idx]
            row_bytes = len(json.dumps(r_vals))
            if chunk_rows and (approx_bytes + row_bytes) > MAX_BYTES_PER_BATCH:
                break
            chunk_rows.append(r_vals)
            last_key = r_key
            approx_bytes += row_bytes
            app_idx += 1

        a1_table_anchor = f"'{worksheet_name}'!A1:{last_col_letter}1"
        batches.append(
            PlannedBatchOperation(
                batch_seq=seq,
                operation="APPEND",
                target_range=a1_table_anchor,
                values=chunk_rows,
                first_row_key=first_key,
                last_row_key=last_key,
                payload_checksum=_checksum_rows(chunk_rows),
            )
        )
        seq += 1

    return SheetExportPlan(
        header_row=header_row,
        batches=batches,
        rows_source_total=len(seen_in_current_plan),
        rows_unchanged_skipped=unchanged_skipped,
        rows_updated=len(updates_by_row),
        rows_appended=len(appends),
        duplicate_keys_warned=scan.duplicate_keys_count,
        duplicate_key_details=scan.duplicate_key_rows,
    )


def build_column_formatting_requests(
    *,
    worksheet_gid: int,
    mappings: list[ColumnMappingSpec],
    hide_internal_key_column: bool = True,
) -> list[dict[str, Any]]:
    """
    Generates Google Sheets `spreadsheets.batchUpdate` requests to apply presentation formats
    separately from `RAW` data writes (Requirement #4).
    """
    requests: list[dict[str, Any]] = []

    if hide_internal_key_column:
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": worksheet_gid,
                        "dimension": "COLUMNS",
                        "startIndex": 0,
                        "endIndex": 1,
                    },
                    "properties": {"hiddenByUser": True},
                    "fields": "hiddenByUser",
                }
            }
        )

    format_map: dict[str, dict[str, str]] = {
        "NUMBER": {"type": "NUMBER", "pattern": "#,##0.##"},
        "CURRENCY": {"type": "CURRENCY", "pattern": "#,##0.00"},
        "PERCENT": {"type": "PERCENT", "pattern": "0.00%"},
        "ISO_DATE": {"type": "DATE", "pattern": "yyyy-mm-dd"},
        "TEXT": {"type": "TEXT"},
    }

    for pos, m in enumerate(sorted(mappings, key=lambda x: x.column_index), start=1):
        number_format = format_map.get(m.format_type)
        if not number_format:
            continue
        requests.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": worksheet_gid,
                        "startRowIndex": 1,  # Leave Row 1 header unformatted as text
                        "startColumnIndex": pos,
                        "endColumnIndex": pos + 1,
                    },
                    "cell": {"userEnteredFormat": {"numberFormat": number_format}},
                    "fields": "userEnteredFormat.numberFormat",
                }
            }
        )

    return requests
