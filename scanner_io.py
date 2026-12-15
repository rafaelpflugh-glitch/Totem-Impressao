import io
import time
from pathlib import Path
from typing import List, Optional
from urllib.parse import urljoin

import requests
from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter

# A4 em 1/300 de polegada (padrão eSCL: 210mm x 297mm)
A4_ESCL_W = 2480
A4_ESCL_H = 3508


def _build_scan_xml(
    source: str = "Platen",
    color_mode: str = "Grayscale8",
    dpi: int = 200,
    adf_duplex: bool = False,
) -> bytes:
    is_feeder = source == "Feeder"
    duplex_tag = "<scan:Duplex>true</scan:Duplex>" if (is_feeder and adf_duplex) else ""
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<scan:ScanSettings xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03"
                   xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm">
  <pwg:Version>2.5</pwg:Version>
  <scan:Intent>Document</scan:Intent>
  <pwg:ScanRegions>
    <pwg:ScanRegion>
      <pwg:ContentRegionUnits>escl:ThreeHundredthsOfInches</pwg:ContentRegionUnits>
      <pwg:XOffset>0</pwg:XOffset>
      <pwg:YOffset>0</pwg:YOffset>
      <pwg:Width>{A4_ESCL_W}</pwg:Width>
      <pwg:Height>{A4_ESCL_H}</pwg:Height>
    </pwg:ScanRegion>
  </pwg:ScanRegions>
  <pwg:InputSource>{'Feeder' if is_feeder else 'Platen'}</pwg:InputSource>
  {duplex_tag}
  <scan:ColorMode>{color_mode}</scan:ColorMode>
  <pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat>
  <scan:XResolution>{dpi}</scan:XResolution>
  <scan:YResolution>{dpi}</scan:YResolution>
</scan:ScanSettings>"""
    return xml.encode("utf-8")


def scan_from_escl(
    ip: str,
    source: str = "Platen",
    color_mode: str = "Grayscale8",
    dpi: int = 200,
    adf_duplex: bool = False,
    timeout_seconds: float = 60.0,
) -> List[bytes]:
    """Aciona o scanner da Lexmark via eSCL (AirScan) e devolve 1 JPEG por página."""
    base_url = f"http://{ip.strip()}"
    payload = _build_scan_xml(
        source=source,
        color_mode=color_mode,
        dpi=dpi,
        adf_duplex=adf_duplex,
    )

    try:
        resp = requests.post(
            f"{base_url}/eSCL/ScanJobs",
            data=payload,
            headers={"Content-Type": "text/xml; charset=utf-8"},
            timeout=15,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"Sem comunicação com o scanner ({ip}): {exc}") from exc

    if resp.status_code == 409:
        if source == "Feeder":
            raise RuntimeError(
                "Nenhuma folha detectada no alimentador superior (ADF). Coloque o papel ou mude para 'No Vidro'."
            )
        raise RuntimeError("Scanner ocupado ou com tampa/ADF em erro. Verifique o documento.")
    if resp.status_code == 503:
        raise RuntimeError("Scanner temporariamente ocupado. Aguarde alguns segundos e tente de novo.")
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Scanner recusou iniciar ({resp.status_code}): {resp.text[:160]}")

    loc = resp.headers.get("Location", "").strip()
    if not loc:
        raise RuntimeError("Scanner não retornou o endereço do trabalho eSCL (Location vazio).")
    job_url = urljoin(f"{base_url}/", loc).rstrip("/")

    pages: List[bytes] = []
    deadline = time.monotonic() + timeout_seconds

    try:
        while time.monotonic() < deadline:
            doc_resp = requests.get(f"{job_url}/NextDocument", timeout=30)

            if doc_resp.status_code == 200 and doc_resp.content:
                pages.append(doc_resp.content)
                # No vidro só existe 1 folha por acionamento
                if source != "Feeder":
                    break
                continue

            if doc_resp.status_code == 503:
                # Scanner ainda puxando/processando a folha
                time.sleep(0.8)
                continue

            if doc_resp.status_code == 404:
                # Fim das folhas no ADF
                break

            raise RuntimeError(f"Erro ao receber página do scanner ({doc_resp.status_code}).")
    finally:
        try:
            requests.delete(job_url, timeout=5)
        except Exception:
            pass

    if not pages:
        if source == "Feeder":
            raise RuntimeError(
                "Nenhuma folha foi puxada pelo alimentador (ADF). Verifique se o papel está bem encaixado."
            )
        raise RuntimeError("Nenhuma imagem foi retornada pelo scanner.")

    return pages


def images_to_pdf_append(
    jpeg_pages: List[bytes],
    dst_pdf: Path,
    existing_pdf: Optional[Path] = None,
    enhance_bw: bool = False,
    dpi: float = 200.0,
) -> int:
    """Converte as imagens escaneadas para PDF A4 e anexa a um PDF existente (se houver)."""
    new_buf = io.BytesIO()
    pil_pages: List[Image.Image] = []

    for raw in jpeg_pages:
        img = Image.open(io.BytesIO(raw))
        if enhance_bw:
            img = ImageOps.grayscale(img)
            img = ImageOps.autocontrast(img, cutoff=1)
        elif img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        pil_pages.append(img)

    first, rest = pil_pages[0], pil_pages[1:]
    first.save(new_buf, format="PDF", resolution=dpi, save_all=True, append_images=rest)
    new_buf.seek(0)

    if existing_pdf and existing_pdf.exists():
        writer = PdfWriter()
        for page in PdfReader(str(existing_pdf)).pages:
            writer.add_page(page)
        for page in PdfReader(new_buf).pages:
            writer.add_page(page)
        with open(dst_pdf, "wb") as f:
            writer.write(f)
        return len(writer.pages)

    dst_pdf.write_bytes(new_buf.getvalue())
    return len(pil_pages)