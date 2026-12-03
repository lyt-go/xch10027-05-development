"""交接补件领域服务：航次浮游样品的现场签收、航次结案回执与陆上鉴定更正补录。

业务背景（V-27 / net_8 场景）
-----------------------------
船长在航次快离港时提交结案，陆组同一时间报来 ``net_8`` 的鉴定更正：
样品已在现场签收，但鉴定尚未写进航次材料。本服务把这条链路做成可审计、
可幂等恢复的闭环，并守住以下不变量：

1. 每个航次（``航次编号`` 精确匹配）下，一个样品编号只有一条样品记录、
   至多一条现场签收记录；一次签收只算一份样品。
2. 结案「当轮」只统计本航次已签收样品；另一航次的同号样品（如 V-26 的
   net_8）按航次隔离，绝不进入 V-27 的结案计数，只在回执中列作排除项。
3. 每件鉴定补件绑定具体签收记录，补件的接手人强制取该签收记录上的
   真实接手人，不允许按样品编号全局模糊匹配。
4. 结案提交按客户端 ``request_id`` 幂等：回包中断后用同一请求号重放，
   取回的是同一张原回执；重新发出回执只生成新的回执文书，计数仍来自
   唯一签收记录，不会把一次签收算成两份样品。
5. 现场签收时点（``signed_at``，来源 on_site）与陆上补入鉴定时点
   （``reported_at`` / ``applied_at``，来源 land）分别留痕，供结案后复核。

持久化复用 ``app.store`` 的 SQLite 数据库文件，另建 ``handover_state``
单文档表，保证一次结案内「回执 + 计数 + 事件」原子落库。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from app.store import store

# 浮游调查模块的标准字段：补入鉴定时把更正写回这些列。
PLANKTON_ID_FIELDS = [
    "调查站点", "网具型号", "采样深度", "优势物种", "个体密度",
    "调查人", "调查日期", "备注说明",
]

SOURCE_ON_SITE = "on_site"        # 现场（船端交接/签收）
SOURCE_LAND = "land"               # 陆上组补入鉴定
SOURCE_VOYAGE = "voyage"           # 船长/航次结案动作
SOURCE_SYSTEM = "system"


class BusinessError(Exception):
    """业务规则拒绝：路由层统一转成 ``{ok: False, message}``。"""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def normalize_dt(value: Any) -> str:
    """把客户端传入的时间统一成 ``YYYY-MM-DDTHH:MM:SS``；无法解析则取当前时间。"""
    if value in (None, ""):
        return now_iso()
    text = str(value).strip().replace("/", "-")
    if "T" not in text and " " in text:
        text = text.replace(" ", "T", 1)
    if len(text) == 10:
        text = f"{text}T00:00:00"
    try:
        return datetime.fromisoformat(text).replace(microsecond=0).isoformat()
    except ValueError:
        return now_iso()


def sort_key_dt(value: str) -> tuple[float, int]:
    try:
        return (datetime.fromisoformat(str(value)).timestamp(), 0)
    except (ValueError, TypeError):
        return (0.0, 1)


def pick(data: dict[str, Any], names: list[str], default: Any = None) -> Any:
    """按一组中英文别名取字段，空字符串视为缺失。"""
    for name in names:
        if name in data and data[name] not in (None, ""):
            return data[name]
    return default


def sanitize_code(value: str) -> str:
    return str(value).strip().replace("/", "-").replace(" ", "")


def code_slug(value: Any) -> str:
    """把航次/样品编号压成回执单号可用的短码：V-27 -> V27，RESE-0001 -> RESE0001。"""
    import re

    return re.sub(r"[^0-9A-Za-z一-鿿]+", "", str(value or "")) or "VOY"


class HandoverRepository:
    """``handover_state`` 单文档存储，进程内锁 + SQLite 立即事务。"""

    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with sqlite3.connect(self.path, timeout=10) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS handover_state ("
                "id INTEGER PRIMARY KEY CHECK (id = 1), "
                "payload TEXT NOT NULL, updated_at TEXT NOT NULL)"
            )
            db.execute(
                "INSERT OR IGNORE INTO handover_state (id, payload, updated_at) "
                "VALUES (1, ?, ?)",
                (json.dumps(self._empty_state(), ensure_ascii=False), now_iso()),
            )
            db.commit()

    @staticmethod
    def _empty_state() -> dict[str, Any]:
        return {
            "samples": [],        # 交接样品（含签收记录 sign）
            "receipts": [],       # 结案回执 / 重发回执文书
            "supplements": [],    # 鉴定更正补件
            "idempotency": {},    # request_id -> {scope, resource_id, receipt_no}
            "audit_events": [],   # 额外审计事件（关键动作同时由聚合记录派生时间线）
        }

    def snapshot(self) -> dict[str, Any]:
        with sqlite3.connect(self.path, timeout=10) as db:
            row = db.execute(
                "SELECT payload FROM handover_state WHERE id = 1"
            ).fetchone()
        state = json.loads(row[0]) if row and row[0] else self._empty_state()
        for key, default in self._empty_state().items():
            state.setdefault(key, default if not isinstance(default, list) else [])
        state.setdefault("idempotency", {})
        return state

    @contextmanager
    def transaction(self) -> Iterator[dict[str, Any]]:
        with self._lock:
            db = sqlite3.connect(self.path, timeout=10)
            try:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT payload FROM handover_state WHERE id = 1"
                ).fetchone()
                state = json.loads(row[0]) if row and row[0] else self._empty_state()
                for key, default in self._empty_state().items():
                    state.setdefault(key, list(default) if isinstance(default, list) else default)
                state.setdefault("idempotency", {})
                yield state
                db.execute(
                    "UPDATE handover_state SET payload = ?, updated_at = ? WHERE id = 1",
                    (json.dumps(state, ensure_ascii=False), now_iso()),
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.close()


class HandoverService:
    """交接补件领域服务；路由层只做协议适配，业务规则全部在这里。"""

    MODULE = "handover"
    ENTITY = "交接补件"

    def __init__(self) -> None:
        self.repo = HandoverRepository(store.path)

    # ── 航次档案 ────────────────────────────────────────────────

    def find_voyage(self, voyage_no: Any) -> dict[str, Any] | None:
        key = str(voyage_no or "").strip()
        if not key:
            return None
        rows = store.rows("research_voyage")
        for row in rows:
            if str(row.get("航次编号", "")).strip() == key:
                return row
        for row in rows:  # 允许直接传航次档案 id
            if str(row.get("id")) == key:
                return row
        return None

    def list_voyages(self, keyword: str | None = None) -> dict[str, Any]:
        state = self.repo.snapshot()
        handover_codes = {s["voyage_no"] for s in state["samples"]} | {
            r["voyage_no"] for r in state["receipts"]
        }
        voyages = list(store.rows("research_voyage"))
        by_code = {str(v.get("航次编号", "")).strip(): v for v in voyages}

        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for code in [*by_code.keys(), *sorted(handover_codes - set(by_code))]:
            if not code:
                continue
            seen.add(code)
            voyage = by_code.get(code)
            summary = self._voyage_summary(state, code)
            item: dict[str, Any] = {"voyage_no": code}
            if voyage:
                item.update({k: voyage.get(k) for k in (
                    "id", "航次编号", "调查海域", "起止日期", "调查目标",
                    "参与人员", "船舶名称", "航次状态", "status", "备注说明",
                )})
            else:
                item["voyage_status"] = "未登记航次档案"
            item["handover"] = summary
            items.append(item)

        if keyword:
            kw = keyword.casefold()
            items = [
                it for it in items
                if kw in str(it.get("voyage_no", "")).casefold()
                or kw in str(it.get("调查海域", "")).casefold()
                or kw in str(it.get("船舶名称", "")).casefold()
                or kw in str(it.get("调查目标", "")).casefold()
            ]
        return {"items": items, "total": len(items)}

    def _voyage_samples(self, state: dict[str, Any], voyage_no: str) -> list[dict[str, Any]]:
        return [s for s in state["samples"] if s.get("voyage_no") == voyage_no]

    def _voyage_summary(self, state: dict[str, Any], voyage_no: str) -> dict[str, Any]:
        samples = self._voyage_samples(state, voyage_no)
        receipts = [r for r in state["receipts"] if r.get("voyage_no") == voyage_no]
        supplements = [p for p in state["supplements"] if p.get("voyage_no") == voyage_no]
        signed = [s for s in samples if s.get("sign")]
        pending = [
            s for s in signed
            if (s.get("identification") or {}).get("status") != "已补入"
        ]
        latest_closure = next(
            (r for r in reversed(receipts) if (r.get("document_kind") or r.get("kind")) == "closure"), None
        )
        latest_receipt = receipts[-1] if receipts else None
        return {
            "registered_samples": len(samples),
            "signed_samples": len(signed),
            "unsigned_samples": len(samples) - len(signed),
            "pending_identification": len(pending),
            "identified_samples": len(signed) - len(pending),
            "supplements": len(supplements),
            "supplements_applied": sum(1 for p in supplements if p.get("status") == "已补入"),
            "closure_count": sum(1 for r in receipts if (r.get("document_kind") or r.get("kind")) == "closure"),
            "receipt_count": len(receipts),
            "latest_receipt_no": latest_receipt.get("receipt_no") if latest_receipt else None,
            "latest_request_id": latest_closure.get("request_id") if latest_closure else None,
            "closed": bool(latest_closure),
        }

    def get_voyage_detail(self, voyage_no: str) -> dict[str, Any] | None:
        state = self.repo.snapshot()
        code = str(voyage_no).strip()
        voyage = self.find_voyage(code)
        samples = self._voyage_samples(state, code)
        if voyage is None and not samples and not any(
            r.get("voyage_no") == code for r in state["receipts"]
        ):
            return None
        receipts = [r for r in state["receipts"] if r.get("voyage_no") == code]
        supplements = [p for p in state["supplements"] if p.get("voyage_no") == code]
        detail_samples = [self._sample_view(s, state) for s in sorted(samples, key=lambda x: x["id"])]
        pending = [
            {
                "sample_id": s["id"],
                "sample_code": s["sample_code"],
                "sign_id": s["sign"]["sign_id"],
                "owner_receiver": s["sign"].get("receiver"),
                "owner_org": s["sign"].get("receiver_org"),
                "signed_at": s["sign"].get("signed_at"),
                "identification_status": (s.get("identification") or {}).get("status", "未鉴定"),
                "supplement_id": (s.get("identification") or {}).get("supplement_id"),
            }
            for s in samples
            if s.get("sign") and (s.get("identification") or {}).get("status") != "已补入"
        ]
        return {
            "voyage_no": code,
            "voyage": voyage,
            "summary": self._voyage_summary(state, code),
            "samples": detail_samples,
            "receipts": list(reversed(receipts)),
            "supplements": list(reversed(supplements)),
            "pending_identifications": pending,
            "timeline": self.build_timeline(code, state=state),
        }

    def _sample_view(self, sample: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        others = [
            {
                "sample_id": o["id"],
                "voyage_no": o["voyage_no"],
                "sign_id": (o.get("sign") or {}).get("sign_id"),
                "receiver": (o.get("sign") or {}).get("receiver"),
            }
            for o in state["samples"]
            if o["sample_code"] == sample["sample_code"] and o["voyage_no"] != sample["voyage_no"]
        ]
        view = dict(sample)
        view["same_code_other_voyages"] = others
        return view

    # ── 时间线：分清现场签收与陆上补入的时点 ─────────────────────

    def build_timeline(self, voyage_no: str, state: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        state = state or self.repo.snapshot()
        events: list[dict[str, Any]] = []
        samples = self._voyage_samples(state, voyage_no)

        for s in samples:
            code = s["sample_code"]
            events.append({
                "id": f"evt-register-{s['id']}",
                "at": s.get("created_at"),
                "source": SOURCE_ON_SITE,
                "source_label": "现场登记",
                "type": "sample_registered",
                "title": f"样品 {code} 登记入航次 {voyage_no}",
                "actor": s.get("registered_by") or s.get("collector") or "船上调查组",
                "detail": f"网具 {s.get('gear') or '—'}，深度 {s.get('depth') or '—'}",
                "refs": {"sample_id": s["id"], "sample_code": code},
            })
            sign = s.get("sign")
            if sign:
                events.append({
                    "id": f"evt-sign-{s['id']}",
                    "at": sign.get("signed_at"),
                    "source": SOURCE_ON_SITE,
                    "source_label": "现场签收",
                    "type": "sample_signed",
                    "title": f"样品 {code} 现场签收，接手人：{sign.get('receiver')}",
                    "actor": sign.get("receiver"),
                    "detail": f"签收单号 {sign.get('sign_id')}；地点：{sign.get('sign_location') or '船端交接'}",
                    "refs": {"sample_id": s["id"], "sign_id": sign.get("sign_id")},
                })
            ident = s.get("identification") or {}
            if ident.get("reported_at"):
                events.append({
                    "id": f"evt-correction-reported-{s['id']}",
                    "at": ident.get("reported_at"),
                    "source": SOURCE_LAND,
                    "source_label": "陆上补入",
                    "type": "supplement_reported",
                    "title": f"陆组报来 {code} 鉴定更正（补件 {ident.get('supplement_no') or ident.get('supplement_id')}）",
                    "actor": ident.get("reported_by") or "陆上鉴定组",
                    "detail": self._correction_summary(ident.get("correction") or {}),
                    "refs": {"sample_id": s["id"], "supplement_id": ident.get("supplement_id")},
                })
            if ident.get("applied_at"):
                events.append({
                    "id": f"evt-identification-applied-{s['id']}",
                    "at": ident.get("applied_at"),
                    "source": SOURCE_LAND,
                    "source_label": "陆上补入",
                    "type": "identification_applied",
                    "title": f"{code} 鉴定结果补入航次材料",
                    "actor": ident.get("applied_by") or "陆上鉴定组",
                    "detail": self._correction_summary(ident.get("correction") or {}),
                    "refs": {"sample_id": s["id"], "supplement_id": ident.get("supplement_id")},
                })

        for receipt in state["receipts"]:
            if receipt.get("voyage_no") != voyage_no:
                continue
            receipt_kind = receipt.get("document_kind") or receipt.get("kind")
            if receipt_kind == "closure":
                events.append({
                    "id": f"evt-closure-submitted-{receipt['id']}",
                    "at": receipt.get("submitted_at"),
                    "source": SOURCE_VOYAGE,
                    "source_label": "航次结案",
                    "type": "closure_submitted",
                    "title": f"船长提交航次结案（原请求 {receipt.get('request_id')}）",
                    "actor": receipt.get("captain") or "船长",
                    "detail": (
                        f"当轮签收 {receipt['summary']['signed_samples']} 份，"
                        f"待鉴定 {receipt['summary']['pending_identification']} 份；"
                        f"回执 {receipt.get('receipt_no')}"
                    ),
                    "refs": {"receipt_id": receipt["id"], "receipt_no": receipt.get("receipt_no"),
                             "request_id": receipt.get("request_id")},
                })
                events.append({
                    "id": f"evt-receipt-issued-{receipt['id']}",
                    "at": receipt.get("issued_at"),
                    "source": SOURCE_SYSTEM,
                    "source_label": "回执出具",
                    "type": "receipt_issued",
                    "title": f"航次结案回执出具：{receipt.get('receipt_no')}",
                    "actor": "系统",
                    "detail": "回执载明每份已签收样品的去向与接手人",
                    "refs": {"receipt_id": receipt["id"], "receipt_no": receipt.get("receipt_no")},
                })
            else:
                events.append({
                    "id": f"evt-receipt-reissued-{receipt['id']}",
                    "at": receipt.get("reissued_at") or receipt.get("issued_at"),
                    "source": SOURCE_SYSTEM,
                    "source_label": "回执重发",
                    "type": "receipt_reissued",
                    "title": f"重新发出交接回执：{receipt.get('receipt_no')}（原回执 {receipt.get('original_receipt_no')}）",
                    "actor": receipt.get("operator") or receipt.get("captain") or "船长",
                    "detail": f"重发请求 {receipt.get('request_id')}；计数沿用原签收记录，不重复计样",
                    "refs": {"receipt_id": receipt["id"], "receipt_no": receipt.get("receipt_no"),
                             "original_receipt_no": receipt.get("original_receipt_no")},
                })

        for event in state.get("audit_events", []):
            if event.get("voyage_no") == voyage_no:
                events.append(event)

        events.sort(key=lambda e: sort_key_dt(str(e.get("at") or "")))
        for index, event in enumerate(events, start=1):
            event["order"] = index
        return events

    @staticmethod
    def _correction_summary(correction: dict[str, Any]) -> str:
        parts = []
        for key in ("优势物种", "物种鉴定", "鉴定结论", "个体密度", "更正说明"):
            if correction.get(key):
                parts.append(f"{key}={correction[key]}")
        return "；".join(parts) or "鉴定更正"

    def pending_identifications(self, voyage_no: str) -> list[dict[str, Any]]:
        detail = self.get_voyage_detail(voyage_no)
        if detail is None:
            raise BusinessError(f"航次 {voyage_no} 不存在")
        return detail["pending_identifications"]

    # ── 样品登记 ────────────────────────────────────────────────

    def register_sample(self, payload: dict[str, Any]) -> dict[str, Any]:
        voyage_no = str(pick(payload, ["voyage_no", "voyageCode", "voyage_number", "voyage", "航次编号", "航次"], "") or "").strip()
        code = sanitize_code(str(pick(payload, ["sample_code", "sample_no", "sampleNo", "code", "样品编号", "样品号", "样本编号"], "") or ""))
        if not voyage_no:
            raise BusinessError("缺少航次编号（voyage_no / 航次编号）")
        if not code:
            raise BusinessError("缺少样品编号（sample_code / 样品编号），例如 net_8")
        voyage = self.find_voyage(voyage_no)
        if voyage is None:
            raise BusinessError(
                f"航次 {voyage_no} 尚未登记航次档案，请先在「调查航次」登记该航次后再登记交接样品",
                details={"voyage_no": voyage_no, "code": "voyage_not_found"},
            )

        state = self.repo.snapshot()
        for existing in state["samples"]:
            if existing["voyage_no"] == voyage_no and existing["sample_code"] == code:
                return {
                    "sample": self._sample_view(existing, state),
                    "replayed": True,
                    "message": f"样品 {code} 已登记在航次 {voyage_no} 名下，不重复登记",
                }

        station = str(pick(payload, ["station", "调查站点", "采样站点"], "") or "")
        gear = str(pick(payload, ["gear", "net_model", "网具型号"], "") or "")
        depth = str(pick(payload, ["depth", "sampling_depth", "采样深度"], "") or "")
        collector = str(pick(payload, ["collector", "investigator", "调查人", "采集人"], "") or "")
        collected_at = normalize_dt(pick(payload, ["collected_at", "collected_time", "调查日期", "采样时间"], None))
        sample_kind = str(pick(payload, ["sample_kind", "样品类型", "样品类别"], "浮游生物") or "浮游生物")
        registered_by = str(pick(payload, ["registered_by", "operator", "登记人", "船长"], "") or "")
        note = str(pick(payload, ["note", "remark", "备注说明"], "") or "")
        link_plankton = pick(payload, ["plankton_entry_id", "plankton_id", "浮游记录id"], None)

        # 先在浮游生物调查模块落一条航次材料记录（备注带航次号，沿用既有链路约定）。
        plankton_id = self._ensure_plankton_row(
            voyage_no=voyage_no, code=code, station=station, gear=gear, depth=depth,
            collector=collector, collected_at=collected_at, note=note,
            plankton_entry_id=link_plankton,
        )

        with self.repo.transaction() as st:
            sample_id = max((s["id"] for s in st["samples"]), default=0) + 1
            sample = {
                "id": sample_id,
                "sample_code": code,
                "voyage_no": voyage_no,
                "voyage_id": voyage.get("id"),
                "sample_kind": sample_kind,
                "station": station,
                "gear": gear,
                "depth": depth,
                "collector": collector,
                "collected_at": collected_at,
                "created_at": now_iso(),
                "registered_by": registered_by or voyage.get("参与人员", ""),
                "note": note,
                "plankton_entry_id": plankton_id,
                "status": "已登记待签收",
                "sign": None,
                "identification": {"status": "未鉴定", "correction": None, "supplement_id": None},
            }
            st["samples"].append(sample)
        return {"sample": self._sample_view(sample, self.repo.snapshot()), "replayed": False,
                "message": f"浮游样品 {code} 已登记到航次 {voyage_no}，等待现场签收"}

    def _ensure_plankton_row(
        self, *, voyage_no: str, code: str, station: str, gear: str, depth: str,
        collector: str, collected_at: str, note: str, plankton_entry_id: Any,
    ) -> int | None:
        """创建或关联 plankton_survey 记录；鉴定补入时回写这条航次材料。"""
        if plankton_entry_id:
            try:
                pid = int(plankton_entry_id)
            except (TypeError, ValueError):
                pid = None
            if pid is not None and store.find("plankton_survey", pid) is not None:
                return pid

        with store.edit("plankton_survey"):
            rows = store.rows("plankton_survey")
            # 同航次同编号的浮游记录已存在则复用，避免重复建材料。
            for row in rows:
                if str(row.get("样品编号", "")) == code and str(row.get("航次编号", "")) == voyage_no:
                    return int(row["id"])
            new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            survey_date = collected_at[:10] if collected_at else now_iso()[:10]
            row = {
                "id": new_id,
                "status": "已调查",
                "pending": True,
                "abnormal": False,
                "调查站点": station or f"{voyage_no} 调查站位",
                "网具型号": gear or "WP2-200μm",
                "采样深度": depth or "0-200m",
                "优势物种": "待鉴定",
                "个体密度": "",
                "调查人": collector or "船上调查组",
                "调查日期": survey_date,
                "备注说明": f"{voyage_no} 航次浮游样品交接；样品编号 {code}；{note}".strip("；"),
                "样品编号": code,
                "航次编号": voyage_no,
                "交接来源": "交接补件",
            }
            rows.append(row)
            return new_id

    def list_samples(self, voyage_no: str | None = None) -> list[dict[str, Any]]:
        state = self.repo.snapshot()
        samples = state["samples"]
        if voyage_no:
            samples = self._voyage_samples(state, str(voyage_no).strip())
        return [self._sample_view(s, state) for s in sorted(samples, key=lambda x: (x["voyage_no"], x["id"]))]

    # ── 现场签收（一次签收唯一） ─────────────────────────────────

    def sign_sample(self, sample_id: int | None, payload: dict[str, Any]) -> dict[str, Any]:
        state = self.repo.snapshot()
        sample = self._find_sample_by_ref(state, sample_id=sample_id, payload=payload)
        assert sample is not None

        if sample.get("sign"):
            return {
                "sample": self._sample_view(sample, state),
                "replayed": True,
                "message": (
                    f"样品 {sample['sample_code']} 已于 {sample['sign'].get('signed_at')} "
                    f"由 {sample['sign'].get('receiver')} 签收；签收记录唯一，不重复计数"
                ),
            }

        receiver = str(pick(payload, ["receiver", "receiver_name", "signer", "recipient", "接手人", "签收人", "真实接手人"], "") or "").strip()
        if not receiver:
            raise BusinessError("缺少真实接手人（receiver / 接手人），签收必须写明由谁接收")
        receiver_org = str(pick(payload, ["receiver_org", "org", "organization", "接手单位", "接收单位", "签收单位"], "") or "").strip()
        signed_at = normalize_dt(pick(payload, ["signed_at", "signed_time", "sign_time", "签收时间", "现场签收时间"], None))
        location = str(pick(payload, ["sign_location", "location", "place", "签收地点", "交接地点"], "") or f"{sample['voyage_no']} 船端交接").strip()
        sign_note = str(pick(payload, ["note", "remark", "签收备注"], "") or "")
        sign_id = f"SIGN-{sample['id']:05d}"

        with self.repo.transaction() as st:
            target = next(s for s in st["samples"] if s["id"] == sample["id"])
            if target.get("sign"):  # 并发下的二次保险
                return {
                    "sample": self._sample_view(target, st),
                    "replayed": True,
                    "message": "该样品已存在签收记录，本次未重复签收",
                }
            target["sign"] = {
                "sign_id": sign_id,
                "receiver": receiver,
                "receiver_org": receiver_org,
                "signed_at": signed_at,
                "sign_location": location,
                "note": sign_note,
                "source": SOURCE_ON_SITE,
            }
            target["status"] = "已签收"
        return {
            "sample": self._sample_view(next(s for s in self.repo.snapshot()["samples"] if s["id"] == sample["id"]), self.repo.snapshot()),
            "replayed": False,
            "message": f"样品 {sample['sample_code']} 已由 {receiver}（{receiver_org or '未填单位'}）现场签收，接手人即后续补件归属人",
        }

    def sign_by_code(self, payload: dict[str, Any]) -> dict[str, Any]:
        """按 航次编号 + 样品编号 签收；航次隔离，绝不跨航次找同号样品。"""
        voyage_no = str(pick(payload, ["voyage_no", "voyage", "航次编号", "航次"], "") or "").strip()
        code = sanitize_code(str(pick(payload, ["sample_code", "sample_no", "code", "样品编号"], "") or ""))
        if not voyage_no:
            raise BusinessError("按样品编号签收必须提供航次编号（voyage_no），防止把另一航次的同号样品签入本航次")
        if not code:
            raise BusinessError("缺少样品编号（sample_code）")
        state = self.repo.snapshot()
        matches = [s for s in state["samples"] if s["voyage_no"] == voyage_no and s["sample_code"] == code]
        if not matches:
            others = [s for s in state["samples"] if s["sample_code"] == code]
            if others:
                other_desc = "；".join(f"{o['sample_code']} 属于航次 {o['voyage_no']}" for o in others)
                raise BusinessError(
                    f"航次 {voyage_no} 名下没有样品 {code}；{other_desc}。"
                    "另一航次的同号样品不得用于本航次签收或结案",
                    details={"code": code, "voyage_no": voyage_no,
                             "cross_voyage_matches": [{"voyage_no": o["voyage_no"], "sample_id": o["id"]} for o in others]},
                )
            raise BusinessError(f"航次 {voyage_no} 名下没有样品 {code}，请先登记样品")
        return self.sign_sample(matches[0]["id"], payload)

    def _find_sample_by_ref(
        self, state: dict[str, Any], *, sample_id: int | None, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        if sample_id is not None:
            found = next((s for s in state["samples"] if s["id"] == int(sample_id)), None)
            if found is None:
                raise BusinessError(f"交接样品 {sample_id} 不存在")
            return found
        voyage_no = str(pick(payload, ["voyage_no", "voyage", "航次编号"], "") or "").strip()
        code = sanitize_code(str(pick(payload, ["sample_code", "sample_no", "code", "样品编号"], "") or ""))
        if not code:
            raise BusinessError("需要 sample_id 或 sample_code 定位样品")
        if voyage_no:
            matches = [s for s in state["samples"] if s["voyage_no"] == voyage_no and s["sample_code"] == code]
            if not matches:
                raise BusinessError(f"航次 {voyage_no} 名下没有样品 {code}")
            return matches[0]
        matches = [s for s in state["samples"] if s["sample_code"] == code]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise BusinessError(f"样品 {code} 不存在")
        raise BusinessError(
            f"样品编号 {code} 在多个航次存在（{', '.join(sorted({m['voyage_no'] for m in matches}))}），"
            "请附带 voyage_no 明确航次，禁止跨航次混用同号样品",
            details={"code": code, "matches": [{"sample_id": m["id"], "voyage_no": m["voyage_no"]} for m in matches]},
        )

    # ── 航次结案 + 回执（幂等） ────────────────────────────────

    def submit_closure(self, payload: dict[str, Any]) -> dict[str, Any]:
        voyage_no = str(pick(payload, ["voyage_no", "voyageCode", "voyage", "voyage_number", "航次编号", "航次"], "") or "").strip()
        if not voyage_no:
            raise BusinessError("缺少航次编号（voyage_no / 航次编号）")
        voyage = self.find_voyage(voyage_no)
        if voyage is None:
            raise BusinessError(f"航次 {voyage_no} 尚未登记航次档案，无法提交结案")

        request_id = str(pick(payload, ["request_id", "request_no", "idempotency_key", "idempotencyKey", "client_request_id", "请求号", "提交请求号"], "") or "").strip()
        if not request_id:
            request_id = f"REQ-{voyage_no}-{datetime.now().strftime('%Y%m%d%H%M%S')}-{id(self) % 9000 + 1000}"

        state = self.repo.snapshot()
        existing = state["idempotency"].get(request_id)
        if existing and existing.get("scope") == "closure":
            receipt = next((r for r in state["receipts"] if r["id"] == existing["resource_id"]), None)
            if receipt is not None:
                return {"receipt": receipt, "replayed": True,
                        "message": f"原结案提交请求 {request_id} 已受理，返回原航次结案回执 {receipt['receipt_no']}（未重复计样）"}

        captain = str(pick(payload, ["captain", "captain_name", "master", "船长", "提交人"], "") or voyage.get("参与人员", "") or "船长").strip()
        submitted_at = normalize_dt(pick(payload, ["submitted_at", "submitted_time", "closed_at", "closure_at", "提交时间", "结案时间"], None))
        note = str(pick(payload, ["note", "remark", "结案说明"], "") or "").strip()

        # 结案同时把航次档案推进到「已完成」（路由层不做业务判断，这里是领域动作）。
        self._mark_voyage_completed(voyage_no)

        with self.repo.transaction() as st:
            # 事务内再查一次幂等，防止并发重复提交。
            dup = st["idempotency"].get(request_id)
            if dup and dup.get("scope") == "closure":
                receipt = next(r for r in st["receipts"] if r["id"] == dup["resource_id"])
                return {"receipt": receipt, "replayed": True,
                        "message": f"原结案请求 {request_id} 的回执已存在，直接返回 {receipt['receipt_no']}"}

            receipt_id = max((r["id"] for r in st["receipts"]), default=0) + 1
            closure_seq = sum(1 for r in st["receipts"] if r.get("voyage_no") == voyage_no and r.get("document_kind") == "closure") + 1
            date_part = submitted_at[:10].replace("-", "")
            receipt_no = f"HJ-{code_slug(voyage_no)}-{date_part}-{receipt_id:03d}"
            round_id = f"R-{code_slug(voyage_no)}-{closure_seq:03d}"
            receipt = self._build_receipt_doc(
                st, voyage_no=voyage_no, voyage=voyage, receipt_id=receipt_id,
                receipt_no=receipt_no, kind="closure", request_id=request_id,
                captain=captain, submitted_at=submitted_at, note=note,
                round_id=round_id, round_seq=closure_seq,
            )
            st["receipts"].append(receipt)
            st["idempotency"][request_id] = {
                "scope": "closure", "resource_id": receipt_id, "receipt_no": receipt_no,
                "created_at": now_iso(),
            }
        return {"receipt": receipt, "replayed": False,
                "message": (
                    f"航次 {voyage_no} 已结案并出具回执 {receipt_no}："
                    f"当轮计入已签收样品 {receipt['summary']['signed_samples']} 份，"
                    f"未办鉴定 {receipt['summary']['pending_identification']} 份"
                )}

    def _mark_voyage_completed(self, voyage_no: str) -> None:
        with store.edit("research_voyage"):
            rows = store.rows("research_voyage")
            target = next((r for r in rows if str(r.get("航次编号", "")).strip() == voyage_no), None)
            if target is None:
                return
            target["status"] = "已完成"
            target["航次状态"] = "已完成"
            target["pending"] = False
            target["abnormal"] = bool(target.get("abnormal", False))

    def _build_receipt_doc(
        self, state: dict[str, Any], *, voyage_no: str, voyage: dict[str, Any],
        receipt_id: int, receipt_no: str, kind: str, request_id: str,
        captain: str, submitted_at: str, note: str, round_id: str, round_seq: int,
        original: dict[str, Any] | None = None, operator: str = "", reason: str = "",
    ) -> dict[str, Any]:
        samples = self._voyage_samples(state, voyage_no)
        lines: list[dict[str, Any]] = []
        sign_ids: list[str] = []
        for s in sorted(samples, key=lambda x: x["id"]):
            sign = s.get("sign")
            counted = bool(sign)
            if counted:
                sign_ids.append(sign["sign_id"])
            ident = s.get("identification") or {}
            id_status = ident.get("status") or "未鉴定"
            correction = ident.get("correction") or {}
            receiver = sign.get("receiver") if sign else None
            org = sign.get("receiver_org") if sign else None
            if counted:
                destination = f"{org + '·' if org else ''}{receiver}（真实接手人）"
            else:
                destination = "未签收：样品未完成交接，留存船端随航次保管"
            lines.append({
                "line_id": f"line-{s['id']}",
                "sample_id": s["id"],
                "sample_code": s["sample_code"],
                "sample_kind": s.get("sample_kind", "浮游生物"),
                "counted": counted,
                "handover_state": "已签收" if counted else "未签收",
                "destination": destination,
                "receiver": receiver,
                "receiver_org": org,
                "sign_id": sign.get("sign_id") if sign else None,
                "signed_at": sign.get("signed_at") if sign else None,
                "sign_location": sign.get("sign_location") if sign else None,
                "identification_status": id_status,
                "identification_species": correction.get("优势物种") or correction.get("物种鉴定") or s.get("species_hint") or None,
                "supplement_id": ident.get("supplement_id"),
                "supplement_no": ident.get("supplement_no"),
            })

        # 另一航次的同号样品：只作排除披露，绝不参与计数。
        voyage_codes = {s["sample_code"] for s in samples}
        cross_excluded = []
        for other in state["samples"]:
            if other["voyage_no"] != voyage_no and other["sample_code"] in voyage_codes:
                cross_excluded.append({
                    "sample_id": other["id"],
                    "sample_code": other["sample_code"],
                    "belongs_to_voyage": other["voyage_no"],
                    "receiver": (other.get("sign") or {}).get("receiver"),
                    "signed_at": (other.get("sign") or {}).get("signed_at"),
                    "reason": f"同号样品 {other['sample_code']} 属于航次 {other['voyage_no']}，按航次隔离，不得计入 {voyage_no} 结案",
                })

        signed_lines = [ln for ln in lines if ln["counted"]]
        if len(sign_ids) != len(set(sign_ids)):
            # 不变量被破坏属于程序错误，直接抛出而不是静默重复计数。
            raise BusinessError("签收记录出现重复 sign_id，拒绝出具回执以避免一份签收算两份样品")

        summary = {
            "registered_samples": len(samples),
            "signed_samples": len(signed_lines),
            "unsigned_samples": len(lines) - len(signed_lines),
            "identified_samples": sum(1 for ln in lines if ln["identification_status"] == "已补入"),
            "pending_identification": sum(1 for ln in signed_lines if ln["identification_status"] != "已补入"),
            "supplement_count": sum(1 for p in state["supplements"] if p.get("voyage_no") == voyage_no),
            "unique_sign_records": len(set(sign_ids)),
        }
        issued_at = now_iso()
        return {
            "id": receipt_id,
            "receipt_no": receipt_no,
            "kind": kind,
            "document_kind": kind,
            "status": "已出具",
            "voyage_no": voyage_no,
            "voyage_id": voyage.get("id") if voyage else (original or {}).get("voyage_id"),
            "voyage_name": voyage.get("船舶名称") if voyage else (original or {}).get("voyage_name"),
            "request_id": request_id,
            "original_request_id": (original or {}).get("request_id") if kind == "reissue" else request_id,
            "original_receipt_no": (original or {}).get("receipt_no") if kind == "reissue" else None,
            "captain": captain or (original or {}).get("captain"),
            "operator": operator or (captain if kind == "reissue" else ""),
            "reason": reason,
            "submitted_at": submitted_at if kind == "closure" else (original or {}).get("submitted_at", issued_at),
            "issued_at": issued_at,
            "reissued_at": issued_at if kind == "reissue" else None,
            "round": {"round_id": round_id, "sequence": round_seq},
            "summary": summary,
            "lines": lines,
            "cross_voyage_excluded": cross_excluded,
            "note": note,
            "counts_fingerprint": f"signed={summary['signed_samples']}|signs={','.join(sorted(sign_ids)) or 'none'}",
            "created_at": issued_at,
        }

    def list_closures(self, voyage_no: str | None = None) -> list[dict[str, Any]]:
        state = self.repo.snapshot()
        receipts = state["receipts"]
        if voyage_no:
            receipts = [r for r in receipts if r.get("voyage_no") == str(voyage_no).strip()]
        return list(reversed(receipts))

    def get_receipt(self, *, receipt_no: str | None = None, receipt_id: int | None = None) -> dict[str, Any] | None:
        state = self.repo.snapshot()
        if receipt_id is not None:
            return next((r for r in state["receipts"] if r["id"] == int(receipt_id)), None)
        if receipt_no:
            return next((r for r in state["receipts"] if r.get("receipt_no") == receipt_no), None)
        return None

    def get_by_request(self, request_id: str) -> dict[str, Any] | None:
        state = self.repo.snapshot()
        record = state["idempotency"].get(request_id)
        if record and record.get("scope") == "closure":
            return next((r for r in state["receipts"] if r["id"] == record["resource_id"]), None)
        # 兼容：回执自身携带 request_id 也能查到。
        return next((r for r in state["receipts"] if r.get("request_id") == request_id
                     or r.get("original_request_id") == request_id), None)

    def reissue_receipt(self, receipt_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        state = self.repo.snapshot()
        original = next((r for r in state["receipts"] if r["id"] == int(receipt_id)), None)
        if original is None:
            raise BusinessError(f"回执 {receipt_id} 不存在")

        request_id = str(pick(payload, ["request_id", "request_no", "idempotency_key", "请求号", "重发请求号"], "") or "").strip()
        if request_id and request_id in state["idempotency"]:
            record = state["idempotency"][request_id]
            if record.get("scope") == "reissue":
                receipt = next(r for r in state["receipts"] if r["id"] == record["resource_id"])
                return {"receipt": receipt, "replayed": True,
                        "message": f"重发请求 {request_id} 已处理，返回已发出的回执 {receipt['receipt_no']}，计数未增加"}
        if not request_id:
            request_id = f"REQ-REISSUE-{original['voyage_no']}-{datetime.now().strftime('%Y%m%d%H%M%S')}-{receipt_id}"

        operator = str(pick(payload, ["operator", "captain", "operator_name", "操作人", "船长"], "") or original.get("captain", "船长")).strip()
        reason = str(pick(payload, ["reason", "note", "remark", "重发原因", "备注"], "") or "回包中断或回执遗失，重新发出交接回执").strip()

        with self.repo.transaction() as st:
            original_in_tx = next(r for r in st["receipts"] if r["id"] == int(receipt_id))
            dup = st["idempotency"].get(request_id)
            if dup and dup.get("scope") == "reissue":
                receipt = next(r for r in st["receipts"] if r["id"] == dup["resource_id"])
                return {"receipt": receipt, "replayed": True,
                        "message": f"重发请求 {request_id} 已存在，返回 {receipt['receipt_no']}"}
            new_id = max((r["id"] for r in st["receipts"]), default=0) + 1
            date_part = now_iso()[:10].replace("-", "")
            new_no = f"HJ-{code_slug(original_in_tx['voyage_no'])}-{date_part}-{new_id:03d}"
            # 重发沿用原结案轮次与原提交时间，计数行从 canonical 签收记录重建。
            receipt = self._build_receipt_doc(
                st, voyage_no=original_in_tx["voyage_no"],
                voyage=store.find("research_voyage", original_in_tx.get("voyage_id")) or {},
                receipt_id=new_id, receipt_no=new_no, kind="reissue",
                request_id=request_id, captain=original_in_tx.get("captain", ""),
                submitted_at=original_in_tx.get("submitted_at"), note=reason,
                round_id=original_in_tx["round"]["round_id"],
                round_seq=original_in_tx["round"]["sequence"],
                original=original_in_tx, operator=operator, reason=reason,
            )
            st["receipts"].append(receipt)
            st["idempotency"][request_id] = {
                "scope": "reissue", "resource_id": new_id, "receipt_no": new_no,
                "original_receipt_no": original_in_tx["receipt_no"], "created_at": now_iso(),
            }
        return {"receipt": receipt, "replayed": False,
                "message": f"已重新发出交接回执 {new_no}（源自 {original['receipt_no']}）；"
                           f"样品份数仍为 {receipt['summary']['signed_samples']} 份，一次签收未重复计样"}

    # ── 鉴定更正补件 ─────────────────────────────────────────────

    def report_supplement(self, payload: dict[str, Any]) -> dict[str, Any]:
        voyage_no = str(pick(payload, ["voyage_no", "voyage", "航次编号", "航次"], "") or "").strip()
        code = sanitize_code(str(pick(payload, ["sample_code", "sample_no", "code", "样品编号"], "") or ""))
        if not voyage_no:
            raise BusinessError("报来补件必须带航次编号（voyage_no），补件只跟随本航次已签收样品")
        if not code:
            raise BusinessError("缺少样品编号（sample_code / 样品编号），例如 net_8")

        request_id = str(pick(payload, ["request_id", "request_no", "idempotency_key", "client_request_id", "请求号", "补件请求号"], "") or "").strip()
        if not request_id:
            request_id = f"REQ-SUP-{voyage_no}-{code}-{datetime.now().strftime('%Y%m%d%H%M%S')}"

        state = self.repo.snapshot()
        dup = state["idempotency"].get(request_id)
        if dup and dup.get("scope") == "supplement":
            sup = next((p for p in state["supplements"] if p["id"] == dup["resource_id"]), None)
            if sup is not None:
                return {"supplement": sup, "replayed": True,
                        "message": f"补件请求 {request_id} 已报来，返回原补件 {sup.get('supplement_no')}，未重复建档"}

        sample = self._find_signed_sample(state, voyage_no, code, payload)
        sign = sample["sign"]

        correction = payload.get("correction")
        if not isinstance(correction, dict):
            correction = {}
        # 允许把鉴定字段平铺在请求体里。
        for key in ("优势物种", "物种鉴定", "鉴定结论", "个体密度", "更正说明", "species", "density"):
            if key in payload and payload[key] not in (None, ""):
                correction[key] = payload[key]
        correction = {str(k): str(v) for k, v in correction.items() if v not in (None, "")}
        if not correction:
            raise BusinessError("鉴定更正内容为空：请提供 correction（如 优势物种 / 鉴定结论 / 更正说明）")

        reported_by = str(pick(payload, ["reported_by", "reporter", "report_org", "报告人", "报来人", "陆组"], "") or "陆上鉴定组").strip()
        reported_at = normalize_dt(pick(payload, ["reported_at", "reported_time", "received_at", "report_time", "报来时间"], None))
        note = str(pick(payload, ["note", "remark", "更正说明"], "") or "").strip()
        requested_receiver = str(pick(payload, ["receiver", "receiver_name", "接手人", "指定接手人"], "") or "").strip()

        with self.repo.transaction() as st:
            dup2 = st["idempotency"].get(request_id)
            if dup2 and dup2.get("scope") == "supplement":
                sup = next(p for p in st["supplements"] if p["id"] == dup2["resource_id"])
                return {"supplement": sup, "replayed": True,
                        "message": f"补件请求 {request_id} 已存在，返回 {sup.get('supplement_no')}"}
            sup_id = max((p["id"] for p in st["supplements"]), default=0) + 1
            sup_no = f"BJ-{code_slug(voyage_no)}-{sup_id:03d}"
            routing_note = ""
            owner_receiver = sign.get("receiver")
            owner_org = sign.get("receiver_org")
            if requested_receiver and requested_receiver != owner_receiver:
                routing_note = (
                    f"陆组填报接手人为「{requested_receiver}」，但签收记录显示真实接手人为「{owner_receiver}」；"
                    "补件按规则跟随已签收样品送交签收记录上的真实接手人"
                )
            elif not routing_note:
                routing_note = f"补件随样品 {code} 送交现场签收真实接手人：{owner_org + '·' if owner_org else ''}{owner_receiver}"
            supplement = {
                "id": sup_id,
                "supplement_no": sup_no,
                "kind": "identification_correction",
                "voyage_no": voyage_no,
                "sample_id": sample["id"],
                "sample_code": code,
                "sign_id": sign["sign_id"],
                "owner_receiver": owner_receiver,
                "owner_org": owner_org,
                "requested_receiver": requested_receiver or None,
                "routing_note": routing_note,
                "reported_by": reported_by,
                "reported_at": reported_at,
                "received_at": now_iso(),
                "correction": correction,
                "note": note,
                "request_id": request_id,
                "status": "已报来",
                "applied_at": None,
                "applied_by": None,
                "created_at": now_iso(),
            }
            st["supplements"].append(supplement)
            target = next(s for s in st["samples"] if s["id"] == sample["id"])
            target["identification"] = {
                "status": "更正待补入",
                "correction": correction,
                "supplement_id": sup_id,
                "supplement_no": sup_no,
                "reported_by": reported_by,
                "reported_at": reported_at,
                "applied_at": None,
            }
            st["idempotency"][request_id] = {
                "scope": "supplement", "resource_id": sup_id,
                "supplement_no": sup_no, "created_at": now_iso(),
            }
        return {
            "supplement": supplement,
            "replayed": False,
            "routing": {"owner_receiver": owner_receiver, "owner_org": owner_org,
                        "bound_sign_id": sign["sign_id"], "routing_note": routing_note},
            "message": (
                f"net 鉴定更正补件 {sup_no} 已报来并绑定签收单 {sign['sign_id']}；"
                f"未办鉴定归真实接手人 {owner_receiver}（{owner_org or '陆上鉴定组'}），待补入航次材料"
            ),
        }

    def _find_signed_sample(
        self, state: dict[str, Any], voyage_no: str, code: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        matches = [s for s in state["samples"] if s["voyage_no"] == voyage_no and s["sample_code"] == code]
        if not matches:
            others = [s for s in state["samples"] if s["sample_code"] == code]
            if others:
                desc = "；".join(f"{o['sample_code']}（航次 {o['voyage_no']}）" for o in others)
                raise BusinessError(
                    f"补件只能跟随本航次已签收样品：{voyage_no} 名下没有 {code}；同号样品存在于：{desc}。"
                    "禁止用另一航次的同号样品办理补件或结案",
                    details={"cross_voyage_matches": [{"voyage_no": o["voyage_no"], "sample_id": o["id"]} for o in others]},
                )
            raise BusinessError(f"航次 {voyage_no} 名下没有样品 {code}，请先登记并签收")
        sample = matches[0]
        sign_id = pick(payload, ["sign_id", "signId", "签收单号"], None)
        if sign_id and sample.get("sign") and str(sign_id) != str(sample["sign"]["sign_id"]):
            raise BusinessError(
                f"补件指定的签收单 {sign_id} 与样品 {code} 的实际签收单 {sample['sign']['sign_id']} 不一致"
            )
        if not sample.get("sign"):
            raise BusinessError(
                f"样品 {code} 在航次 {voyage_no} 尚未签收；补件必须跟着已签收的样品交给真实接手人，"
                "请先完成现场签收",
                details={"sample_id": sample["id"], "code": code, "voyage_no": voyage_no, "code": "not_signed"},
            )
        return sample

    def list_supplements(self, voyage_no: str | None = None) -> list[dict[str, Any]]:
        state = self.repo.snapshot()
        items = state["supplements"]
        if voyage_no:
            items = [p for p in items if p.get("voyage_no") == str(voyage_no).strip()]
        return list(reversed(items))

    def apply_supplement(self, supplement_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        state = self.repo.snapshot()
        sup = next((p for p in state["supplements"] if p["id"] == int(supplement_id)), None)
        if sup is None:
            raise BusinessError(f"补件 {supplement_id} 不存在")
        sample = next((s for s in state["samples"] if s["id"] == sup["sample_id"]), None)
        if sample is None:
            raise BusinessError(f"补件 {sup['supplement_no']} 关联的样品已不存在")

        if sup.get("status") == "已补入":
            return {"supplement": sup, "replayed": True,
                    "message": f"补件 {sup['supplement_no']} 的鉴定结果已写入航次材料，不重复补录"}

        operator = str(pick(payload, ["operator", "applied_by", "handler", "处理人", "补入人", "鉴定人"], "") or sup.get("owner_receiver", "陆上鉴定组")).strip()
        applied_at = normalize_dt(pick(payload, ["applied_at", "processed_at", "apply_time", "补入时间", "处理时间"], None))

        # 1) 把鉴定更正写回浮游生物调查航次材料。
        self._write_identification_to_plankton(sample, sup, applied_at, operator)

        # 2) 更新补件与样品的陆上补入时点。
        with self.repo.transaction() as st:
            sup_tx = next(p for p in st["supplements"] if p["id"] == sup["id"])
            sup_tx["status"] = "已补入"
            sup_tx["applied_at"] = applied_at
            sup_tx["applied_by"] = operator
            sample_tx = next(s for s in st["samples"] if s["id"] == sample["id"])
            ident = sample_tx.setdefault("identification", {})
            ident["status"] = "已补入"
            ident["applied_at"] = applied_at
            ident["applied_by"] = operator
            ident["correction"] = sup["correction"]
        updated = next(p for p in self.repo.snapshot()["supplements"] if p["id"] == sup["id"])
        return {"supplement": updated, "replayed": False,
                "message": f"补件 {sup['supplement_no']} 已由 {operator} 补入 {sup['voyage_no']} 航次材料，"
                           f"样品 {sup['sample_code']} 鉴定完成；现场签收时点与陆上补入时点均已留痕"}

    def _write_identification_to_plankton(
        self, sample: dict[str, Any], sup: dict[str, Any], applied_at: str, operator: str
    ) -> None:
        with store.edit("plankton_survey"):
            rows = store.rows("plankton_survey")
            row = next((r for r in rows if r.get("id") == sample.get("plankton_entry_id")), None)
            if row is None:
                row = next((r for r in rows
                            if str(r.get("样品编号", "")) == sample["sample_code"]
                            and str(r.get("航次编号", "")) == sample["voyage_no"]), None)
            if row is None:
                # 关联材料缺失时补建一条，保证鉴定始终落在相应航次名下。
                new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
                row = {"id": new_id}
                rows.append(row)
            correction = sup.get("correction") or {}
            for key, value in correction.items():
                row[key] = value
            if correction.get("优势物种"):
                row["优势物种"] = correction["优势物种"]
            if correction.get("个体密度"):
                row["个体密度"] = correction["个体密度"]
            row["status"] = "已鉴定"
            row["pending"] = False
            row["样品编号"] = sample["sample_code"]
            row["航次编号"] = sample["voyage_no"]
            row["鉴定补入来源"] = "陆上鉴定更正补件"
            row["补件编号"] = sup.get("supplement_no")
            row["补入时间"] = applied_at
            row["补入人"] = operator
            old_note = str(row.get("备注说明", ""))
            marker = f"[陆组补入 {sup.get('supplement_no')}@{applied_at[:16].replace('T', ' ')}]"
            if marker not in old_note:
                row["备注说明"] = f"{old_note} {marker}".strip()

    # ── 复核与不变量核对 ────────────────────────────────────────

    def invariants(self) -> dict[str, Any]:
        state = self.repo.snapshot()
        voyages = sorted({s["voyage_no"] for s in state["samples"]} | {
            r["voyage_no"] for r in state["receipts"]})
        voyage_checks = []
        violations: list[str] = []
        for code in voyages:
            samples = self._voyage_samples(state, code)
            sign_records = [s["sign"]["sign_id"] for s in samples if s.get("sign")]
            duplicate_signs = sorted({sid for sid in sign_records if sign_records.count(sid) > 1})
            if duplicate_signs:
                violations.append(f"航次 {code} 存在重复签收单：{duplicate_signs}")
            receipt_checks = []
            for r in state["receipts"]:
                if r["voyage_no"] != code:
                    continue
                counted_lines = [ln for ln in r["lines"] if ln["counted"]]
                ok = (
                    r["summary"]["signed_samples"] == len(counted_lines)
                    == r["summary"]["unique_sign_records"]
                    == len({ln["sign_id"] for ln in counted_lines if ln["sign_id"]})
                )
                if not ok:
                    violations.append(f"回执 {r['receipt_no']} 计数与签收记录不一致")
                receipt_checks.append({
                    "receipt_no": r["receipt_no"], "kind": r["document_kind"],
                    "request_id": r["request_id"], "ok": ok,
                    "counted_samples": r["summary"]["signed_samples"],
                    "line_count": len(counted_lines),
                })
            latest_closure = next((r for r in reversed(state["receipts"])
                                   if r["voyage_no"] == code and r["document_kind"] == "closure"), None)
            current_round = None
            if latest_closure:
                current_round = {
                    "round_id": latest_closure["round"]["round_id"],
                    "receipt_no": latest_closure["receipt_no"],
                    "request_id": latest_closure["request_id"],
                    "counted_codes": [ln["sample_code"] for ln in latest_closure["lines"] if ln["counted"]],
                    "excluded_cross_voyage_codes": [
                        {"sample_code": x["sample_code"], "voyage": x["belongs_to_voyage"]}
                        for x in latest_closure["cross_voyage_excluded"]
                    ],
                    "pending_identifications": [
                        {"sample_code": ln["sample_code"], "owner_receiver": ln["receiver"],
                         "sign_id": ln["sign_id"]}
                        for ln in latest_closure["lines"]
                        if ln["counted"] and ln["identification_status"] != "已补入"
                    ],
                }
            voyage_checks.append({
                "voyage_no": code,
                "registered": len(samples),
                "signed": len(sign_records),
                "duplicate_sign_ids": duplicate_signs,
                "receipts": receipt_checks,
                "current_round": current_round,
            })
        return {"ok": not violations, "violations": violations, "voyages": voyage_checks,
                "counts": {"samples": len(state["samples"]), "receipts": len(state["receipts"]),
                           "supplements": len(state["supplements"]),
                           "idempotency_keys": len(state["idempotency"])}}

    def state_overview(self) -> dict[str, Any]:
        return self.repo.snapshot()


handover_service = HandoverService()
