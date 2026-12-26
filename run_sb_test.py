import os
import re
import subprocess
from pathlib import Path
import requests
from PIL import Image, ImageDraw

OUT = Path("out")
WORK = Path("work")
PHOTOS = WORK / "photos"
for d in (OUT, WORK, PHOTOS):
    d.mkdir(parents=True, exist_ok=True)

LOGS = []
def log(msg: str):
    print(msg)
    LOGS.append(msg)

YT_REGEX = re.compile(r"(https?://(?:www\.)?(?:youtube\.com/watch\?v=[\w-]+|youtu\.be/[\w-]+)[^\s\"'<>]*)")
W, H = 1280, 720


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
        log(f"DRIVE: No file ID found in {url}")
        return False
    if "/document/d/" in url:
        try:
            r = requests.get(f"https://docs.google.com/document/d/{fid}/export?format=txt", timeout=30)
            if r.status_code == 200 and r.text.strip():
                dest.write_text(r.text, encoding="utf-8")
                log(f"DRIVE: Google Doc exported ({len(r.text)} chars)")
                return True
        except Exception as e:
            log(f"DRIVE DOC ERROR: {e}")
    res = subprocess.run(["gdown", "--fuzzy", f"https://drive.google.com/uc?id={fid}", "-O", str(dest)], capture_output=True, text=True)
    ok = dest.exists() and dest.stat().st_size > 1024
    log(f"DRIVE: gdown ok={ok} size={dest.stat().st_size if dest.exists() else 0}")
    if not ok and res.stderr:
        log(f"DRIVE STDERR: {res.stderr[-300:]}")
    return ok


def fetch_wikimedia_photos(keywords: list[str], limit_per_kw: int = 2) -> list[Path]:
    headers = {"User-Agent": "SBNewsEditorTest/1.0 (https://github.com/)"}
    saved = []
    idx = 1
    for kw in keywords:
        kw = kw.strip()
        if not kw:
            continue
        try:
            params = {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrnamespace": 6,
                "gsrsearch": f"{kw} filetype:bitmap",
                "gsrlimit": limit_per_kw,
                "prop": "imageinfo",
                "iiprop": "url|size",
                "iiurlwidth": 1280,
            }
            r = requests.get("https://commons.wikimedia.org/w/api.php", params=params, headers=headers, timeout=20)
            pages = r.json().get("query", {}).get("pages", {})
            for p in pages.values():
                info = (p.get("imageinfo") or [{}])[0]
                img_url = info.get("thumburl") or info.get("url")
                if not img_url or info.get("width", 0) < 600:
                    continue
                img_r = requests.get(img_url, headers=headers, timeout=20)
                if img_r.status_code == 200 and len(img_r.content) > 10000:
                    out_p = PHOTOS / f"photo_{idx:02d}.jpg"
                    out_p.write_bytes(img_r.content)
                    saved.append(out_p)
                    idx += 1
        except Exception as e:
            log(f"PHOTO ERROR ({kw}): {e}")
    log(f"PHOTOS: Downloaded {len(saved)} photos from Wikimedia")
    return saved


def make_contact_sheet(paths: list[Path], out_path: Path):
    if not paths:
        return
    tw, th = 320, 180
    cols = min(3, len(paths))
    rows = (len(paths) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * th), (25, 25, 25))
    draw = ImageDraw.Draw(sheet)
    for i, p in enumerate(paths):
        try:
            im = Image.open(p).convert("RGB").resize((tw, th))
            x, y = (i % cols) * tw, (i // cols) * th
            sheet.paste(im, (x, y))
            draw.text((x + 8, y + 8), p.name, fill=(255, 200, 0))
        except Exception:
            pass
    sheet.save(out_path, "JPEG", quality=85)


def find_bengali_font() -> str:
    found = subprocess.run(["fc-list", ":lang=bn", "file"], capture_output=True, text=True).stdout.splitlines()
    for line in found:
        p = line.split(":")[0].strip()
        if Path(p).exists():
            return p
    return ""


def esc(t: str) -> str:
    return t.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace("[", "\\[").replace("]", "\\]")


def audio_duration(path: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True
    )
    try:
        return max(6.0, float(r.stdout.strip()))
    except Exception:
        return 15.0


def main():
    voice_url = os.environ.get("VOICE_URL", "").strip()
    script_url = os.environ.get("SCRIPT_URL", "").strip()
    video_url = os.environ.get("VIDEO_URL", "").strip()
    photo_kw_raw = os.environ.get("PHOTO_KEYWORDS", "Bangladesh Dhaka news")
    lt_h = os.environ.get("LT_HEADING", "সময় বার্তা — বিশেষ প্রতিবেদন").strip()
    lt_s = os.environ.get("LT_SUBTEXT", "সর্বশেষ পরিস্থিতি ও বিস্তারিত বিশ্লেষণ").strip()

    # 1) Voice
    raw_voice = WORK / "voice_raw"
    voice_wav = WORK / "voice.wav"
    if download_drive(voice_url, raw_voice):
        subprocess.run(["ffmpeg", "-y", "-i", str(raw_voice), "-af", "volume=1.4,alimiter=limit=0.9", "-ar", "48000", "-ac", "2", str(voice_wav)], check=False)
    if not voice_wav.exists() or voice_wav.stat().st_size == 0:
        log("VOICE: Using 15s silent fallback track.")
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "15", str(voice_wav)], check=True)
    dur = audio_duration(voice_wav)
    log(f"VOICE: Final duration {dur:.1f}s")

    # 2) Script links
    links = []
    if video_url:
        links.append(video_url)
    if script_url:
        sp = WORK / "script_file"
        if download_drive(script_url, sp):
            txt = sp.read_text(encoding="utf-8", errors="ignore")
            links.extend(YT_REGEX.findall(txt))
    links = list(dict.fromkeys(links))
    log(f"LINKS: Found {len(links)} link(s): {links}")

    # 3) Photos from Wikimedia Commons (no API key needed)
    keywords = [k.strip() for k in photo_kw_raw.split(",") if k.strip()]
    photo_paths = fetch_wikimedia_photos(keywords, limit_per_kw=2)
    make_contact_sheet(photo_paths, OUT / "contact_sheet_photos.jpg")

    # 4) B-roll attempt via yt-dlp (muted, 0.5x slow-mo)
    broll_clip = WORK / "broll_05x.mp4"
    broll_ok = False
    for url in links:
        src = WORK / "src_yt.mp4"
        dl = subprocess.run(
            ["yt-dlp", "-f", "bestvideo[height<=720][ext=mp4]/best[ext=mp4]/best", "--no-playlist", "-o", str(src), url],
            capture_output=True, text=True
        )
        if dl.returncode == 0 and src.exists():
            vf = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},crop={W}:{int(H*0.84)}:0:{int(H*0.08)},scale={W}:{H},setpts=PTS/0.5,fps=30"
            r = subprocess.run(
                ["ffmpeg", "-y", "-ss", "10", "-t", "12", "-i", str(src), "-an", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", str(broll_clip)],
                capture_output=True, text=True
            )
            if r.returncode == 0 and broll_clip.exists():
                broll_ok = True
                log(f"BROLL: Success from {url}")
                break
        else:
            log(f"BROLL FAILED ({url}): {(dl.stderr or '')[-250:]}")

    # 5) Fallback visual: slideshow from fetched photos if B-roll failed
    base_video = WORK / "base_video.mp4"
    if broll_ok:
        subprocess.run(["ffmpeg", "-y", "-stream_loop", "-1", "-i", str(broll_clip), "-t", str(dur), "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(base_video)], check=True)
    elif photo_paths:
        # Turn photos into a simple slideshow
        concat_txt = WORK / "photos.txt"
        per = max(3.0, dur / len(photo_paths))
        lines = []
        for p in photo_paths:
            lines.append(f"file '{p.resolve()}'")
            lines.append(f"duration {per:.2f}")
        lines.append(f"file '{photo_paths[-1].resolve()}'")
        concat_txt.write_text("\n".join(lines), encoding="utf-8")
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
             "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=30",
             "-t", str(dur), "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(base_video)],
            check=True
        )
        log("VIDEO BASE: Built slideshow from Wikimedia photos.")
    else:
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=0x2B090C:s={W}x{H}:r=30:d={dur}", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(base_video)], check=True)
        log("VIDEO BASE: Used dark red fallback background.")

    # 6) Overlay simple Bengali Lower Third + merge voiceover
    font = find_bengali_font()
    bar_h = 114
    bar_y = H - bar_h - 42
    filters = [
        f"drawbox=x=0:y={bar_y}:w=920:h={bar_h}:color=0x2A2E33@0.88:t=fill",
        f"drawbox=x=0:y={bar_y}:w=14:h={bar_h}:color=0xE51A1A@1.0:t=fill",
    ]
    if font:
        filters.append(f"drawtext=fontfile='{esc(font)}':text='{esc(lt_h)}':fontcolor=0xFFC800:fontsize=34:x=34:y={bar_y + 18}")
        filters.append(f"drawtext=fontfile='{esc(font)}':text='{esc(lt_s)}':fontcolor=0xFFFFFF:fontsize=23:x=34:y={bar_y + 66}")
    else:
        log("FONT WARNING: No Bengali font found.")

    final_mp4 = OUT / "final_test.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(base_video), "-i", str(voice_wav),
         "-vf", ",".join(filters),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-shortest", str(final_mp4)],
        check=True
    )

    # 7) Backup XML
    frames = max(30, int(round(dur * 30)))
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<xmeml version="5"><sequence><name>SB_Hybrid_Test_Backup</name><duration>{frames}</duration>
<rate><timebase>30</timebase><ntsc>FALSE</ntsc></rate>
<media><video><format><samplecharacteristics><width>{W}</width><height>{H}</height><rate><timebase>30</timebase><ntsc>FALSE</ntsc></rate></samplecharacteristics></format>
<track><clipitem id="c1"><name>final_test.mp4</name><start>0</start><end>{frames}</end><in>0</in><out>{frames}</out>
<file id="f1"><name>final_test.mp4</name><pathurl>file://localhost/final_test.mp4</pathurl></file></clipitem></track></video></media>
</sequence></xmeml>"""
    (OUT / "backup_project.xml").write_text(xml, encoding="utf-8")
    (OUT / "debug_log.txt").write_text("\n".join(LOGS), encoding="utf-8")
    print("ALL DONE.")


if __name__ == "__main__":
    main()
