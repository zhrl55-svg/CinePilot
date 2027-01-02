from app.db.models import ComfyWorkflowTemplate

WORKFLOW = {
    "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "a slow pan"}},
    "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
}


def test_import_reuses_equivalent_graph_and_mapping(client, monkeypatch):
    import app.services.comfyui as comfy
    monkeypatch.setattr(comfy, "fetch_object_info_safe", lambda *_: {})
    url = "/api/v1/comfyui/templates/import"
    first = client.post(url, json={"name": "原模板", "workflow": WORKFLOW}).json()
    reordered = dict(reversed(list(WORKFLOW.items())))
    second = client.post(url, json={"name": "重复文件", "workflow": reordered}).json()
    assert second["reused"] and second["template"]["id"] == first["template"]["id"]
    changed = client.post(url, json={"name": "不同映射", "workflow": WORKFLOW,
                                    "slot_mapping": {"prompt": {"node_id": "1", "field": "other"}}})
    assert changed.status_code == 201
    assert changed.json()["template"]["id"] != first["template"]["id"]


def test_existing_duplicates_are_grouped_without_deleting_history(client, db_session_factory, monkeypatch):
    import app.services.comfyui as comfy
    monkeypatch.setattr(comfy, "fetch_object_info_safe", lambda *_: {})
    url = "/api/v1/comfyui/templates/import"
    original = client.post(url, json={"name": "原模板", "workflow": WORKFLOW}).json()["template"]
    with db_session_factory() as db:
        duplicate = ComfyWorkflowTemplate(name="旧副本", model_family=original["model_family"],
                                          workflow_json=original["workflow_json"],
                                          slot_mapping=original["slot_mapping"])
        db.add(duplicate)
        db.flush()
        duplicate_id = duplicate.id
        db.commit()
    listed = client.get("/api/v1/comfyui/templates").json()["items"]
    assert len(listed) == 1 and listed[0]["duplicate_ids"] == [duplicate_id]
    assert client.get(f"/api/v1/comfyui/templates/{duplicate_id}").status_code == 200
    assert client.delete(f"/api/v1/comfyui/templates/{original['id']}?include_duplicates=true").status_code == 204
    assert client.get("/api/v1/comfyui/templates").json()["items"] == []
