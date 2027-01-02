import pytest

from app.image_limits import IMAGE_MULTIPART_OVERHEAD_BYTES, MAX_IMAGE_BYTES

PNG_HEADER = b"\x89PNG\r\n\x1a\n"


@pytest.fixture(scope="module")
def image_at_limit():
    return PNG_HEADER + b"\0" * (MAX_IMAGE_BYTES - len(PNG_HEADER))


@pytest.mark.parametrize("kind", ["character", "scene", "prop"])
def test_asset_upload_accepts_25_mib_and_rejects_larger(client, tmp_path, monkeypatch, image_at_limit, kind):
    import app.api.asset_image_routes as routes
    monkeypatch.setattr(routes, "ASSET_IMAGE_ROOT", tmp_path / "assets")
    pid = client.post("/api/v1/projects", json={"name": "图片大小测试"}).json()["id"]
    asset = client.post(f"/api/v1/projects/{pid}/{kind}s", json={"name": "测试资产"}).json()
    url = f"/api/v1/assets/{kind}/{asset['id']}/images"
    ok = client.post(url, files={"image": ("test.png", image_at_limit, "image/png")},
                     data={"prompt": "角色视觉提示词"})
    assert ok.status_code == 201, ok.text
    assert ok.json()["size_bytes"] == MAX_IMAGE_BYTES
    over = client.post(url, files={"image": ("test.png", image_at_limit + b"x", "image/png")})
    assert over.status_code == 413 and over.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_shot_upload_and_replacement_share_limit(client, image_at_limit):
    pid = client.post("/api/v1/projects", json={"name": "参考图大小测试"}).json()["id"]
    shot = client.post(f"/api/v1/projects/{pid}/shots", json={
        "order_index": 0, "start_ms": 0, "duration_ms": 3000, "action": "测试镜头",
    }).json()
    upload = f"/api/v1/shots/{shot['id']}/reference-images"
    headers = {"Content-Type": "image/png"}
    ok = client.post(upload, content=image_at_limit, headers=headers)
    assert ok.status_code == 201, ok.text
    replace = f"/api/v1/reference-images/{ok.json()['id']}/replace"
    assert client.post(replace, content=image_at_limit, headers=headers).status_code == 200
    for url in (upload, replace):
        over = client.post(url, content=image_at_limit + b"x", headers=headers)
        assert over.status_code == 413 and over.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_multipart_envelope_is_bounded_without_raising_json_limit(client):
    url = "/api/v1/assets/character/missing/images"
    r = client.post(url, content=b"x", headers={
        "Content-Type": "multipart/form-data; boundary=test",
        "Content-Length": str(MAX_IMAGE_BYTES + IMAGE_MULTIPART_OVERHEAD_BYTES + 1),
    })
    assert r.status_code == 413
    assert r.json()["error"]["details"]["max_body_bytes"] == MAX_IMAGE_BYTES + IMAGE_MULTIPART_OVERHEAD_BYTES
    r = client.post("/api/v1/projects", content=b"x" * (2 * 1024 * 1024 + 1))
    assert r.status_code == 413
