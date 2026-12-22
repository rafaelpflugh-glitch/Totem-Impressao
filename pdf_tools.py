import io
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageEnhance, ImageOps
from pypdf import PdfReader, PdfWriter

from config import (
    LOW_RES_THRESHOLD_PX,
    MAX_IMAGE_PIXELS,
    MAX_PDF_PAGE_DIM_PT,
    MAX_PDF_PAGES,
)

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass

# A4 em 300 DPI (alta definição para fotos e documentos em laser 1200 IQ / colorida)
A4_DPI = 300.0
A4_W = 2480
A4_H = 3508
MARGIN = 120
OFFICE_EXTENSIONS = {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"}

# Bloqueia imagens-bomba permitindo fotos normais de celular até MAX_IMAGE_PIXELS
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


def validate_upload_filename(filename: str) -> None:
    """Recusa arquivos do pacote Office com instrução clara para salvar em PDF."""
    ext = Path((filename or "").strip()).suffix.lower()
    if ext in OFFICE_EXTENSIONS:
        raise ValueError("Envie em PDF ou foto (no Word/Docs, use Salvar como PDF).")


def count_pdf_pages(pdf_path: Path, max_pages: int = MAX_PDF_PAGES) -> int:
    try:
        reader = PdfReader(str(pdf_path))
    except Exception as exc:
        raise ValueError("PDF corrompido ou formato inválido.") from exc

    if reader.is_encrypted:
        try:
            res = reader.decrypt("")
            if res == 0:
                raise ValueError("PDF protegido por senha não é suportado.")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("PDF protegido por senha não é suportado.") from exc

    try:
        total = len(reader.pages)
    except Exception as exc:
        raise ValueError("PDF corrompido ou ilegível.") from exc

    if total <= 0:
        raise ValueError("PDF sem páginas válidas.")
    if max_pages > 0 and total > max_pages:
        raise ValueError(
            f"PDF com {total} páginas excede o limite de {max_pages} páginas por pedido."
        )
    # Proteção contra PDF-bomba com dimensões absurdas
    for idx in range(min(total, 10)):
        try:
            box = reader.pages[idx].mediabox
            if float(box.width) > MAX_PDF_PAGE_DIM_PT or float(box.height) > MAX_PDF_PAGE_DIM_PT:
                raise ValueError("PDF com dimensões de página fora do padrão suportado.")
        except ValueError:
            raise
        except Exception:
            pass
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


def _flatten_rgb(img: Image.Image) -> Image.Image:
    """Converte qualquer modo (RGBA, LA, P, CMYK, PNG 16-bit, WebP) para RGB sobre fundo branco."""
    if img.mode.startswith("I;16") or img.mode == "I":
        img = img.point(lambda i: i * (1.0 / 256.0)).convert("L").convert("RGB")
        return img
    if img.mode == "F":
        img = img.convert("L").convert("RGB")
        return img
    if img.mode == "CMYK":
        return img.convert("RGB")
    if img.mode == "P":
        if "transparency" in img.info:
            img = img.convert("RGBA")
        else:
            return img.convert("RGB")
    if img.mode in ("RGBA", "LA"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        return bg
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _open_oriented_image(raw_bytes: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img.load()
    except Exception as exc:
        raise ValueError("Imagem inválida ou formato não suportado.") from exc
    img = ImageOps.exif_transpose(img)
    return _flatten_rgb(img)


def inspect_image_resolution(raw_bytes: bytes) -> Tuple[int, int, Optional[str]]:
    """Retorna (largura, altura, aviso_opcional) para imagens de baixa resolução (< 900 px)."""
    img = _open_oriented_image(raw_bytes)
    w, h = img.size
    warning = None
    if max(w, h) < LOW_RES_THRESHOLD_PX:
        warning = (
            f"Imagem com baixa resolução ({w}×{h} px) — "
            "pode sair borrada em folha A4."
        )
    return w, h, warning


def image_to_a4_pdf(
    raw_bytes: bytes,
    dst_path: Path,
    color_mode: str = "gray",
) -> int:
    """Converte JPG/PNG/WebP/HEIC em 1 página A4 300 DPI centralizada (P&B ou Colorida)."""
    img = _open_oriented_image(raw_bytes)

    # Se for mais larga que alta, rotaciona 90° para aproveitar melhor o A4
    if img.width > img.height * 1.15:
        img = img.rotate(90, expand=True)

    max_w = A4_W - 2 * MARGIN
    max_h = A4_H - 2 * MARGIN

    if color_mode == "color":
        prepared = ImageOps.contain(img, (max_w, max_h), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (A4_W, A4_H), (255, 255, 255))
        x = (A4_W - prepared.width) // 2
        y = (A4_H - prepared.height) // 2
        canvas.paste(prepared, (x, y))
        canvas.save(str(dst_path), "PDF", resolution=A4_DPI, quality=95)
        return 1

    gray = ImageOps.grayscale(img)
    gray = ImageOps.autocontrast(gray, cutoff=0.5)
    gray = ImageOps.contain(gray, (max_w, max_h), Image.Resampling.LANCZOS)

    canvas = Image.new("L", (A4_W, A4_H), 255)
    x = (A4_W - gray.width) // 2
    y = (A4_H - gray.height) // 2
    canvas.paste(gray, (x, y))
    canvas.save(str(dst_path), "PDF", resolution=A4_DPI, quality=95)
    return 1


def id_front_back_to_a4_pdf(
    front_bytes: bytes,
    back_bytes: bytes,
    dst_path: Path,
    color_mode: str = "gray",
) -> int:
    """Monta frente e verso de RG/CNH centralizados em uma única folha A4 300 DPI."""
    is_color = color_mode == "color"
    canvas = Image.new("RGB" if is_color else "L", (A4_W, A4_H), (255, 255, 255) if is_color else 255)
    slot_margin = 220
    slot_gap = 180
    slot_w = A4_W - 2 * slot_margin
    slot_h = (A4_H - 2 * slot_margin - slot_gap) // 2

    y_positions = [slot_margin, slot_margin + slot_h + slot_gap]

    for idx, raw in enumerate((front_bytes, back_bytes)):
        img = _open_oriented_image(raw)

        # Documento costuma ser horizontal; se veio em pé, gira para encaixar melhor
        if img.height > img.width * 1.15:
            img = img.rotate(90, expand=True)

        if is_color:
            prepared = ImageEnhance.Contrast(img).enhance(1.06)
            prepared = ImageOps.contain(prepared, (slot_w, slot_h), Image.Resampling.LANCZOS)
        else:
            prepared = ImageOps.grayscale(img)
            prepared = ImageOps.autocontrast(prepared, cutoff=1)
            prepared = ImageEnhance.Contrast(prepared).enhance(1.15)
            prepared = ImageOps.contain(prepared, (slot_w, slot_h), Image.Resampling.LANCZOS)

        x = (A4_W - prepared.width) // 2
        y = y_positions[idx] + (slot_h - prepared.height) // 2
        canvas.paste(prepared, (x, y))

    canvas.save(str(dst_path), "PDF", resolution=A4_DPI, quality=95)
    return 1
