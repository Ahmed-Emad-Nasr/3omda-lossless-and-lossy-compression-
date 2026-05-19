# 🖼️ Image Compression Tool v2.0

Batch and single-image compressor with **Lossless**, **Lossy**, and **Auto** modes.  
Multi-threaded · Format conversion · Resize · EXIF strip · JSON log

---

## 📦 Installation

```bash
# Required
pip install Pillow

# Recommended
pip install tqdm                 # progress bar
pip install pillow-avif-plugin   # AVIF support (optional, falls back to WEBP)
```

Or install everything at once:

```bash
pip install -r requirements.txt
```

---

## 🚀 Usage

```bash
python image_compressor.py
```

The interactive menu will guide you through all options step by step.

---

## 🎛️ Interactive Menu — Options Explained

### 1. Compression Mode

| Mode | Description |
|---|---|
| `Lossless` | No quality loss. Reduces file size through better encoding only. |
| `Lossy` | Smaller files. You choose the quality level (1–100). |
| `Auto` | Lossless for PNG / BMP / TIFF / GIF — Lossy for JPG / WEBP. Best of both. |

### 2. Quality (Lossy only)

| Value | Result |
|---|---|
| `95` | Near-lossless. Barely noticeable difference. |
| `85` | ✅ Recommended. Great balance of size and quality. |
| `60` | Aggressive compression. Noticeable on large prints. |

### 3. Output Format

| Choice | Notes |
|---|---|
| Keep original | No conversion, same format as input. |
| JPG | Best for photos. No transparency support. |
| PNG | Best for graphics / screenshots. Lossless only. |
| WEBP | Modern format. Excellent compression for both photos and graphics. |
| AVIF | Best compression of all. Requires `pillow-avif-plugin`. |

### 4. Resize

Resizes images to fit within the chosen dimensions while preserving aspect ratio (thumbnail mode).

| Preset | Dimensions |
|---|---|
| No resize | Original size kept |
| Full HD | 1920 × 1080 |
| HD | 1280 × 720 |
| Small | 800 × 600 |
| Custom | You enter width and height |

### 5. Extra Options

| Option | Default | Description |
|---|---|---|
| Strip EXIF / metadata | `yes` | Removes GPS, camera info, and other embedded metadata. |
| Keep original if compressed is larger | `yes` | Protects you from bloated output files. |
| Preserve subfolder structure | `yes` | Mirrors the input folder tree in the output folder. |
| Min / Max file size filter | none | Skip files outside a certain size range (KB). |
| Dry run | `no` | Preview what would be processed — writes nothing to disk. |
| Save JSON log | `yes` | Detailed log per file: sizes, savings %, errors. |

---

## 🎨 Supported Formats

| Format | Lossless | Lossy | Notes |
|---|---|---|---|
| JPG / JPEG | ✅ | ✅ | |
| PNG | ✅ | — | |
| BMP | ✅ | — | Converted to PNG |
| TIFF / TIF | ✅ | — | `tiff_deflate` compression |
| WEBP | ✅ | ✅ | `method=6` (best) |
| AVIF | ✅ | ✅ | Requires `pillow-avif-plugin` |
| GIF | ✅ | — | `optimize=True` |

---

## 📂 Output Structure

Each run creates a **new timestamped folder** inside your input folder — nothing is ever overwritten.

```
your_photos/
├── photo1.jpg
├── subfolder/
│   └── photo2.png
└── compressed_lossy_20250518_142300/   ← output here
    ├── photo1.jpg
    ├── subfolder/
    │   └── photo2.png
    └── compression_log.json
```

---

## 📊 Example Output

```
╔══════════════════════════════════════════════════════════╗
║        🖼️   IMAGE COMPRESSION TOOL  v2.0                ║
╚══════════════════════════════════════════════════════════╝

🔍 Scanning for images...
✅ Found 42 image(s)
🚀 Threads: 16 | Mode: lossy | Quality: 85

Compressing: 100%|████████████████████| 42/42 [00:08<00:00]

══════════════════════════════════════════════════════════════
  📊  COMPRESSION SUMMARY
══════════════════════════════════════════════════════════════
  📁 Input  : /home/user/photos
  📤 Output : /home/user/photos/compressed_lossy_20250518_142300

  ✅ Success : 41
  ⏭️  Skipped : 1  (output ≥ original, kept original)
  ❌ Failed  : 0

  💾 Original   : 112.40 MB
  💾 Compressed : 34.87 MB
  📉 Saved      : 77.53 MB (68.97%)
══════════════════════════════════════════════════════════════

📄 Log saved → /home/user/photos/compressed_lossy_20250518_142300/compression_log.json
```

---

## 🗂️ JSON Log Format

```json
[
  {
    "file": "photo1.jpg",
    "mode": "lossy",
    "original_bytes": 4823210,
    "compressed_bytes": 1502344,
    "saved_bytes": 3320866,
    "saving_pct": 68.86,
    "output": "/home/user/photos/compressed_lossy_.../photo1.jpg",
    "status": "success"
  },
  {
    "file": "broken.jpg",
    "status": "failed",
    "error": "cannot identify image file"
  }
]
```

---

## ⚙️ Use as a Python Module

```python
from image_compressor import compress_folder, compress_single

# Batch — lossy, convert to WEBP, resize to HD
compress_folder(
    "path/to/photos",
    mode="lossy",
    quality=85,
    target_format="webp",
    max_size=(1280, 720),
    preserve_structure=True,
    strip_metadata=True,
    save_log=True,
)

# Single image — lossless
compress_single(
    "path/to/image.png",
    mode="lossless",
)
```

---

## 🔄 Changelog

### v2.0
- ✅ Added **Lossy** and **Auto** compression modes
- ✅ Quality selector (1–100) with presets
- ✅ Output format conversion (JPG / PNG / WEBP / AVIF)
- ✅ Resize / thumbnail with optional sharpening
- ✅ EXIF / metadata stripping
- ✅ Skip-if-larger protection
- ✅ File size filter (min / max KB)
- ✅ Dry run mode
- ✅ JSON log per run
- ✅ GIF support added
- ✅ Improved summary with skipped-file tracking

### v1.0
- Lossless compression only
- Basic multi-threading
- Progress bar (tqdm)
- Folder structure preservation

---

## ⚖️ License

Open source — use freely.
