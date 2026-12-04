"""为本地 Nexus 初始化 PyPI 和 npm 代理仓库及仓库组。"""

import base64
import json
import tomllib
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

API_URL = "http://nexus:8081/service/rest/v1"
CONFIG_FILE = Path("/setup/init.toml")
INITIAL_PASSWORD_FILE = Path("/nexus-data/admin.password")
OPENER = build_opener(ProxyHandler({}))


def load_config():
    config = tomllib.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
    admin = config.get("admin")
    password = admin.get("password") if isinstance(admin, dict) else None
    if (
        not isinstance(password, str)
        or not password.strip()
        or password == "replace-with-your-nexus-admin-password"
    ):
        raise ValueError("Set admin.password in docker/nexus/init.toml.")

    proxies_by_format = {}
    names = {"pypi-group", "npm-group"}
    for format_name in ("pypi", "npm"):
        proxies = config.get(format_name)
        if not isinstance(proxies, dict) or not proxies:
            raise ValueError(f"Set at least one proxy in [{format_name}].")
        for name, upstream in proxies.items():
            if not name.strip() or name in names:
                raise ValueError(f"Invalid or duplicate proxy name in [{format_name}].")
            if not isinstance(upstream, str) or not upstream.startswith(("https://", "http://")):
                raise ValueError(f"Use an HTTP or HTTPS URL for {name} in [{format_name}].")
            names.add(name)
        proxies_by_format[format_name] = proxies

    return password, proxies_by_format


def request(path, *, method="GET", password=None, body=None):
    headers = {"Accept": "application/json"}
    if password:
        token = base64.b64encode(f"admin:{password}".encode()).decode()
        headers["Authorization"] = f"Basic {token}"
    if isinstance(body, str):
        headers["Content-Type"] = "text/plain"
        payload = body.encode()
    elif body is not None:
        headers["Content-Type"] = "application/json"
        payload = json.dumps(body).encode()
    else:
        payload = None

    with OPENER.open(
        Request(f"{API_URL}/{path}", data=payload, headers=headers, method=method),
        timeout=15,
    ) as response:
        data = response.read()
        return json.loads(data) if data else None


def repositories_ready(proxies_by_format):
    try:
        repositories = request("repositories")
    except HTTPError as exc:
        if exc.code in {401, 403}:
            return False
        raise
    available = {
        (entry["name"], entry["format"], entry["type"]) for entry in repositories
    }
    return all(
        (f"{format_name}-group", format_name, "group") in available
        and all((name, format_name, "proxy") in available for name in proxies)
        for format_name, proxies in proxies_by_format.items()
    )


def can_authenticate(password):
    try:
        request("security/anonymous", password=password)
    except HTTPError as exc:
        if exc.code in {401, 403}:
            return False
        raise
    return True


def ensure_admin_password(password):
    if can_authenticate(password):
        return

    try:
        initial_password = INITIAL_PASSWORD_FILE.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        initial_password = None

    if not initial_password or not can_authenticate(initial_password):
        raise RuntimeError(
            "Could not authenticate to Nexus. For an already configured instance, "
            "set admin.password in docker/nexus/init.toml to its current password."
        )

    request(
        "security/users/admin/change-password",
        method="PUT",
        password=initial_password,
        body=password,
    )


def ensure_repository(
    repositories, password, format_name, kind, name, config, *, create_defaults=None
):
    path = f"repositories/{format_name}/{kind}"
    existing = repositories.get(name)
    if existing:
        if existing["format"] != format_name or existing["type"] != kind:
            raise RuntimeError(
                f"Nexus repository {name} already has a different format or type."
            )
        path = f"{path}/{name}"
        body = request(path, password=password)
        for field in ("format", "type", "url"):
            body.pop(field, None)
        method = "PUT"
    else:
        body = {
            "name": name,
            "online": True,
            "storage": {
                "blobStoreName": "default",
                "strictContentTypeValidation": True,
            },
            **(create_defaults or {}),
        }
        method = "POST"

    changed = False
    for section, settings in config.items():
        current = body.get(section) or {}
        updated = {**current, **settings}
        if updated != current:
            body[section] = updated
            changed = True

    if not existing or changed:
        request(path, method=method, password=password, body=body)
        print(f"Nexus repository {name}: {method}")


def main():
    password, proxies_by_format = load_config()
    ensure_admin_password(password)
    repositories = {
        entry["name"]: entry for entry in request("repositories", password=password)
    }

    for format_name, proxies in proxies_by_format.items():
        for name, upstream in proxies.items():
            config = {"proxy": {"remoteUrl": upstream}}
            if format_name == "pypi":
                # Nexus 会将 Remote Index Path 拼接到代理地址后面。
                config["pypi"] = {"suffix": "/simple"}
            ensure_repository(
                repositories,
                password,
                format_name,
                "proxy",
                name,
                config,
                create_defaults={
                    "proxy": {"contentMaxAge": -1, "metadataMaxAge": 60},
                    "negativeCache": {"enabled": True, "timeToLive": 5},
                    "httpClient": {"blocked": False, "autoBlock": True},
                },
            )
        ensure_repository(
            repositories,
            password,
            format_name,
            "group",
            f"{format_name}-group",
            {"group": {"memberNames": list(proxies)}},
        )

    anonymous = request("security/anonymous", password=password)
    if not anonymous["enabled"]:
        anonymous["enabled"] = True
        request("security/anonymous", method="PUT", password=password, body=anonymous)

    if not repositories_ready(proxies_by_format):
        raise RuntimeError("Nexus repositories are not available for anonymous reads.")
    print("Nexus PyPI and npm repository groups are configured.")


if __name__ == "__main__":
    main()
