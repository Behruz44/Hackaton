"""Сборка резервного видео из кадров record.py: сцена — отдельный файл H.264 (концентрат кадров с их длительностями,
подпись шага внизу), затем склейка concat с -c copy. Кадры не меняются, кроме полосы подписи.

    python3 scripts/build_demo_video.py /tmp/demo_frames MARKET_COMMAND_demo_backup_<head>.mp4
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

FR, OUT = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30"]


def main() -> int:
    rec = json.loads((FR / "record.json").read_text(encoding="utf-8"))
    work = FR / "_build"
    work.mkdir(exist_ok=True)
    parts = []
    for sc in rec["scenes"]:
        if "frames" not in sc:
            continue
        d = FR / sc["key"]
        lst = work / f"{sc['key']}.txt"
        lines = []
        for fr in sc["frames"]:
            lines += [f"file '{d / fr['file']}'", f"duration {fr['dur']}"]
        lines.append(f"file '{d / sc['frames'][-1]['file']}'")      # concat: длительность последнего кадра учитывается так
        lst.write_text("\n".join(lines) + "\n", encoding="utf-8")
        cap = work / f"{sc['key']}_caption.txt"
        cap.write_text(sc["caption"], encoding="utf-8")
        vf = (f"fps=30,format=yuv420p,drawbox=x=0:y=ih-76:w=iw:h=76:color=0x0d1b2a@0.93:t=fill,"
              f"drawtext=fontfile={FONT}:textfile={cap}:fontcolor=white:fontsize=28:x=36:y=h-52")
        tmp = work / f"{sc['key']}.tmp.mp4"
        res = work / f"{sc['key']}.mp4"
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                            "-vf", vf, *ENC, str(tmp)], capture_output=True, text=True)
        if r.returncode != 0:
            print(r.stderr[-800:])
            return 1
        os.replace(tmp, res)
        parts.append(res)
    joined = work / "all.txt"
    joined.write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
    tmp = OUT.with_suffix(".tmp.mp4")
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(joined), "-c", "copy",
                        "-movflags", "+faststart", str(tmp)], capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stderr[-800:])
        return 1
    os.replace(tmp, OUT)
    dur = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(OUT)],
                         capture_output=True, text=True).stdout.strip()
    man = {"video": OUT.name, "sha256": hashlib.sha256(OUT.read_bytes()).hexdigest(), "seconds": float(dur),
           "head": rec["head"], "isolation": rec["isolation"], "browser": rec["browser"], "viewport": rec["viewport"],
           "console_errors": rec["console_errors"], "external_requests": rec["external_requests"],
           "scenes": [{"key": s["key"], "caption": s.get("caption"), "url": s.get("url"), "seconds": s.get("seconds"),
                       "error": s.get("error")} for s in rec["scenes"]]}
    (OUT.with_suffix(".json")).write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: man[k] for k in ("video", "seconds", "head", "isolation")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
