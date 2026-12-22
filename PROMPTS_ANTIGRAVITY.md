# Roteiro de Prompts Econômicos para o Antigravity

> **Objetivo:** gastar o mínimo possível de créditos no Antigravity.
> **Regra de ouro:** rode **1 prompt por sessão limpa** (chat novo), sempre limitando quais arquivos o agente deve ler. Só avance para o próximo prompt depois de rodar os testes e fazer `git commit`.

---

## Antes de abrir o Antigravity (Checklist de Economia)

1. Confirme que `venv/`, `totem.db`, `certs/` e `*.pdf` estão no `.gitignore` (evita indexação inútil).
2. Crie uma branch de trabalho antes da Fase 4:
   - Prompts 1, 2 e 3 podem rodar direto na `main` (mantêm **Windows + SQLite** funcionando na bancada).
   - Antes do Prompt 4, crie a branch de produção: `git checkout -b feat/prod-postgres-docker`.
3. Nunca peça *"leia o projeto todo"*. Cole exatamente o prompt da etapa abaixo.

---

## Prompt 1 — Qualidade Máxima, Scanner 300 DPI e UX Mobile (`ui.py` + `scanner_io.py`)

```text
Leia APENAS os arquivos: ui.py, scanner_io.py, snmp_monitor.py e ANTIGRAVITY_HANDOFF.md (seção Fase 1).
NÃO altere banco de dados nem crie arquivos Docker. Salve tudo em UTF-8 sem BOM.

Execute exatamente estas 5 tarefas:
1. ui.py (#stepPix): coloque o botão "Copiar código Pix (Copia e Cola)" em destaque no topo com passo a passo curto (3 linhas), adicione fallback de cópia (textarea + execCommand) caso navigator.clipboard falhe, e recolha o #pixQrSvg dentro de um <details> ("Outra pessoa vai pagar? Mostrar QR Code"). Preserve todos os IDs JS existentes.
2. ui.py (persistência mobile): salve o job_id ativo no localStorage (e ?job= na URL) ao criar/pagar um pedido. Ao recarregar a página (quando o cliente volta do app do banco), consulte GET /api/jobs/{id} e restaure automaticamente o passo atual (Pix, Imprimindo ou Concluído). Limpe o localStorage ao cancelar ou concluir.
3. ui.py (/admin): adicione o botão <a class="btn sec" href="/visor">Editar Visor</a> no card "Acesso do Cliente (QR Code)".
4. Corrija o mojibake "Kit manutenÃ§Ã£o" exibido no card SNMP (verifique snmp_monitor.py e ui.py).
5. scanner_io.py: garanta resolução XResolution=300 e YResolution=300 no XML eSCL (vidro e ADF), garanta DELETE explícito na URL do job eSCL dentro de um bloco finally (evita 409/503 preso) e retorne mensagem clara em português se o ADF estiver vazio.

Ao final, valide a sintaxe com `python -m py_compile ui.py scanner_io.py snmp_monitor.py` e resuma em 5 linhas o que mudou.
```

---

## Prompt 2 — Blindagem Anti-Fraude, Idempotência e Testes (`printer_io.py` + `app.py` + `pytest`)

```text
Leia APENAS os arquivos: printer_io.py, app.py, db.py e ANTIGRAVITY_HANDOFF.md (seções Regras Obrigatórias e Anti-Fraude).
Mantenha compatibilidade total com Windows + SQLite e com Ghostscript ps2write 600 DPI via porta 9100.

Execute exatamente estas tarefas:
1. printer_io.py:
   - Mantenha `-sDEVICE=ps2write -r600 /DeviceGray` e adicione `-dDownsampleColorImages=false`, `-dDownsampleGrayImages=false`, `-dDownsampleMonoImages=false`, `-dJPEGQ=95`.
   - No PJL, adicione `@PJL SET ECONOMODE=OFF`, `@PJL SET RESOLUTION=600` e `@PJL SET LIMAGEENHANCE=ON`.
   - No loop de auditoria SNMP: verifique `delta >= expected_total` SEMPRE ANTES de qualquer flag de erro (se a folha já saiu, retorna SUCCESS).
   - Se ocorrer `doorOpen` ou `inputTrayMissing` durante o job, entre em espera de recuperação de até 60s antes de falhar (se fecharem e concluir, retorna SUCCESS).
   - NUNCA retorne erro de estorno automático quando a impressora ficar `offline` após o envio TCP 9100; retorne status `PENDING_AUDIT`.
2. app.py e db.py:
   - Trate o status `PENDING_AUDIT` sem disparar estorno automático (registre alerta e mantenha pendente de auditoria).
   - Implemente estorno estritamente proporcional: `nao_impressas = max(0, expected_total - actual_delta)` (devolve apenas o que não saiu).
   - Garanta idempotência na confirmação Pix: transição `PENDING_PIX -> PAID` via UPDATE atômico verificando rowcount == 1 (evita impressão duplicada por webhook repetido).
   - Trave fila por máquina (Lock em memória no MVP) para impedir dois jobs simultâneos disputando o contador SNMP.
   - Se chegar confirmação Pix para job já `EXPIRED`, dispare estorno automático imediato (`LATE_PAYMENT_REFUND`).
   - Adicione startup recovery ao subir o FastAPI para tratar jobs presos em `PAID`/`PRINTING`.
3. Crie `tests/test_antifraud.py` usando pytest e mocks (sem impressora real) cobrindo: (a) porta aberta após folha sair = SUCCESS; (b) cabo desconectado/offline após envio = PENDING_AUDIT sem estorno; (c) falha na folha 3 de 5 = estorno proporcional de 2 páginas; (d) webhook duplicado = imprime apenas 1 vez; (e) Pix após expiração = estorno automático.

Rode `pytest -v` e só encerre quando todos os testes estiverem passando.
```

---

## Prompt 3 — Alertas Proativos (Telegram) e Robustez de Arquivos (`pdf_tools.py` + `alerts.py`)

```text
Leia APENAS os arquivos: pdf_tools.py, app.py e tunnel_manager.py.

Execute exatamente estas tarefas:
1. tunnel_manager.py: adicione `--protocol http2` nos argumentos do cloudflared para evitar travamentos em redes corporativas que bloqueiam QUIC (UDP 7844).
2. pdf_tools.py:
   - Confirme 300 DPI (2480x3508, quality=95) em fotos e RG/CNH.
   - Trate corretamente imagens CMYK, RGBA, WebP, PNG 16-bit e HEIC convertendo para RGB sobre fundo branco antes de virar escala de cinza.
   - Adicione alerta/validação para PDFs protegidos por senha, corrompidos ou com limite acima de 50 páginas (recusar antes de gerar Pix).
3. Crie `alerts.py` (leve, usando apenas urllib/httpx já presente no projeto) para enviar alertas assíncronos para Telegram (se `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID` estiverem definidos) nos eventos: `PENDING_AUDIT`, `REFUND_ERROR`, toner < 15% e impressora offline > 3 min (com anti-spam de 30 min por evento). Conecte no `app.py`.
4. Adicione testes unitários em `tests/test_pdf_tools.py` cobrindo PNG transparente, CMYK e PDF inválido, e rode `pytest -v`.
```

---

## Prompt 4 — Migração Multi-Máquinas para PostgreSQL (Rodar na branch `feat/prod-postgres-docker`)

```text
Leia APENAS os arquivos: db.py, app.py, infra/schema_postgres.sql e TOTEM_PRINT_SPEC.md (seção Banco de Dados).
NÃO altere printer_io.py, pdf_tools.py ou scanner_io.py.

Execute exatamente estas tarefas:
1. Refatore a camada de acesso em `db.py` para suportar `DATABASE_URL`:
   - Se `DATABASE_URL` começar com `postgresql://`, use `psycopg` (v3) com pool de conexões seguindo `infra/schema_postgres.sql` (suporte a múltiplas máquinas via `machine_id`).
   - Se `DATABASE_URL` não estiver definida, mantenha fallback para SQLite local (`totem.db`) para não quebrar a bancada Windows.
2. Substitua o Lock em memória da fila de impressão por `pg_advisory_lock(hashtext(machine_id))` quando rodando em PostgreSQL (mantendo o Lock em memória no SQLite).
3. Atualize as rotas `/p/{machine_id}`, `/parceiro` e `/admin` para respeitar `machine_id` dinamicamente.
4. Rode `pytest -v` garantindo que todos os testes anteriores continuam passando.
```

---

## Prompt 5 — Empacotamento Final Linux/Docker + VPN (Rodar na branch `feat/prod-postgres-docker`)

```text
Leia APENAS os arquivos: infra/Dockerfile, infra/docker-compose.yml, infra/Caddyfile, infra/.env.example, requirements.txt e app.py (apenas rotas /health e startup).

Execute exatamente estas tarefas:
1. Garanta que exista endpoint `GET /health` retornando 200 OK com status do banco (usado pelo HEALTHCHECK do Dockerfile).
2. Revise `infra/Dockerfile` e `infra/docker-compose.yml` para garantir que o container `app` consiga alcançar a sub-rede WireGuard `10.8.0.0/24` (via rede do host ou `network_mode: "service:wg-easy"` com Caddy roteando para o serviço certo) sem precisar configurar rotas manuais no kernel.
3. Atualize `requirements.txt` fixando apenas dependências necessárias (incluindo `psycopg[binary]` e `pytest`).
4. Escreva um guia curto `DEPLOY_LINUX.md` com os comandos exatos de subida na VPS Ubuntu (UFW, `.env`, `docker compose up -d`, túnel SSH para o painel `wg-easy` e cron de backup `pg_dump`).
```
