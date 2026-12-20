#!/usr/bin/env python3
"""Export reviewable ATLAS per-skill ZIPs for Claude.ai-compatible Skills import."""
from pathlib import Path
import zipfile
root=Path(__file__).resolve().parents[1]
skills=root/'skills'
if skills.is_symlink() or any(f.is_symlink() for f in skills.rglob('*')):
    raise SystemExit('FAIL: symlink in package source')
output=root/'dist'/'claude-skills'
skill_files=sorted(skills.glob('*/SKILL.md'))
if (output.parent.is_symlink() or output.is_symlink()
        or any((output/f'{file.parent.name}.zip').is_symlink() for file in skill_files)):
    raise SystemExit('FAIL: symlink in package output')
output.mkdir(parents=True,exist_ok=True)
for file in skill_files:
    parent=file.parent
    destination=output/f'{parent.name}.zip'
    with zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED) as z:
        for f in sorted(parent.rglob('*')):
            if f.is_file() and '__pycache__' not in f.parts:
                z.write(f,(Path(parent.name)/f.relative_to(parent)).as_posix())
    print(destination.relative_to(root))
