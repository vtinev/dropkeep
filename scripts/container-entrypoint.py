"""Initialize the data mount, then run the application without root privileges."""

import os
from pathlib import Path

root = Path(os.environ.get("PW_DATA_DIR", "/app/data"))
root.mkdir(parents=True, exist_ok=True)
if os.getuid() == 0:
    # Preserve the existing ./data bind mount, including databases from older images.
    for directory, dirs, files in os.walk(root, followlinks=False):
        for path in [Path(directory), *(Path(directory) / name for name in files)]:
            if not path.is_symlink():
                os.chown(path, 10001, 10001)
    os.setgroups([])
    os.setgid(10001)
    os.setuid(10001)
root.chmod(0o700)
os.execvp("pricewatch", ["pricewatch", "serve"])
