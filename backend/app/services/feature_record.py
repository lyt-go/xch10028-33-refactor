"""遗迹记录 -- 发掘中揭露的遗迹现象记录。上游依赖探方，下游供摄影和绘图引用。"""
from __future__ import annotations
from typing import Any
from app.services.base import BaseModuleService
from app.services.archive_manifest import (
    drawings_of_feature,
    photos_of_feature,
)
from app.store import store


class FeatureRecordService(BaseModuleService):
    MODULE = "feature_record"
    ENTITY = "遗迹档案"
    LIST_FIELDS = ["遗迹编号", "所属探方", "遗迹类型", "开口层位", "打破关系", "记录人", "记录日期", "备注说明"]
    REQUIRED_FIELDS = ["遗迹编号", "所属探方", "遗迹类型"]
    STATUS_ORDER = ["待记录", "已记录", "已绘图", "已发表"]
    ACTION_RULES = {"确认遗迹": "已记录", "完成绘图": "已绘图", "发表记录": "已发表"}
    NEGATIVE_ACTIONS = []
    LINK_FIELD = "所属探方"
    LINK_TARGET = "trench_layout"
    LINK_TARGET_FIELD = "探方编号"
    CROSS_CHECK = [
        {"actions": ["确认遗迹"], "module": "trench_layout",
         "link_field": "所属探方", "target_field": "探方编号",
         "require_statuses": ["已布设", "发掘中"], "require_exists": True},
    ]

    def feature_media_overview(self, feature_id: int) -> dict[str, Any]:
        """遗迹媒体档案概览：关联摄影和绘图。

        匹配口径已收敛到共用归档清册装配模块
        （``app.services.archive_manifest``），投影字段与计数保持原样。
        """
        entry = store.find(self.MODULE, feature_id)
        if entry is None:
            return {"ok": False, "message": f"遗迹 {feature_id} 不存在"}
        feat_code = entry.get("遗迹编号", "")
        photos = photos_of_feature(feat_code)
        drawings = drawings_of_feature(feat_code)
        return {
            "ok": True, "feature": entry,
            "photos": [{"id": p["id"], "type": p.get("拍摄类型"), "angle": p.get("拍摄角度"),
                        "date": p.get("拍摄日期"), "status": p.get("status")}
                       for p in photos],
            "drawings": [{"id": d["id"], "type": d.get("绘图类型"), "scale": d.get("绘图比例"),
                          "date": d.get("绘图日期"), "status": d.get("status")}
                         for d in drawings],
            "full_documented": len(photos) >= 2 and len(drawings) >= 1,
        }
