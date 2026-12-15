import io
from pathlib import Path
from typing import List

from PIL import Image, ImageEnhance, ImageOps
from pypdf import PdfReader, PdfWriter

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass

# A4 em 150 DPI (leve para rede e nítido em laser P&B)
A4_W = 1240
A4_H = 1754
MARGIN = 60


def count_pdf_pages(pdf_path: Path) -> int:
    reader = PdfReader(str(pdf_path))
    if reader.is_encrypted:
        try:
            res = reader.decrypt("")
            if res == 0:
                raise ValueError("PDF protegido por senha não é suportado.")
        except Exception as exc:
            raise ValueError("PDF protegido por senha não é suportado.") from exc
    total = len(reader.pages)
    if total <= 0:
        raise ValueError("PDF sem páginas válidas.")
    return total


def parse_page_range(range_str: str, total_pages: int) -> List[int]:
    """Retorna índices base-0 válidos a partir de strings como '1-3, 5' ou vazio (todas)."""
    raw = (range_str or "").strip().lower()
    if not raw or raw in ("all", "todas", "*"):
        return list(range(total_pages))

    selected: List[int] = []
    seen = set()
    for part in raw.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-")
            if len(bounds) != 2 or not bounds[0].isdigit() or not bounds[1].isdigit():
                raise ValueError(f"Intervalo inválido: '{part}'")
            start, end = int(bounds[0]), int(bounds[1])
            if start < 1 or end > total_pages or start > end:
                raise ValueError(
                    f"Intervalo '{part}' fora do limite (1 a {total_pages})."
                )
            for p in range(start - 1, end):
                if p not in seen:
                    seen.add(p)
                    selected.append(p)
        else:
            if not part.isdigit():
                raise ValueError(f"Página inválida: '{part}'")
            p = int(part)
            if p < 1 or p > total_pages:
                raise ValueError(f"Página {p} fora do limite (1 a {total_pages}).")
            if (p - 1) not in seen:
                seen.add(p - 1)
                selected.append(p - 1)

    if not selected:
        raise ValueError("Nenhuma página válida selecionada.")
    return selected


def slice_pdf(src_path: Path, dst_path: Path, page_indices: List[int]) -> int:
    reader = PdfReader(str(src_path))
    if reader.is_encrypted:
        reader.decrypt("")
    writer = PdfWriter()
    for idx in page_indices:
        writer.add_page(reader.pages[idx])
    with open(dst_path, "wb") as f:
        writer.write(f)
    return len(page_indices)


def _open_oriented_image(raw_bytes: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(raw_bytes))
    img = ImageOps.exif_transpose(img)
    return img


def image_to_a4_pdf(raw_bytes: bytes, dst_path: Path) -> int:
    """Converte JPG/PNG/HEIC em 1 página A4 centralizada em P&B de alto contraste."""
    img = _open_oriented_image(raw_bytes)
    if img.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P":
            img = img.convert("RGBA")
        bg.paste(img, mask=img.split()[-1] if "A" in img.mode else None)
        img = bg

    # Se for mais larga que alta, rotaciona 90° para aproveitar melhor o A4
    if img.width > img.height * 1.15:
        img = img.rotate(90, expand=True)

    gray = ImageOps.grayscale(img)
    gray = ImageOps.autocontrast(gray, cutoff=1)

    max_w = A4_W - 2 * MARGIN
    max_h = A4_H - 2 * MARGIN
    gray.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)

    canvas = Image.new("L", (A4_W, A4_H), 255)
    x = (A4_W - gray.width) // 2
    y = (A4_H - gray.height) // 2
    canvas.paste(gray, (x, y))
    canvas.save(str(dst_path), "PDF", resolution=150.0)
    return 1


def id_front_back_to_a4_pdf(front_bytes: bytes, back_bytes: bytes, dst_path: Path) -> int:
    """Monta frente e verso de RG/CNH centralizados em uma única folha A4 P&B limpa."""
    canvas = Image.new("L", (A4_W, A4_H), 255)
    slot_w = A4_W - 2 * 110
    slot_h = (A4_H - 2 * 110 - 90) // 2

    y_positions = [110, 110 + slot_h + 90]

    for idx, raw in enumerate((front_bytes, back_bytes)):
        img = _open_oriented_image(raw)
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            bg.paste(img, mask=img.split()[-1] if "A" in img.mode else None)
            img = bg

        # Documento costuma ser horizontal; se veio em pé, gira para encaixar melhor
        if img.height > img.width * 1.15:
            img = img.rotate(90, expand=True)

        gray = ImageOps.grayscale(img)
        gray = ImageOps.autocontrast(gray, cutoff=2)
        gray = ImageEnhance.Contrast(gray).enhance(1.25)
        gray.thumbnail((slot_w, slot_h), Image.Resampling.LANCZOS)

        x = (A4_W - gray.width) // 2
        y = y_positions[idx] + (slot_h - gray.height) // 2
        canvas.paste(gray, (x, y))

    canvas.save(str(dst_path), "PDF", resolution=150.0)
    return 1