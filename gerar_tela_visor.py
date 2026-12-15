import os
from pathlib import Path

import qrcode
import requests
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).parent
API_URL = "http://127.0.0.1:8080/api/admin/dashboard"


def load_font(size: int, bold: bool = False):
    candidates = (
        ["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"]
        if bold
        else ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"]
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            pass
    return ImageFont.load_default()


def main() -> None:
    pin = input("PIN do /admin [Enter para 1234]: ").strip() or "1234"
    resp = requests.get(API_URL, headers={"X-Admin-Pin": pin}, timeout=10)
    if resp.status_code == 401:
        print("PIN incorreto. Rode novamente com o PIN configurado no /admin.")
        return
    resp.raise_for_status()
    data = resp.json()

    client_url = data["client_url"]
    machine_name = data.get("machine_name") or "Totem Print"

    # Canvas 800x480 (visor 7" Lexmark MX611) com margem superior para a barra da impressora
    w, h = 800, 480
    img = Image.new("RGB", (w, h), (11, 16, 27))
    draw = ImageDraw.Draw(img)

    # Faixa discreta de destaque no topo e rodape
    draw.rectangle([0, 0, w, 6], fill=(16, 185, 129))
    draw.rectangle([0, h - 6, w, h], fill=(37, 99, 235))

    # Lado esquerdo: mensagem direta (comeca em y=88 para nao bater na barra superior da Lexmark)
    f_badge = load_font(16, bold=True)
    f_h1 = load_font(42, bold=True)
    f_h2 = load_font(46, bold=True)
    f_sub = load_font(34, bold=True)
    f_item = load_font(20, bold=False)
    f_hint = load_font(19, bold=True)

    draw.rounded_rectangle([36, 86, 294, 120], radius=16, fill=(16, 185, 129))
    draw.text((54, 93), "AUTOATENDIMENTO PIX", fill=(9, 11, 16), font=f_badge)

    draw.text((36, 136), "Escaneie o", fill=(243, 246, 252), font=f_h1)
    draw.text((36, 184), "QR Code", fill=(52, 211, 153), font=f_h2)
    draw.text((36, 238), "para imprimir", fill=(243, 246, 252), font=f_sub)

    bullets = [
        "- PDF, Fotos e RG/CNH",
        "- Xerox e Scanner p/ PDF",
        "- Sem cadastro e na hora",
    ]
    y = 304
    for b in bullets:
        draw.text((38, y), b, fill=(203, 213, 225), font=f_item)
        y += 32

    draw.text((38, 422), machine_name[:28], fill=(143, 155, 179), font=f_item)

    # Lado direito: cartao branco de alto contraste com QR Code grande
    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        border=2,
        box_size=10,
    )
    qr.add_data(client_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    qr_img = qr_img.resize((284, 284), Image.Resampling.NEAREST)

    draw.rounded_rectangle([454, 86, 766, 398], radius=18, fill=(255, 255, 255))
    img.paste(qr_img, (468, 100))
    draw.text((488, 412), "Aponte a camera do celular", fill=(96, 165, 250), font=f_hint)

    out_jpg = BASE_DIR / "tela_mx611.jpg"
    out_png = BASE_DIR / "tela_mx611.png"
    img.save(out_jpg, "JPEG", quality=95)
    img.save(out_png, "PNG")

    print(f"URL gravada no QR: {client_url}")
    print(f"Arquivos gerados:\n  {out_jpg}\n  {out_png}")
    try:
        os.startfile(str(out_jpg))
    except OSError:
        pass


if __name__ == "__main__":
    main()