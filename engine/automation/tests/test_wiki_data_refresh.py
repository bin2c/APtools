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


def test_merge_homestead_and_mounts_extract_promilia_ecology():
    from engine.wiki_data_refresh import merge_homestead, merge_mounts

    primary = [
        {
            "id": "500295",
            "title": "猎燃狂鲨",
            "iconographyNumber": "156",
            "facets": {"元素": ["水", "火"], "骑乘类型": ["陆行", "游泳"]},
        }
    ]
    details = {
        "500295": {
            "id": "500295",
            "title": "猎燃狂鲨",
            "attributes": [
                {"label": "图鉴编号", "value": "NO.156"},
                {"label": "元素", "value": "水、火"},
                {"label": "种族", "value": "异生类·鳞形族"},
                {"label": "阶段", "value": "成熟期"},
                {"label": "体型", "value": "中"},
                {"label": "家园工种", "value": "浇水、燃火"},
            ],
            "petTraits": [{"title": "蓄力燃烧", "body": "暴击率提升"}],
            "petAcquisition": {"locations": [{"mapName": "弗利斯"}], "sources": [{"kind": "野外捕捉", "title": "海岸"}]},
            "petEcology": {
                "labor": [{"name": "浇水", "min": 50, "max": 70}, {"name": "燃火", "min": 45, "max": 65}],
                "talentPools": [{"name": "浪涌灌注"}],
                "ranch": [{"name": "灵鳞", "intervalSeconds": 720}],
                "mount": {
                    "fixedSpeed": False,
                    "displaySpeed": {
                        "byMode": {
                            "陆行": {"min": 598, "max": 715, "cruise": 6.5},
                            "游泳": {"min": 837, "max": 1000, "cruise": 9.1},
                        }
                    },
                    "skill": {"name": "炽热横行", "description": "水中移速提高20%"},
                },
                "acquisition": {"catchable": True},
            },
        }
    }

    home = merge_homestead({"jobs": ["浇水", "燃火"], "sizes": ["中型"], "curve": [], "kibos": []}, primary, details, "2026-12-24")
    assert home is not None and len(home["kibos"]) == 1
    k0 = home["kibos"][0]
    assert k0["scores"] == {"浇水": 70, "燃火": 65}
    assert k0["size"] == "中型"
    assert k0["talents"] == "浪涌灌注"
    assert k0["product"] == "灵鳞(720s)"

    mounts = merge_mounts({}, primary, details, "2026-12-24")
    assert mounts is not None and len(mounts["mounts"]) == 1
    m0 = mounts["mounts"][0]
    assert m0["moves"] == ["陆行", "游泳"]
    assert m0["run"] == 650.0 and m0["swim"] == 910.0
    assert m0["speedMax"] == 1000
    assert m0["skill"]["name"] == "炽热横行"

