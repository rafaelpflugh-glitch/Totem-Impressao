# Relatório de Bancada — Handoff para o Antigravity

> **Data:** 15/12/2026  
> **Ambiente atual:** Bancada Windows + SQLite + Lexmark MX611dhe (`192.168.14.134`)  
> **Acesso remoto de bancada:** Tailscale Funnel (`https://<host>.ts.net`, fixo e gratuito)  
> **Instrução de economia de créditos:** NÃO leia o repositório inteiro. Use este relatório como contexto inicial e execute **1 prompt por sessão limpa** seguindo exatamente o roteiro em `PROMPTS_ANTIGRAVITY.md`.

---

## 1. O que já foi validado e corrigido na bancada (NÃO quebrar)

* **Motor de Impressão (`printer_io.py`):**
  * Validado Ghostscript `ps2write` em 600 DPI `/DeviceGray` via TCP 9100 com `-dFIXEDMEDIA -dPDFFitPage` e flags anti-downsampling (`-dDownsampleColorImages=false`, `-dDownsampleGrayImages=false`, `-dDownsampleMonoImages=false`, `-dJPEGQ=95`).
  * PJL atualizado com `@PJL SET ECONOMODE=OFF`, `@PJL SET RESOLUTION=600` e `@PJL SET LIMAGEENHANCE=ON` (1200 IQ).
  * **Resultado físico:** fotos recentes tiradas no celular imprimiram em folha A4 inteira com qualidade excelente.
* **Conversão de Imagens (`pdf_tools.py`):**
  * Corrigido bug em que `gray.thumbnail()` não ampliava fotos menores que o canvas A4 300 DPI (`2480x3508`), fazendo-as sair em tamanho ~3×4 cm.
  * Substituído por `ImageOps.contain(..., Image.Resampling.LANCZOS)` tanto em `image_to_a4_pdf` quanto em `id_front_back_to_a4_pdf`, com conversão segura para RGB.
* **Conectividade de Bancada (`tunnel_manager.py` / `/admin`):**
  * Quick Tunnels (`trycloudflare.com`) apresentaram falhas recorrentes de publicação DNS (`NXDOMAIN`).
  * Adotado **Tailscale Funnel** configurado via campo **URL Pública Manual** no `/admin` (`public_base_url`). O `app.py` já ignora automaticamente o `QuickTunnelManager` quando `public_base_url` está preenchido.
* **Arquitetura já confirmada no código:**
  * `ui.py`: tarifas no topo (`priceHint`) já são 100% dinâmicas lidas do `/admin`.
  * `app.py`: `_execute_print_job` já roda em `threading.Thread(..., daemon=True)` com `print_lock` e `scan_lock`.

---

## 2. Problemas observados em teste e pendências prioritárias

1. **Travamento percebido na tela de pagamento (`ui.py` / `app.py`):**
   * Em um dos testes, a interface demorou/travou na etapa de pagamento.
   * **Ação esperada:** garantir feedback visual imediato ao confirmar pagamento (*"Pagamento aprovado — preparando impressão..."*), polling resiliente (`try/catch`, intervalo ~1,5 s) e confirmar que `GET /api/jobs/{id}` nunca faz chamada SNMP bloqueante.
2. **UX Mobile e `/admin` (`ui.py` + `snmp_monitor.py`):**
   * Colocar Pix Copia e Cola em destaque com fallback de cópia (`textarea + execCommand`) e QR Code recolhido em `<details>`.
   * Salvar `job_id` no `localStorage` (e `?job=` na URL) para o cliente não perder o pedido quando o celular recarrega a aba ao voltar do app do banco.
   * Adicionar atalho `/visor` no `/admin` e corrigir o mojibake `"Kit manutenÃ§Ã£o"` no card SNMP.
3. **Scanner eSCL (`scanner_io.py`):**
   * Garantir 300 DPI no XML eSCL, `DELETE` explícito do job dentro de `finally` (evita sessão presa `409/503`) e mensagem clara para ADF vazio.
4. **Blindagem Anti-Fraude e Testes (`printer_io.py`, `app.py`, `tests/`):**
   * Checar `delta >= expected_total` antes de qualquer erro SNMP; espera de recuperação (`AWAITING_RECOVERY`, até 60 s) em `doorOpen`/`inputTrayMissing`; nunca estornar automaticamente em `offline` (marcar `PENDING_AUDIT`); estorno estritamente proporcional; idempotência atômica no webhook Pix (`rowcount == 1`); estorno imediato se Pix chegar após expiração; *startup recovery* de jobs presos.
   * Criar suíte `pytest` com mocks cobrindo todos os cenários acima.
5. **Robustez de Arquivos e Segurança Física (`pdf_tools.py`, `alerts.py`):**
   * Fotos muito antigas/baixa resolução (< 900 px) ficam pixeladas ao preencher A4 — adicionar aviso amigável antes do Pix quando a imagem tiver baixa resolução.
   * Tratar CMYK/RGBA/WebP/16-bit e recusar PDFs protegidos ou > 50 páginas antes de cobrar.
   * Avaliar/implementar trava anti-abuso remoto no scanner/eSCL (Pix de entrada ou token rotativo em `/visor`).
   * Adicionar módulo `alerts.py` (Telegram) para `PENDING_AUDIT`, `REFUND_ERROR`, toner < 15% e offline > 3 min.

---

## 3. Testes físicos pendentes na MX611dhe (fazer na bancada)

* [ ] Testar 1 PDF de 3 páginas em **Frente e Verso (Duplex)** e anotar se o contador SNMP sobe `+3` (`per_face`) ou `+2` (`per_sheet`).
* [ ] Testar 1 **boleto bancário real** para validar leitura do código de barras via `ps2write` 600 DPI + 1200 IQ.
* [ ] Testar **Xerox e Digitalização** pelo vidro e pelo ADF.

---

## 4. Ordem de execução recomendada para o Antigravity

Siga os 5 prompts prontos em **`PROMPTS_ANTIGRAVITY.md`** (1 por sessão):
1. **Prompt 1 (`main`):** UX Mobile (`localStorage` + Pix Copia e Cola + resposta rápida no pagamento) + fix mojibake + `scanner_io.py` 300 DPI.
2. **Prompt 2 (`main`):** Blindagem anti-fraude completa + idempotência + `tests/test_antifraud.py` (`pytest`).
3. **Prompt 3 (`main`):** Robustez `pdf_tools.py` (aviso baixa resolução, CMYK/WebP) + `alerts.py` (Telegram) + `tests/test_pdf_tools.py`.
4. **Prompt 4 (`feat/prod-postgres-docker`):** Migração `db.py` para PostgreSQL multi-máquinas com fallback SQLite + `pg_advisory_lock`.
5. **Prompt 5 (`feat/prod-postgres-docker`):** `/health`, ajustes Docker/WireGuard e `DEPLOY_LINUX.md` (produção com VPS + Cloudflare Named Tunnel + domínio próprio).