"""Tests of pfauto.config.load (no PowerFactory)."""

from pfauto import config


def test_load_falls_back_to_the_example(tmp_path, monkeypatch):
    example = tmp_path / "settings.example.toml"
    example.write_text('[paths]\noutput = "out"\n', encoding="utf-8")
    monkeypatch.delenv("PFAUTO_CONFIG", raising=False)
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "settings.toml")
    monkeypatch.setattr(config, "EXAMPLE_PATH", example)
    assert config.load() == {"paths": {"output": "out"}}
    (tmp_path / "settings.toml").write_text('[paths]\noutput = "local"\n', encoding="utf-8")
    assert config.load()["paths"]["output"] == "local"


def test_versioned_example_is_valid():
    cfg = config.load(config.EXAMPLE_PATH)
    assert cfg["paths"]["output"] == "output"
    assert config.protection(cfg) == config.Protection((), (), ())
    config.limits(cfg)
    config.short_circuit(cfg)


def test_res_from_toml(tmp_path):
    path = tmp_path / "settings.toml"
    path.write_text("""
[res]
cosphi_min_q = 0.9
[res.sites]
"Wind East" = { technology = "wind", mw = 200.0 }
"PV West" = { technology = "solar", mw = 100.0 }
""", encoding="utf-8")
    r = config.res(config.load(path))
    assert r.sites["PV West"] == config.ResSite("solar", 100.0) and r.cosphi_min_q == 0.9
    assert config.res({}) == config.Res()
