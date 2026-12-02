"""运行在 OpenSandbox 容器内的 Harness。"""

# 服务先把请求写入该路径，Worker 启动后从同一路径读取。
REQUEST_FILE = "/tmp/xlaunch-request.json"
