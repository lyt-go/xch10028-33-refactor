"""FEAT-3326 归档清册重构与完挖归档幂等场景的回归测试。

运行：在 backend 目录执行 ``.venv/bin/python -m pytest tests -q``。
所有业务编码带运行级唯一后缀，避免与同会话其他测试的数据互相干扰；
断言只针对本测试创建的完挖号与编号。
"""
from __future__ import annotations

import os
import tempfile
import uuid

# 独立数据库（若 app 已被更早收集的模块导入，则本文件的数据仍用唯一编码隔离）。
_DB_DIR = tempfile.mkdtemp(prefix="feat3326-pytest-")
os.environ.setdefault("WORKBENCH_DB", os.path.join(_DB_DIR, "workbench.sqlite3"))

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import archive_manifest as am
import app.services.feature_record as fr_mod
import app.services.trench_layout as tl_mod
from app.store import store

RUN = uuid.uuid4().hex[:10]
BOM = "﻿"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _ledger_count(completion_no: str) -> int:
    with store.connect() as db:
        return db.execute(
            "SELECT COUNT(*) FROM archive_completions WHERE completion_no=?",
            (completion_no,),
        ).fetchone()[0]


# ---------------------------------------------------------------------------
# 重构约束：两处重复匹配已收敛到共用装配模块
# ---------------------------------------------------------------------------

def test_duplicated_matching_now_uses_shared_assembler():
    assert fr_mod.photos_of_feature is am.photos_of_feature
    assert fr_mod.drawings_of_feature is am.drawings_of_feature
    assert tl_mod.trench_media_collector is am.trench_media_collector


@pytest.mark.parametrize("feature_id", [1, 3, 8, 18])
def test_feature_media_shape_and_counts_unchanged(client, feature_id):
    resp = client.get(f"/api/feature-media/{feature_id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    code = data["feature"]["遗迹编号"]
    raw_photos = [r for r in store.rows("photography_log")
                  if str(r.get("拍摄对象", "")) == code]
    raw_drawings = [r for r in store.rows("drawing_archive")
                    if str(r.get("绘图对象", "")) == code]
    assert len(data["photos"]) == len(raw_photos)
    assert len(data["drawings"]) == len(raw_drawings)
    assert data["full_documented"] == (len(raw_photos) >= 2 and len(raw_drawings) >= 1)
    for photo in data["photos"]:
        assert set(photo) == {"id", "type", "angle", "date", "status"}
    for drawing in data["drawings"]:
        assert set(drawing) == {"id", "type", "scale", "date", "status"}


@pytest.mark.parametrize("trench_id", [1, 3, 4, 18])
def test_trench_overview_counts_unchanged(client, trench_id):
    data = client.get(f"/api/trench-overview/{trench_id}").json()
    assert data["ok"] is True
    code = data["trench"]["探方编号"]
    features = [r for r in store.rows("feature_record")
                if str(r.get("所属探方", "")) == code]
    photos = [r for r in store.rows("photography_log")
              if any(str(r.get("拍摄对象", "")) == f.get("遗迹编号", "") for f in features)]
    drawings = [r for r in store.rows("drawing_archive")
                if any(str(r.get("绘图对象", "")) == f.get("遗迹编号", "") for f in features)]
    assert data["features"] == len(features)
    assert data["photos"] == len(photos)
    assert data["drawings"] == len(drawings)


def test_export_headers_and_original_fields_unchanged(client):
    text = client.get("/api/drawing_archive/export").text
    header = text.splitlines()[0].lstrip(BOM)
    assert header == "id,绘图编号,绘图对象,绘图类型,绘图比例,绘图材料,绘图人,绘图日期,备注说明,status"
    feat_header = client.get("/api/feature_record/export").text.splitlines()[0].lstrip(BOM)
    assert feat_header == ("id,遗迹编号,所属探方,遗迹类型,开口层位,打破关系,"
                           "记录人,记录日期,备注说明,status")


# ---------------------------------------------------------------------------
# 场景工具
# ---------------------------------------------------------------------------

def _post(client, module, values):
    body = client.post(f"/api/{module}", json={"values": values}).json()
    assert body["ok"], body
    return body["entry"]


def _action(client, module, entry_id, action):
    body = client.post(f"/api/{module}/{entry_id}/actions", json={"action": action}).json()
    assert body["ok"], body
    return body["entry"]


def _setup_trench_feature(client, site_code, trench_code, feat_code):
    site = _post(client, "site_register", {
        "遗址编号": site_code, "遗址名称": f"遗址{site_code}", "所属年代": "测试年代"})
    _action(client, "site_register", site["id"], "确认入库")
    trench = _post(client, "trench_layout", {
        "探方编号": trench_code, "所属遗址": site_code, "边长尺寸": "5×5m"})
    _action(client, "trench_layout", trench["id"], "确认探方")
    feat = _post(client, "feature_record", {
        "遗迹编号": feat_code, "所属探方": trench_code, "遗迹类型": "灰坑"})
    _action(client, "feature_record", feat["id"], "确认遗迹")
    return trench, feat


def _add_photo(client, feat_code, ptype="遗迹全景"):
    return _post(client, "photography_log", {
        "拍摄对象": feat_code, "拍摄类型": ptype, "拍摄角度": "正上方"})


def _add_drawing(client, feat_code, no, dtype="平面图", approved=True):
    drawing = _post(client, "drawing_archive", {
        "绘图编号": no, "绘图对象": feat_code, "绘图类型": dtype, "绘图比例": "1:20"})
    if approved:
        for act in ("完成绘图", "扫描归档", "入库保存"):
            _action(client, "drawing_archive", drawing["id"], act)
    return drawing


def _nos(manifest):
    return [item["original_no"] for item in manifest["drawings"]]


# ---------------------------------------------------------------------------
# FEAT-3326 主场景：幂等重试、中断期间补图、同探方另一遗迹范围
# ---------------------------------------------------------------------------

def test_feat3326_completion_idempotent_retry_and_late_addition(client):
    site_c, trench_c, feat_c, other_c = (
        f"SITE-A-{RUN}", f"TREN-A-{RUN}", f"FEAT-A1-{RUN}", f"FEAT-A2-{RUN}")
    no1, no2, no3 = f"DRAW-A1-01-{RUN}", f"DRAW-A1-02-{RUN}", f"DRAW-A1-03-{RUN}"
    no_other1, no_other2 = f"DRAW-A2-01-{RUN}", f"DRAW-A2-02-{RUN}"
    cmp_no = f"WW-FIRST-{RUN}"

    trench, feat = _setup_trench_feature(client, site_c, trench_c, feat_c)
    other = _post(client, "feature_record", {
        "遗迹编号": other_c, "所属探方": trench_c, "遗迹类型": "房址"})
    _action(client, "feature_record", other["id"], "确认遗迹")

    _add_photo(client, feat_c, "遗迹全景")
    _add_photo(client, feat_c, "地层剖面")
    _add_drawing(client, feat_c, no1, "平面图", approved=True)
    _add_drawing(client, feat_c, no2, "剖面图", approved=False)
    _add_drawing(client, other_c, no_other1, "平面图", approved=True)

    # 重构后既有详情/计数口径不变。
    media = client.get(f"/api/feature-media/{feat['id']}").json()
    assert len(media["photos"]) == 2 and len(media["drawings"]) == 2
    overview = client.get(f"/api/trench-overview/{trench['id']}").json()
    assert (overview["photos"], overview["drawings"], overview["features"]) == (2, 3, 2)

    # 档案员提交前读到的实时清册：已审核与须补核可分列。
    live = client.get(f"/api/archive-manifest/trench/{trench['id']}").json()
    assert live["ok"] is True
    assert sorted(_nos(live)) == sorted([no1, no2, no_other1])
    assert [d["original_no"] for d in live["approved_drawings"]] == [no1, no_other1]
    assert [d["original_no"] for d in live["pending_verification"]] == [no2]
    assert live["complete"] is False  # 还有一张剖面须补核，不能记完整归档

    # 第一次完挖提交。
    r1 = client.post("/api/archive-completions", json={
        "completion_no": cmp_no, "trench_id": trench["id"], "operator": "探方班"}).json()
    assert r1["ok"] and r1["replayed"] is False
    h1 = r1["receipt"]["manifest_hash"]
    assert sorted(_nos(r1["manifest"])) == sorted([no1, no2, no_other1])
    assert r1["receipt"]["回执编号"] == f"ARC-RCPT-{cmp_no}"
    assert r1["receipt"]["pending_original_nos"] == [no2]
    assert _ledger_count(cmp_no) == 1

    # 回包中断后凭原完挖号重试：取回第一次回执，快照逐件不变。
    r2 = client.post("/api/archive-completions", json={
        "completion_no": cmp_no, "trench_id": trench["id"]}).json()
    assert r2["ok"] and r2["replayed"] is True
    assert r2["receipt"]["receipt_no"] == r1["receipt"]["receipt_no"]
    assert r2["receipt"]["manifest_hash"] == h1
    assert _nos(r2["manifest"]) == _nos(r1["manifest"])
    assert _ledger_count(cmp_no) == 1

    # 中断期间档案员补报同一遗迹的一张核准剖面图；另一遗迹也补图。
    late = _add_drawing(client, feat_c, no3, "剖面图", approved=True)
    assert client.get(f"/api/drawing_archive/{late['id']}").json()["status"] == "已归档"
    _add_drawing(client, other_c, no_other2, "平面图", approved=True)

    # 再重试：补录图不得进入第一次清册，也不得另造验收。
    r3 = client.post("/api/archive-completions",
                     json={"完挖号": cmp_no, "探方编号": trench_c}).json()
    assert r3["replayed"] is True
    assert sorted(_nos(r3["manifest"])) == sorted([no1, no2, no_other1])
    assert r3["receipt"]["manifest_hash"] == h1
    assert _ledger_count(cmp_no) == 1

    # 回执可独立查询。
    got = client.get(f"/api/archive-completions/{cmp_no}").json()
    assert got["receipt"]["manifest_hash"] == h1

    # 实时浏览结果已是补录后的 5 件——浏览态不等于封存归档。
    live2 = client.get(f"/api/archive-manifest/trench/{trench['id']}").json()
    assert sorted(_nos(live2)) == sorted([no1, no2, no3, no_other1, no_other2])
    assert no3 in [d["original_no"] for d in live2["approved_drawings"]]
    assert len(client.get(f"/api/feature-media/{feat['id']}").json()["drawings"]) == 3
    assert client.get(f"/api/trench-overview/{trench['id']}").json()["drawings"] == 5


def test_other_feature_has_own_archive_scope_and_completion(client):
    site_c, trench_c, feat_c, other_c = (
        f"SITE-B-{RUN}", f"TREN-B-{RUN}", f"FEAT-B1-{RUN}", f"FEAT-B2-{RUN}")
    no_feat, no_other = f"DRAW-B1-{RUN}", f"DRAW-B2-{RUN}"
    cmp_other = f"WW-OWN-{RUN}"

    _trench, feat = _setup_trench_feature(client, site_c, trench_c, feat_c)
    other = _post(client, "feature_record", {
        "遗迹编号": other_c, "所属探方": trench_c, "遗迹类型": "窖穴"})
    _action(client, "feature_record", other["id"], "确认遗迹")
    _add_drawing(client, feat_c, no_feat, "剖面图", approved=True)
    _add_drawing(client, other_c, no_other, "平面图", approved=True)

    own = client.get(f"/api/archive-manifest/feature/{other['id']}").json()
    assert _nos(own) == [no_other]

    r = client.post("/api/archive-completions", json={
        "completion_no": cmp_other, "feature_id": other["id"]}).json()
    assert r["ok"] is True
    assert _nos(r["manifest"]) == [no_other]
    assert r["receipt"]["scope_key"] == f"feature:{other_c}"

    replay = client.post("/api/archive-completions",
                         json={"completion_no": cmp_other}).json()
    assert replay["replayed"] is True
    assert replay["receipt"]["manifest_hash"] == r["receipt"]["manifest_hash"]
    assert _ledger_count(cmp_other) == 1

    # 同完挖号换范围必须拒绝，且不产生第二条记录。
    conflict = client.post("/api/archive-completions", json={
        "completion_no": cmp_other, "feature_code": feat_c}).json()
    assert conflict["ok"] is False
    assert _ledger_count(cmp_other) == 1


def test_add_section_before_submit_matches_sealed_manifest(client):
    site_c, trench_c, feat_c = f"SITE-C-{RUN}", f"TREN-C-{RUN}", f"FEAT-C1-{RUN}"
    no1, no2 = f"DRAW-C1-{RUN}", f"DRAW-C2-{RUN}"
    cmp_no = f"WW-BEFORE-{RUN}"

    trench, feat = _setup_trench_feature(client, site_c, trench_c, feat_c)
    _add_photo(client, feat_c, "遗迹全景")
    _add_photo(client, feat_c, "地层剖面")
    _add_drawing(client, feat_c, no1, "平面图", approved=True)

    before = client.get(f"/api/archive-manifest/trench/{trench['id']}").json()
    assert _nos(before) == [no1]

    _add_drawing(client, feat_c, no2, "剖面图", approved=True)
    after = client.get(f"/api/archive-manifest/trench/{trench['id']}").json()
    seen = _nos(after)
    assert seen == [no1, no2]
    assert after["complete"] is True

    r = client.post(f"/api/trench-layout/{trench['id']}/archive-completion",
                    json={"完挖号": cmp_no}).json()
    assert r["ok"] is True
    assert _nos(r["manifest"]) == seen
    assert r["receipt"]["manifest_hash"] == am.manifest_hash(after)
    assert r["receipt"]["qualification"] == "完整归档"

    replay = client.post("/api/archive-completions",
                         json={"completion_no": cmp_no}).json()
    assert replay["replayed"] is True
    assert replay["receipt"]["manifest_hash"] == r["receipt"]["manifest_hash"]


def test_original_numbers_distinguish_and_overlay_archive_objects(client):
    site_c, trench_c, feat_c = f"SITE-D-{RUN}", f"TREN-D-{RUN}", f"FEAT-D1-{RUN}"
    no1, no2 = f"DRAW-DUP-1-{RUN}", f"DRAW-DUP-2-{RUN}"
    _trench, feat = _setup_trench_feature(client, site_c, trench_c, feat_c)
    d1 = _add_drawing(client, feat_c, no1, "剖面图", approved=True)
    _add_drawing(client, feat_c, no2, "剖面图", approved=True)

    manifest = am.build_feature_manifest(store.find("feature_record", feat["id"]))
    index = am.index_by_original_no(manifest["drawings"])
    assert set(index) == {no1, no2}
    assert len(manifest["drawings"]) == 2

    # 同原编号重复装配时后装覆盖，不产生第二件；不同原编号始终区分。
    overlay = am.dedupe_by_original_no([
        store.find("drawing_archive", d1["id"]),
        {**store.find("drawing_archive", d1["id"]), "status": "已审核"},
    ])
    assert len(overlay) == 1
    assert overlay[0]["original_no"] == no1
    assert overlay[0]["status"] == "已审核"
