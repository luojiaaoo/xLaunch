"""初始化共享数据库，再启动容器内的 API worker。"""

from pathlib import Path

import uvicorn
from anyio import run

from xlaunch.service.database import initialize_database, open_database
from xlaunch.setting import load_database_config


def main() -> None:
    if not Path("/.dockerenv").is_file():
        raise RuntimeError("xLaunch requires Docker. Run docker compose up --build.")

    config = run(load_database_config)
    engine = open_database(config.path)
    try:
        initialize_database(engine)
    finally:
        engine.dispose()

    uvicorn.run("xlaunch.app:app", host="0.0.0.0", port=8000, workers=4)


if __name__ == "__main__":
    main()
