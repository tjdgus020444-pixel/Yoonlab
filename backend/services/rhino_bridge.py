from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Tuple

EXPORTS_DIR = Path(__file__).resolve().parent.parent / "exports"
EXPORTS_DIR.mkdir(parents=True, exist_ok=True)

RHINO_EXE_CANDIDATES = [
    r"C:\Program Files\Rhino 8\System\Rhino.exe",
    r"C:\Program Files\Rhino 7\System\Rhino.exe",
    r"C:\Program Files\Rhino 6\System\Rhino.exe",
]


def _find_rhino_exe() -> str | None:
    for path in RHINO_EXE_CANDIDATES:
        if os.path.isfile(path):
            return path
    return None


def send_file_to_rhino(file_path: Path) -> Tuple[bool, str, str]:
    """
    Attempt to import the generated 3D site model directly into a running Rhino instance
    via Windows COM automation. If Rhino is not currently open, launches Rhino 8 with
    the import script.
    Returns: (success, mode, message)
    """
    abs_path = str(file_path.resolve())
    escaped_for_ps = abs_path.replace("'", "''")

    # 1. Try attaching to an already-running Rhino instance via COM
    ps_script = f"""
$path = '{escaped_for_ps}'
$rhino = $null
foreach ($progId in @('Rhino.Interface', 'Rhino.Application')) {{
    try {{
        $rhino = [System.Runtime.InteropServices.Marshal]::GetActiveObject($progId)
        if ($rhino -ne $null) {{ break }}
    }} catch {{}}
}}
if ($rhino -ne $null) {{
    $cmd = '-_Import "' + $path + '" _Enter _SelPolysrf _MergeAllCoplanarFaces _Enter _SelNone _Zoom _All _Extents'
    $rhino.RunScript($cmd, 0) | Out-Null
    Write-Output 'ATTACHED'
}} else {{
    Write-Output 'NOT_RUNNING'
}}
""".strip()

    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=10,
        )
        stdout = (proc.stdout or "").strip()
        if "ATTACHED" in stdout:
            return (
                True,
                "active_rhino_com",
                f"실행 중인 Rhino에 모델을 불러오고 MergeAllCoplanarFaces까지 완료했습니다 ({file_path.name}).",
            )
    except Exception:
        pass

    # 2. If Rhino is not open, launch Rhino 8 directly and run MergeAllCoplanarFaces
    rhino_exe = _find_rhino_exe()
    if rhino_exe:
        try:
            if file_path.suffix.lower() == ".3dm":
                script_arg = "_SelPolysrf _MergeAllCoplanarFaces _Enter _SelNone _Zoom _All _Extents"
                args = [rhino_exe, f"/runscript={script_arg}", abs_path]
            else:
                script_arg = f'-_Import "{abs_path}" _Enter _SelPolysrf _MergeAllCoplanarFaces _Enter _SelNone _Zoom _All _Extents'
                args = [rhino_exe, f"/runscript={script_arg}"]
            subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return (
                True,
                "launched_rhino",
                f"Rhino 8을 실행하고 모델({file_path.name})을 바로 열고 있습니다.",
            )
        except Exception as exc:
            return (
                False,
                "launch_error",
                f"파일은 저장되었으나 Rhino 실행에 실패했습니다: {exc}",
            )

    return (
        False,
        "saved_only",
        f"설치된 Rhino를 찾지 못했습니다. 생성된 파일을 수동으로 Import하세요: {abs_path}",
    )
