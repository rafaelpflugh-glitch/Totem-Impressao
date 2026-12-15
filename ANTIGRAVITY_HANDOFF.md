# Handoff para Antigravity — Totem Print (Status & Backlog)

> **Contexto rápido:** MVP de autoatendimento (impressão, xerox e scanner via Pix) em validação na bancada **Windows + SQLite** com uma **Lexmark MX611dhe** (`192.168.14.134`).
> **Documentação de arquitetura completa:** consultar `TOTEM_PRINT_SPEC.md`.

---

## Regras Obrigatórias para o Agente (Não Quebrar)

1. **Manter Windows + SQLite funcionando agora:** não migrar para Docker/PostgreSQL na branch `main` antes de fechar as Fases 1, 2 e 3 (quando iniciar a Fase 4, criar branch separada, ex.: `feat/docker-postgres-vpn`).
2. **Motor de impressão validado em hardware real:** a MX611dhe imprime código bruto (`%PDF-1.4`) se receber PDF do Pillow direto e fica pontilhada com `pxlmono` (1-bit). **Manter `Ghostscript` com `-sDEVICE=ps2write` em 600 DPI (`/DeviceGray`) + PJL `ENTER LANGUAGE=POSTSCRIPT` via TCP 9100.**
3. **Auditoria SNMP tolerante:** manter tolerância a falhas pontuais de pacotes UDP (4 ciclos offline seguidos e 2 ciclos de erro físico) e **não** incluir `inputTrayEmpty` como erro bloqueante (gera falso positivo quando a bandeja manual está vazia).
4. **Encoding & Segurança:** salvar todos os `.py` em **UTF-8 sem BOM**; nunca versionar `totem.db`, `venv/`, `.env`, `certs/` ou `*.ucf`.

---

## Estado Atual do Repositório (Snapshot)

- **Concluído e validado:**
  - Repositório publicado em `https://github.com/rafaelpflugh-glitch/Totem-Impressao` com `.gitignore` ativo.
  - Ghostscript `10.08.1` (`gswin64c.exe`) instalado na bancada Windows.
  - `printer_io.py` migrado para `ps2write` 600 DPI + SNMP tolerante (página de teste com degradê validada na MX611dhe).
  - Scanner eSCL confirmado nativamente na MX611dhe (`/eSCL/ScannerCapabilities`).
  - Visor da MX611dhe limpo (itens da tela inicial e apps desativados).
- **Aplicado parcialmente / pendente de revisão e teste:**
  - `pdf_tools.py` (conferir se já está salvo em 300 DPI / `2480x3508` / `quality=95`).
  - `printer_io.py` (ainda faltam as flags anti-downsampling no GS e comandos PJL de qualidade máxima).
  - `ui.py` (patch do Pix Copia e Cola ainda não aplicado por erro de encoding no PowerShell; botão do `/visor` no `/admin` pendente).
  - `scanner_io.py` (resolução eSCL ainda não auditada para garantir 300 DPI).

---

## Backlog Estruturado

### Fase 1 — Ajustes de Código Pendentes (Bancada Windows)

- [ ] **`printer_io.py` — Qualidade máxima (1200 IQ):**
  - Adicionar ao comando do Ghostscript: `-dDownsampleColorImages=false`, `-dDownsampleGrayImages=false`, `-dDownsampleMonoImages=false`, `-dJPEGQ=95`.
  - Adicionar ao cabeçalho PJL: `@PJL SET ECONOMODE=OFF`, `@PJL SET RESOLUTION=600`, `@PJL SET LIMAGEENHANCE=ON`.
- [ ] **`pdf_tools.py` — Imagens e RG/CNH em 300 DPI:**
  - Garantir `A4_DPI = 300.0`, `A4_W = 2480`, `A4_H = 3508`, `quality=95` e contraste suave em `image_to_a4_pdf` e `id_front_back_to_a4_pdf`.
- [ ] **`scanner_io.py` — Captura eSCL em 300 DPI:**
  - Verificar XML de envio para `/eSCL/ScanJobs` (vidro e ADF) e garantir `XResolution=300` e `YResolution=300` tanto para Xerox quanto para Digitalização em PDF.
- [ ] **`ui.py` — UX de pagamento no celular (`#stepPix`):**
  - Colocar **Copiar código Pix (Copia e Cola)** como ação principal com passo a passo curto (Copiar → app do banco → Pix Copia e Cola).
  - Recolher o QR Code dentro de um `<details>` opcional (*"Outra pessoa vai pagar? Mostrar QR Code"*), preservando os IDs `#pixQrSvg`, `#pixCode`, `#btnCopyPix` e `#btnMockPay`.
- [ ] **`ui.py` — Atalho para `/visor` no `/admin`:**
  - Inserir botão `<a class="btn sec" href="/visor">Editar Visor</a>` no card **Acesso do Cliente (QR Code)**.

### Fase 2 — Bateria de Testes Físicos na MX611dhe (Modo `MOCK`)

- [ ] **Foto + RG/CNH:** confirmar ausência de pontilhado (300 DPI + PostScript 600 DPI + 1200 IQ) e fechamento `COMPLETED` sem estorno falso.
- [ ] **PDF Frente e Verso (Duplex):** conferir se o incremento do contador SNMP bate com a configuração `duplex_counter_mode` (`per_face` vs `per_sheet`) na MX611dhe.
- [ ] **Xerox e Digitalização (eSCL):** testar vidro e ADF; confirmar qualidade do Xerox e garantir que a Digitalização entrega PDF colorido no celular sem alterar o contador físico.
- [ ] **Bloqueio e Estorno Físico:** puxar bandeja de papel (confirmar bloqueio no cliente e `/parceiro`) e abrir porta frontal no meio da impressão (confirmar transição automática para `REFUNDED`).
- [ ] **Hardening Físico da MX611dhe (EWS):**
  - Configurar bloqueio real do painel touchscreen e teclas físicas em *Configurações → Segurança*.
  - Desativar WSD em *Rede/Portas* caso o ícone *Digitalizar para o computador* reapareça.
  - Gerar imagem final no `/visor` na proporção exata do miolo da MX611 (margens topo/base = `0`, sem faixas brancas laterais) e subir no EWS.

### Fase 3 — Validação Financeira Real (Pré-Piloto)

- [ ] Trocar gateway `MOCK` para **Mercado Pago** (ou **Inter PJ** com mTLS `.crt`/`.key`) no `/admin`.
- [ ] **Teste real 1 (R$ 0,10):** pagar via Pix Copia e Cola no app do banco e validar confirmação automática + impressão.
- [ ] **Teste real 2 (R$ 0,10 + falha):** pagar e abrir a porta frontal durante a impressão para validar devolução real na conta bancária.
- [ ] Alterar PINs padrão (`/admin` e `/parceiro`) e conferir exportação CSV + resumo de repasse para WhatsApp.

### Fase 4 — Arquitetura de Produção e Escala (Linux / Docker / VPN)

- [ ] **Migração de banco:** sair do SQLite para **PostgreSQL** com suporte multi-máquinas (`machine_id`, frota centralizada) e backup automatizado (`pg_dump`).
- [ ] **Stack Docker centralizado (`docker-compose.yml`):**
  - `app`: FastAPI + Ghostscript Linux.
  - `db`: PostgreSQL com volume persistente.
  - `vpn`: WireGuard (`wg-easy`) centralizando os túneis das lojas.
  - `proxy`: Caddy com domínio fixo e HTTPS automático (elimina `trycloudflare.com`, atraso de DNS e troca de QR Code no visor).
- [ ] **Conectividade em campo (sem Raspberry Pi):** pré-configurar roteador compacto com cliente WireGuard nativo (Cudy WR1300/WR3000, MikroTik ou GL.iNet) com túnel de saída atravessando CGNAT + NAT para o IP fixo da impressora.
- [ ] **Operação no ponto piloto:** adesivo guia na tampa para posicionamento de folha/RG no vidro e ADF + revisão de suprimentos (toner/unidade de imagem).