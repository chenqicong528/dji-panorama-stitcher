import multiprocessing
import os
import sys


def _run() -> None:
    multiprocessing.freeze_support()
    if getattr(sys, "frozen", False) and not os.environ.get("AEROPANO_DATA"):
        base = os.path.dirname(os.path.abspath(sys.executable))
        os.environ["AEROPANO_DATA"] = os.path.join(base, "data")
    from run import main
    main()


if __name__ == "__main__":
    _run()
