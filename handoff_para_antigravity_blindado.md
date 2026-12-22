# Handoff para Antigravity — Totem Print (Status, Blindagem & Backlog)

> **Contexto rápido:** MVP de autoatendimento (impressão, xerox e scanner via Pix) em validação na bancada **Windows + SQLite** com uma **Lexmark MX611dhe** (`192.168.14.134`).
> **Documentação de arquitetura completa:** consultar `TOTEM_PRINT_SPEC.md`.

---

## Regras Obrigatórias para o Agente (Não Quebrar)

1. **Manter Windows + SQLite funcionando agora:** não migrar para Docker/PostgreSQL na branch `main` antes de fechar as Fases 1, 2 e 3 (quando iniciar a Fase 4, criar branch separada, ex.: `feat/docker-postgres-vpn`).
2. **Motor de impressão validado em hardware real:** a MX611dhe imprime código bruto (`%PDF-1.4`) se receber PDF do Pillow direto e fica pontilhada com `pxlmono` (1-bit). **Manter `Ghostscript` com `-sDEVICE=ps2write` em 600 DPI (`/DeviceGray`) + PJL `ENTER LANGUAGE=POSTSCRIPT` via TCP 9100.**
3. **Auditoria SNMP tolerante e anti-fraude:**
   - **Nunca** incluir `inputTrayEmpty` como erro bloqueante (gera falso positivo quando a bandeja manual está vazia).
   - **Sempre** checar `delta >= expected_total` **antes** de avaliar qualquer flag de erro (`doorOpen`, `inputTrayMissing`, etc.).
   - **Nunca** estornar automaticamente por `offline` após o envio TCP 9100 (evita golpe de puxar o cabo de rede/tomada enquanto a máquina imprime da RAM).
4. **Encoding & Segurança:** salvar todos os `.py` em **UTF-8 sem BOM**; nunca versionar `totem.db`, `venv/`, `.env`, `certs/` ou `*.ucf`.

---

## Estado Atual do Repositório (Snapshot)

- **Concluído e validado:**
  - Repositório publicado em `https://github.com/rafaelpflugh-glitch/Totem-Impressao` com `.gitignore` ativo.
  - Ghostscript `10.08.1` (`gswin64c.exe`) instalado na bancada Windows.
  - `printer_io.py` migrado para `ps2write` 600 DPI + SNMP tolerante (página de teste com degradê validada na MX611dhe).
  - Scanner eSCL confirmado nativamente na MX611dhe (`/eSCL/ScannerCapabilities`).
  - Visor da MX611dhe limpo (itens da tela inicial e apps desativados).
- **Pendente de aplicação/revisão:**
  - `printer_io.py`: adicionar flags anti-downsampling/1200 IQ e implementar blindagem anti-fraude (abaixo).
  - `pdf_tools.py`: confirmar salvamento em 300 DPI (`2480x3508`, `quality=95`).
  - `scanner_io.py`: auditar XML eSCL para garantir captura em 300 DPI.
  - `ui.py`: aplicar patch do Pix Copia e Cola em destaque + botão `/visor` no `/admin`.

---

## Backlog Estruturado

### Fase 1 — Ajustes de Código e Blindagem Anti-Fraude (Bancada Windows)

- [ ] **`printer_io.py` — Qualidade máxima (1200 IQ):**
  - Adicionar ao comando do Ghostscript: `-dDownsampleColorImages=false`, `-dDownsampleGrayImages=false`, `-dDownsampleMonoImages=false`, `-dJPEGQ=95`.
  - Adicionar ao cabeçalho PJL: `@PJL SET ECONOMODE=OFF`, `@PJL SET RESOLUTION=600`, `@PJL SET LIMAGEENHANCE=ON`.
- [ ] **`printer_io.py` + `app.py` — Blindagem Anti-Fraude ("À prova de espertinhos"):**
  - **Ordem de checagem:** verificar `delta >= expected_total` **antes** de verificar `doorOpen`, `inputTrayMissing` ou `offline`. Se a folha já saiu e o contador subiu, encerrar imediatamente como `SUCCESS`.
  - **Sem estorno imediato por `doorOpen` / `inputTrayMissing`:** se ocorrer no meio do job, entrar em estado `AWAITING_RECOVERY` por 60–90 s exibindo aviso na tela (*"Porta ou gaveta aberta — feche para concluir"*). Só auditar o contador depois que o usuário fechar ou estourar o tempo.
  - **Sem estorno automático por `offline` pós-envio:** se o SNMP cair depois que os bytes já foram enviados na porta `9100`, marcar o job como `PENDING_AUDIT` (sem devolver o Pix). Quando a máquina voltar online, o watchdog lê o `life_count` na NVRAM da Lexmark e audita a diferença real.
  - **Estorno estritamente proporcional:** calcular `nao_impressas = max(0, expected_total - actual_delta)`. Devolver apenas o valor correspondente às páginas que comprovadamente não saíram (zero se `actual_delta >= expected_total`).
  - **Fila travada por máquina (Mutex):** impedir que dois jobs rodem simultaneamente na mesma impressora (o segundo cliente aguarda em fila até o primeiro fechar em `idle`).
  - **Validação de webhook e limites de upload:** sempre confirmar o status do pagamento diretamente na API do gateway Pix (nunca confiar só no payload do webhook), limitar upload (ex.: 25 MB / 50 páginas) e manter Xerox/ADF no fluxo *"digitalizar primeiro → contar páginas reais → gerar Pix depois"*.
- [ ] **`pdf_tools.py` — Imagens e RG/CNH em 300 DPI:**
  - Garantir `A4_DPI = 300.0`, `A4_W = 2480`, `A4_H = 3508`, `quality=95` e contraste suave em `image_to_a4_pdf` e `id_front_back_to_a4_pdf`.
- [ ] **`scanner_io.py` — Captura eSCL em 300 DPI:**
  - Verificar XML de envio para `/eSCL/ScanJobs` (vidro e ADF) e garantir `XResolution=300` e `YResolution=300` tanto para Xerox quanto para Digitalização em PDF.
- [ ] **`ui.py` — UX de pagamento no celular (`#stepPix`) e atalho `/visor`:**
  - Colocar **Copiar código Pix (Copia e Cola)** como ação principal com passo a passo curto.
  - Recolher o QR Code dentro de um `<details>` opcional (*"Outra pessoa vai pagar? Mostrar QR Code"*), preservando os IDs `#pixQrSvg`, `#pixCode`, `#btnCopyPix` e `#btnMockPay`.
  - Inserir botão `<a class="btn sec" href="/visor">Editar Visor</a>` no card **Acesso do Cliente (QR Code)** do `/admin`.

### Fase 2 — Bateria de Testes Físicos na MX611dhe (Modo `MOCK`)

- [ ] **Foto + RG/CNH:** confirmar ausência de pontilhado (300 DPI + PostScript 600 DPI + 1200 IQ) e fechamento `COMPLETED` sem estorno falso.
- [ ] **PDF Frente e Verso (Duplex):** conferir se o incremento do contador SNMP bate com `duplex_counter_mode` (`per_face` vs `per_sheet`) na MX611dhe.
- [ ] **Xerox e Digitalização (eSCL):** testar vidro e ADF; confirmar qualidade do Xerox e garantir que a Digitalização entrega PDF colorido no celular sem alterar o contador físico.
- [ ] **Simulação de falhas e anti-fraude:**
  - Puxar bandeja antes do pagamento → bloqueia novos pedidos no cliente e `/parceiro`.
  - Abrir porta no meio da impressão → entra em `AWAITING_RECOVERY`; fechando a porta, conclui sem estornar o que já saiu.
  - Desplugar cabo de rede no meio da impressão → marca `PENDING_AUDIT` sem devolver dinheiro indevidamente.
- [ ] **Hardening Físico e EWS da MX611dhe:**
  - Bloqueio real do painel touchscreen e teclas físicas em *Configurações → Segurança* com senha forte.
  - Desativar porta USB frontal no EWS + instalar trava física barata (~R$ 5).
  - Desativar WSD, Telnet, FTP, AirPrint/mDNS e SNMP write; trocar community `public` por string própria.
  - Ativar TCP/IP Access Control aceitando conexões (`9100`, `161`, `80`) **apenas** do IP do roteador (`192.168.50.1`).
  - Subir imagem final do `/visor` na proporção exata do miolo (margens = `0`, sem faixas brancas laterais).

### Fase 3 — Validação Financeira Real (Pré-Piloto)

- [ ] Trocar gateway `MOCK` para **Mercado Pago** (ou **Inter PJ** com mTLS `.crt`/`.key`) no `/admin`.
- [ ] **Teste real 1 (R$ 0,10):** pagar via Pix Copia e Cola no app do banco e validar confirmação automática + impressão.
- [ ] **Teste real 2 (R$ 0,10 + falha real):** validar estorno proporcional real na conta bancária.
- [ ] Alterar PINs padrão (`/admin` e `/parceiro`) e conferir exportação CSV + resumo de repasse para WhatsApp.

### Fase 4 — Arquitetura de Produção, Rede VPN e Estrutura Física (Linux / Docker)

- [ ] **Migração de banco:** sair do SQLite para **PostgreSQL** com suporte multi-máquinas (`machine_id`), *advisory locks* por impressora e backup diário via `pg_dump` fora da VPS.
- [ ] **Stack Docker centralizado (`docker-compose.yml`):**
  - `app`: FastAPI + Ghostscript Linux (preferir WireGuard no host Linux ou `network_mode: "service:wg-easy"` para alcançar `10.8.0.x` sem rotas manuais).
  - `db`: PostgreSQL com volume persistente (nunca expor porta `5432`).
  - `vpn`: WireGuard (`wg-easy` com painel restrito a `127.0.0.1:51821`, acesso apenas via túnel SSH).
  - `proxy`: Caddy com domínio fixo e HTTPS automático (elimina `trycloudflare.com` e troca de QR Code).
- [ ] **Hardening da VPS Linux:** Ubuntu/Debian LTS, SSH somente por chave (sem senha/root), `fail2ban`, `unattended-upgrades`, UFW liberando apenas `80/tcp`, `443/tcp` e `51820/udp`, e alertas no Telegram (VPN offline > 3 min, `PENDING_AUDIT`, `REFUND_ERROR`, suprimentos < 15%).
- [ ] **Roteador VPN em campo (sem Raspberry Pi):** usar **MikroTik hAP lite (`RB941-2nD-TC`)** com o template blindado `infra/mikrotik_ponto_template.rsc` (portas `ether3`/`ether4` desativadas, DHCP desligado após fixar `192.168.50.10`, impressora sem acesso à internet, administração apenas via VPN `10.8.0.1` e Netwatch auto-recuperável).
- [ ] **Estrutura física no ponto piloto:** instalar sobre **móvel/balcão compacto com compartimento inferior trancado a chave** e tampa traseira cobrindo as portas AC e RJ45 da MX611 (nunca colocar o roteador dentro da carcaça da impressora por calor e blindagem metálica). Acomodar dentro do gabinete trancado: MikroTik + nobreak/filtro de linha + resmas de papel A4.