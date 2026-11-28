"""内存数据仓库：带事件日志和跨模块索引，支持执行历史重建和配额校验。

真实项目里这里会换成数据库访问层；当前实现只依赖标准库，保证克隆下来就能起。
"""
from __future__ import annotations

import copy
import time
from typing import Any

from app.seed import SEED_ROWS


class EventLog:
    """记录所有跨模块有意义的业务事件，用于执行历史重建。"""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    def record(
        self,
        module: str,
        entry_id: int,
        action: str,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        event = {
            "id": len(self.entries) + 1,
            "timestamp": time.time(),
            "module": module,
            "entry_id": entry_id,
            "action": action,
            "before": copy.deepcopy(before) if before else None,
            "after": copy.deepcopy(after) if after else None,
            "extra": extra or {},
        }
        self.entries.append(event)
        return event

    def for_module(self, module: str, entry_id: int | None = None) -> list[dict[str, Any]]:
        if entry_id is not None:
            return [e for e in self.entries if e["module"] == module and e["entry_id"] == entry_id]
        return [e for e in self.entries if e["module"] == module]

    def for_booth(self, booth_no: str) -> list[dict[str, Any]]:
        """反查与指定展位编号相关的全部事件（跨模块执行历史）。"""
        results: list[dict[str, Any]] = []
        for event in self.entries:
            extra = event.get("extra", {})
            if extra.get("booth_no") == booth_no:
                results.append(event)
        # Also search in booth_service related events
        for event in self.entries:
            if event["module"] == "booth":
                after = event.get("after") or {}
                if after.get("展位编号") == booth_no:
                    results.append(event)
        # deduplicate by id
        seen: set[int] = set()
        deduped: list[dict[str, Any]] = []
        for event in results:
            if event["id"] not in seen:
                seen.add(event["id"])
                deduped.append(event)
        return sorted(deduped, key=lambda e: e["timestamp"])

    def all_events(self) -> list[dict[str, Any]]:
        return list(self.entries)


class MemoryStore:
    def __init__(self) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {
            name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
        }
        self._id_counters: dict[str, int] = {}
        for name, rows in self._tables.items():
            if rows:
                self._id_counters[name] = max(int(row.get("id", 0)) for row in rows)
            else:
                self._id_counters[name] = 0
        self.event_log = EventLog()
        # 索引：展位编号 → 展位记录
        self._booth_index: dict[str, dict[str, Any]] = {}
        for row in self._tables.get("booth", []):
            if row.get("展位编号"):
                self._booth_index[str(row["展位编号"])] = row
        # 展位 → 用电回路索引
        self._booth_electrical_index: dict[str, list[dict[str, Any]]] = {}
        for row in self._tables.get("electrical", []):
            booth_no = str(row.get("所属展位", ""))
            if booth_no:
                self._booth_electrical_index.setdefault(booth_no, []).append(row)
        # 展位 → 安全巡检索引
        self._booth_safety_index: dict[str, list[dict[str, Any]]] = {}
        for row in self._tables.get("safety", []):
            booth_no = str(row.get("检查点位", ""))
            if booth_no:
                self._booth_safety_index.setdefault(booth_no, []).append(row)
        # 展位 → 验收清单索引
        self._booth_checklist_index: dict[str, list[dict[str, Any]]] = {}
        for row in self._tables.get("checklist", []):
            booth_no = str(row.get("负责班组", ""))
            if booth_no:
                self._booth_checklist_index.setdefault(booth_no, []).append(row)
        # 展位 → 交场单索引
        self._booth_handover_index: dict[str, list[dict[str, Any]]] = {}
        for row in self._tables.get("handover", []):
            booth_no = str(row.get("遗留事项", ""))
            if booth_no:
                self._booth_handover_index.setdefault(booth_no, []).append(row)
        # 交场回执：一张交场单只出具一张最终回执，按交场单 id 索引供持续回查
        self._receipts: list[dict[str, Any]] = []
        self._receipt_by_handover: dict[int, dict[str, Any]] = {}
        self._receipt_seq = 0
        # 复验请求记录（含被现场接班签字驳回的），按验收项/展位反查
        self._rechecks: list[dict[str, Any]] = []
        self._recheck_seq = 0

    def module_names(self) -> list[str]:
        return sorted(self._tables)

    def rows(self, module: str) -> list[dict[str, Any]]:
        if module not in self._tables:
            self._tables[module] = []
        return self._tables[module]

    def find(self, module: str, entry_id: int) -> dict[str, Any] | None:
        for row in self.rows(module):
            if int(row.get("id", 0)) == entry_id:
                return row
        return None

    def next_id(self, module: str) -> int:
        counter = self._id_counters.get(module, 0) + 1
        self._id_counters[module] = counter
        return counter

    def overview(self) -> dict[str, object]:
        modules: list[dict[str, object]] = []
        for name in self.module_names():
            rows_list = self.rows(name)
            modules.append({
                "name": name,
                "created": len(rows_list),
                "pending": sum(1 for row in rows_list if row.get("pending")),
                "abnormal": sum(1 for row in rows_list if row.get("abnormal")),
            })
        cards = [
            {"label": "业务模块", "value": len(modules)},
            {"label": "今日新增", "value": sum(int(item["created"]) for item in modules)},
            {"label": "待处理", "value": sum(int(item["pending"]) for item in modules)},
            {"label": "异常量", "value": sum(int(item["abnormal"]) for item in modules)},
        ]
        return {"cards": cards, "modules": modules}

    # ---------- 跨模块索引查询 ----------

    def find_booth(self, booth_no: str) -> dict[str, Any] | None:
        return self._booth_index.get(booth_no)

    def booth_electrical(self, booth_no: str) -> list[dict[str, Any]]:
        return self._booth_electrical_index.get(booth_no, [])

    def booth_safety(self, booth_no: str) -> list[dict[str, Any]]:
        return self._booth_safety_index.get(booth_no, [])

    def booth_checklist(self, booth_no: str) -> list[dict[str, Any]]:
        return self._booth_checklist_index.get(booth_no, [])

    def booth_handover(self, booth_no: str) -> list[dict[str, Any]]:
        return self._booth_handover_index.get(booth_no, [])

    # ---------- 交场回执与复验请求 ----------

    def register_receipt(self, receipt: dict[str, Any]) -> dict[str, Any]:
        """登记一张交场回执；同一交场单重复登记会被拒绝，保证只形成一次最终接场。"""
        handover_id = int(receipt.get("handover_id", 0))
        if handover_id in self._receipt_by_handover:
            return self._receipt_by_handover[handover_id]
        self._receipt_seq += 1
        receipt["seq"] = self._receipt_seq
        self._receipts.append(receipt)
        self._receipt_by_handover[handover_id] = receipt
        return receipt

    def next_receipt_seq(self) -> int:
        return self._receipt_seq + 1

    def handover_receipt(self, handover_id: int) -> dict[str, Any] | None:
        return self._receipt_by_handover.get(handover_id)

    def booth_receipt(self, booth_no: str) -> dict[str, Any] | None:
        for receipt in self._receipts:
            if receipt.get("booth_no") == booth_no:
                return receipt
        return None

    def receipts(self) -> list[dict[str, Any]]:
        return list(self._receipts)

    def record_recheck(self, recheck: dict[str, Any]) -> dict[str, Any]:
        """登记一条复验请求（待复验或已驳回），返回带 id 的记录。"""
        self._recheck_seq += 1
        recheck["id"] = self._recheck_seq
        recheck.setdefault("requested_at", time.time())
        self._rechecks.append(recheck)
        return recheck

    def rechecks_for_booth(self, booth_no: str) -> list[dict[str, Any]]:
        return [r for r in self._rechecks if r.get("booth_no") == booth_no]

    def rechecks_for_item(self, checklist_id: int) -> list[dict[str, Any]]:
        return [r for r in self._rechecks if int(r.get("checklist_id", 0)) == checklist_id]

    def pending_recheck_for_item(self, checklist_id: int) -> dict[str, Any] | None:
        for recheck in reversed(self.rechecks_for_item(checklist_id)):
            if recheck.get("status") == "待复验":
                return recheck
        return None

    def rebuild_indices(self) -> None:
        """重建所有跨模块索引（在数据变更后调用）。"""
        self._booth_index = {}
        for row in self._tables.get("booth", []):
            if row.get("展位编号"):
                self._booth_index[str(row["展位编号"])] = row
        self._booth_electrical_index = {}
        for row in self._tables.get("electrical", []):
            booth_no = str(row.get("所属展位", ""))
            if booth_no:
                self._booth_electrical_index.setdefault(booth_no, []).append(row)
        self._booth_safety_index = {}
        for row in self._tables.get("safety", []):
            booth_no = str(row.get("检查点位", ""))
            if booth_no:
                self._booth_safety_index.setdefault(booth_no, []).append(row)
        self._booth_checklist_index = {}
        for row in self._tables.get("checklist", []):
            booth_no = str(row.get("负责班组", ""))
            if booth_no:
                self._booth_checklist_index.setdefault(booth_no, []).append(row)
        self._booth_handover_index = {}
        for row in self._tables.get("handover", []):
            booth_no = str(row.get("遗留事项", ""))
            if booth_no:
                self._booth_handover_index.setdefault(booth_no, []).append(row)


store = MemoryStore()