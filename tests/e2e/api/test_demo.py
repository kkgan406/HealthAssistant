from pathlib import Path

from fastapi.testclient import TestClient

from examples.run_demo import build_demo


def test_demo_routes_seeded_data_and_roles(tmp_path: Path) -> None:
    """FR-01, FR-04, FR-09 / T01, T13, T21, T27."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "assets" / "demo.js").write_text("export {}", encoding="utf-8")
    (dist / "index.html").write_text("<title>Demo</title>", encoding="utf-8")
    app, tokens = build_demo(tmp_path / "demo.sqlite3", dist)
    auth = {
        role: {"Authorization": f"Bearer {token}"} for role, token in tokens.items()
    }
    assert len(set(tokens.values())) == len(tokens) == 4

    with TestClient(app) as client:
        assert (
            client.get("/").text == client.get("/admin").text == "<title>Demo</title>"
        )
        assert client.get("/assets/demo.js").text == "export {}"
        assert client.get("/api/v1/missing").status_code == 404
        answer = client.post("/api/v1/knowledge/answer", json={"query": "合成订单资料"})
        assert answer.status_code == 200
        assert answer.json()["evidence"][0]["title"] == "合成订单资料"

        knowledge = "/api/v1/admin/knowledge"
        model = "/api/v1/admin/model-control"
        assert client.get(knowledge, headers=auth["user_a"]).status_code == 403
        assert client.get(knowledge, headers=auth["operator"]).status_code == 403
        assert client.get(model, headers=auth["reviewer"]).status_code == 403
        assert client.get(model, headers=auth["operator"]).json()["enabled"] is True
        assert (
            client.get(knowledge, headers=auth["reviewer"]).json()["items"][0]["status"]
            == "published"
        )

        consent = "/api/v1/consents/order_personalization"
        for role, name in (("user_a", "合成商品 A"), ("user_b", "合成商品 B")):
            assert client.get("/api/v1/orders", headers=auth[role]).status_code == 403
            assert (
                client.put(
                    consent,
                    headers=auth[role],
                    json={"granted": True, "expected_version": 0},
                ).status_code
                == 200
            )
            orders = client.get("/api/v1/orders", headers=auth[role]).json()["items"]
            assert [item["product_name"] for item in orders] == [name]
