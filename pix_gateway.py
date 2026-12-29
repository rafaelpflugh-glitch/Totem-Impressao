import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

import requests

from config import MP_MIN_EXPIRATION_MINUTES

BASE_DIR = Path(__file__).parent
_INTER_TOKEN_CACHE: Dict[Tuple[str, str], Tuple[str, float]] = {}


@dataclass
class PixCharge:
    txid: str
    copia_e_cola: str
    mode: str


@dataclass
class PixStatus:
    state: str            # pending | approved | rejected | cancelled
    e2e_id: str = ""


@dataclass
class PixRefund:
    success: bool
    message: str


class PixGateway:
    def create_charge(
        self,
        job_id: str,
        amount: float,
        description: str,
        webhook_url: Optional[str] = None,
        expire_minutes: int = 10,
    ) -> PixCharge:
        raise NotImplementedError

    def check_status(self, txid: str) -> PixStatus:
        raise NotImplementedError

    def refund(self, txid: str, e2e_id: str, amount: float, reason: str) -> PixRefund:
        raise NotImplementedError


class MockPixGateway(PixGateway):
    """Gateway simulado 100% gratuito para bancada."""

    def create_charge(
        self,
        job_id: str,
        amount: float,
        description: str,
        webhook_url: Optional[str] = None,
        expire_minutes: int = 10,
    ) -> PixCharge:
        txid = f"MOCK{job_id.upper()}{uuid.uuid4().hex[:10].upper()}"
        amount_str = f"{amount:.2f}"
        copia_e_cola = (
            f"00020126580014BR.GOV.BCB.PIX0136MOCK-TOTEM-PRINT-TESTE"
            f"52040000530398654{len(amount_str):02d}{amount_str}"
            f"5802BR5911TOTEM PRINT6012PORTO ALEGRE62070503***6304MOCK"
        )
        return PixCharge(txid=txid, copia_e_cola=copia_e_cola, mode="MOCK")

    def check_status(self, txid: str) -> PixStatus:
        return PixStatus(state="pending")

    def refund(self, txid: str, e2e_id: str, amount: float, reason: str) -> PixRefund:
        return PixRefund(
            success=True,
            message=f"[MOCK] Estorno simulado de R$ {amount:.2f} para {txid} ({reason}).",
        )


class MercadoPagoPixGateway(PixGateway):
    """API oficial Pix do Mercado Pago (PF ou PJ, ~0,99%, estorno automático)."""

    BASE = "https://api.mercadopago.com/v1"

    def __init__(self, access_token: str, payer_email: str = "cliente@totemprint.local"):
        self.access_token = access_token.strip()
        self.payer_email = payer_email.strip() or "cliente@totemprint.local"
        if not self.access_token:
            raise RuntimeError("Access Token do Mercado Pago não configurado no /admin.")

    def _headers(self, idempotency_key: Optional[str] = None) -> Dict[str, str]:
        h = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            h["X-Idempotency-Key"] = idempotency_key
        return h

    def create_charge(
        self,
        job_id: str,
        amount: float,
        description: str,
        webhook_url: Optional[str] = None,
        expire_minutes: int = 10,
    ) -> PixCharge:
        payload: Dict[str, object] = {
            "transaction_amount": round(float(amount), 2),
            "description": description[:200],
            "payment_method_id": "pix",
            "external_reference": job_id,
            "payer": {"email": self.payer_email},
            # Sem este campo o Pix valeria 24 h. O MP não aceita menos de 30 min;
            # o que for pago depois da expiração do pedido é estornado pela conciliação.
            "date_of_expiration": (
                datetime.now(timezone.utc)
                + timedelta(minutes=max(MP_MIN_EXPIRATION_MINUTES + 1, int(expire_minutes)))
            ).isoformat(timespec="milliseconds"),
        }
        if webhook_url and webhook_url.startswith("https://"):
            payload["notification_url"] = webhook_url

        resp = requests.post(
            f"{self.BASE}/payments",
            json=payload,
            headers=self._headers(idempotency_key=f"totem-pay-{job_id}"),
            timeout=15,
        )
        data = resp.json()
        if resp.status_code not in (200, 201):
            err_msg = data.get("message") or str(data)
            raise RuntimeError(f"Mercado Pago recusou criar Pix ({resp.status_code}): {err_msg}")

        txid = str(data["id"])
        tx_data = data.get("point_of_interaction", {}).get("transaction_data", {})
        copia_e_cola = tx_data.get("qr_code", "")
        if not copia_e_cola:
            raise RuntimeError("Mercado Pago não retornou o código Pix Copia e Cola.")

        return PixCharge(txid=txid, copia_e_cola=copia_e_cola, mode="MERCADO_PAGO")

    def check_status(self, txid: str) -> PixStatus:
        resp = requests.get(
            f"{self.BASE}/payments/{txid}",
            headers=self._headers(),
            timeout=10,
        )
        if resp.status_code != 200:
            return PixStatus(state="pending")
        data = resp.json()
        status = str(data.get("status", "pending")).lower()
        return PixStatus(state=status, e2e_id=str(data.get("id", "")))

    def refund(self, txid: str, e2e_id: str, amount: float, reason: str) -> PixRefund:
        cents = round(float(amount) * 100)
        key = f"totem-refund-{txid}-{cents}"
        try:
            # O que já foi devolvido? Evita estorno em dobro e permite chave nova numa nova tentativa
            # (a mesma chave repetiria para sempre a recusa anterior, ex.: saldo insuficiente).
            prev = requests.get(f"{self.BASE}/payments/{txid}/refunds", headers=self._headers(), timeout=10)
            if prev.status_code == 200 and isinstance(prev.json(), list):
                valid = [
                    r for r in prev.json()
                    if str(r.get("status") or "").lower() not in ("rejected", "cancelled")
                ]
                if round(sum(float(r.get("amount") or 0) for r in valid) * 100) >= cents:
                    return PixRefund(success=True, message=f"Estorno de R$ {amount:.2f} já constava no Mercado Pago.")
                key += f"-{int(time.time() // 60)}"
            resp = requests.post(
                f"{self.BASE}/payments/{txid}/refunds",
                # Sem "amount" o Mercado Pago devolve o pagamento INTEIRO
                json={"amount": round(float(amount), 2)},
                headers=self._headers(idempotency_key=key),
                timeout=15,
            )
            if resp.status_code in (200, 201):
                status = str(resp.json().get("status") or "approved").lower()
                if status in ("rejected", "cancelled"):
                    return PixRefund(
                        success=False, message=f"Mercado Pago não efetivou o estorno ({status})."
                    )
                return PixRefund(
                    success=True,
                    message=f"Estorno automático de R$ {amount:.2f} concluído no Mercado Pago (ID {txid}).",
                )
            return PixRefund(
                success=False,
                message=f"Mercado Pago recusou estorno ({resp.status_code}): {resp.text[:160]}",
            )
        except Exception as exc:
            return PixRefund(success=False, message=f"Erro de rede no estorno MP: {exc}")


class InterPJPixGateway(PixGateway):
    """API Pix v2 oficial Banco Inter PJ (mTLS + OAuth2, taxa 0%, devolução automática via e2eId)."""

    BASE = "https://cdpj.partners.bancointer.com.br"

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        pix_key: str,
        cert_path: str,
        key_path: str,
    ):
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.pix_key = pix_key.strip()
        self.cert_file = self._resolve(cert_path)
        self.key_file = self._resolve(key_path)

        if not (self.client_id and self.client_secret and self.pix_key):
            raise RuntimeError("Preencha Client ID, Client Secret e Chave Pix do Inter PJ no /admin.")
        if not self.cert_file.is_file() or not self.key_file.is_file():
            raise RuntimeError(
                f"Certificados mTLS do Inter não encontrados ({self.cert_file.name} / {self.key_file.name})."
            )

    @staticmethod
    def _resolve(path_str: str) -> Path:
        p = Path(path_str.strip())
        return p if p.is_absolute() else (BASE_DIR / p)

    @property
    def _cert(self) -> Tuple[str, str]:
        return (str(self.cert_file), str(self.key_file))

    def _get_token(self) -> str:
        cache_key = (self.client_id, str(self.cert_file))
        cached = _INTER_TOKEN_CACHE.get(cache_key)
        now = time.monotonic()
        if cached and now < cached[1]:
            return cached[0]

        resp = requests.post(
            f"{self.BASE}/oauth/v2/token",
            data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "grant_type": "client_credentials",
                "scope": "cob.write cob.read pix.read pix.write",
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            cert=self._cert,
            timeout=15,
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"Erro OAuth Inter PJ ({resp.status_code}): {resp.text[:180]}")

        data = resp.json()
        token = data["access_token"]
        expires_in = int(data.get("expires_in", 3600))
        _INTER_TOKEN_CACHE[cache_key] = (token, now + max(60, expires_in - 120))
        return token

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self._get_token()}",
            "Content-Type": "application/json",
        }

    def create_charge(
        self,
        job_id: str,
        amount: float,
        description: str,
        webhook_url: Optional[str] = None,
        expire_minutes: int = 10,
    ) -> PixCharge:
        # Padrão Bacen exige txid alfanumérico entre 26 e 35 caracteres
        clean_id = "".join(c for c in job_id.upper() if c.isalnum())
        txid = f"TOTEM{clean_id}{uuid.uuid4().hex.upper()}"[:32]

        payload = {
            "calendario": {"expiracao": max(60, int(expire_minutes) * 60)},
            "valor": {"original": f"{round(float(amount), 2):.2f}"},
            "chave": self.pix_key,
            "solicitacaoPagador": description[:120],
        }
        resp = requests.put(
            f"{self.BASE}/pix/v2/cob/{txid}",
            json=payload,
            headers=self._headers(),
            cert=self._cert,
            timeout=15,
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"Inter PJ recusou criar cobrança ({resp.status_code}): {resp.text[:180]}")

        data = resp.json()
        copia_e_cola = data.get("pixCopiaECola", "")
        if not copia_e_cola:
            raise RuntimeError("Inter PJ não retornou pixCopiaECola.")

        return PixCharge(txid=txid, copia_e_cola=copia_e_cola, mode="INTER_PJ")

    def check_status(self, txid: str) -> PixStatus:
        resp = requests.get(
            f"{self.BASE}/pix/v2/cob/{txid}",
            headers=self._headers(),
            cert=self._cert,
            timeout=12,
        )
        if resp.status_code != 200:
            return PixStatus(state="pending")
        data = resp.json()
        status = str(data.get("status", "")).upper()
        if status == "CONCLUIDA":
            pix_list = data.get("pix") or []
            e2e_id = str(pix_list[0].get("endToEndId", "")) if pix_list else ""
            return PixStatus(state="approved", e2e_id=e2e_id)
        if status in ("REMOVIDA_PELO_USUARIO_RECEBEDOR", "REMOVIDA_PELO_PSP"):
            return PixStatus(state="cancelled")
        return PixStatus(state="pending")

    def refund(self, txid: str, e2e_id: str, amount: float, reason: str) -> PixRefund:
        try:
            # Se o e2eId não veio gravado ainda, recupera direto da cobrança antes de estornar
            target_e2e = (e2e_id or "").strip()
            if not target_e2e:
                st = self.check_status(txid)
                target_e2e = st.e2e_id
            if not target_e2e:
                return PixRefund(
                    success=False,
                    message="e2eId do pagamento não encontrado para devolução no Inter PJ.",
                )

            # Um ID recusado (NAO_REALIZADO) não pode ser reutilizado: parte para o próximo
            for prefix in ("DEV", "DV2", "DV3", "DV4", "DV5", "DV6"):
                dev_url = f"{self.BASE}/pix/v2/pix/{target_e2e}/devolucao/{prefix}{txid}"[:400]
                args = {"headers": self._headers(), "cert": self._cert}
                prev = requests.get(dev_url, timeout=12, **args)
                if prev.status_code == 200:
                    if str(prev.json().get("status") or "").upper() == "NAO_REALIZADO":
                        continue
                    resp = prev  # tentativa anterior funcionou e só a resposta tinha se perdido
                else:
                    resp = requests.put(
                        dev_url, json={"valor": f"{round(float(amount), 2):.2f}"}, timeout=15, **args
                    )
                break
            else:
                return PixRefund(success=False, message="Inter PJ recusou a devolução repetidas vezes.")
            if resp.status_code in (200, 201):
                if str(resp.json().get("status") or "").upper() == "NAO_REALIZADO":
                    return PixRefund(
                        success=False, message="Inter PJ não realizou a devolução (NAO_REALIZADO)."
                    )
                return PixRefund(
                    success=True,
                    message=f"Devolução Pix Inter PJ de R$ {amount:.2f} enviada (e2eId {target_e2e[:16]}...).",
                )
            return PixRefund(
                success=False,
                message=f"Inter PJ recusou devolução ({resp.status_code}): {resp.text[:160]}",
            )
        except Exception as exc:
            return PixRefund(success=False, message=f"Erro de rede na devolução Inter PJ: {exc}")


def refund_with_retry(
    gateway: PixGateway,
    txid: str,
    e2e_id: str,
    amount: float,
    reason: str,
    attempts: int = 3,
    delay: float = 3.0,
) -> PixRefund:
    """Tenta o estorno até 3 vezes caso a internet da loja oscile no instante da falha."""
    last = PixRefund(success=False, message="Estorno não executado.")
    for i in range(attempts):
        last = gateway.refund(txid=txid, e2e_id=e2e_id, amount=amount, reason=reason)
        if last.success:
            return last
        if i < attempts - 1:
            time.sleep(delay)
    return last


def settings_for_job(settings: Dict[str, str], job: Dict[str, object]) -> Dict[str, str]:
    """Consulta e estorno usam o gateway que criou a cobrança, mesmo que o painel tenha mudado."""
    mode = str(job.get("pix_mode") or "").upper()
    if not mode and str(job.get("pix_txid") or "").startswith("MOCK"):
        mode = "MOCK"
    return {**settings, "pix_mode": mode} if mode else settings


def get_pix_gateway(settings: Dict[str, str]) -> PixGateway:
    mode = (settings.get("pix_mode") or "MOCK").upper()
    if mode == "MERCADO_PAGO":
        return MercadoPagoPixGateway(
            access_token=settings.get("mp_access_token", ""),
            payer_email=settings.get("mp_payer_email", "cliente@totemprint.local"),
        )
    if mode == "INTER_PJ":
        return InterPJPixGateway(
            client_id=settings.get("inter_client_id", ""),
            client_secret=settings.get("inter_client_secret", ""),
            pix_key=settings.get("inter_pix_key", ""),
            cert_path=settings.get("inter_cert_path", "certs/inter.crt"),
            key_path=settings.get("inter_key_path", "certs/inter.key"),
        )
    return MockPixGateway()
