"""Pack the playground up for sharing.

    python tools/package.py              # the site and the zip
    python tools/package.py --site-only  # just the site

Two things are written to dist/:

  site/                    what a web host needs, and nothing else.  Upload
                           it to any static host; the GitHub workflow in
                           .github/workflows/pages.yml publishes it to
                           GitHub Pages.
  market-playground.zip    everything a person needs to run it on their own
                           computer and to read and change the code: the
                           page, the engine, the example bots, the guides,
                           the tests and the start scripts.

Only the files listed here go in, so nothing else in the folder is shared by
accident.
"""

from __future__ import annotations

import pathlib
import shutil
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
NAME = "market-playground"

# What the page needs to run.
SITE = ["web/*.html", "web/*.css", "web/*.js", "web/*.py",
        "marketsim/*.py", "examples/bots/*.py", "docs/tutorial/*.mp4",
        "LICENSE*"]             # a copy of the code carries its licence
# What a person gets on top of that.
EXTRAS = ["README.md", "pyproject.toml", "start.bat", "start.sh",
          "docs/*.md", "docs/images/*", "examples/*.py", "tests/*.py", "tools/*.py"]

REDIRECT = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Market Playground</title>
  <meta http-equiv="refresh" content="0; url=web/">
  <link rel="canonical" href="web/">
</head>
<body><p><a href="web/">Open Market Playground</a></p></body>
</html>
"""


def gather(patterns: list) -> list:
    files = []
    for pattern in patterns:
        files += sorted(path for path in ROOT.glob(pattern) if path.is_file())
    return files


def build_site() -> pathlib.Path:
    site = DIST / "site"
    if site.exists():
        shutil.rmtree(site)
    files = gather(SITE)
    for path in files:
        target = site / path.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    (site / "index.html").write_text(REDIRECT, encoding="utf-8")
    # GitHub Pages would otherwise skip files whose names start with an
    # underscore, such as marketsim/__init__.py.
    (site / ".nojekyll").write_text("", encoding="utf-8")
    size = sum(path.stat().st_size for path in files) / 1e6
    print(f"site: {len(files) + 2} files, {size:.1f} MB  ->  {site.relative_to(ROOT)}")
    return site


def build_zip() -> pathlib.Path:
    target = DIST / f"{NAME}.zip"
    files = gather(SITE + EXTRAS)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            name = f"{NAME}/{path.relative_to(ROOT).as_posix()}"
            if path.name == "start.sh":
                # Keep it runnable on Mac and Linux after unzipping.
                info = zipfile.ZipInfo.from_file(path, name)
                info.external_attr = (0o755 & 0xFFFF) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, path.read_bytes())
            else:
                archive.write(path, name)
    print(f"zip:  {len(files)} files, {target.stat().st_size / 1e6:.1f} MB  ->  "
          f"{target.relative_to(ROOT)}")
    return target


def main() -> int:
    missing = [name for name in ("web/index.html", "marketsim/engine.py")
               if not (ROOT / name).exists()]
    if missing:
        print(f"Run this from the playground's folder: {', '.join(missing)} not found.")
        return 1
    DIST.mkdir(exist_ok=True)
    build_site()
    if "--site-only" not in sys.argv[1:]:
        build_zip()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
