from poe2_overlay.runtime_limits import apply_numeric_thread_env

apply_numeric_thread_env()

from poe2_overlay.app import main

if __name__ == "__main__":
    raise SystemExit(main())
