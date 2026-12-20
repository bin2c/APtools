from engine.wiki_data_refresh import allowed_url, cache_image, codex_number, kibo_baseline, merge_kibos


def test_new_bundled_map_points_are_imported_without_changing_cached_progress_id():
    cached = {"items": [{"id": "old-id", "codexNo": "NO.49A", "wikiImage": "cached.webp"}]}
    point = {"region": "fls", "x": 100, "y": 200}
    bundled = {"items": [{"id": "500747", "codexNo": "NO.49A", "spawns": [point]}]}
    assert kibo_baseline(bundled, cached)["items"] == [
        {"id": "old-id", "codexNo": "NO.49A", "wikiImage": "cached.webp", "spawns": [point]},
    ]


def test_kibo_merge_preserves_existing_ids_and_only_uses_verified_spawn_coordinates():
    old = {"items": [{"id": "partner-049a", "name": "小火球", "codexNo": "NO.49A",
                      "isBoss": False, "regions": ["xysg"],
                      "spawns": [{"region": "xysg", "x": 100, "y": 200}]}]}
    primary = [
        {"id": "500747", "title": "小火球", "iconographyNumber": "049a",
         "facets": {"元素": ["火"], "捕捉地图": ["弗利斯城邦"]}},
        {"id": "500871", "title": "玉鳞玄龙", "iconographyNumber": "198",
         "facets": {"元素": ["水"], "捕捉地图": ["尚未接入的地图"]}},
    ]
    merged = merge_kibos(old, primary, [{"id": "500747", "image": "f" * 64 + ".webp"}], "2026-12-20")
    existing, new = merged["items"]
    assert merged["totalSpecies"] == 2
    assert existing["id"] == "partner-049a" and existing["spawns"] == old["items"][0]["spawns"]
    assert existing["regions"] == ["xysg", "fls"] and existing["wikiImage"].endswith(".webp")
    assert new["id"] == "500871" and new["spawns"] == [] and new["regions"] == []
    assert codex_number("no.0159a") == "NO.159A"


def test_image_checks_detail_before_secondary_wiki(tmp_path, monkeypatch):
    from engine import wiki_data_refresh as refresh

    blob = bytes.fromhex("89504e470d0a1a0a") + b"test"
    monkeypatch.setattr(refresh, "read_json", lambda _url: {"image": {"url": "/detail-icon.png"}})
    monkeypatch.setattr(refresh, "read_url", lambda _url, _limit: blob)
    name, source = cache_image(tmp_path, "pet", {"id": "500747"})
    assert source == "archive" and (tmp_path / name).read_bytes() == blob


def test_wiki_urls_reject_non_sources_and_unencrypted_requests():
    assert allowed_url("https://promilia.wiki/media/example.webp")
    assert not allowed_url("https://promilia.wiki.example/media/example.webp")
    assert not allowed_url("http://promilia.wiki/media/example.webp")
    assert not allowed_url("https://promilia.wiki@localhost/media/example.webp")
