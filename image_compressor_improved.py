import os
import sys
import json
import shutil
import threading
from PIL import Image, ImageFilter
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
import multiprocessing

# ─── Optional dependencies ───────────────────────────────────────────────────
try:
    import pillow_avif
    AVIF_SUPPORT = True
except ImportError:
    AVIF_SUPPORT = False

try:
    from tqdm import tqdm
    TQDM_AVAILABLE = True
except ImportError:
    TQDM_AVAILABLE = False

# ─── Constants ────────────────────────────────────────────────────────────────
SUPPORTED_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".tiff", ".tif", ".webp", ".avif", ".gif")
MAX_THREADS = min(8, multiprocessing.cpu_count() * 2)   # FIX: 50 threads كان مبالغة — 8 كافية وأأمن

MODES = {
    "1": "lossless",
    "2": "lossy",
    "3": "auto",
}

FORMAT_CHOICES = {
    "1": "original",
    "2": "jpg",
    "3": "png",
    "4": "webp",
    "5": "avif",
}

RESIZE_PRESETS = {
    "1": None,
    "2": (1920, 1080),
    "3": (1280, 720),
    "4": (800, 600),
    "5": "custom",
}

LOG_FILE = "compression_log.json"


# ─── Stats (Thread-safe) ──────────────────────────────────────────────────────
# FIX: أضفنا Lock لأن ThreadPoolExecutor بيشتغل concurrent وبيحصل race conditions
class CompressionStats:
    def __init__(self):
        self._lock = threading.Lock()
        self.total_files = 0
        self.successful = 0
        self.failed = 0
        self.skipped = 0
        self.original_size = 0
        self.compressed_size = 0
        self.errors = []
        self.log_entries = []

    def add_success(self, filename, original_size, compressed_size, mode, output_path):
        saving = original_size - compressed_size
        pct = (saving / original_size * 100) if original_size > 0 else 0
        entry = {
            "file": filename,
            "mode": mode,
            "original_bytes": original_size,
            "compressed_bytes": compressed_size,
            "saved_bytes": saving,
            "saving_pct": round(pct, 2),
            "output": str(output_path),
            "status": "success",
        }
        with self._lock:
            self.successful += 1
            self.original_size += original_size
            self.compressed_size += compressed_size
            self.log_entries.append(entry)

    def add_failure(self, filename, error):
        entry = {"file": filename, "status": "failed", "error": str(error)}
        with self._lock:
            self.failed += 1
            self.errors.append((filename, str(error)))
            self.log_entries.append(entry)

    def add_skip(self, filename, reason, original_size=0):
        entry = {"file": filename, "status": "skipped", "reason": reason}
        with self._lock:
            self.skipped += 1
            # FIX: نحسب حجم الملفات المتخطاة في الإجماليات عشان الملخص يبقى صح
            self.original_size += original_size
            self.compressed_size += original_size
            self.log_entries.append(entry)

    def savings_pct(self):
        if self.original_size == 0:
            return 0
        return (self.original_size - self.compressed_size) / self.original_size * 100

    @staticmethod
    def fmt(size_bytes):
        for unit in ["B", "KB", "MB", "GB"]:
            if size_bytes < 1024.0:
                return f"{size_bytes:.2f} {unit}"
            size_bytes /= 1024.0
        return f"{size_bytes:.2f} TB"


# ─── Path helpers ─────────────────────────────────────────────────────────────
def output_path_for(input_path, output_root, preserve_structure, base_folder, target_ext=None):
    input_path = Path(input_path)
    if preserve_structure:
        rel = input_path.relative_to(base_folder)
        out_dir = Path(output_root) / rel.parent
    else:
        out_dir = Path(output_root)
    out_dir.mkdir(parents=True, exist_ok=True)

    stem = input_path.stem
    ext = ("." + target_ext.lstrip(".")) if target_ext else input_path.suffix
    return out_dir / (stem + ext)


# ─── Core compression ─────────────────────────────────────────────────────────
def compress_image(
    input_path,
    output_path,
    stats,
    mode="lossless",
    quality=85,
    target_format=None,
    max_size=None,
    skip_if_larger=True,
    strip_metadata=True,
    sharpen_after_resize=False,
):
    input_path = Path(input_path)
    try:
        original_size = os.path.getsize(input_path)

        # FIX: كانت بتفتح الصورة مرتين — مرة داخل with ومرة برّاه
        # الصح: نفتح مرة واحدة بس ونعمل load() عشان نضمن القراءة الكاملة
        with Image.open(input_path) as img:
            img.load()
            img = img.copy()  # نعمل copy قبل ما الـ context manager يقفل الملف

        # ── Strip metadata ────────────────────────────────────────────
        if strip_metadata:
            # FIX: getdata() بيكسر animated GIFs وPalette images
            # الحل: نتحقق من النوع الأول
            is_animated = hasattr(img, "n_frames") and img.n_frames > 1
            if is_animated:
                # للـ animated GIFs نسيبها زي ما هي — strip metadata مش منطقي هنا
                pass
            elif img.mode == "P":
                # Palette mode — نحول لـ RGBA أو RGB محتفظين بالألوان
                converted = img.convert("RGBA" if "transparency" in img.info else "RGB")
                img = converted
            else:
                data = list(img.getdata())
                clean = Image.new(img.mode, img.size)
                clean.putdata(data)
                img = clean

        # ── Resize ───────────────────────────────────────────────────
        if max_size:
            img.thumbnail(max_size, Image.LANCZOS)
            if sharpen_after_resize:
                img = img.filter(ImageFilter.SHARPEN)

        # ── Determine output format ───────────────────────────────────
        src_ext = input_path.suffix.lower()
        if target_format and target_format != "original":
            fmt_map = {
                "jpg": "JPEG", "jpeg": "JPEG", "png": "PNG",
                "webp": "WEBP", "avif": "AVIF", "tiff": "TIFF", "gif": "GIF"
            }
            fmt = fmt_map.get(target_format.lower(), "JPEG")
            # FIX: كان فيه .replace("jpg", "jpg") زائدة — نظفناها
            out_ext = "jpg" if target_format.lower() == "jpg" else target_format.lower()
            output_path = output_path.with_suffix("." + out_ext)
        else:
            fmt_map = {
                ".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG",
                ".bmp": "PNG",
                ".webp": "WEBP", ".avif": "AVIF",
                ".tiff": "TIFF", ".tif": "TIFF", ".gif": "GIF"
            }
            fmt = fmt_map.get(src_ext, "JPEG")
            if src_ext == ".bmp":
                output_path = output_path.with_suffix(".png")

        # ── RGBA → RGB for JPEG ───────────────────────────────────────
        if fmt == "JPEG" and img.mode in ("RGBA", "P", "LA"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            if img.mode in ("RGBA", "LA"):
                bg.paste(img, mask=img.split()[-1])
            else:
                bg.paste(img)
            img = bg
        elif fmt == "JPEG" and img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        elif fmt not in ("PNG", "WEBP", "GIF") and img.mode == "P":
            img = img.convert("RGB")

        # ── Auto mode ────────────────────────────────────────────────
        if mode == "auto":
            lossless_fmts = {".png", ".bmp", ".tiff", ".tif", ".gif"}
            mode = "lossless" if src_ext in lossless_fmts else "lossy"

        # ── Save kwargs ───────────────────────────────────────────────
        save_kwargs = {}

        if fmt == "JPEG":
            if mode == "lossless":
                save_kwargs = {"optimize": True, "quality": 100, "subsampling": 0}
            else:
                save_kwargs = {"optimize": True, "quality": quality, "subsampling": 2}

        elif fmt == "PNG":
            save_kwargs = {"optimize": True, "compress_level": 9}

        elif fmt == "WEBP":
            if mode == "lossless":
                save_kwargs = {"lossless": True, "method": 6}
            else:
                save_kwargs = {"lossless": False, "quality": quality, "method": 6}

        elif fmt == "AVIF":
            if AVIF_SUPPORT:
                if mode == "lossless":
                    save_kwargs = {"lossless": True}
                else:
                    save_kwargs = {"quality": quality}
            else:
                # Fallback to WebP
                fmt = "WEBP"
                output_path = output_path.with_suffix(".webp")
                save_kwargs = {"lossless": mode == "lossless", "quality": quality, "method": 6}

        elif fmt == "TIFF":
            save_kwargs = {"compression": "tiff_deflate"}

        elif fmt == "GIF":
            save_kwargs = {"optimize": True}

        img.save(output_path, format=fmt, **save_kwargs)
        img.close()

        compressed_size = os.path.getsize(output_path)

        # ── Skip if larger ────────────────────────────────────────────
        if skip_if_larger and compressed_size >= original_size:
            shutil.copy2(input_path, output_path)
            # FIX: بنمرر original_size عشان الـ stats تحسب الإجماليات صح
            stats.add_skip(input_path.name, "compressed ≥ original, kept original", original_size)
            return True

        stats.add_success(input_path.name, original_size, compressed_size, mode, output_path)
        return True

    except Exception as e:
        stats.add_failure(input_path.name if hasattr(input_path, "name") else str(input_path), e)
        return False


# ─── File discovery ───────────────────────────────────────────────────────────
def find_images(folder_path, min_size_kb=0, max_size_kb=None):
    images = []
    skip_dirs = {"compressed_lossless", "compressed_lossy", "compressed_auto", "compressed_output"}
    for root, dirs, files in os.walk(folder_path):
        dirs[:] = [d for d in dirs if not any(s in d for s in skip_dirs)]
        for f in files:
            if f.lower().endswith(SUPPORTED_EXTENSIONS):
                full = os.path.join(root, f)
                size_kb = os.path.getsize(full) / 1024
                if size_kb < min_size_kb:
                    continue
                if max_size_kb and size_kb > max_size_kb:
                    continue
                images.append(full)
    return images


# ─── Batch compress ───────────────────────────────────────────────────────────
def compress_folder(
    folder_path,
    preserve_structure=True,
    mode="lossless",
    quality=85,
    target_format=None,
    max_size=None,
    skip_if_larger=True,
    strip_metadata=True,
    sharpen_after_resize=False,
    min_size_kb=0,
    max_size_kb=None,
    dry_run=False,
    save_log=True,
):
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    # FIX: كان بيعمل replace بنفس القيمة (dead code) — حذفناها
    output_folder = os.path.join(folder_path, f"compressed_{mode}_{timestamp}")

    if not dry_run:
        os.makedirs(output_folder, exist_ok=True)

    print("🔍 Scanning for images...")
    images = find_images(folder_path, min_size_kb=min_size_kb, max_size_kb=max_size_kb)

    if not images:
        print("❌ No images found.")
        return

    print(f"✅ Found {len(images)} image(s)")

    if dry_run:
        print("\n🧪 DRY RUN – no files will be written.")
        total = sum(os.path.getsize(p) for p in images)
        # FIX: كان بيعمل CompressionStats.fmt(CompressionStats, total) وده خطأ
        # لأنه بيمرر الـ class نفسه كـ self — الصح: نناديها كـ static method صح
        print(f"   Would process: {len(images)} files | {CompressionStats.fmt(total)}")
        return

    ext_override = target_format if target_format and target_format != "original" else None

    print(f"🚀 Threads: {MAX_THREADS} | Mode: {mode} | Quality: {quality if mode != 'lossless' else 'N/A'}\n")

    stats = CompressionStats()
    stats.total_files = len(images)

    with ThreadPoolExecutor(max_workers=MAX_THREADS) as executor:
        futures = []
        for img_path in images:
            out_path = output_path_for(
                img_path, output_folder, preserve_structure,
                Path(folder_path), target_ext=ext_override
            )
            futures.append(executor.submit(
                compress_image, img_path, out_path, stats,
                mode, quality, target_format, max_size,
                skip_if_larger, strip_metadata, sharpen_after_resize
            ))

        iterator = as_completed(futures)
        if TQDM_AVAILABLE:
            iterator = tqdm(iterator, total=len(futures), desc="Compressing", unit="img")
        for f in iterator:
            f.result()

    _print_summary(stats, folder_path, output_folder)

    if save_log:
        log_path = os.path.join(output_folder, LOG_FILE)
        with open(log_path, "w", encoding="utf-8") as lf:
            json.dump(stats.log_entries, lf, indent=2, ensure_ascii=False)
        print(f"\n📄 Log saved → {log_path}")


def compress_single(
    image_path,
    mode="lossless",
    quality=85,
    target_format=None,
    max_size=None,
    skip_if_larger=True,
    strip_metadata=True,
    sharpen_after_resize=False,
):
    parent = os.path.dirname(image_path)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.join(parent, f"compressed_{mode}_{timestamp}")
    os.makedirs(out_dir, exist_ok=True)

    stats = CompressionStats()
    stats.total_files = 1

    ext_override = target_format if target_format and target_format != "original" else None
    out_path = output_path_for(image_path, out_dir, False, Path(parent), target_ext=ext_override)

    success = compress_image(
        image_path, out_path, stats,
        mode, quality, target_format, max_size,
        skip_if_larger, strip_metadata, sharpen_after_resize
    )

    if success:
        print(f"✅ Done → {out_path}")
        orig = os.path.getsize(image_path)
        comp = os.path.getsize(out_path)
        saved = orig - comp
        pct = saved / orig * 100 if orig else 0
        print(f"   {CompressionStats.fmt(orig)} → {CompressionStats.fmt(comp)} "
              f"({'−' if saved >= 0 else '+'}{abs(pct):.1f}%)")
    else:
        for name, err in stats.errors:
            print(f"❌ {name}: {err}")


# ─── Print summary ────────────────────────────────────────────────────────────
def _print_summary(stats, input_path, output_path):
    bar = "═" * 62
    print(f"\n{bar}")
    print("  📊  COMPRESSION SUMMARY")
    print(bar)
    print(f"  📁 Input  : {input_path}")
    print(f"  📤 Output : {output_path}")
    print(f"\n  ✅ Success : {stats.successful}")
    print(f"  ⏭️  Skipped : {stats.skipped}  (output ≥ original, kept original)")
    print(f"  ❌ Failed  : {stats.failed}")
    if stats.errors:
        for name, err in stats.errors[:5]:
            print(f"     • {name}: {err}")
        if len(stats.errors) > 5:
            print(f"     … and {len(stats.errors) - 5} more (see log)")
    print(f"\n  💾 Original   : {stats.fmt(stats.original_size)}")
    print(f"  💾 Compressed : {stats.fmt(stats.compressed_size)}")
    saved = stats.original_size - stats.compressed_size
    print(f"  📉 Saved      : {stats.fmt(abs(saved))} ({stats.savings_pct():.2f}%)")
    print(bar)


# ─── Interactive menu ─────────────────────────────────────────────────────────
def ask(prompt, default=None, choices=None):
    if default is not None:
        prompt = f"{prompt} [{default}]"
    while True:
        val = input(prompt + ": ").strip()
        if not val and default is not None:
            return default
        if choices and val not in choices:
            print(f"   ⚠️  Choose one of: {', '.join(choices)}")
            continue
        return val


def ask_int(prompt, default, lo=1, hi=100):
    while True:
        raw = input(f"{prompt} [{default}]: ").strip()
        if not raw:
            return default
        try:
            v = int(raw)
            if lo <= v <= hi:
                return v
            print(f"   ⚠️  Enter a number between {lo} and {hi}")
        except ValueError:
            print("   ⚠️  Numbers only please")


def main():
    print()
    print("╔══════════════════════════════════════════════════════════╗")
    print("║        🖼️   IMAGE COMPRESSION TOOL  v2.1                ║")
    print("║   Lossless · Lossy · Auto | Batch & Single | Multi-thread ║")
    print("╚══════════════════════════════════════════════════════════╝")
    print(f"\nSupported: {', '.join(SUPPORTED_EXTENSIONS)}")
    print()

    # ── Path ──────────────────────────────────────────────────────────────────
    path_input = input("📁 Folder or image path: ").strip().strip('"').strip("'")
    if not os.path.exists(path_input):
        print("❌ Path does not exist.")
        return

    is_file = os.path.isfile(path_input)

    # ── Mode ──────────────────────────────────────────────────────────────────
    print("\n── Compression Mode ─────────────────────────────")
    print("  1. Lossless  (no quality loss, smaller file)")
    print("  2. Lossy     (smaller file, you choose quality)")
    print("  3. Auto      (lossless for PNG/BMP/TIFF, lossy for JPG/WEBP)")
    mode_key = ask("Choose", default="1", choices=["1", "2", "3"])
    mode = MODES[mode_key]

    # ── Quality (lossy only) ──────────────────────────────────────────────────
    quality = 85
    if mode == "lossy":
        print("\n── Quality (1–100) ──────────────────────────────")
        print("  Recommended: 85 (great balance) | 95 (near-lossless) | 60 (small size)")
        quality = ask_int("Quality", default=85, lo=1, hi=100)

    # ── Output format ─────────────────────────────────────────────────────────
    print("\n── Output Format ────────────────────────────────")
    print("  1. Keep original format")
    print("  2. Convert to JPG")
    print("  3. Convert to PNG")
    print("  4. Convert to WEBP  (best compression, modern browsers)")
    print("  5. Convert to AVIF  (best of all, requires pillow-avif)")
    fmt_key = ask("Choose", default="1", choices=["1", "2", "3", "4", "5"])
    target_format = FORMAT_CHOICES[fmt_key]
    if target_format == "avif" and not AVIF_SUPPORT:
        print("  ⚠️  pillow-avif not installed → will fallback to WEBP")

    # ── Resize ────────────────────────────────────────────────────────────────
    print("\n── Resize (thumbnail, keeps aspect ratio) ───────")
    print("  1. No resize")
    print("  2. 1920×1080  (Full HD)")
    print("  3. 1280×720   (HD)")
    print("  4. 800×600")
    print("  5. Custom")
    resize_key = ask("Choose", default="1", choices=["1", "2", "3", "4", "5"])
    max_size = RESIZE_PRESETS[resize_key]
    if max_size == "custom":
        w = ask_int("Max width (px)", default=1280, lo=1, hi=99999)
        h = ask_int("Max height (px)", default=720, lo=1, hi=99999)
        max_size = (w, h)

    sharpen = False
    if max_size:
        sharpen_input = ask("Sharpen after resize? (y/n)", default="n")
        sharpen = sharpen_input.lower() == "y"

    # ── Extra options ─────────────────────────────────────────────────────────
    print("\n── Extra Options ────────────────────────────────")
    strip_meta = ask("Strip EXIF/metadata? (y/n)", default="y").lower() == "y"
    skip_larger = ask("Keep original if compressed is larger? (y/n)", default="y").lower() == "y"

    # ── Folder-only options ───────────────────────────────────────────────────
    preserve = True
    min_kb = 0
    max_kb = None
    dry_run = False
    save_log = True

    if not is_file:
        print()
        preserve = ask("Preserve subfolder structure? (y/n)", default="y").lower() == "y"
        min_kb_raw = ask("Min file size to process (KB, 0=all)", default="0")
        min_kb = int(min_kb_raw) if min_kb_raw.isdigit() else 0
        max_kb_raw = ask("Max file size (KB, Enter=no limit)", default="")
        max_kb = int(max_kb_raw) if max_kb_raw.isdigit() else None
        dry_run = ask("Dry run (preview only)? (y/n)", default="n").lower() == "y"
        save_log = ask("Save JSON log file? (y/n)", default="y").lower() == "y"

    # ── Go ────────────────────────────────────────────────────────────────────
    print("\n" + "─" * 60)
    if is_file:
        print(f"🚀 Compressing single image | mode={mode}" +
              (f" | quality={quality}" if mode == "lossy" else ""))
        compress_single(
            path_input, mode=mode, quality=quality,
            target_format=target_format, max_size=max_size,
            skip_if_larger=skip_larger, strip_metadata=strip_meta,
            sharpen_after_resize=sharpen,
        )
    else:
        print(f"🚀 Starting batch | mode={mode}" +
              (f" | quality={quality}" if mode == "lossy" else ""))
        compress_folder(
            path_input, preserve_structure=preserve,
            mode=mode, quality=quality,
            target_format=target_format, max_size=max_size,
            skip_if_larger=skip_larger, strip_metadata=strip_meta,
            sharpen_after_resize=sharpen,
            min_size_kb=min_kb, max_size_kb=max_kb,
            dry_run=dry_run, save_log=save_log,
        )


if __name__ == "__main__":
    main()