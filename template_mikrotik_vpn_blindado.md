# ==============================================================================
# TOTEM PRINT — TEMPLATE BLINDADO MIKROTIK hAP lite (RB941-2nD / RB941-2nD-TC)
# RouterOS v7.x — Ponto Piloto (Ex.: tabacaria_01)
# ==============================================================================
# ARQUITETURA:
#   - ether1 (WAN) : Cabo de rede da internet da loja (DHCP Client)
#                    (Para usar Wi-Fi da loja em vez de cabo, configurar wlan1
#                     em modo station e mover o dhcp-client/NAT para wlan1)
#   - ether2 (LAN) : Cabo direto para a Lexmark MX611dhe (IP FIXO 192.168.50.10)
#   - ether3/ether4: DESATIVADAS fisicamente (impede plugar notebook na loja)
#   - wg-totem     : Túnel WireGuard para a VPS (IP deste ponto: 10.8.0.11/24)
#
# IMPORTANTE ANTES DE COLAR NO TERMINAL DO MIKROTIK:
#   1. Substitua os 5 campos entre <...> pelos dados reais da VPS e deste ponto.
#   2. Na Lexmark MX611dhe (EWS), configure IP estático:
#        IP: 192.168.50.10 | Máscara: 255.255.255.0 | Gateway: 192.168.50.1
#        TCP/IP Access Control: permitir 9100, 161, 80 SOMENTE de 192.168.50.1
# ==============================================================================

# 1. IDENTIDADE E SENHA FORTE DO ROTEADOR
/system identity set name="totem-tabacaria-01"
/user set admin password="<SENHA_FORTE_ADMIN_MIKROTIK>"

# 2. DESATIVAR PORTAS FÍSICAS SOBRANDO E WI-FI LOCAL (SEGURANÇA FÍSICA)
/interface ethernet set [find default-name=ether3] disabled=yes comment="DESATIVADA - SEGURANCA"
/interface ethernet set [find default-name=ether4] disabled=yes comment="DESATIVADA - SEGURANCA"
/interface wireless disable [find default-name=wlan1]

# 3. REDE WAN (INTERNET DA LOJA VIA CABO NA ETHER1)
/ip dhcp-client add interface=ether1 disabled=no use-peer-dns=yes add-default-route=yes

# 4. REDE LAN ISOLADA (SOMENTE ETHER2 -> IMPRESSORA 192.168.50.10)
# DHCP Server mantido DESATIVADO em produção: impressora usa IP estático.
/ip address add address=192.168.50.1/24 interface=ether2 comment="LAN Impressora"

# 5. TÚNEL WIREGUARD PARA A VPS CENTRAL
/interface wireguard add name=wg-totem listen-port=51820 private-key="<CHAVE_PRIVADA_DESTE_ROTEADOR>"
/ip address add address=10.8.0.11/24 interface=wg-totem comment="IP VPN deste ponto"
/interface wireguard peers add interface=wg-totem \
    public-key="<CHAVE_PUBLICA_DA_VPS>" \
    endpoint-address="<IP_OU_DOMINIO_DA_VPS>" \
    endpoint-port=51820 \
    allowed-address=10.8.0.0/24 \
    persistent-keepalive=25s \
    comment="VPS Central Totem Print"

# 6. NAT 1-PARA-1 (VPS -> 10.8.0.11 REDIRECIONA PARA A MX611 192.168.50.10)
# Somente as portas estritamente necessárias: 9100 (Print), 161 (SNMP), 80 (eSCL/EWS)
/ip firewall nat
add chain=dstnat in-interface=wg-totem protocol=tcp dst-port=9100 action=dst-nat to-addresses=192.168.50.10 to-ports=9100 comment="RAW Print 9100"
add chain=dstnat in-interface=wg-totem protocol=udp dst-port=161  action=dst-nat to-addresses=192.168.50.10 to-ports=161  comment="SNMP 161"
add chain=dstnat in-interface=wg-totem protocol=tcp dst-port=80   action=dst-nat to-addresses=192.168.50.10 to-ports=80   comment="eSCL / EWS 80"

# Masquerade na saída para a LAN: a MX611 enxerga o tráfego da VPS como vindo de 192.168.50.1
add chain=srcnat out-interface=ether2 dst-address=192.168.50.10 action=masquerade comment="Masquerade VPN->MX611"

# 7. FIREWALL BLINDADO
/ip firewall filter
# Input (tráfego destinado ao próprio MikroTik)
add chain=input connection-state=established,related action=accept
add chain=input in-interface=wg-totem src-address=10.8.0.1 action=accept comment="Admin APENAS da VPS via VPN"
add chain=input action=drop comment="Bloqueia todo o resto (WAN e LAN nao administram o roteador)"

# Forward (tráfego atravessando o roteador)
add chain=forward connection-state=established,related action=accept
add chain=forward in-interface=wg-totem out-interface=ether2 dst-address=192.168.50.10 action=accept comment="VPS -> Impressora"
add chain=forward in-interface=ether2 out-interface=ether1 action=drop comment="BLOQUEIA impressora de acessar a internet (evita update firmware)"
add chain=forward action=drop comment="Drop padrao"

# 8. DESATIVAR SERVIÇOS ADMINISTRATIVOS INSEGUROS / DESNECESSÁRIOS
/ip service disable telnet,ftp,www,api,api-ssl
/ip service set ssh address=10.8.0.1/32
/ip service set winbox address=10.8.0.1/32
/tool mac-server set allowed-interface-list=none
/tool mac-server mac-winbox set allowed-interface-list=none
/ip neighbor discovery-settings set discover-interface-list=none

# 9. WATCHDOG (NETWATCH) — RECONECTA O WIREGUARD SOZINHO SE A INTERNET DA LOJA OSCILAR
/tool netwatch add host=10.8.0.1 interval=30s timeout=3s \
    down-script="/interface wireguard disable wg-totem; :delay 2s; /interface wireguard enable wg-totem; :log warning \"WireGuard reiniciado pelo Netwatch\"" \
    comment="Auto-recuperacao VPN"

# 10. RELÓGIO NTP (LOGS PRECISOS)
/system ntp client set enabled=yes
/system ntp client servers add address=a.st1.ntp.br
/system clock set time-zone-name=America/Sao_Paulo