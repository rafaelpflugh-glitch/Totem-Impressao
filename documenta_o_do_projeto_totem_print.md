# Totem Print — Documentação Técnica, Estado Atual e Roadmap de Produção

> **Propósito deste documento:** Consolidar a arquitetura atual (protótipo Windows), registrar os bugs/pendências exatos da bancada e estruturar o plano de migração para produção (Linux, Docker, PostgreSQL e VPN) de forma clara para versionamento no GitHub e continuidade no **Antigravity**.

---

## 1. Visão Geral do Projeto

O **Totem Print** é um sistema de autoatendimento para impressão, xerox e digitalização em multifuncionais corporativas, operado 100% pelo celular do cliente via **Pix** — sem cadastro, sem aplicativo e sem intervenção dos funcionários da loja parceira.

### Diferenciais Técnicos
- **Auditoria Física via SNMP:** lê o contador vitalício da impressora antes e depois de cada trabalho.
- **Estorno Automático (Anti-prejuízo):** se houver atolamento, falta de papel, porta aberta ou divergência no contador físico durante o job, o sistema tenta devolver o Pix automaticamente (com retry e alerta `REFUND_ERROR` em caso de falha de rede).
- **Scanner Remoto via Rede (eSCL / AirScan):** permite tirar xerox e digitalizar para PDF (colorido ou P&B) direto pelo celular, mesmo com o painel físico da impressora bloqueado.
- **Privacidade (LGPD):** arquivos dos clientes são removidos imediatamente após a impressão ou expirados em 15 minutos.

---

## 2. Estado Atual — Fase 1 (Bancada Windows + SQLite)

O protótipo está rodando localmente em Windows (`C:\totem-print\bloco2_mvp`) via `iniciar_totem.bat` na porta `8080`, conectado a uma multifuncional **Lexmark MX611dhe** (`192.168.14.134`).

### Stack Atual
- **Backend:** Python 3.11+, FastAPI, Uvicorn.
- **Banco de Dados:** SQLite (`totem.db` em modo WAL).
- **Monitoramento e Hardware:** SNMP (UDP 161), IPP (631) / RAW (TCP 9100), eSCL (`/eSCL/ScanJobs`).
- **Processamento de Arquivos:** `pypdf`, `Pillow`, `pillow-heif`, `qrcode`.
- **Acesso Externo (4G/5G):** `cloudflared` (Quick Tunnel dinâmico `trycloudflare.com`).

### Estrutura de Arquivos
| Arquivo | Função |
| :--- | :--- |
| `app.py` | API FastAPI, rotas, webhooks Pix, fila de impressão e watchdog SNMP. |
| `database.py` | Persistência SQLite (`settings`, `jobs`, `maintenance_logs`, `counter_audits`) e relatórios financeiros. |
| `ui.py` | Interfaces web: Cliente (`/` e `/p/{machine_id}`), Técnico (`/admin`) e Parceiro (`/parceiro`). |
| `screen_designer.py` | Editor visual `/visor` para gerar a arte do QR Code e enviar mensagem PJL à barra da impressora. |
| `pix_gateway.py` | Integração Pix com modos `MOCK` (teste grátis), `MERCADO_PAGO` e `INTER_PJ` (mTLS). |
| `snmp_monitor.py` | Leitura SNMP de motor, contador físico, flags de erro e níveis de suprimentos. |
| `printer_io.py` | Envio de impressão com auditoria de contador antes/depois (alvo atual de correção PCL6). |
| `scanner_io.py` | Acionamento do vidro e do alimentador superior (ADF) via eSCL. |
| `pdf_tools.py` | Contagem, recorte de intervalo de páginas e montagem de fotos / RG-CNH em A4. |
| `tunnel_manager.py` | Sobe o `cloudflared` e captura a URL HTTPS para gerar o QR Code automaticamente. |
| `iniciar_totem.bat` | Inicializador local no Windows. |

### Interfaces e Acessos (Bancada)
- **Cliente:** `http://127.0.0.1:8080/` (ou link HTTPS do QR Code).
- **Painel Técnico:** `http://127.0.0.1:8080/admin` (PIN padrão `1234`) — telemetria SNMP, modo manutenção, página de teste, histórico, fechamento financeiro (CSV/WhatsApp) e configurações.
- **Portal da Loja:** `http://127.0.0.1:8080/parceiro` (PIN padrão `0000`) — visão limpa de faturamento, repasse e alertas amigáveis (ex.: repor papel), sem dados técnicos.
- **Editor do Visor:** `http://127.0.0.1:8080/visor` — ajuste de dimensões, textos e geração da imagem de fundo da tela.

---

## 3. Diagnóstico Atual e Pendências para o Antigravity

### O que já está validado
- Comunicação ponta a ponta (QR Code → celular → confirmação → envio à impressora).
- Telemetria SNMP ao vivo (contador físico, toner, unidade de imagem, kit manutenção, detecção de porta aberta/bandeja).
- Separação das interfaces Técnico, Parceiro e Cliente + relatórios financeiros.
- Remoção dos ícones da Tela de Início na MX611dhe (visor limpo exibindo apenas a imagem de fundo com o QR Code).

### Pendências Críticas (Ordem de Ataque)
1. **BUG CRÍTICO — Impressão saindo "lixo" (`%PDF-1.4` em texto bruto):**
   - **Sintoma:** A MX611 imprime o código-fonte do PDF (`%PDF-1.4 / % created by Pillow PDF driver ...`) em formato de texto "escadinha".
   - **Causa:** A impressora recebe os bytes, mas o interpretador/SmartSwitch trata o fluxo como texto PCL5 em vez de PDF.
   - **Ação no Antigravity:** Verificar no `printer_io.py` se o Ghostscript (`gswin64c.exe`) está sendo efetivamente encontrado e invocado para converter o PDF em **PCL6 (`pxlmono`)** antes do envio na porta `9100` (e adicionar log explícito no terminal mostrando qual caminho/executável foi usado em cada job, além de testar também `ps2write` / PostScript caso necessário).
2. **Validação do Scanner (eSCL) e Estorno Automático:**
   - Testar **Tirar Xerox** (vidro e ADF) e **Digitalizar para PDF Colorido** pelo celular.
   - Simular falha física (abrir porta frontal durante impressão) para confirmar transição automática para `REFUNDED`.
3. **Ajuste Fino do Visor (`/visor`):**
   - Adicionar botão/link direto para `/visor` dentro do `/admin` (`ui.py`).
   - Cravar a resolução exata do miolo central da MX611 (baseada na proporção larga do arquivo de referência `CPA_Tela_GrupoCPA_Opcao1_TopoEsquerdo.png`, com margens `0`) para eliminar as faixas brancas laterais.
4. **Bloqueio Físico da MX611dhe (EWS Clássico):**
   - Mapear as opções reais em *Configurações → Segurança* no EWS da MX611 para exigir PIN técnico no painel e teclas físicas sem bloquear impressão em rede (9100/631) nem scanner eSCL.
5. **Teste Real de Pix:**
   - Validar cobrança e estorno real de R$ 0,10 em produção com `MERCADO_PAGO` ou `INTER_PJ`.

---

## 4. Arquitetura de Produção — Diretrizes do Chefe de TI (Fase 2)

Após a validação completa do protótipo no Windows, o sistema migrará para uma arquitetura centralizada, resiliente e pronta para escalar para múltiplas lojas (ex.: `tabacaria_01`, `condominio_01`, etc.).

### Visão Coesa da Arquitetura Final
```text
[Celular do Cliente (4G/5G)]
        │ HTTPS (Domínio Fixo)
        ▼
┌──────────────────────────────────────────────────────────┐
│            SERVIDOR CENTRAL LINUX (DOCKER)               │
│                                                          │
│  [caddy] ──► [app: FastAPI + Ghostscript PCL6]           │
│                     │                 │                  │
│                     ▼                 ▼                  │
│            [db: PostgreSQL]   [vpn: WireGuard]           │
└───────────────────────────────────────│──────────────────┘
                                        │ Túnel WireGuard (atravessa CGNAT)
                                        ▼
                       ┌────────────────────────────────┐
                       │  Roteador VPN na Loja (~R$200) │
                       │  (Cudy / MikroTik / GL.iNet)   │
                       └────────────────│───────────────┘
                                        │ Cabo de Rede (IP Fixo + NAT 1:1)
                                        ▼
                         [Multifuncional Lexmark na Loja]
```

### Decisões Técnicas Consolidadas

| Pilar (Ideia TI) | Decisão Arquitetural | Justificativa Prática |
| :--- | :--- | :--- |
| **Pular o Raspberry Pi (Servidor Central + VPN)** | **Não colocar computador/Raspberry Pi nas lojas.** Usar apenas **1 roteador compacto com cliente WireGuard nativo** (ex.: Cudy WR1300/WR3000, MikroTik hEX Lite ou GL.iNet) atrás de cada impressora. | Reduz custo por ponto (R$ 160–300 vs. R$ 500+), elimina corrupção de cartão SD em quedas de energia, atravessa CGNAT da internet da loja sem mexer no roteador do cliente e centraliza 100% da manutenção. Cada loja ganha um IP fixo na VPN (ex.: `10.8.0.11`, `10.8.0.12`) fazendo NAT direto para a impressora. |
| **Linux + Docker (Containers Separados)** | Separar a infraestrutura do servidor central em containers independentes via `docker-compose.yml`: **`app`** (FastAPI + Ghostscript), **`db`** (PostgreSQL 16), **`vpn`** (WireGuard / `wg-easy`) e **`proxy`** (Caddy HTTPS). | Isolamento de falhas, reinício automático (`restart: unless-stopped`), deploy idêntico em qualquer VPS/servidor Linux e domínio fixo HTTPS (o QR Code no visor nunca mais muda e webhooks Pix ficam estáveis). |
| **Banco de Dados PostgreSQL** | Migrar o `database.py` de SQLite para **PostgreSQL** com pool de conexões (`psycopg2`) e volume persistente. | Suporta múltiplas impressoras e acessos simultâneos (clientes + `/admin` + `/parceiro`) sem trava de escrita, além de backups padronizados com `pg_dump`. |
| **Ghostscript (PCL6) em vez de PPD / CUPS** | Manter a rasterização de PDFs para **PCL6 (`pxlmono`)** dentro do container `app` via Ghostscript, enviando direto na porta `9100`. | Dispensa instalar CUPS e gerenciar arquivos **PPD** específicos para cada modelo de impressora; resolve definitivamente páginas de "lixo" em boletos/PDFs de celular e mantém o controle exato da auditoria SNMP. |
| **SDK (Lexmark eSF)** | Não depender de compilação de app próprio via eSF SDK. | O firmware de produção da Lexmark exige **assinatura digital oficial** nos arquivos `.fls`. Para tela cheia sem barras: usar `.fls` oficial assinado (*Background and Idle Screen*) se disponível na MX611, ou usar modelos com *Display Customization* nativo (como a série MX621) em campo. |

---

## 5. Checklist de Execução (Do Protótipo à Produção)

- [ ] **Etapa 1 — Versionamento:** Criar `.gitignore` (bloqueando `totem.db`, `venv/`, `certs/`, `.env`, `*.ucf`) e subir o projeto no GitHub (`main`).
- [ ] **Etapa 2 — Motor de Impressão (Antigravity):** Garantir que o `printer_io.py` converta e imprima via Ghostscript PCL6 com sucesso na MX611 (Página de Teste + PDF real + RG/CNH).
- [ ] **Etapa 3 — Validação Completa no Windows:** Testar Xerox/Scan (eSCL), estorno em falha física, ajuste final do `/visor` e Pix real de R$ 0,10.
- [ ] **Etapa 4 — Containerização:** Migrar `database.py` para PostgreSQL e empacotar `app` + `db` + `vpn` + `proxy` em `docker-compose.yml`.
- [ ] **Etapa 5 — Multi-Máquinas & Campo:** Adaptar tabelas/rotas para múltiplas impressoras, configurar o primeiro roteador WireGuard em bancada e implantar no primeiro ponto parceiro.