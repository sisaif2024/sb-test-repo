import os
import re
import subprocess
from pathlib import Path
import requests

OUT = Path("out")
WORK = Path("work")
OUT.mkdir(parents=True, exist_ok=True)
WORK.mkdir(parents=True, exist_ok=True)

YT_REGEX = re.compile(r"(https?://(?:www\.)?(?:youtube\.com/watch\?v=[\w-]+|youtu\.be/[\w-]+)[^\s\"'<>]*)")


def drive_id(url: str) -> str | None:
    if not url:
        return None
    for pat in [r"/file/d/([a-zA-Z0-9_-]+)", r"/document/d/([a-zA-Z0-9_-]+)", r"[?&]id=([a-zA-Z0-9_-]+)"]:
        m = re.search(pat, url)
        if m:
            return m.group(1)
    return None


def download_drive(url: str, dest: Path) -> bool:
    fid = drive_id(url)
    if not fid:
        return False
    if "/document/d/" in url:
        try:
            r = requests.get(f"https://docs.google.com/document/d/{fid}/export?format=txt", timeout=30)
            if r.status_code == 200 and r.text.strip():
                dest.write_text(r.text, encoding="utf-8")
                return True
        except Exception:
            pass
    subprocess.run(["gdown", "--fuzzy", f"https://drive.google.com/uc?id={fid}", "-O", str(dest)], check=False)
    return dest.exists() and dest.stat().st_size > 1024


def extract_text_from_script(path: Path) -> str:
    if not path.exists():
        return ""
    if path.suffix.lower() == ".docx":
        try:
            import docx
            doc = docx.Document(str(path))
            return "\n".join(p.text for p in doc.paragraphs)
        except Exception:
            pass
    return path.read_text(encoding="utf-8", errors="ignore")


def audio_duration(path: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True
    )
    try:
        return max(5.0, float(r.stdout.strip()))
    except Exception:
        return 15.0


def make_backup_xml(mp4_name: str, w: int, h: int, dur: float):
    fps = 30
    frames = max(30, int(round(dur * fps)))
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<xmeml version="5">
  <sequence>
    <name>SB_Test_Backup</name>
    <duration>{frames}</duration>
    <rate><timebase>{fps}</timebase><ntsc>FALSE</ntsc></rate>
    <media><video><format><samplecharacteristics><width>{w}</width><height>{h}</height><rate><timebase>{fps}</timebase><ntsc>FALSE</ntsc></rate></samplecharacteristics></format>
    <track><clipitem id="clip_1"><name>{mp4_name}</name><start>0</start><end>{frames}</end><in>0</in><out>{frames}</out>
    <file id="file_1"><name>{mp4_name}</name><pathurl>file://localhost/{mp4_name}</pathurl></file>
    </clipitem></track></video></media>
  </sequence>
</xmeml>
"""
    (OUT / "backup_project.xml").write_text(xml, encoding="utf-8")


def main():
    voice_url = os.environ.get("VOICE_URL", "").strip()
    script_url = os.environ.get("SCRIPT_URL", "").strip()
    video_url = os.environ.get("VIDEO_URL", "").strip()
    res = os.environ.get("RESOLUTION", "720p").strip()
    w, h = (1920, 1080) if res == "1080p" else (1280, 720)

    # 1) Voice
    raw_voice = WORK / "voice_raw"
    voice_ok = download_drive(voice_url, raw_voice)
    voice_wav = WORK / "voice.wav"
    if voice_ok:
        subprocess.run(["ffmpeg", "-y", "-i", str(raw_voice), "-af", "volume=1.4,alimiter=limit=0.9", "-ar", "48000", "-ac", "2", str(voice_wav)], check=False)
    if not voice_wav.exists() or voice_wav.stat().st_size == 0:
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "15", str(voice_wav)], check=True)

    dur = audio_duration(voice_wav)

    # 2) Script & YouTube links
    links = []
    if video_url:
        links.append(video_url)
    if script_url:
        script_path = WORK / "script_file"
        if download_drive(script_url, script_path):
            txt = extract_text_from_script(script_path)
            links.extend(YT_REGEX.findall(txt))

    (OUT / "extracted_links.txt").write_text("\n".join(dict.fromkeys(links)) or "NO_LINKS_FOUND", encoding="utf-8")

    # 3) Download first working B-roll clip (muted + 0.5x slow-mo)
    broll_clip = WORK / "broll_05x.mp4"
    broll_ok = False
    for url in dict.fromkeys(links):
        src_mp4 = WORK / "src_yt.mp4"
        dl = subprocess.run(
            ["yt-dlp", "-f", "bestvideo[height<=720][ext=mp4]/best[ext=mp4]/best", "--no-playlist", "-o", str(src_mp4), url],
            capture_output=True, text=True
        )
        if dl.returncode == 0 and src_mp4.exists():
            # Trim 20s segment, crop 8% top/bottom to reduce logos, 0.5x slow-mo, muted
            crop_h = int(h * 0.84)
            crop_y = int(h * 0.08)
            vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},crop={w}:{crop_h}:0:{crop_y},scale={w}:{h},setpts=PTS/0.5,fps=30"
            r = subprocess.run(
                ["ffmpeg", "-y", "-ss", "15", "-t", "20", "-i", str(src_mp4), "-an", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", str(broll_clip)],
                capture_output=True, text=True
            )
            if r.returncode == 0 and broll_clip.exists():
                broll_ok = True
                break

    # 4) Compose MP4
    final_mp4 = OUT / "final_test.mp4"
    if broll_ok:
        subprocess.run(
            ["ffmpeg", "-y", "-stream_loop", "-1", "-i", str(broll_clip), "-i", str(voice_wav),
             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(final_mp4)],
            check=True
        )
    else:
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=0x2B090C:s={w}x{h}:r=30:d={dur}", "-i", str(voice_wav),
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest", str(final_mp4)],
            check=True
        )

    make_backup_xml("final_test.mp4", w, h, dur)
    print("DONE:", final_mp4)


if __name__ == "__main__":
    main()
