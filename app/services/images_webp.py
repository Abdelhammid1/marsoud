"""MARSOUD-PERF-WEBP-01 (Abdelhamid 2026-12-19) — real WebP variants.
Batch 3 of the 31-point performance checklist (point 2).

Pillow is already a dependency and ships WebP support, so no new
dependency. Rules that keep this safe:

- The ORIGINAL file and its URL never change — old links, email
  logos and PDF rendering keep using the original. The variant is a
  sibling ``<name>.webp`` offered via ``<picture>`` with the
  original as the ``<img>`` fallback.
- A variant is kept only when it is SMALLER than the original;
  otherwise it is deleted and the original is served.
- Generation is atomic (tmp + replace) and lazy: on logo upload,
  or on first display for pre-existing logos. A stale variant
  (older than its source) is regenerated.
- Only raster png/jpg/jpeg convert. gif (animation), svg (vector)
  and webp itself are left alone.
- Company isolation is unchanged: logo files already live at
  ``static/logos/<company_id>.<ext>``; the variant sits beside the
  original under the same name/ownership, and private uploads
  (user files, employee documents) are NOT converted or exposed.
"""
import logging
import os
import threading

logger = logging.getLogger("ledgeros.webp")

CONVERTIBLE_EXTS = {"png", "jpg", "jpeg"}
WEBP_QUALITY = 82
_lock = threading.Lock()
# (path, source_mtime) pairs already known to have no useful
# variant, so a non-compressible logo is not re-encoded per page.
_no_variant = set()


def variant_path(disk_path):
    root, _ext = os.path.splitext(disk_path)
    return root + ".webp"


def ensure_webp_variant(disk_path):
    """Return the variant path if a smaller WebP exists/ was made,
    else None (caller serves the original). Never raises."""
    try:
        ext = os.path.splitext(disk_path)[1].lstrip(".").lower()
        if ext not in CONVERTIBLE_EXTS or not os.path.isfile(disk_path):
            return None
        out = variant_path(disk_path)
        src_mtime = os.path.getmtime(disk_path)
        if os.path.isfile(out) and os.path.getmtime(out) >= src_mtime:
            return out if os.path.getsize(out) < os.path.getsize(
                disk_path) else None
        key = (disk_path, int(src_mtime))
        if key in _no_variant:
            return None
        with _lock:
            # Re-check inside the lock: another thread may have won.
            if os.path.isfile(out) and os.path.getmtime(out) >= src_mtime:
                return out
            from PIL import Image
            with Image.open(disk_path) as img:
                img.load()
                if img.mode in ("RGBA", "LA", "P"):
                    img = img.convert("RGBA")
                elif img.mode != "RGB":
                    img = img.convert("RGB")
                tmp = out + f".tmp{os.getpid()}"
                img.save(tmp, "WEBP", quality=WEBP_QUALITY, method=4)
            if os.path.getsize(tmp) < os.path.getsize(disk_path):
                os.replace(tmp, out)
                return out
            os.remove(tmp)
            _no_variant.add(key)
            return None
    except Exception:
        logger.exception("webp variant failed for %s", disk_path)
        return None


def remove_webp_variant(disk_path):
    try:
        out = variant_path(disk_path)
        if os.path.isfile(out):
            os.remove(out)
    except OSError:
        pass


def webp_url_for(company, logo_path, root_path):
    """Template helper: WebP URL for a company logo, or None.
    Respects the company switch; generates lazily on first display
    for logos uploaded before this batch."""
    if not logo_path or company is None:
        return None
    if not getattr(company, "webp_enabled", True):
        return None
    rel = logo_path.lstrip("/")
    disk = os.path.join(root_path, rel)
    variant = ensure_webp_variant(disk)
    if not variant:
        return None
    return "/" + os.path.relpath(variant, root_path).replace(os.sep, "/")


def static_webp_stats(static_folder):
    """Superadmin: static image sizes, original vs WebP variant."""
    rows = []
    img_dir = os.path.join(static_folder or "", "img")
    for name in sorted(os.listdir(img_dir)) if os.path.isdir(
            img_dir) else []:
        ext = os.path.splitext(name)[1].lstrip(".").lower()
        if ext not in CONVERTIBLE_EXTS:
            continue
        disk = os.path.join(img_dir, name)
        variant = variant_path(disk)
        rows.append({
            "name": name,
            "bytes": os.path.getsize(disk),
            "webp_bytes": (os.path.getsize(variant)
                           if os.path.isfile(variant) else None),
        })
    return rows
