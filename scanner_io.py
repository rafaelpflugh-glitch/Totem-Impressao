import io
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

import requests
from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter

from config import MAX_PDF_PAGES
from logger import get_logger

logger = get_logger(__name__)

# A4 em 1/300 de polegada (padrão eSCL: 210mm x 297mm)
A4_ESCL_W = 2480
A4_ESCL_H = 3508

ADF_ALERT_MESSAGES = {
    "ScannerAdfJam": (
        "Papel atolado no alimentador superior (ADF). "
        "Retire a folha com cuidado ou avise o suporte."
    ),
    "ScannerAdfCoverOpen": (
        "Tampa do alimentador superior (ADF) aberta. "
        "Feche bem a tampa e tente novamente."
    ),
    "ScannerAdfMispick": (
        "O alimentador não conseguiu puxar a folha. "
        "Alinhe o papel (sem grampos) e tente novamente."
    ),
}


class ScanError(RuntimeError):
    """Erro estruturado do fluxo eSCL com código HTTP e flag de alerta operacional."""

    def __init__(
        self,
        message: str,
        status_code: int = 502,
        code: str = "SCAN_ERROR",
        alert_admin: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.alert_admin = alert_admin


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def parse_scanner_status_xml(xml_bytes: bytes) -> Tuple[str, str]:
    """Extrai (State, AdfState) do XML de /eSCL/ScannerStatus ignorando namespaces."""
    state = ""
    adf_state = ""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return state, adf_state

    for elem in root.iter():
        name = _local_tag(elem.tag)
        txt = (elem.text or "").strip()
        if name == "State" and not state and txt:
            state = txt
        elif name == "AdfState" and not adf_state and txt:
            adf_state = txt
    return state, adf_state


def check_escl_adf_status(ip: str, timeout: float = 8.0) -> Tuple[str, str]:
    """Pré-checagem do sensor ADF em /eSCL/ScannerStatus antes de girar o motor."""
    base_url = f"http://{ip.strip()}"
    try:
        resp = requests.get(f"{base_url}/eSCL/ScannerStatus", timeout=timeout)
    except requests.RequestException as exc:
        logger.error("Scanner %s sem comunicação: %s", ip, exc)
        raise ScanError(
            "Scanner sem comunicação no momento. Tente novamente em alguns minutos.",
            status_code=502,
            code="SCANNER_UNREACHABLE",
            alert_admin=False,
        ) from exc

    if resp.status_code != 200 or not resp.content:
        return "", ""

    state, adf_state = parse_scanner_status_xml(resp.content)

    if adf_state == "ScannerAdfEmpty":
        raise ScanError(
            "Coloque a folha no alimentador superior com o texto para cima até encostar no fundo e tente novamente.",
            status_code=409,
            code="ScannerAdfEmpty",
            alert_admin=False,
        )

    if adf_state in ADF_ALERT_MESSAGES:
        logger.warning("eSCL ADF alerta físico ip=%s state=%s", ip, adf_state)
        raise ScanError(
            ADF_ALERT_MESSAGES[adf_state],
            status_code=409,
            code=adf_state,
            alert_admin=True,
        )

    if state == "Processing":
        raise ScanError(
            "Scanner ocupado no momento. Aguarde alguns segundos e tente novamente.",
            status_code=503,
            code="SCANNER_BUSY",
            alert_admin=False,
        )

    return state, adf_state


def _build_scan_xml(
    source: str = "Feeder",
    color_mode: str = "Grayscale8",
    dpi: int = 300,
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
    source: str = "Feeder",
    color_mode: str = "Grayscale8",
    dpi: int = 300,
    adf_duplex: bool = False,
    timeout_seconds: float = 60.0,
) -> List[bytes]:
    """Aciona o scanner da multifuncional via eSCL (AirScan) e devolve 1 JPEG por página."""
    base_url = f"http://{ip.strip()}"
    norm_source = "Feeder" if source == "Feeder" else "Platen"

    # Pré-checagem do sensor físico do ADF antes de abrir sessão de scan
    if norm_source == "Feeder":
        check_escl_adf_status(ip)

    payload = _build_scan_xml(
        source=norm_source,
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
        logger.error("Scanner %s sem comunicação: %s", ip, exc)
        raise ScanError(
            "Scanner sem comunicação no momento. Tente novamente em alguns minutos.",
            status_code=502,
            code="SCANNER_UNREACHABLE",
        ) from exc

    if resp.status_code == 409:
        if norm_source == "Feeder":
            # Reconsulta o sensor para diferenciar ADF vazio de atolamento/tampa aberta
            check_escl_adf_status(ip)
            raise ScanError(
                "Coloque a folha no alimentador superior com o texto para cima até encostar no fundo e tente novamente.",
                status_code=409,
                code="ScannerAdfEmpty",
                alert_admin=False,
            )
        raise ScanError(
            "Scanner ocupado ou com tampa em erro. Verifique o documento.",
            status_code=409,
            code="SCANNER_CONFLICT",
        )
    if resp.status_code == 503:
        raise ScanError(
            "Scanner temporariamente ocupado. Aguarde alguns segundos e tente de novo.",
            status_code=503,
            code="SCANNER_BUSY",
        )
    if resp.status_code not in (200, 201):
        raise ScanError(
            f"O scanner recusou iniciar a leitura (código {resp.status_code}). Tente novamente.",
            status_code=502,
            code="SCAN_START_FAILED",
        )

    loc = resp.headers.get("Location", "").strip()
    if not loc:
        raise ScanError(
            "Scanner não retornou o endereço do trabalho eSCL (Location vazio).",
            status_code=502,
            code="MISSING_LOCATION",
        )
    # Só o caminho: pela VPN, o endereço que a impressora conhece (rede da loja) não existe no servidor
    job_url = base_url + urlsplit(urljoin(f"{base_url}/", loc)).path.rstrip("/")

    pages: List[bytes] = []
    deadline = time.monotonic() + timeout_seconds

    try:
        while time.monotonic() < deadline:
            try:
                doc_resp = requests.get(f"{job_url}/NextDocument", timeout=30)
            except requests.RequestException as exc:
                logger.error("Scanner %s caiu durante a leitura: %s", ip, exc)
                raise ScanError(
                    "O scanner perdeu a comunicação durante a leitura. Recoloque as folhas e tente novamente.",
                    status_code=502,
                    code="SCANNER_UNREACHABLE",
                ) from exc

            if doc_resp.status_code == 200 and doc_resp.content:
                pages.append(doc_resp.content)
                # No vidro só existe 1 folha por acionamento
                if norm_source != "Feeder":
                    break
                if len(pages) >= MAX_PDF_PAGES:
                    break
                # O prazo vale por folha: um lote grande não pode sair cortado pela metade
                deadline = time.monotonic() + timeout_seconds
                continue

            if doc_resp.status_code == 503:
                # Scanner puxando folha ou pausado por atolamento no meio do lote
                if norm_source == "Feeder":
                    try:
                        st_resp = requests.get(f"{base_url}/eSCL/ScannerStatus", timeout=5)
                        if st_resp.status_code == 200 and st_resp.content:
                            _, adf_st = parse_scanner_status_xml(st_resp.content)
                            if adf_st in ADF_ALERT_MESSAGES:
                                raise ScanError(
                                    ADF_ALERT_MESSAGES[adf_st],
                                    status_code=409,
                                    code=adf_st,
                                    alert_admin=True,
                                )
                    except ScanError:
                        raise
                    except requests.RequestException:
                        pass
                time.sleep(0.8)
                continue

            if doc_resp.status_code == 404:
                # Fim das folhas no ADF — confirma se não parou por atolamento no meio do lote
                if norm_source == "Feeder":
                    try:
                        st_resp = requests.get(f"{base_url}/eSCL/ScannerStatus", timeout=5)
                        if st_resp.status_code == 200 and st_resp.content:
                            _, adf_st = parse_scanner_status_xml(st_resp.content)
                            if adf_st in ADF_ALERT_MESSAGES:
                                raise ScanError(
                                    ADF_ALERT_MESSAGES[adf_st],
                                    status_code=409,
                                    code=adf_st,
                                    alert_admin=True,
                                )
                    except ScanError:
                        raise
                    except requests.RequestException:
                        pass
                break

            raise ScanError(
                f"Erro ao receber página do scanner ({doc_resp.status_code}).",
                status_code=502,
                code="NEXT_DOC_ERROR",
            )
    finally:
        try:
            requests.delete(job_url, timeout=5)
        except Exception:
            pass

    if not pages:
        if norm_source == "Feeder":
            raise ScanError(
                "Coloque a folha no alimentador superior com o texto para cima até encostar no fundo e tente novamente.",
                status_code=409,
                code="ScannerAdfEmpty",
                alert_admin=False,
            )
        raise ScanError("Nenhuma imagem foi retornada pelo scanner.", status_code=502)

    return pages


def images_to_pdf_append(
    jpeg_pages: List[bytes],
    dst_pdf: Path,
    existing_pdf: Optional[Path] = None,
    enhance_bw: bool = False,
    dpi: float = 300.0,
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
