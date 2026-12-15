"""Compatibility entry point for C's standalone subtitle tools."""

from videocut.subtitle_segmentation import *  # noqa: F401,F403


if __name__ == "__main__":
    raise SystemExit(main())
