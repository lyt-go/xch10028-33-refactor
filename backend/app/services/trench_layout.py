"""探方布设 -- 遗址内发掘探方的规划与管理。上游依赖遗址登记。"""
from __future__ import annotations
from typing import Any
from app.services.base import BaseModuleService
from app.services.archive_manifest import trench_media_collector
from app.store import store


class TrenchLayoutService(BaseModuleService):
    MODULE = "trench_layout"
    ENTITY = "探方档案"
    LIST_FIELDS = ["探方编号", "所属遗址", "边长尺寸", "探方坐标", "发掘层位", "布设人", "布设日期", "备注说明"]
    REQUIRED_FIELDS = ["探方编号", "所属遗址", "边长尺寸"]
    STATUS_ORDER = ["待布设", "已布设", "发掘中", "已发掘"]
    ACTION_RULES = {"确认探方": "已布设", "开始发掘": "发掘中", "完成发掘": "已发掘"}
    NEGATIVE_ACTIONS = []
    LINK_FIELD = "所属遗址"
    LINK_TARGET = "site_register"
    LINK_TARGET_FIELD = "遗址编号"
    CROSS_CHECK = [
        {"actions": ["确认探方", "开始发掘"], "module": "site_register",
         "link_field": "所属遗址", "target_field": "遗址编号",
         "require_statuses": ["已入库", "发掘中"], "require_exists": True},
    ]

    def trench_strata_overview(self, trench_id: int) -> dict[str, Any]:
        """探方地层概览：该探方下的所有地层、遗物、遗迹。"""
        entry = store.find(self.MODULE, trench_id)
        if entry is None:
            return {"ok": False, "message": f"探方 {trench_id} 不存在"}
        trench_code = entry.get("探方编号", "")
        strata = [r for r in store.rows("stratum_record")
                  if str(r.get("所属探方", "")) == trench_code]
        features = [r for r in store.rows("feature_record")
                    if str(r.get("所属探方", "")) == trench_code]
        all_artifacts = []
        for s in strata:
            all_artifacts.extend([r for r in store.rows("artifact_register")
                                  if str(r.get("出土层位", "")) == s.get("层位编号", "")])
        journals = [r for r in store.rows("daily_journal")
                    if str(r.get("所属探方", "")) == trench_code]
        samples = [r for r in store.rows("soil_sample_tag")
                   if any(str(r.get("取样层位", "")) == s.get("层位编号", "") for s in strata)]
        # 照片/图件匹配与遗迹媒体概览共用同一套归档清册装配口径。
        media = trench_media_collector(trench_code)
        photos = media["photos"]
        drawings = media["drawings"]
        return {
            "ok": True, "trench": entry,
            "strata": len(strata), "features": len(features),
            "artifacts": len(all_artifacts), "journals": len(journals),
            "samples": len(samples), "photos": len(photos), "drawings": len(drawings),
            "strata_list": [{"id": s["id"], "code": s.get("层位编号"), "depth": s.get("层厚数据"), "status": s.get("status")} for s in strata],
        }

    def generate_trench_grid(self, site_code: str = "") -> dict[str, Any]:
        """生成探方布局网格图数据。"""
        trenches = store.rows(self.MODULE)
        if site_code:
            trenches = [r for r in trenches if str(r.get("所属遗址", "")) == site_code]
        grid_cells = []
        for t in trenches:
            coord = t.get("探方坐标", "")
            size = t.get("边长尺寸", "")
            strata_count = sum(1 for r in store.rows("stratum_record")
                               if str(r.get("所属探方", "")) == t.get("探方编号", ""))
            grid_cells.append({
                "id": t["id"], "code": t.get("探方编号", ""),
                "coord": coord, "size": size,
                "status": t.get("status", ""),
                "strata_count": strata_count,
            })
        return {"ok": True, "grid": grid_cells, "count": len(grid_cells)}