"""service.get_config() 的 NUWA_* 环境变量覆盖（Docker 注入 LLM 密钥）"""
import importlib


def test_llm_api_key_env_override(monkeypatch, tmp_path):
    """NUWA_LLM_API_KEY 应覆盖 config.yaml，且其他键保持不变"""
    # 给空配置目录，避免依赖真实 config.yaml
    monkeypatch.setattr("nuwa_server.service._project_root", lambda: tmp_path)
    monkeypatch.setenv("NUWA_LLM_API_KEY", "sk-test-from-env")
    monkeypatch.setenv("NUWA_LLM_MODEL_NAME", "model-from-env")

    service = importlib.import_module("nuwa_server.service")
    cfg = service.get_config()

    assert cfg.get("llm_api_key") == "sk-test-from-env"
    assert cfg.get("llm_model_name") == "model-from-env"


def test_env_override_does_not_write_yaml(monkeypatch, tmp_path):
    """环境变量覆盖只在内存中，不能写回 config.yaml（避免凭据落盘）"""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "config.yaml").write_text("llm_api_key: original\nproject_name: nuwa\n", encoding="utf-8")
    monkeypatch.setattr("nuwa_server.service._project_root", lambda: tmp_path)
    monkeypatch.setenv("NUWA_LLM_API_KEY", "sk-secret")

    service = importlib.import_module("nuwa_server.service")
    cfg = service.get_config()

    assert cfg["llm_api_key"] == "sk-secret"
    assert cfg["project_name"] == "nuwa"
    assert "sk-secret" not in (cfg_dir / "config.yaml").read_text(encoding="utf-8")


def test_env_override_fills_placeholder_provider(monkeypatch, tmp_path):
    """Docker 注入的 LLM 变量也要覆盖 model_providers 里的占位凭据/地址"""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "config.yaml").write_text(
        "model_providers:\n"
        "  - id: kilo\n"
        "    base_url: REPLACE_WITH_LLM_BASE_URL\n"
        "    api_key: REPLACE_WITH_LLM_API_KEY\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("nuwa_server.service._project_root", lambda: tmp_path)
    monkeypatch.setenv("NUWA_LLM_API_KEY", "sk-from-env")
    monkeypatch.setenv("NUWA_LLM_BASE_URL", "https://gateway.example/v1")

    service = importlib.import_module("nuwa_server.service")
    provider = service.get_config()["model_providers"][0]
    assert provider["api_key"] == "sk-from-env"
    assert provider["base_url"] == "https://gateway.example/v1"


def test_no_env_keeps_yaml_value(monkeypatch, tmp_path):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "config.yaml").write_text("llm_api_key: from-yaml\n", encoding="utf-8")
    monkeypatch.setattr("nuwa_server.service._project_root", lambda: tmp_path)
    for key in ("NUWA_LLM_API_KEY", "NUWA_LLM_BASE_URL", "NUWA_LLM_MODEL_NAME"):
        monkeypatch.delenv(key, raising=False)

    service = importlib.import_module("nuwa_server.service")
    assert service.get_config()["llm_api_key"] == "from-yaml"
