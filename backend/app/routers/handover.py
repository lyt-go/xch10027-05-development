"""交接补件接口：样品登记/签收、航次结案回执、鉴定更正补件、时间线与复核。

主前缀 ``/api/handover``；同时把同一组操作挂到
``/api/handover-supplement`` 与 ``/api/voyage-handover`` 两个别名前缀，
便于不同入口（工作台、航次详情页、外部核对脚本）按业务名调用。

业务规则全部在 ``app.services.handover``，本文件只做参数适配与协议返回。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.routing import APIRoute

from app.services.handover import BusinessError, handover_service

router = APIRouter(tags=["交接补件"])

PRIMARY_PREFIX = "/api/handover"
ALIAS_PREFIXES = ["/api/handover-supplement", "/api/voyage-handover"]


def ok(message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": True, "message": message, **extra}


def fail(error: BusinessError) -> dict[str, Any]:
    # 与通用资源路由一致：业务拒绝返回 200 + ok=False，由前端展示原因。
    return {"ok": False, "message": error.message, "details": error.details}


# ── 航次交接总览与详情 ────────────────────────────────────────────

@router.get(f"{PRIMARY_PREFIX}")
def handover_index() -> dict[str, Any]:
    """交接补件模块入口：航次交接列表 + 全局计数。"""
    listing = handover_service.list_voyages()
    inv = handover_service.invariants()
    return ok("交接补件处理已就绪", voyages=listing["items"], total=listing["total"], invariants=inv)


@router.post(f"{PRIMARY_PREFIX}")
def handover_root_create(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """模块根登记入口：兼容通用资源契约 ``{values: {...}}`` 与直接样品报文。

    交接补件的主登记对象是「航次交接样品」，因此根 POST 分派到样品登记；
    完整工作流请使用 /samples、/samples/{id}/sign、/closures 等语义端点。
    """
    values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
    try:
        result = handover_service.register_sample(values)
    except BusinessError as exc:
        return fail(exc)
    return ok(result["message"], sample=result["sample"], replayed=result["replayed"])


@router.get(f"{PRIMARY_PREFIX}/voyages")
def list_handover_voyages(keyword: str | None = Query(default=None)) -> dict[str, Any]:
    listing = handover_service.list_voyages(keyword=keyword)
    return ok("航次交接列表读取成功", items=listing["items"], total=listing["total"])


@router.get(f"{PRIMARY_PREFIX}/voyages/{{voyage_no}}")
def voyage_detail(voyage_no: str) -> dict[str, Any]:
    detail = handover_service.get_voyage_detail(voyage_no)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"航次 {voyage_no} 没有交接记录且航次档案不存在")
    return ok("航次交接详情读取成功", **detail)


@router.get(f"{PRIMARY_PREFIX}/voyages/{{voyage_no}}/timeline")
def voyage_timeline(voyage_no: str) -> dict[str, Any]:
    if handover_service.find_voyage(voyage_no) is None and not handover_service.get_voyage_detail(voyage_no):
        raise HTTPException(status_code=404, detail=f"航次 {voyage_no} 不存在")
    events = handover_service.build_timeline(voyage_no)
    return ok("时间线读取成功", voyage_no=voyage_no, events=events, total=len(events))


@router.get(f"{PRIMARY_PREFIX}/voyages/{{voyage_no}}/pending-identifications")
def pending_identifications(voyage_no: str) -> dict[str, Any]:
    try:
        items = handover_service.pending_identifications(voyage_no)
    except BusinessError as exc:
        return fail(exc)
    return ok("待办鉴定归属读取成功", voyage_no=voyage_no, items=items, total=len(items))


# ── 样品登记与签收 ─────────────────────────────────────────────────

@router.get(f"{PRIMARY_PREFIX}/samples")
def list_samples(voyage_no: str | None = Query(default=None)) -> dict[str, Any]:
    items = handover_service.list_samples(voyage_no)
    return ok("交接样品列表读取成功", items=items, total=len(items))


@router.post(f"{PRIMARY_PREFIX}/samples")
def register_sample(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    try:
        result = handover_service.register_sample(payload)
    except BusinessError as exc:
        return fail(exc)
    return ok(result["message"], sample=result["sample"], replayed=result["replayed"])


@router.post(f"{PRIMARY_PREFIX}/samples/{{sample_id}}/sign")
def sign_sample(sample_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    try:
        result = handover_service.sign_sample(sample_id, payload)
    except BusinessError as exc:
        return fail(exc)
    return ok(result["message"], sample=result["sample"], replayed=result["replayed"])


@router.post(f"{PRIMARY_PREFIX}/sign")
def sign_by_code(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """按 航次编号 + 样品编号 现场签收（航次隔离）。"""
    try:
        result = handover_service.sign_by_code(payload)
    except BusinessError as exc:
        return fail(exc)
    return ok(result["message"], sample=result["sample"], replayed=result["replayed"])


# ── 结案提交与回执 ────────────────────────────────────────────────

@router.post(f"{PRIMARY_PREFIX}/closures")
def submit_closure(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """船长提交航次结案；同一 request_id 重放返回原回执（回包中断恢复）。"""
    try:
        result = handover_service.submit_closure(payload)
    except BusinessError as exc:
        return fail(exc)
    return ok(result["message"], receipt=result["receipt"], replayed=result["replayed"])


@router.get(f"{PRIMARY_PREFIX}/closures")
def list_closures(voyage_no: str | None = Query(default=None)) -> dict[str, Any]:
    items = handover_service.list_closures(voyage_no)
    return ok("结案回执列表读取成功", items=items, total=len(items))


@router.get(f"{PRIMARY_PREFIX}/closures/by-request/{{request_id}}")
def closure_by_request(request_id: str) -> dict[str, Any]:
    """回包中断后，从原提交请求号查询航次结案回执。"""
    receipt = handover_service.get_by_request(request_id)
    if receipt is None:
        return {"ok": False, "message": f"未查询到请求 {request_id} 对应的结案提交",
                "request_id": request_id, "receipt": None}
    detail = handover_service.get_voyage_detail(receipt["voyage_no"])
    return ok("已从航次结案回执查询到原提交请求", receipt=receipt,
             voyage_no=receipt["voyage_no"],
             pending_identifications=(detail or {}).get("pending_identifications", []))


@router.get(f"{PRIMARY_PREFIX}/receipts/{{receipt_no}}")
def get_receipt(receipt_no: str) -> dict[str, Any]:
    receipt = handover_service.get_receipt(receipt_no=receipt_no)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"回执 {receipt_no} 不存在")
    return ok("回执读取成功", receipt=receipt)


@router.post(f"{PRIMARY_PREFIX}/receipts/{{receipt_id}}/reissue")
def reissue_receipt(receipt_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """重新发出交接回执：生成新文书，计数仍来自唯一签收记录。"""
    try:
        result = handover_service.reissue_receipt(receipt_id, payload)
    except BusinessError as exc:
        return fail(exc)
    return ok(result["message"], receipt=result["receipt"], replayed=result["replayed"])


# ── 鉴定更正补件 ─────────────────────────────────────────────────

@router.get(f"{PRIMARY_PREFIX}/supplements")
def list_supplements(voyage_no: str | None = Query(default=None)) -> dict[str, Any]:
    items = handover_service.list_supplements(voyage_no)
    return ok("鉴定补件列表读取成功", items=items, total=len(items))


@router.post(f"{PRIMARY_PREFIX}/supplements")
def report_supplement(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """陆组报来鉴定更正：绑定本航次已签收样品，归属真实接手人。"""
    try:
        result = handover_service.report_supplement(payload)
    except BusinessError as exc:
        return fail(exc)
    return ok(result["message"], supplement=result["supplement"],
              routing=result.get("routing"), replayed=result["replayed"])


@router.post(f"{PRIMARY_PREFIX}/supplements/{{supplement_id}}/apply")
def apply_supplement(supplement_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """继续处理样品鉴定：把更正补入航次材料（plankton_survey）并记录陆上补入时点。"""
    try:
        result = handover_service.apply_supplement(supplement_id, payload)
    except BusinessError as exc:
        return fail(exc)
    return ok(result["message"], supplement=result["supplement"], replayed=result["replayed"])


# ── 复核与不变量 ─────────────────────────────────────────────────

@router.get(f"{PRIMARY_PREFIX}/invariants")
def invariants() -> dict[str, Any]:
    return ok("交接计数不变量核对完成", **handover_service.invariants())


@router.get(f"{PRIMARY_PREFIX}/state")
def state_overview() -> dict[str, Any]:
    return ok("交接状态快照", state=handover_service.state_overview())


# ── 别名前缀：同一组处理函数挂到业务别名路径 ──────────────────────

def _register_aliases() -> None:
    primary_routes = [r for r in router.routes if isinstance(r, APIRoute)]
    for route in primary_routes:
        if not route.path.startswith(PRIMARY_PREFIX):
            continue
        suffix = route.path[len(PRIMARY_PREFIX):]
        for alias_prefix in ALIAS_PREFIXES:
            alias_path = f"{alias_prefix}{suffix}"
            if any(isinstance(r, APIRoute) and r.path == alias_path for r in router.routes):
                continue
            router.add_api_route(
                alias_path,
                route.endpoint,
                methods=sorted(route.methods - {"HEAD"}),
                include_in_schema=False,
                name=f"alias_{route.name}",
            )


_register_aliases()
