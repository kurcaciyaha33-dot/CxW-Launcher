from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(__file__).resolve().parent.parent
source = root / "dist" / "CxWLauncher"
target = root / "dist" / "CxWLauncherPayload.zip"
with ZipFile(target, "w", ZIP_DEFLATED, compresslevel=1) as archive:
    for path in source.rglob("*"):
        if path.is_file():
            archive.write(path, path.relative_to(source))
