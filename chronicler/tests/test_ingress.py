import os
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chronicler.app import ingress
from chronicler.app.config import Cfg


GATEWAY = {"name": "gateway", "ingress_gateway": True}
APP = {"name": "example", "ingress": {"path": "/example/", "port": 1234}}


def test_publish_only_declared_routes_and_reject_stale_revision(tmp_path, monkeypatch):
    monkeypatch.setattr(Cfg, "DATA_ROOT", tmp_path)
    tools = [GATEWAY, APP]
    with patch.dict(os.environ, {"LAN_IP": "192.168.50.240", "LAN_HTTP_PORT": "8088"}):
        with pytest.raises(ValueError, match="只能发布"):
            ingress.publish(tools, ["arbitrary"], "")
        revision = ingress.publish(tools, ["example"], "")
        snapshot = tmp_path / "private/gateway/routes/routes.conf"
        assert "http://example:1234" in snapshot.read_text()
        with pytest.raises(FileExistsError):
            ingress.publish(tools, [], "")
        ingress.publish(tools, [], revision)
        assert "http://example:1234" not in snapshot.read_text()


def test_route_conflicts_and_reserved_prefixes_are_rejected():
    other = {**APP, "name": "other"}
    for entries in ([APP, other], [{**APP, "ingress": {"path": "/api/", "port": 80}}]):
        with pytest.raises(ValueError, match="冲突"):
            ingress.describe(entries)


def test_gateway_sso_requires_tls_and_leaves_identity_provider_unguarded():
    identity = {"name": "identity", "ingress": {"path": "/sso/", "port": 8080,
                                             "https_only": True, "identity_provider": True}}
    with patch.dict(os.environ, {"LAN_IP": "192.168.50.240", "LAN_SCHEME": "http",
                                 "LAN_SSO_REQUIRED": "true"}):
        with pytest.raises(ValueError, match="HTTPS"):
            ingress._catalog([GATEWAY, identity, APP])
    with patch.dict(os.environ, {"LAN_IP": "192.168.50.240", "LAN_SCHEME": "https",
                                 "LAN_SSO_REQUIRED": "true"}):
        _, routes = ingress._catalog([GATEWAY, identity, APP])
        assert "auth" not in routes["identity"]
        assert routes["example"]["auth"] == "user"
        config, _ = ingress._render(routes, list(routes))
        assert config.count("auth_request /_gateway/auth/user") == 1


def test_proxy_strips_only_declared_prefix_and_sandboxes_document_pages():
    root = Path(__file__).resolve().parents[1] / "components"
    import yaml

    tools = [yaml.safe_load((root / name / "plugin.yaml").read_text(encoding="utf-8"))
             for name in ("gitea", "openproject", "mkdocs")]
    routes = ingress.describe(tools)
    config, _ = ingress._render(routes, list(routes))
    assert 'if ($request_uri ~ "^/git(/.*)$")' in config
    assert "proxy_pass $route_upstream$route_uri;" in config
    assert "http://openproject:80;" in config
    assert 'add_header Content-Security-Policy "sandbox allow-scripts" always;' in config
    with patch.dict(os.environ, {"LAN_IP": "192.168.50.240", "LAN_HTTP_PORT": "8088"}):
        assert ingress.compose_environment(tools[0])["GITEA_WEB_URL"] == "http://192.168.50.240:8088/git/"
        assert ingress.compose_environment(tools[1])["OPENPROJECT_HOST__NAME"] == "192.168.50.240:8088"


def test_repo_declares_routes_without_accepting_an_upstream_from_the_browser():
    root = Path(__file__).resolve().parents[1]
    import yaml

    jenkins = yaml.safe_load((root / "components/jenkins/plugin.yaml").read_text(encoding="utf-8"))
    with patch.dict(os.environ, {"LAN_IP": "192.168.50.240", "LAN_HTTP_PORT": "8088"}):
        values = ingress.compose_environment(jenkins)
    assert values["JENKINS_URL"] == "http://192.168.50.240:8088/jenkins/"
    assert values["JENKINS_PREFIX"] == "/jenkins"
    assert values["JENKINS_BIND_IP"] == "127.0.0.1"


def test_management_requires_admin_and_audits_publication(monkeypatch):
    from chronicler.app.auth import current_user
    from chronicler.app.routers import ingress as routes

    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    payload = {"enabled": ["example"], "revision": ""}
    assert client.put("/api/ingress", json=payload).status_code == 401
    app.dependency_overrides[current_user] = lambda: {"role": "user", "username": "reader"}
    assert client.get("/api/ingress").status_code == 403
    assert client.put("/api/ingress", json=payload).status_code == 403
    app.dependency_overrides[current_user] = lambda: {"role": "admin", "username": "operator"}
    monkeypatch.setattr(routes.tools, "load_tools", lambda: [GATEWAY, APP])
    with patch.object(ingress, "publish", return_value="new-version") as publish, \
         patch.object(routes, "record") as audit:
        assert client.put("/api/ingress", json=payload).json() == {"revision": "new-version"}
    publish.assert_called_once_with([GATEWAY, APP], ["example"], "")
    audit.assert_called_once_with("ingress.publish", "routes", actor="operator",
                                  revision="new-version", route_count=1, result="pending")
