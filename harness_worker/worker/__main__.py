"""支持通过 python -m harness_worker.worker 启动 Worker。"""

from asyncer import runnify

from . import main


if __name__ == "__main__":
    runnify(main)()
