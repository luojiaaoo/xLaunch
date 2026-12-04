"""为本地 Nexus 初始化 PyPI 和 npm 代理仓库及仓库组。"""

import base64
import json
import os
from secrets import token_urlsafe
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

API_URL = "http://nexus:8081/service/rest/v1"
INITIAL_PASSWORD_FILE = "/nexus-data/admin.password"
ADMIN_PASSWORD_FILE = "/nexus-data/xlaunch-admin.password"
PROXIES = {
    "pypi": {
        "pypi-tuna": "https://mirrors.tuna.tsinghua.edu.cn/pypi/web/",
        "pypi-nju": "https://mirror.nju.edu.cn/pypi/web/",
        "pypi-ustc": "https://mirrors.ustc.edu.cn/pypi/",
        "pypi-proxy": "https://pypi.org/",
    },
    "npm": {
        "npm-npmmirror": "https://registry.npmmirror.com/",
        "npm-tencent": "https://mirrors.cloud.tencent.com/npm/",
        "npm-proxy": "https://registry.npmjs.org/",
    },
}
OPENER = build_opener(ProxyHandler({}))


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


def repositories_ready():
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
        for format_name, proxies in PROXIES.items()
    )


def admin_password():
    try:
        with open(ADMIN_PASSWORD_FILE, encoding="utf-8") as password_file:
            password = password_file.read().strip()
    except FileNotFoundError:
        password = None

    if password:
        try:
            request("security/anonymous", password=password)
        except HTTPError as exc:
            if exc.code not in {401, 403}:
                raise
        else:
            return password

    with open(INITIAL_PASSWORD_FILE, encoding="utf-8") as password_file:
        initial_password = password_file.read().strip()
    if not password:
        password = token_urlsafe(24)
        # 先保存新密码，初始化在修改密码后意外停止时也可以继续。
        os.umask(0o077)
        with open(ADMIN_PASSWORD_FILE, "x", encoding="utf-8") as password_file:
            password_file.write(password + "\n")

    request(
        "security/users/admin/change-password",
        method="PUT",
        password=initial_password,
        body=password,
    )
    return password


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
    password = admin_password()
    repositories = {
        entry["name"]: entry for entry in request("repositories", password=password)
    }

    # 仓库组按这里的顺序排列成员，最后包含对应的官方源。
    for format_name, proxies in PROXIES.items():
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

    if not repositories_ready():
        raise RuntimeError("Nexus repositories are not available for anonymous reads.")
    print("Nexus PyPI and npm repository groups are configured.")


if __name__ == "__main__":
    main()
