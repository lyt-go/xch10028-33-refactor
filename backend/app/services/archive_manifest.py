"""共用的归档图件清册装配。

遗迹媒体概览（``feature_record.feature_media_overview``）与探方概览
（``trench_layout.trench_strata_overview``）原本各自手写了一遍
“按遗迹编号匹配照片/图件”的代码。本模块把匹配与清册装配收敛到一处：

* 匹配一律沿用既有口径：``摄影记录.拍摄对象 == 遗迹编号``、
  ``绘图档案.绘图对象 == 遗迹编号``（字符串化后比较），因此详情投影、
  探方计数与 CSV 导出的既有行为保持不变；
* 归档图件清册以图件的**原编号**（``绘图编号``，兼容 ``原编号`` 字段）
  作为归档对象身份与去重/覆盖键——同一原编号的记录后装覆盖先装，
  不同原编号的两件归档对象始终逐件区分，不会因为同属一个遗迹/探方而合并；
* 清册同时给出每件图件的审核状态（已审核/核准 vs 须补核），
  供完挖归档快照与档案员核对使用。

完挖归档的幂等提交与回执见 :mod:`app.services.archive_completion`。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Iterable

from app.store import store

FEATURE_MODULE = "feature_record"
TRENCH_MODULE = "trench_layout"
PHOTO_MODULE = "photography_log"
DRAWING_MODULE = "drawing_archive"

FEATURE_CODE_FIELD = "遗迹编号"
TRENCH_CODE_FIELD = "探方编号"
FEATURE_TRENCH_FIELD = "所属探方"
PHOTO_OBJECT_FIELD = "拍摄对象"
DRAWING_OBJECT_FIELD = "绘图对象"
DRAWING_NO_FIELD = "绘图编号"
ORIGINAL_NO_FIELD = "原编号"
DRAWING_TYPE_FIELD = "绘图类型"

#: 视为“已审核 / 已核准”的图件状态（含绘图档案既有终态“已归档”）。
APPROVED_STATUSES = {
    "已归档", "已审核", "已核准", "审查通过", "审核通过", "复核通过",
    "已复核", "验收通过", "已验收", "已入库",
}
#: 明确退回 / 不通过的状态。
REJECTED_STATUSES = {
    "审核不通过", "审查不通过", "核准不通过", "未通过", "已退回", "退回修改",
    "不合格", "验收不通过",
}
#: 显式审核标记字段（测试/档案台账可能在原始行上携带）。
REVIEW_MARKER_FIELDS = [
    "审核状态", "审查状态", "核准状态", "核验状态", "校对状态",
    "审核结果", "审查结果", "核准结果", "复核结果", "验收结果",
]
#: 布尔型 / 短值审核标记字段。
APPROVED_FLAG_FIELDS = [
    "已审核", "已核准", "已核验", "审核通过", "审查通过", "核准通过",
    "reviewed", "approved", "verified", "is_approved", "audit_passed",
]
APPROVED_MARKER_TOKENS = ("通过", "核准", "合格", "已核", "approved", "pass", "ok")
REJECTED_MARKER_TOKENS = ("不通过", "未通过", "退回", "驳回", "不合格", "reject", "fail")
APPROVED_SCALAR_VALUES = {"已审核", "已核准", "已核验", "通过", "核准", "合格",
                          "true", "1", "yes", "y", "approved", "pass"}

SECTION_TYPE_TOKENS = ("剖面",)


# ---------------------------------------------------------------------------
# 基础匹配：与旧两处手写代码完全同口径
# ---------------------------------------------------------------------------

def match_rows(module: str, field: str, code: Any) -> list[dict[str, Any]]:
    """按业务编号字段精确匹配行；比较口径与旧实现一致（行值字符串化）。"""
    return [
        row for row in store.rows(module)
        if str(row.get(field, "")) == code
    ]


def feature_code(feature: dict[str, Any]) -> str:
    return str(feature.get(FEATURE_CODE_FIELD, "") or "")


def trench_code(trench: dict[str, Any]) -> str:
    return str(trench.get(TRENCH_CODE_FIELD, "") or "")


def features_of_trench(trench_code_value: str) -> list[dict[str, Any]]:
    """该探方下的全部遗迹（``feature_record.所属探方 == 探方编号``）。"""
    return match_rows(FEATURE_MODULE, FEATURE_TRENCH_FIELD, trench_code_value)


def photos_of_feature(feature_code_value: Any) -> list[dict[str, Any]]:
    return match_rows(PHOTO_MODULE, PHOTO_OBJECT_FIELD, feature_code_value)


def drawings_of_feature(feature_code_value: Any) -> list[dict[str, Any]]:
    return match_rows(DRAWING_MODULE, DRAWING_OBJECT_FIELD, feature_code_value)


def photos_of_trench(trench_code_value: str) -> list[dict[str, Any]]:
    """探方下全部遗迹的照片（保持旧概览的 any 匹配与顺序）。"""
    features = features_of_trench(trench_code_value)
    photos: list[dict[str, Any]] = []
    for photo in store.rows(PHOTO_MODULE):
        if any(str(photo.get(PHOTO_OBJECT_FIELD, "")) == f.get(FEATURE_CODE_FIELD, "")
               for f in features):
            photos.append(photo)
    return photos


def drawings_of_trench(trench_code_value: str) -> list[dict[str, Any]]:
    """探方下全部遗迹的归档图件（保持旧概览的 any 匹配与顺序）。"""
    features = features_of_trench(trench_code_value)
    drawings: list[dict[str, Any]] = []
    for drawing in store.rows(DRAWING_MODULE):
        if any(str(drawing.get(DRAWING_OBJECT_FIELD, "")) == f.get(FEATURE_CODE_FIELD, "")
               for f in features):
            drawings.append(drawing)
    return drawings


def trench_media_collector(trench_code_value: str) -> dict[str, list[dict[str, Any]]]:
    """一次性取回探方范围的遗迹、照片、图件，供概览计数与清册共用。"""
    features = features_of_trench(trench_code_value)
    feature_codes = [f.get(FEATURE_CODE_FIELD, "") for f in features]
    photos = [
        row for row in store.rows(PHOTO_MODULE)
        if any(str(row.get(PHOTO_OBJECT_FIELD, "")) == code for code in feature_codes)
    ]
    drawings = [
        row for row in store.rows(DRAWING_MODULE)
        if any(str(row.get(DRAWING_OBJECT_FIELD, "")) == code for code in feature_codes)
    ]
    return {"features": features, "photos": photos, "drawings": drawings}


# ---------------------------------------------------------------------------
# 原编号身份、审核状态与清册条目
# ---------------------------------------------------------------------------

def drawing_original_no(drawing: dict[str, Any]) -> str:
    """图件的原编号：优先 ``绘图编号``，兼容台账上的 ``原编号``。"""
    value = drawing.get(DRAWING_NO_FIELD)
    if value in (None, ""):
        value = drawing.get(ORIGINAL_NO_FIELD)
    return str(value or "")


def is_section_drawing(drawing: dict[str, Any]) -> bool:
    drawing_type = str(drawing.get(DRAWING_TYPE_FIELD, "") or "")
    return any(token in drawing_type for token in SECTION_TYPE_TOKENS)


def _marker_state(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return "approved" if value else "pending"
    if isinstance(value, (int, float)):
        return "approved" if value == 1 else "pending"
    text = str(value).strip()
    low = text.casefold()
    if any(token in text for token in REJECTED_MARKER_TOKENS) or \
            any(token in low for token in ("reject", "fail")):
        return "rejected"
    if text in APPROVED_SCALAR_VALUES or low in {v.casefold() for v in APPROVED_SCALAR_VALUES}:
        return "approved"
    if any(token in text for token in APPROVED_MARKER_TOKENS) or \
            any(token in low for token in ("approved", "pass")):
        return "approved"
    return None


def drawing_review_state(drawing: dict[str, Any]) -> str:
    """返回 ``approved``（已审核/核准）、``pending``（须补核/审查中）或 ``rejected``。"""
    status = str(drawing.get("status", "") or "").strip()
    if status in REJECTED_STATUSES:
        return "rejected"
    if status in APPROVED_STATUSES:
        return "approved"
    for field in REVIEW_MARKER_FIELDS:
        state = _marker_state(drawing.get(field))
        if state is not None:
            return state
    for field in APPROVED_FLAG_FIELDS:
        if field in drawing:
            state = _marker_state(drawing.get(field))
            if state is not None:
                return state
    if status in REJECTED_STATUSES:
        return "rejected"
    return "pending"


def photo_review_state(photo: dict[str, Any]) -> str:
    status = str(photo.get("status", "") or "").strip()
    if status in {"需重拍", "审核不通过", "未通过", "退回"}:
        return "rejected"
    if status in {"已归档", "已整理", "已审核", "已核准", "已复核"}:
        return "approved" if status != "已整理" else "pending"
    for field in REVIEW_MARKER_FIELDS + APPROVED_FLAG_FIELDS:
        if field in photo:
            state = _marker_state(photo.get(field))
            if state is not None:
                return state
    return "pending"


def drawing_manifest_item(drawing: dict[str, Any]) -> dict[str, Any]:
    """把绘图档案行规范化为清册条目（保留原编号与全部原始字段）。"""
    no = drawing_original_no(drawing)
    state = drawing_review_state(drawing)
    section = is_section_drawing(drawing)
    item: dict[str, Any] = {
        # 身份键：原编号
        "id": drawing.get("id"),
        "original_no": no,
        "原编号": no,
        "code": no,
        "drawing_no": no,
        DRAWING_NO_FIELD: drawing.get(DRAWING_NO_FIELD),
        # 归属
        "feature_code": str(drawing.get(DRAWING_OBJECT_FIELD, "") or ""),
        DRAWING_OBJECT_FIELD: drawing.get(DRAWING_OBJECT_FIELD),
        # 展示字段（与遗迹媒体/探方概览投影同源）
        "type": drawing.get(DRAWING_TYPE_FIELD),
        DRAWING_TYPE_FIELD: drawing.get(DRAWING_TYPE_FIELD),
        "scale": drawing.get("绘图比例"),
        "绘图比例": drawing.get("绘图比例"),
        "date": drawing.get("绘图日期"),
        "绘图日期": drawing.get("绘图日期"),
        "material": drawing.get("绘图材料"),
        "绘图材料": drawing.get("绘图材料"),
        "author": drawing.get("绘图人"),
        "绘图人": drawing.get("绘图人"),
        "remark": drawing.get("备注说明"),
        "备注说明": drawing.get("备注说明"),
        "status": drawing.get("status"),
        # 审核核对
        "review_state": state,
        "reviewed": state == "approved",
        "approved": state == "approved",
        "audit_status": {"approved": "已审核", "pending": "须补核", "rejected": "退回补核"}[state],
        "审核状态": {"approved": "已审核", "pending": "待补核", "rejected": "审核不通过"}[state],
        "is_section": section,
        "section_drawing": section,
        "剖面图": section,
        "record": drawing,
        "raw": drawing,
    }
    return item


def photo_manifest_item(photo: dict[str, Any]) -> dict[str, Any]:
    state = photo_review_state(photo)
    return {
        "id": photo.get("id"),
        "photo_id": photo.get("id"),
        "feature_code": str(photo.get(PHOTO_OBJECT_FIELD, "") or ""),
        PHOTO_OBJECT_FIELD: photo.get(PHOTO_OBJECT_FIELD),
        "type": photo.get("拍摄类型"),
        "拍摄类型": photo.get("拍摄类型"),
        "angle": photo.get("拍摄角度"),
        "拍摄角度": photo.get("拍摄角度"),
        "date": photo.get("拍摄日期"),
        "拍摄日期": photo.get("拍摄日期"),
        "location": photo.get("存储位置"),
        "存储位置": photo.get("存储位置"),
        "photographer": photo.get("拍摄人"),
        "拍摄人": photo.get("拍摄人"),
        "status": photo.get("status"),
        "review_state": state,
        "approved": state == "approved",
        "record": photo,
        "raw": photo,
    }


def index_by_original_no(items: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """按原编号建索引；同一原编号后装覆盖先装，不同原编号各自保留。"""
    index: dict[str, dict[str, Any]] = {}
    for item in items:
        no = str(item.get("original_no") or item.get("原编号") or "")
        if not no:
            # 没有原编号的异常台账行退化为按 id 区分，绝不互相覆盖。
            no = f"#id-{item.get('id')}"
            item = {**item, "original_no": no, "原编号": no}
        index[no] = item  # 覆盖（overlay）：同原编号以最新装配结果为准
    return index


def dedupe_by_original_no(drawings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """保持首次出现顺序、按原编号去重并覆盖。"""
    indexed = index_by_original_no(drawing_manifest_item(d) for d in drawings)
    return list(indexed.values())


# ---------------------------------------------------------------------------
# 清册装配
# ---------------------------------------------------------------------------

def _summarize_feature(feature: dict[str, Any],
                       photos: list[dict[str, Any]],
                       drawings: list[dict[str, Any]]) -> dict[str, Any]:
    photo_items = [photo_manifest_item(p) for p in photos]
    drawing_items = dedupe_by_original_no(drawings)
    approved = [d for d in drawing_items if d["review_state"] == "approved"]
    pending = [d for d in drawing_items if d["review_state"] != "approved"]
    sections = [d for d in drawing_items if d["is_section"]]
    verified_checklist = [
        {"original_no": d["original_no"], "原编号": d["原编号"],
         "type": d["type"], "status": d["status"], "id": d["id"]}
        for d in approved
    ]
    missing: list[str] = []
    if not photo_items:
        missing.append(f"{feature_code(feature)} 缺少照片记录")
    if not sections:
        missing.append(f"{feature_code(feature)} 缺少剖面图")
    for d in pending:
        kind = "剖面图" if d["is_section"] else "图件"
        missing.append(
            f"{feature_code(feature)} {kind} {d['original_no']} "
            f"审核状态为{d['audit_status']}，须补核"
        )
    return {
        "id": feature.get("id"),
        "feature_code": feature_code(feature),
        "原编号": feature_code(feature),
        "feature": feature,
        "photo_count": len(photo_items),
        "drawing_count": len(drawing_items),
        "section_count": len(sections),
        "approved_count": len(approved),
        "pending_count": len(pending),
        "photos": photo_items,
        "drawings": drawing_items,
        "items": drawing_items,
        "section_drawings": sections,
        "剖面图": sections,
        "approved_drawings": approved,
        "reviewed_drawings": approved,
        "adopted_drawings": drawing_items,
        "pending_verification": pending,
        "needs_recheck": pending,
        "checklist": verified_checklist,
        "已核清单": verified_checklist,
        "complete": not missing,
        "missing": missing,
    }


def build_trench_manifest(trench: dict[str, Any]) -> dict[str, Any]:
    """装配一个探方的共用归档图件清册（当前实时台账，不做快照封存）。"""
    t_code = trench_code(trench)
    collected = trench_media_collector(t_code)
    feature_blocks = [
        _summarize_feature(f, photos_of_feature(f.get(FEATURE_CODE_FIELD, "")),
                           drawings_of_feature(f.get(FEATURE_CODE_FIELD, "")))
        for f in collected["features"]
    ]
    all_photos = [photo_manifest_item(p) for p in collected["photos"]]
    all_drawings = dedupe_by_original_no(collected["drawings"])
    approved = [d for d in all_drawings if d["review_state"] == "approved"]
    pending = [d for d in all_drawings if d["review_state"] != "approved"]
    sections = [d for d in all_drawings if d["is_section"]]
    checklist = [
        {"original_no": d["original_no"], "原编号": d["原编号"],
         "feature_code": d["feature_code"], "type": d["type"],
         "status": d["status"], "id": d["id"]}
        for d in approved
    ]
    missing: list[str] = []
    for block in feature_blocks:
        missing.extend(block["missing"])
    complete = bool(feature_blocks) and not missing
    return {
        "ok": True,
        "scope": "trench",
        "scope_key": f"trench:{t_code}",
        "trench_id": trench.get("id"),
        "trench_code": t_code,
        "探方编号": t_code,
        "trench": trench,
        "feature_count": len(feature_blocks),
        "features": feature_blocks,
        # 平铺的逐件清单（依原编号区分、按原编号去重覆盖）
        "photos": all_photos,
        "photo_items": all_photos,
        "drawings": all_drawings,
        "drawing_manifest": all_drawings,
        "items": all_drawings,
        "archive_manifest": all_drawings,
        "section_drawings": sections,
        "approved_drawings": approved,
        "reviewed_drawings": approved,
        "adopted_drawings": all_drawings,
        "pending_verification": pending,
        "needs_recheck": pending,
        "checklist": checklist,
        "已核清单": checklist,
        "photo_count": len(all_photos),
        "drawing_count": len(all_drawings),
        "section_count": len(sections),
        "approved_count": len(approved),
        "pending_count": len(pending),
        "complete": complete,
        "archive_complete": complete,
        "qualified": complete,
        "missing": missing,
        "reconciliation": reconcile_manifest(all_photos, all_drawings, checklist),
        "assembled_at": datetime.now().isoformat(timespec="seconds"),
    }


def build_feature_manifest(feature: dict[str, Any]) -> dict[str, Any]:
    """装配单个遗迹自己的归档范围（同一探方下不同遗迹各有独立清册）。"""
    code = feature_code(feature)
    photos = photos_of_feature(code)
    drawings = drawings_of_feature(code)
    block = _summarize_feature(feature, photos, drawings)
    block.update({
        "ok": True,
        "scope": "feature",
        "scope_key": f"feature:{code}",
        "feature_id": feature.get("id"),
        "feature_code": code,
        "遗迹编号": code,
        "feature": feature,
        "trench_code": feature.get(FEATURE_TRENCH_FIELD, ""),
        "trench_id": _trench_id_of_code(str(feature.get(FEATURE_TRENCH_FIELD, "") or "")),
        "photos": block["photos"],
        "drawings": block["drawings"],
        "items": block["items"],
        "drawing_manifest": block["drawings"],
        "archive_manifest": block["drawings"],
        "section_drawings": block["section_drawings"],
        "approved_drawings": block["approved_drawings"],
        "reviewed_drawings": block["reviewed_drawings"],
        "adopted_drawings": block["adopted_drawings"],
        "pending_verification": block["pending_verification"],
        "needs_recheck": block["needs_recheck"],
        "checklist": block["checklist"],
        "已核清单": block["已核清单"],
        "photo_count": block["photo_count"],
        "drawing_count": block["drawing_count"],
        "section_count": block["section_count"],
        "approved_count": block["approved_count"],
        "pending_count": block["pending_count"],
        "complete": block["complete"],
        "archive_complete": block["complete"],
        "qualified": block["complete"],
        "missing": block["missing"],
        "reconciliation": reconcile_manifest(block["photos"], block["drawings"], block["checklist"]),
        "assembled_at": datetime.now().isoformat(timespec="seconds"),
    })
    return block


def reconcile_manifest(photos: list[dict[str, Any]],
                        drawings: list[dict[str, Any]],
                        checklist: list[dict[str, Any]]) -> dict[str, Any]:
    """照片、剖面图与已核清单逐件核对的结果。"""
    section_nos = [d["original_no"] for d in drawings if d.get("is_section")]
    approved_nos = [d["original_no"] for d in drawings if d.get("review_state") == "approved"]
    checklist_nos = [str(c.get("original_no") or c.get("原编号") or "") for c in checklist]
    unique_nos = {d["original_no"] for d in drawings}
    items_match = (
        len(unique_nos) == len(drawings)
        and set(checklist_nos) == set(approved_nos)
    )
    return {
        "photos": len(photos),
        "photo_items": len(photos),
        "drawings": len(drawings),
        "section_drawings": len(section_nos),
        "section_nos": section_nos,
        "verified_checklist": len(checklist),
        "checked_nos": checklist_nos,
        "approved_nos": approved_nos,
        "unique_original_nos": sorted(unique_nos),
        "items_match": items_match,
        "reconciled": items_match,
    }


def manifest_hash(manifest: dict[str, Any]) -> str:
    """对封存清册的逐件身份与审核状态取哈希，供回执逐件比对。"""
    canonical = {
        "scope_key": manifest.get("scope_key"),
        "trench_code": manifest.get("trench_code"),
        "feature_code": manifest.get("feature_code"),
        "items": [
            {
                "original_no": d.get("original_no"),
                "id": d.get("id"),
                "status": d.get("status"),
                "review_state": d.get("review_state"),
                "type": d.get("type"),
            }
            for d in manifest.get("drawings", [])
        ],
        "photos": [
            {"id": p.get("id"), "status": p.get("status"), "type": p.get("type")}
            for p in manifest.get("photos", [])
        ],
    }
    raw = json.dumps(canonical, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _trench_id_of_code(trench_code_value: str) -> int | None:
    trench = next(
        (t for t in store.rows(TRENCH_MODULE)
         if str(t.get(TRENCH_CODE_FIELD, "")) == trench_code_value),
        None,
    )
    return trench.get("id") if trench else None


def resolve_trench(*, trench_id: Any = None, trench_code: Any = None) -> dict[str, Any] | None:
    if trench_id not in (None, ""):
        trench = store.find(TRENCH_MODULE, int(trench_id))
        if trench is not None:
            return trench
    if trench_code not in (None, ""):
        code = str(trench_code)
        return next(
            (t for t in store.rows(TRENCH_MODULE)
             if str(t.get(TRENCH_CODE_FIELD, "")) == code),
            None,
        )
    return None


def resolve_feature(*, feature_id: Any = None, feature_code: Any = None) -> dict[str, Any] | None:
    if feature_id not in (None, ""):
        feature = store.find(FEATURE_MODULE, int(feature_id))
        if feature is not None:
            return feature
    if feature_code not in (None, ""):
        code = str(feature_code)
        return next(
            (f for f in store.rows(FEATURE_MODULE)
             if str(f.get(FEATURE_CODE_FIELD, "")) == code),
            None,
        )
    return None


class ArchiveManifestService:
    """归档图件清册的只读装配服务（供路由与其他领域服务调用）。"""

    MODULE = "archive_manifest"

    def trench_manifest(self, trench_id: Any = None,
                        trench_code: Any = None) -> dict[str, Any]:
        trench = resolve_trench(trench_id=trench_id, trench_code=trench_code)
        if trench is None:
            return {"ok": False,
                    "message": f"探方 {trench_id or trench_code} 不存在"}
        return build_trench_manifest(trench)

    def feature_manifest(self, feature_id: Any = None,
                         feature_code: Any = None) -> dict[str, Any]:
        feature = resolve_feature(feature_id=feature_id, feature_code=feature_code)
        if feature is None:
            return {"ok": False,
                    "message": f"遗迹 {feature_id or feature_code} 不存在"}
        return build_feature_manifest(feature)


archive_manifest_service = ArchiveManifestService()
