"""归档图件清册与完挖归档接口。

固定业务路径，注册顺序先于通用资源路由，避免 ``/api/{module}`` 动态匹配
吞掉 ``/api/archive-completions`` 等路径。主路径沿用本项目自定义接口的
kebab-case 约定（如 ``/api/feature-media/{id}``），同时提供下划线别名。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

from app.services.archive_completion import archive_completion_service
from app.services.archive_manifest import archive_manifest_service

router = APIRouter(prefix="/api", tags=["归档清册与完挖归档"])


@router.get("/archive-manifest")
@router.get("/archive_manifest")
def archive_manifest_query(
    trench_id: int | None = Query(default=None),
    trench_code: str | None = Query(default=None),
    feature_id: int | None = Query(default=None),
    feature_code: str | None = Query(default=None),
) -> dict[str, Any]:
    """按探方（默认）或遗迹读取当前实时装配的归档图件清册。"""
    if feature_id is not None or feature_code:
        return archive_manifest_service.feature_manifest(
            feature_id=feature_id, feature_code=feature_code)
    return archive_manifest_service.trench_manifest(
        trench_id=trench_id, trench_code=trench_code)


@router.get("/archive-manifest/trench/{trench_id}")
@router.get("/archive_manifest/trench/{trench_id}")
@router.get("/archive-manifest/{trench_id}")
@router.get("/archive_manifest/{trench_id}")
@router.get("/archive/trench/{trench_id}/manifest")
@router.get("/trench-layout/{trench_id}/archive-manifest")
@router.get("/trench_layout/{trench_id}/archive_manifest")
def trench_archive_manifest(trench_id: int) -> dict[str, Any]:
    """探方完成发掘核对用的归档图件清册（实时装配，非封存快照）。"""
    return archive_manifest_service.trench_manifest(trench_id=trench_id)


@router.get("/archive-manifest/feature/{feature_id}")
@router.get("/archive_manifest/feature/{feature_id}")
@router.get("/archive/feature/{feature_id}/manifest")
@router.get("/feature-record/{feature_id}/archive-manifest")
@router.get("/feature_record/{feature_id}/archive_manifest")
def feature_archive_manifest(feature_id: int) -> dict[str, Any]:
    """单个遗迹自己的归档范围清册。"""
    return archive_manifest_service.feature_manifest(feature_id=feature_id)


@router.post("/archive-completions")
@router.post("/archive_completions")
@router.post("/archive-completion")
@router.post("/archive_completion")
@router.post("/archive-manifest")
@router.post("/archive_manifest")
def submit_archive_completion(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """提交完挖归档。以完挖号幂等：重试返回第一次的归档回执与封存清册。"""
    return archive_completion_service.submit(payload)


@router.get("/archive-completions")
@router.get("/archive_completions")
def list_archive_completions() -> dict[str, Any]:
    """完挖归档回执台账（按办结顺序），用于核对验收次数。"""
    records = archive_completion_service.list_all()
    items = [
        {
            "completion_no": r["completion_no"],
            "完挖号": r.get("完挖号", r["completion_no"]),
            "receipt_no": r["receipt"]["receipt_no"],
            "回执编号": r["receipt"]["回执编号"],
            "scope": r.get("scope"),
            "scope_key": r.get("scope_key"),
            "trench_code": r.get("trench_code"),
            "feature_code": r.get("feature_code"),
            "status": r["receipt"]["status"],
            "manifest_hash": r["receipt"]["manifest_hash"],
            "counts": r["receipt"]["counts"],
            "complete": r["receipt"]["complete"],
            "created_at": r.get("created_at"),
        }
        for r in records
    ]
    return {"ok": True, "total": len(items), "items": items}


@router.get("/archive-completions/{completion_no}")
@router.get("/archive_completions/{completion_no}")
@router.get("/archive/completion/{completion_no}")
def get_archive_completion(completion_no: str) -> dict[str, Any]:
    record = archive_completion_service.get_completion(completion_no)
    if record is None:
        raise HTTPException(status_code=404, detail=f"完挖号 {completion_no} 没有归档回执")
    return {
        "ok": True,
        "completion_no": record["completion_no"],
        "完挖号": record["completion_no"],
        "receipt": record["receipt"],
        "archive_receipt": record["receipt"],
        "回执": record["receipt"],
        "manifest": record["manifest"],
        "snapshot": record["manifest"],
        "record": record,
        "replayed": False,
    }


@router.get("/archive-receipt/{completion_no}")
@router.get("/archive_receipt/{completion_no}")
def get_archive_receipt(completion_no: str) -> dict[str, Any]:
    """归档回执的简化查询别名。"""
    receipt = archive_completion_service.get_receipt(completion_no)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"完挖号 {completion_no} 的归档回执不存在")
    return {"ok": True, "receipt": receipt, "回执": receipt}


@router.post("/trench-layout/{trench_id}/archive-completion")
@router.post("/trench_layout/{trench_id}/archive_completion")
@router.post("/archive/trench/{trench_id}/complete")
def submit_trench_archive_completion(
    trench_id: int,
    payload: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    """探方维度的完挖归档提交（完挖号放在请求体中）。"""
    return archive_completion_service.submit(payload, path_trench_id=trench_id)


@router.get("/trench-layout/{trench_id}/archive-completion")
@router.get("/trench_layout/{trench_id}/archive_completion")
def get_trench_archive_completion(
    trench_id: int,
    completion_no: str | None = Query(default=None),
) -> dict[str, Any]:
    """查询探方某次完挖归档；给完挖号取指定回执，否则取最近一次。"""
    if completion_no:
        record = archive_completion_service.get_completion(completion_no)
        if record is None:
            raise HTTPException(status_code=404,
                                detail=f"完挖号 {completion_no} 没有归档回执")
        return {
            "ok": True,
            "completion_no": record["completion_no"],
            "receipt": record["receipt"],
            "manifest": record["manifest"],
            "record": record,
        }
    record = archive_completion_service.latest_for_trench(trench_id=trench_id)
    if record is None:
        return {"ok": False,
                "message": f"探方 {trench_id} 尚无完挖归档回执", "items": []}
    return {
        "ok": True,
        "completion_no": record["completion_no"],
        "receipt": record["receipt"],
        "manifest": record["manifest"],
        "record": record,
    }
