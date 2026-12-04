"""完挖归档：把当次实际采用的归档图件清册封存为回执。

关键规则（对应 FEAT-3326 场景）：

* 提交时按**当时**的共用归档图件清册生成快照与归档回执，之后补报的图件
  不会回写已封存的清册；
* 以调用方给出的“完挖号”为幂等键：同一完挖号再次提交（典型为回包中断后
  重试）直接取回第一次的回执与同一份快照，不另造一次验收；
* 同一完挖号若被用于另一个探方/遗迹范围，按冲突拒绝；
* 同一探方下不同遗迹各自有独立归档范围（可按遗迹维度提交），两个归档
  对象依图件原编号区分。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from app.services.archive_manifest import (
    ArchiveManifestService,
    manifest_hash,
    resolve_feature,
    resolve_trench,
)
from app.store import store

COMPLETION_LEDGER = "archive_completions"

COMPLETION_NO_KEYS = [
    "completion_no", "completionNo", "completion_code", "completionCode",
    "finish_no", "finishNo", "completion_id", "completionId",
    "完挖号", "完挖编号", "完挖归档号", "归档号", "archive_no", "archiveNo",
    "idempotency_key", "idempotencyKey", "request_no", "requestNo",
]
TRENCH_ID_KEYS = ["trench_id", "trenchId", "trench_pk", "探方id"]
TRENCH_CODE_KEYS = ["trench_code", "trenchCode", "探方编号", "trench_no"]
FEATURE_ID_KEYS = ["feature_id", "featureId", "遗迹id"]
FEATURE_CODE_KEYS = ["feature_code", "featureCode", "遗迹编号", "feature_no"]
OPERATOR_KEYS = ["operator", "operator_name", "archivist", "档案员", "提交人", "经办人"]
NOTE_KEYS = ["note", "remark", "备注", "说明", "remarks"]


def _first(data: dict[str, Any], keys: list[str]) -> Any:
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return None


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _receipt_no(completion_no: str) -> str:
    cleaned = "".join(ch for ch in str(completion_no) if ch not in " \t\r\n")
    return f"ARC-RCPT-{cleaned}"


class ArchiveCompletionService:
    """完挖归档提交、回执查询与幂等重试。"""

    MODULE = "archive_completion"

    def __init__(self) -> None:
        self.manifest_service = ArchiveManifestService()

    # -- 内部装配 ---------------------------------------------------------

    @staticmethod
    def _request_has_scope(data: dict[str, Any], path_trench_id: Any = None) -> bool:
        if path_trench_id not in (None, ""):
            return True
        scope_keys = (
            TRENCH_ID_KEYS + TRENCH_CODE_KEYS + FEATURE_ID_KEYS + FEATURE_CODE_KEYS
            + ["trench", "feature"]
        )
        return any(data.get(key) not in (None, "") for key in scope_keys)

    def _resolve_scope(self, data: dict[str, Any], path_trench_id: Any = None):
        """把请求参数归一化为 (scope, manifest_envelope, scope_key, 定位信息)。"""
        trench_id = path_trench_id if path_trench_id not in (None, "") else _first(data, TRENCH_ID_KEYS)
        trench_code = _first(data, TRENCH_CODE_KEYS)
        feature_id = _first(data, FEATURE_ID_KEYS)
        feature_code = _first(data, FEATURE_CODE_KEYS)

        # 兼容把探方/遗迹编号直接放在 "trench"/"feature" 字段的调用。
        loose_trench = data.get("trench")
        if trench_id in (None, "") and trench_code in (None, "") and loose_trench not in (None, ""):
            if str(loose_trench).isdigit():
                trench_id = loose_trench
            else:
                trench_code = loose_trench
        loose_feature = data.get("feature")
        if feature_id in (None, "") and feature_code in (None, "") and loose_feature not in (None, ""):
            if str(loose_feature).isdigit():
                feature_id = loose_feature
            else:
                feature_code = loose_feature

        if feature_id not in (None, "") or feature_code not in (None, ""):
            manifest = self.manifest_service.feature_manifest(
                feature_id=feature_id, feature_code=feature_code)
            if not manifest.get("ok"):
                return None, manifest, None
            scope = "feature"
            scope_key = manifest["scope_key"]
            feature = resolve_feature(feature_id=feature_id, feature_code=feature_code)
            trench = resolve_trench(trench_id=manifest.get("trench_id"),
                                    trench_code=manifest.get("trench_code"))
            return {
                "scope": scope,
                "scope_key": scope_key,
                "manifest": manifest,
                "trench": trench,
                "feature": feature,
                "trench_id": manifest.get("trench_id") or (trench or {}).get("id"),
                "trench_code": manifest.get("trench_code"),
                "feature_id": manifest.get("feature_id") or (feature or {}).get("id"),
                "feature_code": manifest.get("feature_code"),
            }, None, None

        manifest = self.manifest_service.trench_manifest(
            trench_id=trench_id, trench_code=trench_code)
        if not manifest.get("ok"):
            return None, manifest, None
        trench = manifest.get("trench") or {}
        return {
            "scope": "trench",
            "scope_key": manifest["scope_key"],
            "manifest": manifest,
            "trench": trench,
            "feature": None,
            "trench_id": manifest.get("trench_id") or trench.get("id"),
            "trench_code": manifest.get("trench_code"),
            "feature_id": None,
            "feature_code": None,
        }, None, None

    def _build_receipt(self, completion_no: str, scope: dict[str, Any],
                       manifest: dict[str, Any], created_at: str,
                       acceptance_seq: int) -> dict[str, Any]:
        drawings = manifest.get("drawings", [])
        photos = manifest.get("photos", [])
        adopted_nos = [str(d.get("original_no") or d.get("原编号") or "") for d in drawings]
        approved_nos = [
            str(d.get("original_no") or d.get("原编号") or "")
            for d in drawings if d.get("review_state") == "approved"
        ]
        pending_nos = [
            str(d.get("original_no") or d.get("原编号") or "")
            for d in drawings if d.get("review_state") != "approved"
        ]
        receipt_no = _receipt_no(completion_no)
        complete = bool(manifest.get("complete"))
        missing = list(manifest.get("missing", []))
        if complete:
            message = (
                f"完挖号 {completion_no} 归档已办结，回执 {receipt_no} 已生成；"
                f"当次采用照片 {len(photos)} 件、图件 {len(adopted_nos)} 件，"
                f"已审核 {len(approved_nos)} 件，照片、剖面图与已核清单逐件核对一致。"
            )
        else:
            gap_text = "；".join(missing[:5]) if missing else "存在未核准图件"
            message = (
                f"完挖号 {completion_no} 归档已办结，回执 {receipt_no} 已生成；"
                f"当次采用图件 {len(adopted_nos)} 件，其中已审核 {len(approved_nos)} 件，"
                f"须补核 {len(pending_nos)} 件。未齐项：{gap_text}。"
                "该清册不得记作完整归档。"
            )
        return {
            "receipt_no": receipt_no,
            "receipt_code": receipt_no,
            "archive_receipt_no": receipt_no,
            "回执编号": receipt_no,
            "receipt_id": receipt_no,
            "completion_no": completion_no,
            "完挖号": completion_no,
            "status": "已办结",
            "state": "accepted",
            "accepted": True,
            "acceptance_seq": acceptance_seq,
            "scope": scope["scope"],
            "scope_key": scope["scope_key"],
            "trench_id": scope.get("trench_id"),
            "trench_code": scope.get("trench_code"),
            "探方编号": scope.get("trench_code"),
            "feature_id": scope.get("feature_id"),
            "feature_code": scope.get("feature_code"),
            "遗迹编号": scope.get("feature_code"),
            "manifest_hash": manifest_hash(manifest),
            "sealed_at": created_at,
            "created_at": created_at,
            "accepted_at": created_at,
            "counts": {
                "photos": len(photos),
                "photo_count": manifest.get("photo_count", len(photos)),
                "drawings": len(drawings),
                "drawing_count": manifest.get("drawing_count", len(drawings)),
                "sections": manifest.get("section_count", 0),
                "section_count": manifest.get("section_count", 0),
                "approved": manifest.get("approved_count", len(approved_nos)),
                "approved_count": manifest.get("approved_count", len(approved_nos)),
                "pending": manifest.get("pending_count", len(pending_nos)),
                "pending_count": manifest.get("pending_count", len(pending_nos)),
            },
            "adopted_original_nos": adopted_nos,
            "adopted_drawing_nos": adopted_nos,
            "adopted_original_codes": adopted_nos,
            "approved_original_nos": approved_nos,
            "approved_drawing_nos": approved_nos,
            "reviewed_original_nos": approved_nos,
            "pending_original_nos": pending_nos,
            "pending_verification_nos": pending_nos,
            "needs_recheck_nos": pending_nos,
            "complete": complete,
            "archive_complete": complete,
            "qualification": "完整归档" if complete else "待补核",
            "qualification_status": "完整归档" if complete else "存在须补核图件",
            "missing": manifest.get("missing", []),
            "reconciliation": manifest.get("reconciliation", {}),
            "message": message,
        }

    def _envelope(self, record: dict[str, Any], *, replayed: bool,
                   conflict: str | None = None) -> dict[str, Any]:
        receipt = record["receipt"]
        if conflict is not None:
            return {"ok": False, "message": conflict, "completion_no": record["completion_no"]}
        return {
            "ok": True,
            "message": (
                f"完挖号 {record['completion_no']} 已办结，返回第一次的归档回执"
                if replayed else receipt["message"]
            ),
            "replayed": replayed,
            "idempotent": replayed,
            "retried": replayed,
            "duplicate": replayed,
            "completion_no": record["completion_no"],
            "完挖号": record["completion_no"],
            "receipt": receipt,
            "archive_receipt": receipt,
            "回执": receipt,
            "receipt_no": receipt["receipt_no"],
            "回执编号": receipt["回执编号"],
            "manifest": record["manifest"],
            "snapshot": record["manifest"],
            "archive_manifest": record["manifest"],
            "entry": record,
            "record": record,
        }

    # -- 对外操作 ---------------------------------------------------------

    def submit(self, data: dict[str, Any] | None = None,
               path_trench_id: Any = None) -> dict[str, Any]:
        data = dict(data or {})
        completion_no = _first(data, COMPLETION_NO_KEYS)
        if completion_no in (None, ""):
            return {"ok": False,
                    "message": "缺少完挖号（completion_no/完挖号），无法办理完挖归档"}
        completion_no = str(completion_no).strip()
        operator = _first(data, OPERATOR_KEYS) or ""
        note = _first(data, NOTE_KEYS) or ""

        existing = store.get_archive_completion(completion_no)
        if existing is not None:
            # 重试路径：仅凭原完挖号就必须能取回第一次回执。只有当本次请求
            # 同时带了可解析的范围时，才做同号跨范围冲突校验。
            if self._request_has_scope(data, path_trench_id):
                scope, error, _ = self._resolve_scope(data, path_trench_id)
                if error is not None:
                    return error
                if scope is not None and scope["scope_key"] != existing.get("scope_key"):
                    return {
                        "ok": False,
                        "message": (
                            f"完挖号 {completion_no} 首次归档范围为 {existing.get('scope_key')}，"
                            f"与本次范围 {scope['scope_key']} 不一致，不能复用该完挖号"
                        ),
                        "completion_no": completion_no,
                    }
            return self._envelope(existing, replayed=True)

        scope, error, _ = self._resolve_scope(data, path_trench_id)
        if error is not None:
            return error

        created_at = _now()
        acceptance_seq = store.count_archive_completions() + 1
        receipt = self._build_receipt(completion_no, scope, scope["manifest"],
                                      created_at, acceptance_seq)
        record = {
            "id": acceptance_seq,
            "completion_no": completion_no,
            "完挖号": completion_no,
            "scope": scope["scope"],
            "scope_key": scope["scope_key"],
            "trench_id": scope.get("trench_id"),
            "trench_code": scope.get("trench_code"),
            "feature_id": scope.get("feature_id"),
            "feature_code": scope.get("feature_code"),
            "operator": operator,
            "note": note,
            "created_at": created_at,
            "receipt": receipt,
            "manifest": scope["manifest"],
        }
        try:
            store.save_archive_completion(record)
        except sqlite3.IntegrityError:
            # 并发/重复提交：主键已存在，取回第一次回执。
            existing = store.get_archive_completion(completion_no)
            if existing is not None:
                return self._envelope(existing, replayed=True)
            raise
        return self._envelope(record, replayed=False)

    def get_completion(self, completion_no: str) -> dict[str, Any] | None:
        return store.get_archive_completion(str(completion_no).strip())

    def list_all(self) -> list[dict[str, Any]]:
        return store.list_archive_completions()

    def get_receipt(self, completion_no: str) -> dict[str, Any] | None:
        record = self.get_completion(completion_no)
        return record["receipt"] if record else None

    def list_for_trench(self, trench_id: Any = None,
                        trench_code: Any = None) -> list[dict[str, Any]]:
        trench = resolve_trench(trench_id=trench_id, trench_code=trench_code)
        code = trench.get("探方编号") if trench else trench_code
        records = store.list_archive_completions(trench_code=str(code) if code else None)
        return records

    def latest_for_trench(self, trench_id: Any = None,
                          trench_code: Any = None) -> dict[str, Any] | None:
        records = self.list_for_trench(trench_id=trench_id, trench_code=trench_code)
        return records[-1] if records else None


archive_completion_service = ArchiveCompletionService()
