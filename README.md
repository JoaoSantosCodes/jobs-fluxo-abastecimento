# Jobs Fluxo Abastecimento People — DPSP

Painel web local (porta `8041`, **100% stdlib Python**) para monitoramento de incidentes ativos nos Jobs do Fluxo de Abastecimento People, com abertura de chamado no GLPI e geração de mensagem WhatsApp formatada.

## Funcionalidades

- **Painel de incidentes em tempo real** — lista todos os problemas ativos do Zabbix relacionados aos jobs do fluxo de abastecimento (grupo `JOBS PEOPLE` ou prefixos `DSP_`, `DFSP_`, `DPSP_`, `WMS`, `OMS`, etc.)
- **KPIs** — total de incidentes, críticos (Alto/Desastre), alertas (Médio/Aviso) e horário de última atualização
- **Abertura de chamado GLPI** — clique em "Abrir Chamado" em qualquer incidente para criar automaticamente no GLPI (grupo C-DPSP-INFRA-CC, tipo Incidente, prioridade Alta)
- **Mensagem WhatsApp** — após abrir o chamado, a mensagem é gerada automaticamente no formato:

```
🔴 INCIDENTE - FLUXO ABASTECIMENTO

Job: DFSP_VFCAGT
Status: Em Falha
Início: 03/12/2026 14:32
Duração: 1h 15m
Chamado GLPI: #12345
Responsável: Wipro
```

- **WhatsApp Geral** — botão no header gera um resumo de todos os incidentes ativos de uma vez
- **Auto-refresh** — atualiza os incidentes automaticamente a cada 60 segundos
- **Tema Dark/Light** — alternável no header

## Como iniciar

```
Iniciar_Jobs_Abastecimento.bat
```

Ou diretamente:
```
python server.py
```

Acesse: `http://127.0.0.1:8041`

## Credenciais

As credenciais são lidas automaticamente na seguinte ordem:

1. **Windows Credential Manager** — targets `DPSP_JobsAbastecimento_ZabbixAPI` e `DPSP_JobsAbastecimento_GLPIAPI`
2. **.env local** — arquivo `.env` na raiz do projeto (copie `.env.example`)
3. **.env dos projetos irmãos** — `zabbix-automacao/.env` e `portal-command/backend/.env`
4. **Fallback** — tokens salvos pelos robôs Claro/Vivo

Se os outros projetos DPSP já estão configurados, geralmente **não precisa configurar nada**.

## Endpoints da API

| Método | Rota | Descrição |
|--------|------|-----------|
| `GET`  | `/api/health` | Status do servidor |
| `GET`  | `/api/config` | Configurações Zabbix/GLPI |
| `GET`  | `/api/incidents` | Lista incidentes ativos (cache 60s) |
| `GET`  | `/api/incidents?force=1` | Força busca ao vivo no Zabbix |
| `GET`  | `/api/whatsapp/batch` | Resumo WhatsApp de todos os incidentes |
| `POST` | `/api/ticket/open` | Abre chamado no GLPI |
| `POST` | `/api/whatsapp/format` | Formata mensagem WhatsApp individual |
| `POST` | `/api/config/test-zabbix` | Testa conexão com o Zabbix |
| `POST` | `/api/config/test-glpi` | Testa conexão com o GLPI |
| `POST` | `/api/incidents/refresh` | Força refresh do cache |

> Todos os `POST` exigem cabeçalho `X-DPSP-Jobs: 1`.

## Ajuste do filtro de jobs

Edite `config.py` para ajustar quais jobs são monitorados:

```python
JOBS_HOST_GROUP   = "JOBS PEOPLE"   # grupo de hosts no Zabbix
JOBS_NAME_FILTERS = ("DSP_", "DFSP_", "WMS", "OMS", ...)  # prefixos de fallback
```
